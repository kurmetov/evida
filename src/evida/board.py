"""Data access layer (Board): runs index, live streaming, compare/delta, docs tree, provenance & datasets.

Independent of HTTP so the CLI and tests can use Board directly without starting a server.
Supports both structured ``runs/<experiment>/<run_id>/`` and legacy flat ``runs/<run_id>/`` layouts.
"""

from __future__ import annotations

import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from . import datasets as ds
from .config import Config
from .tracking import (
    STEP_KEYS,
    Run,
    _dump,
    _safe_segment,
    append_registry,
    config_hash,
    registry_record,
    write_registry,
)

SAFE_NAME = re.compile(r"^[\w.-]+$")
SAFE_DOC_PATH = re.compile(r"^[\w.-]+(?:/[\w.-]+)*$")
RUN_ID_RE = re.compile(r"\b\d{8}-\d{6}_[\w.-]+\b")
TEXT_SUFFIXES = {".md", ".csv", ".json", ".jsonl", ".diff", ".txt", ".log", ".yaml", ".yml", ".toml"}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(errors="replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def flatten_dict(obj: dict[str, Any], prefix: str = "", out: dict[str, Any] | None = None) -> dict[str, Any]:
    if out is None:
        out = {}
    for k, v in (obj or {}).items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict) and v:
            flatten_dict(v, key, out)
        else:
            out[key] = v
    return out


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v)))


def _is_numeric_map(obj: Any) -> bool:
    return isinstance(obj, dict) and len(obj) >= 2 and all(_is_num(v) for v in obj.values())


def _is_numeric_vec(obj: Any) -> bool:
    return isinstance(obj, list) and len(obj) >= 2 and all(_is_num(v) for v in obj)


def _is_numeric_matrix(obj: Any) -> bool:
    return (
        isinstance(obj, list)
        and len(obj) >= 2
        and all(isinstance(row, list) and len(row) == len(obj[0]) and len(row) >= 2 and all(_is_num(v) for v in row)
                for row in obj)
    )


def _extract_vectors(summary: dict[str, Any], prefix: str = "") -> dict[str, dict[str, Any]]:
    """Find vector/per-class dicts, numeric lists, and 2D matrices inside summary.json."""
    out: dict[str, dict[str, Any]] = {}
    for k, v in (summary or {}).items():
        if k in ("status", "elapsed_s"):
            continue
        key = f"{prefix}.{k}" if prefix else str(k)
        if _is_numeric_matrix(v):
            out[key] = {"kind": "matrix", "value": v}
        elif _is_numeric_vec(v):
            out[key] = {"kind": "vector", "value": v}
        elif _is_numeric_map(v):
            out[key] = {"kind": "map", "value": v}
        elif isinstance(v, dict):
            out.update(_extract_vectors(v, key))
    return out


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _ci95_diff(xs: list[float], ys: list[float], paired: bool = False) -> dict[str, float] | None:
    """95% confidence interval for mean(ys) - mean(xs) (normal approx; zero deps)."""
    if paired and len(xs) == len(ys) and len(xs) >= 2:
        diffs = [b - a for a, b in zip(xs, ys)]
        m = statistics.fmean(diffs)
        sd = statistics.stdev(diffs)
        half = 1.96 * sd / math.sqrt(len(diffs))
        return {"delta": round(m, 6), "ci95": round(half, 6), "n": len(diffs), "paired": True}
    if len(xs) >= 2 and len(ys) >= 2:
        mx, my = statistics.fmean(xs), statistics.fmean(ys)
        vx = statistics.variance(xs)
        vy = statistics.variance(ys)
        se = math.sqrt(vx / len(xs) + vy / len(ys))
        return {"delta": round(my - mx, 6), "ci95": round(1.96 * se, 6), "n_a": len(xs), "n_b": len(ys), "paired": False}
    return None


class Board:
    """All data access, independent of HTTP (also used by the CLI)."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._tables = ds.LRU(16)
        self._graphs = ds.LRU(4)
        self._lock = threading.RLock()
        self._reg_sig: tuple[int, int] | None = None
        self._reg_map: dict[str, dict[str, Any]] = {}
        self._dir_cache: dict[str, tuple[tuple[int, int, int, int], dict[str, Any]]] = {}
        self._prereg_cache: dict[Path, tuple[tuple[int, int], str, list[str]]] = {}
        self._doc_title_cache: dict[Path, tuple[tuple[int, int], str]] = {}

    # --- run discovery & indexing --------------------------------------------
    def _scan_run_dirs(self) -> dict[str, Path]:
        """Discover all run dirs: both structured runs/<exp>/<run_id>/ and legacy runs/<run_id>/."""
        found: dict[str, Path] = {}
        if not self.cfg.runs.is_dir():
            return found
        for entry in self.cfg.runs.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if (entry / "meta.json").is_file():
                found[entry.name] = entry
                continue
            # Structured experiment folder: runs/<exp>/<run_id>/
            for sub in entry.iterdir():
                if sub.is_dir() and not sub.name.startswith(".") and (sub / "meta.json").is_file():
                    found[sub.name] = sub
        return found

    def _run_dir(self, run_id: str) -> Path | None:
        if not SAFE_NAME.match(run_id):
            return None
        # Fast path: check registry/cache dir hint first, then direct path, then scan.
        direct = self.cfg.runs / run_id
        if direct.is_dir() and (direct / "meta.json").is_file():
            return direct
        with self._lock:
            self._load_registry_locked()
            rec = self._reg_map.get(run_id)
            if rec and rec.get("dir"):
                cand = self.cfg.runs / rec["dir"]
                if cand.is_dir() and (cand / "meta.json").is_file():
                    return cand
        return self._scan_run_dirs().get(run_id)

    def _load_registry_locked(self) -> None:
        reg = self.cfg.runs / "registry.jsonl"
        try:
            st = reg.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            self._reg_sig = None
            self._reg_map = {}
            return
        if sig == self._reg_sig:
            return
        parsed: dict[str, dict[str, Any]] = {}
        try:
            for line in reg.read_text(errors="replace").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, dict) and rec.get("run_id"):
                    parsed[rec["run_id"]] = rec
        except OSError:
            parsed = {}
        self._reg_sig = sig
        self._reg_map = parsed

    def _status(self, d: Path, meta: dict[str, Any], summary: dict[str, Any]) -> str:
        if summary:
            return summary.get("status", "ok")
        pid = meta.get("pid")
        host = meta.get("host")
        if isinstance(pid, int) and host and host == platform.node():
            return "running" if _pid_alive(pid) else "incomplete"
        newest = 0.0
        for p in d.iterdir():
            if p.is_file():
                try:
                    newest = max(newest, p.stat().st_mtime)
                except OSError:
                    pass
        return "running" if time.time() - newest < self.cfg.running_window_s else "incomplete"

    def _read_run_entry(self, run_id: str, d: Path) -> dict[str, Any] | None:
        meta_p, sum_p = d / "meta.json", d / "summary.json"
        try:
            mst = meta_p.stat()
            m_sig = (mst.st_mtime_ns, mst.st_size)
        except OSError:
            return None
        try:
            sst = sum_p.stat()
            s_sig = (sst.st_mtime_ns, sst.st_size)
        except OSError:
            s_sig = (0, 0)

        sig = (*m_sig, *s_sig)
        # Use registry entry when finished and both meta.json & summary.json are not newer than registry.
        with self._lock:
            cached = self._dir_cache.get(run_id)
            if cached and cached[0] == sig and s_sig != (0, 0):
                return dict(cached[1])
            reg = self._reg_map.get(run_id)
            if (
                reg
                and s_sig != (0, 0)
                and self._reg_sig is not None
                and reg.get("started_at") is not None
                and "summary" in reg
                and max(m_sig[0], s_sig[0]) <= self._reg_sig[0]
            ):
                entry = {
                    "run_id": run_id,
                    "dir_rel": self._rel(d),
                    "experiment": reg.get("experiment"),
                    "tags": reg.get("tags", {}),
                    "config_hash": reg.get("config_hash"),
                    "started_at": reg.get("started_at"),
                    "git_commit": (reg.get("git_commit") or "")[:10],
                    "git_dirty": reg.get("git_dirty"),
                    "status": reg.get("status", "ok"),
                    "verdict": reg.get("verdict"),
                    "baseline": reg.get("baseline"),
                    "note": reg.get("note"),
                    "elapsed_s": reg.get("elapsed_s"),
                    "host": reg.get("host"),
                    "summary": reg.get("summary") or {},
                }
                self._dir_cache[run_id] = (sig, entry)
                return dict(entry)

        meta = _read_json(meta_p)
        if not meta:
            return None
        summary = _read_json(sum_p) if s_sig != (0, 0) else {}
        summary_metrics = {k: v for k, v in summary.items() if k not in ("status", "elapsed_s")}
        entry = {
            "run_id": run_id,
            "dir_rel": self._rel(d),
            "experiment": meta.get("experiment"),
            "tags": meta.get("tags", {}),
            "config_hash": meta.get("config_hash"),
            "started_at": meta.get("started_at"),
            "git_commit": (meta.get("git_commit") or "")[:10],
            "git_dirty": meta.get("git_dirty"),
            "status": self._status(d, meta, summary),
            "verdict": meta.get("verdict"),
            "baseline": meta.get("baseline"),
            "note": meta.get("note"),
            "elapsed_s": summary.get("elapsed_s"),
            "host": meta.get("host"),
            "summary": summary_metrics,
        }
        if s_sig != (0, 0):
            with self._lock:
                self._dir_cache[run_id] = (sig, entry)
        return dict(entry)

    def _compute_deltas(self, entries: list[dict[str, Any]]) -> None:
        by_id = {r["run_id"]: r for r in entries}
        flat_cache: dict[str, dict[str, Any]] = {}

        def flat_summary(r: dict[str, Any]) -> dict[str, Any]:
            rid = r["run_id"]
            if rid not in flat_cache:
                flat_cache[rid] = flatten_dict(r.get("summary") or {})
            return flat_cache[rid]

        for r in entries:
            base_id = r.get("baseline")
            if not base_id or base_id not in by_id:
                r["delta"] = {}
                continue
            cur = flat_summary(r)
            base = flat_summary(by_id[base_id])
            delta: dict[str, float] = {}
            for k, v in cur.items():
                bv = base.get(k)
                if _is_num(v) and _is_num(bv):
                    delta[k] = round(float(v) - float(bv), 6)
            r["delta"] = delta

    def _config_matches(self, run_id: str, wanted: dict[str, Any]) -> bool:
        d = self._run_dir(run_id)
        if d is None:
            return False
        flat = flatten_dict(_read_json(d / "config.json"))
        for k, v in wanted.items():
            if k not in flat:
                return False
            actual = flat[k]
            if actual == v:
                continue
            if _is_num(actual) and _is_num(v) and math.isclose(float(actual), float(v), rel_tol=1e-9, abs_tol=1e-12):
                continue
            if str(actual) != str(v):
                return False
        return True

    def runs(
        self,
        *,
        experiment: str | None = None,
        status: str | None = None,
        verdict: str | None = None,
        tag: list[str] | None = None,
        config_filter: dict[str, Any] | None = None,
        q: str | None = None,
        sort: str | None = None,
        asc: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock:
            self._load_registry_locked()
        dirs = self._scan_run_dirs()
        out: list[dict[str, Any]] = []
        for run_id in sorted(dirs, reverse=True):
            entry = self._read_run_entry(run_id, dirs[run_id])
            if entry is not None:
                out.append(entry)
        self._compute_deltas(out)
        cited_ids: set[str] = set()
        for f in self._prereg_files():
            cited_ids.update(RUN_ID_RE.findall(self._parsed_doc(f)[0]))
        for r in out:
            r["has_prereg"] = r["run_id"] in cited_ids

        if experiment:
            out = [r for r in out if r.get("experiment") == experiment]
        if status:
            out = [r for r in out if r.get("status") == status]
        if verdict:
            if verdict == "none":
                out = [r for r in out if not r.get("verdict")]
            else:
                out = [r for r in out if r.get("verdict") == verdict]
        if tag:
            for item in tag:
                if "=" in item:
                    k, v = item.split("=", 1)
                    out = [r for r in out if str((r.get("tags") or {}).get(k, "")) == v]
                else:
                    out = [r for r in out if item in (r.get("tags") or {})]
        if config_filter:
            out = [r for r in out if self._config_matches(r["run_id"], config_filter)]
        if q:
            needle = q.lower()
            matched = []
            for r in out:
                hay = " ".join(
                    str(x) for x in (
                        r.get("run_id"), r.get("experiment"), r.get("status"), r.get("verdict"),
                        r.get("note"), r.get("git_commit"),
                        *(f"{k}={v}" for k, v in (r.get("tags") or {}).items()),
                    ) if x
                ).lower()
                if needle in hay:
                    matched.append(r)
                    continue
                d = dirs.get(r["run_id"])
                if d is not None and needle in json.dumps(_read_json(d / "config.json"), ensure_ascii=False).lower():
                    matched.append(r)
            out = matched

        if sort:
            def sort_key(r: dict[str, Any]):
                if sort in ("run_id", "experiment", "status", "verdict", "started_at", "elapsed_s"):
                    val = r.get(sort)
                elif sort.startswith("delta."):
                    val = (r.get("delta") or {}).get(sort[6:])
                else:
                    val = flatten_dict(r.get("summary") or {}).get(sort)
                return (val is None, val if val is not None else "")

            # Put None values at the end regardless of sort direction.
            present = [r for r in out if sort_key(r)[0] is False]
            missing = [r for r in out if sort_key(r)[0] is True]
            try:
                present.sort(key=lambda r: sort_key(r)[1], reverse=not asc)
            except TypeError:
                present.sort(key=lambda r: str(sort_key(r)[1]), reverse=not asc)
            out = present + missing
        return out

    def resolve_run_id(self, ref: str) -> str:
        """Resolve a run selector: exact id, latest[:exp], @last, best:<metric>, min:<metric>, or unique prefix/substr."""
        if not ref:
            raise LookupError("empty run selector")
        if self._run_dir(ref) is not None:
            return ref
        if ref in ("latest", "@last"):
            all_runs = self.runs()
            if not all_runs:
                raise LookupError("no runs found")
            return all_runs[0]["run_id"]
        if ref.startswith("latest:"):
            exp = ref.split(":", 1)[1]
            matches = self.runs(experiment=exp)
            if not matches:
                raise LookupError(f"no runs found for experiment '{exp}'")
            return matches[0]["run_id"]
        if ref.startswith(("best:", "min:")):
            kind, metric = ref.split(":", 1)
            top = self.best(metric, minimize=(kind == "min"), n=1)
            if not top:
                raise LookupError(f"no ok runs with numeric metric '{metric}'")
            return top[0]["run_id"]
        dirs = sorted(self._scan_run_dirs(), reverse=True)
        pref = [rid for rid in dirs if rid.startswith(ref)]
        if len(pref) == 1:
            return pref[0]
        if len(pref) > 1:
            raise LookupError(f"ambiguous run prefix '{ref}': matches {', '.join(pref[:5])}")
        sub = [rid for rid in dirs if ref in rid]
        if len(sub) == 1:
            return sub[0]
        if len(sub) > 1:
            raise LookupError(f"ambiguous run selector '{ref}': matches {', '.join(sub[:5])}")
        raise LookupError(f"run not found: {ref}")

    def find_dup(
        self,
        config: dict[str, Any],
        *,
        experiment: str | None = None,
        exact: bool = False,
    ) -> list[dict[str, Any]]:
        """Find existing runs matching a full config hash (exact=True) or config key-value subset."""
        rows = self.runs(experiment=experiment)
        if not exact:
            return [r for r in rows if self._config_matches(r["run_id"], flatten_dict(config))]
        target_hash = config_hash(config)
        matches = []
        for r in rows:
            ch = r.get("config_hash")
            if not ch:
                d = self._run_dir(r["run_id"])
                ch = config_hash(_read_json(d / "config.json")) if d else ""
            if ch == target_hash:
                matches.append(r)
        return matches

    def brief(
        self,
        *,
        experiment: str | None = None,
        metric: str | None = None,
        n: int = 5,
    ) -> dict[str, Any]:
        """Compact R&D context snapshot for agents: best runs, active jobs, recent runs, and closed/rejected directions."""
        rows = self.runs(experiment=experiment)
        by_status: dict[str, int] = {}
        by_verdict: dict[str, int] = {}
        metric_counts: dict[str, int] = {}
        for r in rows:
            st = r.get("status") or "unknown"
            by_status[st] = by_status.get(st, 0) + 1
            vd = r.get("verdict")
            if vd:
                by_verdict[vd] = by_verdict.get(vd, 0) + 1
            for k, v in flatten_dict(r.get("summary") or {}).items():
                if _is_num(v):
                    metric_counts[k] = metric_counts.get(k, 0) + 1

        chosen_metric = metric
        if not chosen_metric:
            for c in self.cfg.summary_cols:
                if c in metric_counts:
                    chosen_metric = c
                    break
        if not chosen_metric and metric_counts:
            chosen_metric = sorted(metric_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

        def _slim(r: dict[str, Any]) -> dict[str, Any]:
            flat = flatten_dict(r.get("summary") or {})
            keep_metrics = {}
            cols = list(self.cfg.summary_cols)
            if chosen_metric and chosen_metric not in cols:
                cols.insert(0, chosen_metric)
            for c in cols[:4]:
                if c in flat:
                    keep_metrics[c] = flat[c]
            if not keep_metrics:
                for k, v in list(flat.items())[:3]:
                    if _is_num(v):
                        keep_metrics[k] = v
            item: dict[str, Any] = {
                "run_id": r["run_id"],
                "experiment": r["experiment"],
                "status": r["status"],
                "verdict": r.get("verdict"),
                "metrics": keep_metrics,
            }
            if r.get("delta") and chosen_metric and chosen_metric in r["delta"]:
                item["delta"] = r["delta"][chosen_metric]
            if r.get("note"):
                item["note"] = r["note"]
            if r.get("tags"):
                item["tags"] = r["tags"]
            return item

        best_runs = self.best(chosen_metric, experiment=experiment, status="ok", n=n) if chosen_metric else []
        active = [_slim(r) for r in rows if r.get("status") == "running"]
        closed = [_slim(r) for r in rows if r.get("verdict") in ("rejected", "closed")][: max(n * 2, 10)]
        recent = [_slim(r) for r in rows[:n]]

        prov_issues = None
        if self._prereg_files():
            prov_issues = len(self.audit_provenance()["issues"])

        return {
            "project": self.cfg.title,
            "experiment": experiment,
            "total_runs": len(rows),
            "by_status": by_status,
            "by_verdict": by_verdict,
            "metric": chosen_metric,
            "best": [_slim(r) for r in best_runs],
            "active": active,
            "recent": recent,
            "closed_directions": closed,
            "provenance_issues": prov_issues,
        }

    def best(
        self,
        metric: str,
        *,
        experiment: str | None = None,
        status: str | None = "ok",
        verdict: str | None = None,
        tag: list[str] | None = None,
        minimize: bool = False,
        n: int = 5,
    ) -> list[dict[str, Any]]:
        rows = self.runs(experiment=experiment, status=status, verdict=verdict, tag=tag)
        scored = []
        for r in rows:
            val = flatten_dict(r.get("summary") or {}).get(metric)
            if _is_num(val):
                scored.append((float(val), r))
        scored.sort(key=lambda pair: pair[0], reverse=not minimize)
        return [r for _, r in scored[:n]]

    # --- run mutations (verdict, close, reindex, archive) --------------------
    def set_verdict(
        self,
        run_id: str,
        verdict: str | None = None,
        note: str | None = None,
        baseline: str | None = None,
        *,
        update_verdict: bool = True,
        update_note: bool = False,
        update_baseline: bool = False,
    ) -> dict[str, Any] | None:
        d = self._run_dir(run_id)
        if d is None:
            return None
        meta_p = d / "meta.json"
        meta = _read_json(meta_p)
        if not meta:
            return None
        if update_verdict:
            meta["verdict"] = verdict or None
        if update_note:
            meta["note"] = note
        if update_baseline:
            meta["baseline"] = baseline or None
        _dump(meta_p, meta)
        sum_p = d / "summary.json"
        if sum_p.is_file():
            summary = _read_json(sum_p)
            rel_dir = str(d.relative_to(self.cfg.runs))
            append_registry(self.cfg.runs / "registry.jsonl", registry_record(meta, summary, rel_dir))
        with self._lock:
            self._dir_cache.pop(run_id, None)
        return self.run(run_id)

    def close_run(
        self,
        run_id: str,
        summary: dict[str, Any] | None = None,
        status: str = "partial",
        verdict: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        d = self._run_dir(run_id)
        if d is None:
            return None
        rec = Run.finalize(d, summary=summary, status=status, verdict=verdict, note=note, root=self.cfg.runs)
        with self._lock:
            self._dir_cache.pop(run_id, None)
        return rec

    def reindex(self) -> dict[str, Any]:
        """Rebuild registry.jsonl strictly from existing finished run directories."""
        dirs = self._scan_run_dirs()
        records: list[dict[str, Any]] = []
        skipped_unfinished = 0
        for run_id in sorted(dirs):
            d = dirs[run_id]
            meta = _read_json(d / "meta.json")
            summary = _read_json(d / "summary.json")
            if not meta:
                continue
            if not summary:
                skipped_unfinished += 1
                continue
            rel_dir = str(d.relative_to(self.cfg.runs))
            records.append(registry_record(meta, summary, rel_dir))
        write_registry(self.cfg.runs / "registry.jsonl", records)
        with self._lock:
            self._reg_sig = None
            self._dir_cache.clear()
        return {"indexed": len(records), "unfinished": skipped_unfinished}

    def archive(self, run_id: str, dest: str = "aside") -> dict[str, Any] | None:
        """Move a run directory out of runs/ into <project>/<dest>/ and reindex registry.jsonl."""
        d = self._run_dir(run_id)
        if d is None:
            return None
        dest_root = (self.cfg.project / dest).resolve()
        dest_root.mkdir(parents=True, exist_ok=True)
        target = dest_root / run_id
        if target.exists():
            target = dest_root / f"{run_id}_{int(time.time())}"
        shutil.move(str(d), str(target))
        # Clean up empty experiment folder if structured.
        if d.parent != self.cfg.runs and d.parent.is_dir() and not any(d.parent.iterdir()):
            d.parent.rmdir()
        idx = self.reindex()
        return {"run_id": run_id, "moved_to": str(target), **idx}

    # --- run detail, metrics, log, compare -----------------------------------
    def run(self, run_id: str) -> dict[str, Any] | None:
        d = self._run_dir(run_id)
        if d is None:
            return None
        meta, summary = _read_json(d / "meta.json"), _read_json(d / "summary.json")
        files = sorted(str(p.relative_to(d)) for p in d.rglob("*") if p.is_file())
        reports = {f: (d / f).read_text(errors="replace") for f in files if f.endswith(".md") and "/" not in f}
        file_sizes = {f: (d / f).stat().st_size for f in files if (d / f).is_file()}
        delta: dict[str, float] = {}
        base_id = meta.get("baseline")
        if base_id:
            bd = self._run_dir(base_id)
            if bd is not None:
                bsum = _read_json(bd / "summary.json")
                cur_f = flatten_dict({k: v for k, v in summary.items() if k not in ("status", "elapsed_s")})
                base_f = flatten_dict({k: v for k, v in bsum.items() if k not in ("status", "elapsed_s")})
                for k, v in cur_f.items():
                    bv = base_f.get(k)
                    if _is_num(v) and _is_num(bv):
                        delta[k] = round(float(v) - float(bv), 6)
        prereg = self.preregistration(run_id, meta.get("tags", {}), meta.get("experiment"))
        prereg_doc_name = None
        if prereg and self.cfg.docs:
            try:
                prereg_doc_name = (self.cfg.project / prereg["file"]).resolve().relative_to(
                    self.cfg.docs.resolve()).with_suffix("").as_posix()
            except ValueError:
                pass
        return {
            "run_id": run_id,
            "dir_rel": self._rel(d),
            "config": _read_json(d / "config.json"),
            "meta": meta,
            "summary": summary,
            "delta": delta,
            "status": self._status(d, meta, summary),
            "has_log": (d / "stdout.log").is_file(),
            "files": files,
            "file_sizes": file_sizes,
            "reports": reports,
            "preregistration": prereg,
            "prereg_doc_name": prereg_doc_name,
        }

    def metrics(self, run_id: str, offset: int | None = None, tail: int | None = None) -> list[dict] | dict[str, Any] | None:
        d = self._run_dir(run_id)
        if d is None:
            return None
        path = d / "metrics.jsonl"
        if not path.exists():
            return {"rows": [], "total": 0} if offset is not None else []
        rows = []
        for line in path.read_text(errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                pass  # partially written last line of a running job
        if offset is not None:
            start = max(0, offset)
            return {"rows": rows[start:], "total": len(rows)}
        if tail is not None and tail > 0:
            return rows[-tail:]
        return rows

    def log_tail(self, run_id: str, offset: int | None = None, tail: int = 65536) -> dict[str, Any] | None:
        d = self._run_dir(run_id)
        if d is None:
            return None
        path = d / "stdout.log"
        if not path.is_file():
            return {"exists": False, "text": "", "offset": 0, "size": 0}
        size = path.stat().st_size
        start = max(0, size - max(1024, min(tail, 1 << 20))) if offset is None else min(max(0, offset), size)
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(1 << 20)
        return {
            "exists": True,
            "text": data.decode("utf-8", errors="replace"),
            "offset": start + len(data),
            "size": size,
            "truncated": offset is None and start > 0,
        }

    def file(self, run_id: str, rel: str) -> str | None:
        d = self._run_dir(run_id)
        if d is None:
            return None
        p = (d / rel).resolve()
        if d.resolve() not in p.parents or not p.is_file() or p.suffix not in TEXT_SUFFIXES:
            return None
        return p.read_text(errors="replace")

    def compare(self, run_ids: list[str]) -> dict[str, Any] | None:
        runs = []
        for rid in run_ids:
            r = self.run(rid)
            if r is not None:
                runs.append(r)
        if len(runs) < 2:
            return None

        # Scalar diff (config, tags, summary) + delta against run[0].
        flats = [
            flatten_dict({
                "tags": r["meta"].get("tags", {}),
                "meta": {k: r["meta"].get(k) for k in ("verdict", "baseline", "git_commit", "git_dirty") if r["meta"].get(k) is not None},
                "config": r["config"],
                "summary": r["summary"],
            })
            for r in runs
        ]
        all_keys = sorted({k for f in flats for k in f})
        scalars = []
        for k in all_keys:
            vals = [f.get(k) for f in flats]
            changed = len({json.dumps(v, sort_keys=True, default=str) for v in vals}) > 1
            deltas = [None]
            v0 = vals[0]
            for v in vals[1:]:
                deltas.append(round(float(v) - float(v0), 6) if _is_num(v0) and _is_num(v) else None)
            scalars.append({"key": k, "values": vals, "deltas": deltas, "changed": changed})

        # Compute 95% CI from per-seed/fold metrics.jsonl rows between run[0] and run[1] (when available).
        ci_by_metric: dict[str, dict[str, float]] = {}
        m0 = self.metrics(runs[0]["run_id"]) or []
        m1 = self.metrics(runs[1]["run_id"]) or []
        if isinstance(m0, list) and isinstance(m1, list) and m0 and m1:
            # Find final row per seed/fold (ignore intermediate steps).
            def _final_by_seed(rows: list[dict]) -> dict[str, dict]:
                step_k = next((k for k in ("step", "epoch", "global_step") if any(k in r for r in rows)), None)
                seed_k = next((k for k in ("seed", "fold") if any(k in r for r in rows)), None)
                if not seed_k:
                    return {}
                by_s: dict[str, dict] = {}
                for r in rows:
                    if seed_k not in r:
                        continue
                    sk = str(r[seed_k])
                    prev = by_s.get(sk)
                    if prev is None or (step_k and r.get(step_k, -1) >= prev.get(step_k, -1)):
                        by_s[sk] = r
                return by_s

            s0, s1 = _final_by_seed(m0), _final_by_seed(m1)
            if len(s0) >= 2 and len(s1) >= 2:
                shared_seeds = sorted(set(s0) & set(s1))
                num_keys = {
                    k for r in (*s0.values(), *s1.values()) for k, v in r.items()
                    if k not in ("_t", "seed", "fold", *STEP_KEYS) and _is_num(v)
                }
                for mk in sorted(num_keys):
                    if len(shared_seeds) >= 2:
                        xs = [float(s0[s][mk]) for s in shared_seeds if _is_num(s0[s].get(mk)) and _is_num(s1[s].get(mk))]
                        ys = [float(s1[s][mk]) for s in shared_seeds if _is_num(s0[s].get(mk)) and _is_num(s1[s].get(mk))]
                        ci = _ci95_diff(xs, ys, paired=True)
                    else:
                        xs = [float(r[mk]) for r in s0.values() if _is_num(r.get(mk))]
                        ys = [float(r[mk]) for r in s1.values() if _is_num(r.get(mk))]
                        ci = _ci95_diff(xs, ys, paired=False)
                    if ci:
                        ci_by_metric[mk] = ci

        # Structured vectors / maps / matrices (e.g. per-class recall, confusion_matrix).
        vec_maps = [_extract_vectors(r["summary"]) for r in runs]
        vec_keys = sorted({k for vm in vec_maps for k in vm})
        vectors: list[dict[str, Any]] = []
        for k in vec_keys:
            present = [vm.get(k) for vm in vec_maps]
            kind = next((p["kind"] for p in present if p is not None), None)
            if kind == "map":
                subkeys = sorted({sk for p in present if p and p["kind"] == "map" for sk in p["value"]})
                rows_v = []
                for sk in subkeys:
                    vs = [p["value"].get(sk) if (p and p["kind"] == "map") else None for p in present]
                    ds_ = [None] + [
                        round(float(v) - float(vs[0]), 6) if _is_num(vs[0]) and _is_num(v) else None
                        for v in vs[1:]
                    ]
                    rows_v.append({"label": sk, "values": vs, "deltas": ds_})
                vectors.append({"key": k, "kind": "map", "rows": rows_v})
            elif kind == "vector":
                max_len = max((len(p["value"]) for p in present if p and p["kind"] == "vector"), default=0)
                rows_v = []
                for idx in range(max_len):
                    vs = [p["value"][idx] if (p and p["kind"] == "vector" and idx < len(p["value"])) else None for p in present]
                    ds_ = [None] + [
                        round(float(v) - float(vs[0]), 6) if _is_num(vs[0]) and _is_num(v) else None
                        for v in vs[1:]
                    ]
                    rows_v.append({"label": str(idx), "values": vs, "deltas": ds_})
                vectors.append({"key": k, "kind": "vector", "rows": rows_v})
            elif kind == "matrix":
                mats = [p["value"] if (p and p["kind"] == "matrix") else None for p in present]
                diff_mat = None
                if mats[0] is not None and mats[1] is not None and len(mats[0]) == len(mats[1]) and len(mats[0][0]) == len(mats[1][0]):
                    diff_mat = [
                        [round(float(mats[1][i][j]) - float(mats[0][i][j]), 6) for j in range(len(mats[0][0]))]
                        for i in range(len(mats[0]))
                    ]
                vectors.append({"key": k, "kind": "matrix", "matrices": mats, "diff": diff_mat})

        return {
            "runs": [
                {
                    "run_id": r["run_id"],
                    "experiment": r["meta"].get("experiment"),
                    "status": r["status"],
                    "verdict": r["meta"].get("verdict"),
                    "baseline": r["meta"].get("baseline"),
                    "tags": r["meta"].get("tags", {}),
                }
                for r in runs
            ],
            "scalars": scalars,
            "ci95": ci_by_metric,
            "vectors": vectors,
        }

    # --- docs & preregistration (recursive + cached) -------------------------
    def _prereg_files(self) -> list[Path]:
        files: list[Path] = []
        if self.cfg.prereg:
            for p in self.cfg.prereg:
                if p.is_file():
                    files.append(p)
                elif p.is_dir():
                    files.extend(sorted(p.rglob("*.md")))
        elif self.cfg.docs:
            files = sorted(self.cfg.docs.rglob("*.md"))
        seen: set[Path] = set()
        out = []
        for f in files:
            rf = f.resolve()
            if rf not in seen:
                seen.add(rf)
                out.append(f)
        return out

    def _parsed_doc(self, f: Path) -> tuple[str, list[str]]:
        try:
            st = f.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return "", []
        with self._lock:
            cached = self._prereg_cache.get(f)
            if cached and cached[0] == sig:
                return cached[1], cached[2]
        text = f.read_text(errors="replace")
        sections = [s for s in re.split(r"(?m)^(?=## )", text) if s.startswith("## ")]
        with self._lock:
            self._prereg_cache[f] = (sig, text, sections)
        return text, sections

    def preregistration(self, run_id: str, tags: dict, experiment: str | None = None) -> dict | None:
        """Find the doc section or standalone experiment file citing this run_id or matching its tag."""
        files = self._prereg_files()
        parsed = [(f, *self._parsed_doc(f)) for f in files]

        # 1. Exact run_id match (boundary-checked so foo_exp doesn't match foo_exp-2).
        id_re = re.compile(rf"(?<![\w.-]){re.escape(run_id)}(?![\w.-])")
        for f, text, sections in parsed:
            if not id_re.search(text):
                continue
            for s in sections:
                if id_re.search(s):
                    return {"file": str(f.relative_to(self.cfg.project)), "text": s}
            return {"file": str(f.relative_to(self.cfg.project)), "text": text}

        # 2. Match by prereg_tag (e.g. tags["step"] == "E1"):
        #    prefer `## E1 ...`, else standalone file whose `# E1 ...` heading or filename stem matches.
        tag = tags.get(self.cfg.prereg_tag)
        if tag:
            tag_s = str(tag)
            pat_h2 = re.compile(rf"## {re.escape(tag_s)}(\s|$|[·:\-])")
            pat_h1 = re.compile(rf"^# {re.escape(tag_s)}(\s|$|[·:\-])", re.M)
            for f, _text, sections in parsed:
                for s in sections:
                    if pat_h2.match(s):
                        return {"file": str(f.relative_to(self.cfg.project)), "text": s}
            for f, text, _sections in parsed:
                if f.stem == tag_s or f.stem.startswith(f"{tag_s}_") or f.stem.startswith(f"{tag_s}-") or pat_h1.search(text):
                    return {"file": str(f.relative_to(self.cfg.project)), "text": text}

        # 3. Fallback: standalone file in experiments/ matching experiment name.
        if experiment:
            for f, text, _sections in parsed:
                if f.stem == experiment:
                    return {"file": str(f.relative_to(self.cfg.project)), "text": text}
        return None

    def _doc_title(self, p: Path, default: str) -> str:
        """First `# ` heading; cached by (mtime_ns, size) so docs() doesn't reread every file."""
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        with self._lock:
            c = self._doc_title_cache.get(p)
            if c and c[0] == sig:
                return c[1]
        text = p.read_text(errors="replace")
        title = next((l.lstrip("# ").strip() for l in text.splitlines() if l.startswith("# ")), default)
        with self._lock:
            self._doc_title_cache[p] = (sig, title)
        return title

    @staticmethod
    def _doc_sort_key(name: str) -> tuple[int, list[tuple[int, int | str]]]:
        stem = Path(name).stem.lower()
        is_index = 0 if stem in ("index", "readme") else 1
        parts = [(0, int(p)) if p.isdigit() else (1, p.lower()) for p in re.split(r"(\d+)", name)]
        return (is_index, parts)

    def prereg_registry(self) -> list[dict[str, Any]]:
        """Every prereg file with the runs it cites (found) and mentions (missing)."""
        by_id = {r["run_id"]: r for r in self.runs()}
        docs_root = self.cfg.docs.resolve() if self.cfg.docs else None
        files = sorted(self._prereg_files(), key=lambda f: self._doc_sort_key(self._rel(f) or f.name))
        out = []
        for f in files:
            doc_name = None
            if docs_root:
                try:
                    doc_name = f.resolve().relative_to(docs_root).with_suffix("").as_posix()
                except ValueError:
                    pass
            text, _ = self._parsed_doc(f)
            title = next((l.lstrip("# ").strip() for l in text.splitlines() if l.startswith("# ")), f.stem)
            cited, missing = [], []
            for rid in dict.fromkeys(RUN_ID_RE.findall(text)):
                r = by_id.get(rid)
                if r:
                    cited.append({k: r.get(k) for k in ("run_id", "experiment", "status", "verdict", "started_at")})
                else:
                    missing.append(rid)
            out.append({"file": self._rel(f) or f.name, "doc_name": doc_name, "title": title,
                        "cited_runs": cited, "missing_runs": missing})
        return out

    def docs(self) -> list[dict[str, str]]:
        if not self.cfg.docs:
            return []
        all_paths = sorted(self.cfg.docs.rglob("*.md"))
        by_name: dict[str, Path] = {}
        for p in all_paths:
            rel = p.relative_to(self.cfg.docs)
            if any(part.startswith(".") for part in rel.parts):
                continue
            name = rel.with_suffix("").as_posix()
            by_name[name] = p

        # Ordering: doc_order entries can match exact doc names OR folder prefixes (e.g. "experiments").
        pinned = {entry for entry in self.cfg.doc_order if entry in by_name}
        ordered: list[str] = []
        for entry in self.cfg.doc_order:
            if entry in by_name and entry not in ordered:
                ordered.append(entry)
            prefix = entry.rstrip("/") + "/"
            for name in sorted(by_name, key=self._doc_sort_key):
                if name.startswith(prefix) and name not in ordered:
                    ordered.append(name)
        for name in sorted(by_name, key=self._doc_sort_key):
            if name not in ordered:
                ordered.append(name)

        out = []
        for name in ordered:
            title = self._doc_title(by_name[name], Path(name).name)
            group = "" if name in pinned else (name.rsplit("/", 1)[0] if "/" in name else "")
            out.append({"name": name, "title": title, "group": group})
        return out

    def doc(self, name: str) -> dict | None:
        if not self.cfg.docs or not SAFE_DOC_PATH.match(name) or ".." in name.split("/"):
            return None
        p = (self.cfg.docs / f"{name}.md").resolve()
        root = self.cfg.docs.resolve()
        if root not in p.parents or not p.is_file():
            return None
        return {"name": name, "path": str(p.relative_to(self.cfg.project)), "text": p.read_text(errors="replace")}

    def docs_bundle(self, group: str | None = None) -> dict[str, Any]:
        """All docs (or one folder group such as 'experiments') with full markdown text."""
        want = (group or "").strip().strip("/")
        if want == "all":
            want = ""
        prefix = f"{want}/" if want else ""
        items: list[dict[str, Any]] = []
        for meta in self.docs():
            if want and meta["group"] != want and not meta["name"].startswith(prefix):
                continue
            full = self.doc(meta["name"])
            if full:
                items.append({**meta, "path": full["path"], "text": full["text"]})
        return {"group": want or "all", "count": len(items), "docs": items}

    def docs_markdown(self, *, name: str | None = None, group: str | None = None) -> tuple[str, str] | None:
        """Return (filename, markdown) for a single doc or a combined bundle."""
        if name:
            d = self.doc(name)
            if not d:
                return None
            return f"{_safe_segment(Path(name).name)}.md", d["text"]
        bundle = self.docs_bundle(group)
        if not bundle["docs"]:
            return None
        parts = [f"<!-- {d['path']} -->\n\n{d['text'].strip()}" for d in bundle["docs"]]
        label = bundle["group"] if bundle["group"] != "all" else "all-docs"
        fname = f"{_safe_segment(self.cfg.title)}-{_safe_segment(label)}.md"
        return fname, "\n\n---\n\n".join(parts) + "\n"

    def create_prereg(
        self,
        exp_id: str,
        title: str,
        *,
        hypothesis: str | None = None,
        prediction: str | None = None,
        failure: str | None = None,
        dest_dir: str | None = None,
    ) -> dict[str, Any]:
        """Create a structured per-experiment pre-registration file under docs/experiments/."""
        if dest_dir:
            base = (self.cfg.project / dest_dir).resolve()
        else:
            prereg_dir = next((p for p in self.cfg.prereg if p.is_dir() or not p.suffix), None)
            base = prereg_dir if prereg_dir is not None else ((self.cfg.docs or (self.cfg.project / "docs")) / "experiments")
        base.mkdir(parents=True, exist_ok=True)
        slug = _safe_segment(title.lower())[:48]
        fname = f"{_safe_segment(exp_id)}_{slug}.md" if slug else f"{_safe_segment(exp_id)}.md"
        path = base / fname
        if path.exists():
            raise FileExistsError(f"pre-registration already exists: {path.relative_to(self.cfg.project)}")
        lines = [f"# {exp_id} · {title}", ""]
        if hypothesis:
            lines += [f"**Hypothesis.** {hypothesis}", ""]
        if prediction:
            lines += [f"**Prediction.** {prediction}", ""]
        if failure:
            lines += [f"**Failure criterion.** {failure}", ""]
        lines += ["**Run:** (pending)", "", "**Result.** (pending)", ""]
        path.write_text("\n".join(lines))
        return {"id": exp_id, "path": str(path.relative_to(self.cfg.project))}

    def link_run(self, run_id: str, doc_ref: str, *, result: str | None = None) -> dict[str, Any]:
        """Attach ``run_id`` (and optional result summary) to an experiment pre-registration doc."""
        if self._run_dir(run_id) is None:
            raise LookupError(f"run not found: {run_id}")
        target: Path | None = None
        cand = (self.cfg.project / doc_ref)
        if cand.is_file():
            target = cand
        elif self.cfg.docs and (self.cfg.docs / f"{doc_ref}.md").is_file():
            target = self.cfg.docs / f"{doc_ref}.md"
        else:
            for f in self._prereg_files():
                if f.stem == doc_ref or f.stem.startswith(f"{doc_ref}_") or f.stem.startswith(f"{doc_ref}-"):
                    target = f
                    break
        if target is None:
            raise LookupError(f"pre-registration doc not found: {doc_ref}")

        text = target.read_text(errors="replace")
        if run_id not in text:
            if "**Run:** (pending)" in text:
                text = text.replace("**Run:** (pending)", f"**Run:** `{run_id}`", 1)
            elif re.search(r"^\*\*Run:\*\*", text, re.M):
                text = re.sub(r"^(\*\*Run:\*\*.*)$", rf"\1, `{run_id}`", text, count=1, flags=re.M)
            else:
                text = text.rstrip() + f"\n\n**Run:** `{run_id}`\n"
        if result:
            if "**Result.** (pending)" in text:
                text = text.replace("**Result.** (pending)", f"**Result.** {result}", 1)
            else:
                text = text.rstrip() + f"\n\n**Result.** {result}\n"
        target.write_text(text)
        with self._lock:
            self._prereg_cache.pop(target, None)
        return {"run_id": run_id, "file": str(target.relative_to(self.cfg.project))}

    # --- provenance audit ----------------------------------------------------
    def audit_provenance(self) -> dict[str, Any]:
        """Verify cited run_ids in prereg docs exist, are ok, clean, with live git commits, and find uncited ok runs."""
        runs_by_id = {r["run_id"]: r for r in self.runs()}
        cited: dict[str, list[str]] = {}
        for f in self._prereg_files():
            text, _ = self._parsed_doc(f)
            rel = str(f.relative_to(self.cfg.project))
            for rid in RUN_ID_RE.findall(text):
                cited.setdefault(rid, [])
                if rel not in cited[rid]:
                    cited[rid].append(rel)

        # Check git commit reachability once per distinct commit.
        commit_ok: dict[str, bool] = {}

        def _commit_live(sha: str) -> bool:
            if not sha:
                return False
            if sha not in commit_ok:
                r = subprocess.run(
                    ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
                    cwd=self.cfg.project, capture_output=True,
                )
                commit_ok[sha] = r.returncode == 0
            return commit_ok[sha]

        issues: list[dict[str, Any]] = []
        checked: list[dict[str, Any]] = []
        for rid, files in sorted(cited.items()):
            r = runs_by_id.get(rid)
            if r is None:
                entry = {"run_id": rid, "files": files, "ok": False, "problems": ["missing_run"]}
                checked.append(entry)
                issues.append(entry)
                continue
            problems: list[str] = []
            if r.get("status") != "ok":
                problems.append(f"status={r.get('status')}")
            if r.get("git_dirty"):
                problems.append("git_dirty=true")
            d = self._run_dir(rid)
            full_sha = (_read_json(d / "meta.json").get("git_commit") or "") if d else ""
            if full_sha and not _commit_live(full_sha):
                problems.append(f"commit_not_found={full_sha[:10]}")
            entry = {
                "run_id": rid, "files": files, "status": r.get("status"),
                "verdict": r.get("verdict"), "git_commit": full_sha[:10],
                "git_dirty": r.get("git_dirty"), "ok": not problems, "problems": problems,
            }
            checked.append(entry)
            if problems:
                issues.append(entry)

        uncited_ok = [
            {"run_id": r["run_id"], "experiment": r["experiment"], "verdict": r.get("verdict")}
            for r in runs_by_id.values()
            if r.get("status") == "ok" and r["run_id"] not in cited
        ]
        return {
            "prereg_files": [str(f.relative_to(self.cfg.project)) for f in self._prereg_files()],
            "cited_count": len(cited),
            "ok": len(issues) == 0,
            "issues": issues,
            "checked": checked,
            "uncited_ok": uncited_ok,
        }

    # --- datasets ------------------------------------------------------------
    def _data_roots(self) -> list[Path]:
        roots = [r for r in self.cfg.datasets if r.is_dir()]
        for d in self._scan_run_dirs().values():
            art = d / "artifacts"
            if art.is_dir():
                roots.append(art)
        return roots

    def _resolve_data(self, rel: str | None) -> Path | None:
        if not rel:
            return None
        p = (self.cfg.project / rel).resolve()
        allowed = [r.resolve() for r in [*self.cfg.datasets, self.cfg.runs]]
        if not p.is_file() or not any(r == p or r in p.parents for r in allowed):
            return None
        return p

    def datasets(self) -> list[dict]:
        return ds.list_datasets(self._data_roots(), self.cfg.project)

    def dataset(self, rel: str | None, member: str | None) -> dict | None:
        p = self._resolve_data(rel)
        if p is None:
            return None
        fmt, kind, _ = ds.detect(p)
        info: dict[str, Any] = {"path": rel, "format": fmt, "kind": kind, "size": p.stat().st_size, "member": member}
        try:
            if kind == "unsafe":
                raise ds.DatasetError(f"{fmt} files are not loaded: unpickling can execute arbitrary code")
            if kind == "graph":
                info["members"] = []
                info["graph"] = True
                return info

            def _load():
                mems, is_g, src = ds.inspect_file(p, member)
                assert src is not None
                return mems, is_g, ds.summarize_table(src)

            mems, is_g, t = self._tables.get(ds.file_key(p, member, "summary"), _load)
            info["members"] = mems
            info["graph"] = is_g
            info.update(
                columns=t.columns, stats=t.stats, rows_scanned=t.rows_scanned,
                total_rows=t.total_rows, total_exact=t.total_exact, preview=ds.to_json_rows(t.preview),
            )
        except ds.DatasetError as e:
            info["error"] = str(e)
        except (OSError, ValueError, UnicodeDecodeError) as e:
            info["error"] = f"cannot read {p.name}: {e}"
        return info

    def dataset_rows(self, rel: str | None, member: str | None, offset: int, limit: int) -> dict | None:
        p = self._resolve_data(rel)
        if p is None:
            return None
        try:
            src = ds.open_table(p, member)
            return {
                "columns": src.columns, "offset": offset,
                "rows": ds.to_json_rows(ds.page(src, offset, max(1, min(limit, 500)))),
            }
        except (ds.DatasetError, OSError, ValueError) as e:
            return {"error": str(e)}

    def dataset_columns(self, rel: str | None) -> dict | None:
        p = self._resolve_data(rel)
        if p is None:
            return None
        try:
            return {"columns": ds.read_columns(p)}
        except (ds.DatasetError, OSError, ValueError) as e:
            return {"error": str(e)}

    def dataset_audit(
        self,
        rel: str | None,
        member: str | None = None,
        compare_rel: str | None = None,
        text_col: str | None = None,
        label_col: str | None = None,
    ) -> dict | None:
        p = self._resolve_data(rel)
        if p is None:
            return None
        cp = self._resolve_data(compare_rel) if compare_rel else None
        if compare_rel and cp is None:
            return {"error": f"comparison dataset not found: {compare_rel}"}
        try:
            key = ds.file_key(
                p, "audit", member,
                ds.file_key(cp) if cp is not None else None,
                text_col, label_col,
            )

            def _run():
                src = ds.open_table(p, member)
                csrc = ds.open_table(cp) if cp is not None else None
                res = ds.audit_table(src, text_col=text_col, label_col=label_col, compare_src=csrc)
                if compare_rel:
                    res["compare_path"] = compare_rel
                return res

            return self._tables.get(key, _run)
        except (ds.DatasetError, OSError, ValueError, UnicodeDecodeError) as e:
            return {"error": str(e)}

    def graph(self, rel: str | None, member: str | None, node: str | None, hops: int, max_nodes: int,
              nodes_rel: str | None = None, node_id: str | None = None) -> dict | None:
        p = self._resolve_data(rel)
        if p is None:
            return None
        try:
            base = self._graphs.get(ds.file_key(p, member), lambda: ds.load_graph(p))
            g, attrs_note = base, None
            np_ = self._resolve_data(nodes_rel)
            if np_ is not None and node_id:
                def attach():
                    g2 = base.clone()
                    ds.attach_node_attrs(g2, ds.open_table(np_), node_id)
                    return g2
                g = self._graphs.get(ds.file_key(p, member, str(np_), node_id), attach)
                attrs_note = f"{nodes_rel} ({node_id})"
            summary = self._tables.get(
                ds.file_key(p, member, "graph-summary", str(nodes_rel), node_id),
                lambda: ds.graph_summary(g),
            )
            sample = ds.graph_sample(g, node, max(1, min(hops, 4)), max(10, min(max_nodes, 1000)))
            return {"summary": summary, "sample": sample, "node_attrs_from": attrs_note}
        except ds.DatasetError as e:
            return {"error": str(e)}
        except (OSError, ValueError, StopIteration, IndexError) as e:
            return {"error": f"cannot read graph: {e}"}

    # --- misc ----------------------------------------------------------------
    def client_config(self) -> dict[str, Any]:
        return {
            "title": self.cfg.title,
            "lang": self.cfg.lang,
            "sync_label": self.cfg.sync_label,
            "has_docs": self.cfg.docs is not None,
            "runs": str(self.cfg.runs),
            "runs_rel": self._rel(self.cfg.runs),
            "summary_cols": self.cfg.summary_cols,
        }

    def _rel(self, p: Path) -> str | None:
        try:
            return str(p.resolve().relative_to(self.cfg.project.resolve()))
        except ValueError:
            return None

    def sync(self) -> dict[str, Any]:
        if not self.cfg.sync_command:
            return {"ok": False, "output": "sync is not configured"}
        try:
            r = subprocess.run(self.cfg.sync_command, shell=True, cwd=self.cfg.project,
                               capture_output=True, text=True, timeout=600)
            with self._lock:
                self._reg_sig = None
                self._dir_cache.clear()
            return {"ok": r.returncode == 0, "output": (r.stdout + r.stderr)[-4000:]}
        except (OSError, subprocess.TimeoutExpired) as e:
            return {"ok": False, "output": str(e)}
