"""Multi-project Research Hub: project registry, card summaries, and cross-project search.

Stores registered research projects and optional scan roots in:
    $EVIDA_HUB_CONFIG  (default: ~/.config/evida/projects.toml)

No database or background daemon: lazily instantiates one Board per registered project.
"""

from __future__ import annotations

import json
import os
import re
import threading
import tomllib
from pathlib import Path
from typing import Any

from .board import Board, _is_num, flatten_dict
from .config import CONFIG_NAME, load
from .tracking import _safe_segment

SKIP_SCAN = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "runs", "data", "artifacts"}
PROJECT_MARKERS = (CONFIG_NAME, "runboard.toml")


def hub_config_path() -> Path:
    env = os.environ.get("EVIDA_HUB_CONFIG")
    if env:
        return Path(env).expanduser().resolve()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "evida" / "projects.toml"


def load_hub_registry(path: Path | None = None) -> dict[str, list[str]]:
    cfg = path or hub_config_path()
    if not cfg.is_file():
        return {"projects": [], "roots": []}
    try:
        raw = tomllib.loads(cfg.read_text(errors="replace"))
    except (OSError, tomllib.TOMLDecodeError):
        return {"projects": [], "roots": []}
    projects = [str(Path(p).expanduser()) for p in (raw.get("projects") or []) if isinstance(p, str)]
    roots = [str(Path(r).expanduser()) for r in (raw.get("roots") or []) if isinstance(r, str)]
    return {"projects": projects, "roots": roots}


def save_hub_registry(projects: list[str], roots: list[str], path: Path | None = None) -> Path:
    cfg = path or hub_config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# evida Research Hub registry (auto-managed by `evida hub` and `evida init`)",
        "roots = [",
        *(f"  {json.dumps(str(r))}," for r in sorted(dict.fromkeys(roots))),
        "]",
        "projects = [",
        *(f"  {json.dumps(str(p))}," for p in sorted(dict.fromkeys(projects))),
        "]",
        "",
    ]
    tmp = cfg.with_suffix(".toml.tmp")
    tmp.write_text("\n".join(lines))
    tmp.replace(cfg)
    return cfg


def register_project(project_dir: str | Path, config_path: Path | None = None) -> Path:
    p = str(Path(project_dir).expanduser().resolve())
    reg = load_hub_registry(config_path)
    if p not in reg["projects"]:
        reg["projects"].append(p)
        save_hub_registry(reg["projects"], reg["roots"], config_path)
    return Path(p)


def unregister_project(target: str, config_path: Path | None = None) -> bool:
    reg = load_hub_registry(config_path)
    resolved = str(Path(target).expanduser().resolve())
    kept = [p for p in reg["projects"] if p != target and p != resolved and Path(p).name != target]
    if len(kept) == len(reg["projects"]):
        return False
    save_hub_registry(kept, reg["roots"], config_path)
    return True


def add_scan_root(root_dir: str | Path, config_path: Path | None = None) -> Path:
    r = str(Path(root_dir).expanduser().resolve())
    reg = load_hub_registry(config_path)
    if r not in reg["roots"]:
        reg["roots"].append(r)
        save_hub_registry(reg["projects"], reg["roots"], config_path)
    return Path(r)


def _is_evida_project(d: Path) -> bool:
    if any((d / m).is_file() for m in PROJECT_MARKERS):
        return True
    runs = d / "runs"
    return runs.is_dir() and (
        (runs / "registry.jsonl").is_file()
        or any((sub / "meta.json").is_file() for sub in runs.iterdir() if sub.is_dir())
    )


def _discover_in_root(root: Path, max_depth: int = 2) -> list[Path]:
    found: list[Path] = []
    if not root.is_dir():
        return found
    if _is_evida_project(root):
        return [root]

    def walk(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(cur.iterdir())
        except OSError:
            return
        for sub in entries:
            if not sub.is_dir() or sub.name.startswith(".") or sub.name in SKIP_SCAN:
                continue
            if _is_evida_project(sub):
                found.append(sub)
            elif depth < max_depth:
                walk(sub, depth + 1)

    walk(root, 1)
    return found


def _snippet(text: str, needle: str, radius: int = 90) -> str:
    idx = text.lower().find(needle.lower())
    if idx < 0:
        return text[: radius * 2].strip().replace("\n", " ")
    lo = max(0, idx - radius)
    hi = min(len(text), idx + len(needle) + radius)
    frag = re.sub(r"\s+", " ", text[lo:hi]).strip()
    return ("…" if lo > 0 else "") + frag + ("…" if hi < len(text) else "")


class Hub:
    """Multi-project coordinator managing lazy Board instances across registered research repos."""

    def __init__(
        self,
        *,
        projects: list[str | Path] | None = None,
        roots: list[str | Path] | None = None,
        config_path: Path | None = None,
        use_registry: bool = True,
    ):
        self._config_path = config_path
        self._extra_projects = [Path(p).expanduser().resolve() for p in (projects or [])]
        self._extra_roots = [Path(r).expanduser().resolve() for r in (roots or [])]
        self._use_registry = use_registry
        self._lock = threading.RLock()
        self._boards: dict[str, Board] = {}
        self._slug_to_path: dict[str, Path] = {}
        self._path_to_slug: dict[Path, str] = {}
        self.refresh()

    def refresh(self) -> dict[str, Path]:
        raw_paths: list[Path] = []
        if self._use_registry:
            reg = load_hub_registry(self._config_path)
            raw_paths.extend(Path(p).expanduser().resolve() for p in reg["projects"])
            for r in reg["roots"]:
                raw_paths.extend(_discover_in_root(Path(r).expanduser().resolve()))
        raw_paths.extend(self._extra_projects)
        for r in self._extra_roots:
            raw_paths.extend(_discover_in_root(r))

        unique: list[Path] = []
        seen: set[Path] = set()
        for p in raw_paths:
            if p.is_dir() and p not in seen:
                seen.add(p)
                unique.append(p)

        with self._lock:
            slug_map: dict[str, Path] = {}
            path_map: dict[Path, str] = {}
            for p in unique:
                base = _safe_segment(p.name)
                slug = base
                n = 2
                while slug in slug_map and slug_map[slug] != p:
                    slug = f"{base}-{n}"
                    n += 1
                slug_map[slug] = p
                path_map[p] = slug
            self._slug_to_path = slug_map
            self._path_to_slug = path_map
            # Drop boards whose project was removed from registry.
            for dead in [s for s in self._boards if s not in slug_map]:
                self._boards.pop(dead, None)
            return dict(slug_map)

    def slugs(self) -> list[str]:
        self.refresh()
        with self._lock:
            return list(self._slug_to_path)

    def board(self, slug_or_path: str) -> Board | None:
        self.refresh()
        with self._lock:
            p = self._slug_to_path.get(slug_or_path)
            if p is None:
                cand = Path(slug_or_path).expanduser().resolve()
                slug = self._path_to_slug.get(cand)
                if slug is None:
                    return None
                p = cand
                slug_or_path = slug
            if slug_or_path not in self._boards:
                self._boards[slug_or_path] = Board(load(p))
            return self._boards[slug_or_path]

    def add_project(self, project_dir: str | Path) -> dict[str, Any]:
        p = Path(project_dir).expanduser().resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"directory does not exist: {p}")
        if self._use_registry:
            register_project(p, self._config_path)
        else:
            self._extra_projects.append(p)
        self.refresh()
        slug = self._path_to_slug[p]
        b = self.board(slug)
        assert b is not None
        return self._project_card(slug, b)

    def _project_card(self, slug: str, b: Board) -> dict[str, Any]:
        runs = b.runs()
        running = sum(1 for r in runs if r.get("status") == "running")
        ok = sum(1 for r in runs if r.get("status") == "ok")
        failed = sum(1 for r in runs if r.get("status") == "failed")
        incomplete = sum(1 for r in runs if r.get("status") == "incomplete")
        verdicts: dict[str, int] = {}
        exps: dict[str, int] = {}
        metric_counts: dict[str, int] = {}
        for r in runs:
            v = r.get("verdict")
            if v:
                verdicts[v] = verdicts.get(v, 0) + 1
            e = r.get("experiment")
            if e:
                exps[e] = exps.get(e, 0) + 1
            for k, val in flatten_dict(r.get("summary") or {}).items():
                if _is_num(val):
                    metric_counts[k] = metric_counts.get(k, 0) + 1

        primary = next((c for c in b.cfg.summary_cols if c in metric_counts), None)
        if primary is None and metric_counts:
            primary = sorted(metric_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        best_val, best_id = None, None
        if primary:
            top = b.best(primary, status="ok", n=1)
            if top:
                best_id = top[0]["run_id"]
                best_val = flatten_dict(top[0].get("summary") or {}).get(primary)

        latest = runs[0] if runs else None
        return {
            "slug": slug,
            "title": b.cfg.title,
            "path": str(b.cfg.project),
            "lang": b.cfg.lang,
            "has_docs": b.cfg.docs is not None,
            "total_runs": len(runs),
            "running": running,
            "ok": ok,
            "failed": failed,
            "incomplete": incomplete,
            "verdicts": verdicts,
            "primary_metric": primary,
            "best_value": best_val,
            "best_run_id": best_id,
            "last_activity": latest.get("started_at") if latest else None,
            "latest_run_id": latest.get("run_id") if latest else None,
            "latest_experiment": latest.get("experiment") if latest else None,
            "experiments": [k for k, _ in sorted(exps.items(), key=lambda kv: (-kv[1], kv[0]))[:6]],
        }

    def projects(self) -> list[dict[str, Any]]:
        slugs = self.slugs()
        cards = []
        for slug in slugs:
            b = self.board(slug)
            if b is not None:
                cards.append(self._project_card(slug, b))
        # Active running projects first, then most recently active.
        cards.sort(key=lambda c: (c["running"] > 0, c["last_activity"] or "", c["total_runs"]), reverse=True)
        return cards

    def search(
        self,
        q: str,
        *,
        verdict: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        needle = (q or "").strip()
        low = needle.lower()
        proj_hits: list[dict[str, Any]] = []
        run_hits: list[dict[str, Any]] = []
        doc_hits: list[dict[str, Any]] = []

        for slug in self.slugs():
            b = self.board(slug)
            if b is None:
                continue
            title = b.cfg.title
            if low and (low in slug.lower() or low in title.lower() or low in str(b.cfg.project).lower()):
                proj_hits.append(self._project_card(slug, b))

            matched_runs = b.runs(status=status, verdict=verdict, q=needle or None)
            for r in matched_runs:
                if len(run_hits) >= limit:
                    break
                run_hits.append({
                    "project": slug,
                    "project_title": title,
                    "run_id": r["run_id"],
                    "experiment": r["experiment"],
                    "status": r["status"],
                    "verdict": r.get("verdict"),
                    "note": r.get("note"),
                    "tags": r.get("tags", {}),
                    "started_at": r.get("started_at"),
                    "summary": r.get("summary", {}),
                    "delta": r.get("delta", {}),
                })

            if low and b.cfg.docs and len(doc_hits) < limit:
                for d in b.docs():
                    if len(doc_hits) >= limit:
                        break
                    doc_obj = b.doc(d["name"])
                    if not doc_obj:
                        continue
                    text = doc_obj["text"]
                    if low in d["name"].lower() or low in d["title"].lower() or low in text.lower():
                        doc_hits.append({
                            "project": slug,
                            "project_title": title,
                            "name": d["name"],
                            "title": d["title"],
                            "path": doc_obj["path"],
                            "snippet": _snippet(text, needle),
                        })

        run_hits.sort(key=lambda r: r.get("started_at") or "", reverse=True)
        return {
            "query": needle,
            "projects": proj_hits,
            "runs": run_hits[:limit],
            "docs": doc_hits[:limit],
        }

    def client_config(self) -> dict[str, Any]:
        return {
            "mode": "hub",
            "title": "evida",
            "lang": "en",
            "has_docs": False,
            "sync_label": None,
            "runs": "",
            "summary_cols": [],
        }
