"""File-based run tracking, zero-friction command wrapping, and system telemetry.

Every run gets its own directory grouped by experiment:

    <runs>/<experiment>/<run_id>/
        config.json            full resolved config
        meta.json              experiment, tags, pid, context_keys, baseline, verdict, git state, argv
        git.diff               uncommitted changes to tracked files (excluding runs/ and dirty_ignore)
        code_snapshot.tar.gz   untracked code at launch time (default) or full snapshot
        metrics.jsonl          streamed metrics, one JSON object per line
        stdout.log             captured output when launched via `evida wrap`
        summary.json           final metrics + status; its absence means running / interrupted
        artifacts/             large outputs (usually git-ignored)
    <runs>/registry.jsonl      append-only index (flock-protected) read by Board for fast listing
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
from collections.abc import Iterable
from datetime import datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from .config import load as load_config

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

FORMAT_VERSION = 1
DEFAULT_PACKAGES = ("numpy", "pandas", "scipy", "scikit-learn", "torch", "jax", "tensorflow")
SNAPSHOT_MAX_FILE = 1 << 20  # 1 MiB: bigger files are data, not code
SNAPSHOT_MAX_TOTAL = 50 << 20
VERDICTS = ("accepted", "rejected", "closed", "shipped")
STEP_KEYS = frozenset({"step", "epoch", "global_step"})

_SAFE_SEG_RE = re.compile(r"[^\w.-]+")
_KV_METRIC_RE = re.compile(r"([A-Za-z_][\w.-]*)\s*[=:]\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)")


def _safe_segment(name: str) -> str:
    return _SAFE_SEG_RE.sub("_", name).strip("._") or "default"


def _git(repo: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True, check=True
        ).stdout
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def find_repo(start: Path | None = None) -> Path:
    """Git top-level of ``start`` (default: cwd), or ``start`` itself outside git."""
    start = Path(start or Path.cwd()).resolve()
    top = _git(start, "rev-parse", "--show-toplevel").strip()
    return Path(top) if top else start


def _package_versions(names: Iterable[str]) -> dict[str, str]:
    versions = {}
    for name in names:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
    return versions


def _to_jsonable(obj: Any) -> Any:
    if hasattr(obj, "tolist"):  # numpy scalars and arrays (check before .item() which fails on size > 1)
        return obj.tolist()
    if hasattr(obj, "item"):
        return obj.item()
    if isinstance(obj, (Path, datetime)):
        return str(obj)
    if isinstance(obj, (set, tuple)):
        return list(obj)
    raise TypeError(f"not JSON serializable: {type(obj)}")


def _dump(path: Path, obj: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False, default=_to_jsonable))
    tmp.replace(path)


def append_registry(registry: Path, record: dict[str, Any]) -> None:
    """Append one JSON record to registry.jsonl under an exclusive file lock."""
    registry.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=_to_jsonable) + "\n"
    with open(registry, "a") as f:
        if fcntl is not None:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(line)
            f.flush()
        finally:
            if fcntl is not None:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def write_registry(registry: Path, records: list[dict[str, Any]]) -> None:
    """Atomically rewrite registry.jsonl under an exclusive file lock."""
    registry.parent.mkdir(parents=True, exist_ok=True)
    lock_path = registry.with_suffix(".lock")
    body = "".join(json.dumps(r, ensure_ascii=False, default=_to_jsonable) + "\n" for r in records)
    with open(lock_path, "a") as lf:
        if fcntl is not None:
            fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        try:
            tmp = registry.with_suffix(".jsonl.tmp")
            tmp.write_text(body)
            tmp.replace(registry)
        finally:
            if fcntl is not None:
                fcntl.flock(lf.fileno(), fcntl.LOCK_UN)


def _matches_ignore(rel: str, patterns: Iterable[str]) -> bool:
    rel_norm = rel.replace("\\", "/").lstrip("./")
    for raw in patterns:
        pat = raw.replace("\\", "/").strip().lstrip("./")
        if not pat:
            continue
        if pat.endswith("/"):
            prefix = pat.rstrip("/")
            if rel_norm == prefix or rel_norm.startswith(prefix + "/"):
                return True
        elif fnmatch.fnmatch(rel_norm, pat) or rel_norm == pat or rel_norm.startswith(pat + "/"):
            return True
    return False


def _git_exclude_pathspecs(repo: Path, root: Path, dirty_ignore: Iterable[str]) -> list[str]:
    specs: list[str] = []
    try:
        rel_root = root.resolve().relative_to(repo.resolve()).as_posix()
        if rel_root and rel_root != ".":
            specs.append(f":(exclude){rel_root}")
    except ValueError:
        pass
    for raw in dirty_ignore:
        pat = raw.replace("\\", "/").strip().lstrip("./").rstrip("/")
        if pat:
            specs.append(f":(exclude){pat}")
    return specs


def _sys_metrics() -> dict[str, float]:
    """Collect process RAM and (when available) NVIDIA GPU VRAM/utilization without dependencies."""
    out: dict[str, float] = {}
    rss_mb = None
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                rss_mb = int(line.split()[1]) / 1024.0
                break
    except OSError:
        pass
    if rss_mb is None:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        rss_mb = rss / (1024.0 * 1024.0) if sys.platform == "darwin" else rss / 1024.0
    out["sys_ram_mb"] = round(rss_mb, 1)

    try:
        mem: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] in ("MemTotal:", "MemAvailable:"):
                mem[parts[0]] = int(parts[1])
        if "MemTotal:" in mem and "MemAvailable:" in mem and mem["MemTotal:"] > 0:
            used_pct = 100.0 * (mem["MemTotal:"] - mem["MemAvailable:"]) / mem["MemTotal:"]
            out["sys_host_ram_pct"] = round(used_pct, 1)
    except OSError:
        pass

    if shutil.which("nvidia-smi"):
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2, check=True,
            )
            gpus = []
            for line in r.stdout.strip().splitlines():
                vals = [float(x.strip()) for x in line.split(",") if x.strip()]
                if len(vals) >= 3:
                    gpus.append(vals)
            if gpus:
                used, total, util = max(gpus, key=lambda g: g[0])
                out["sys_gpu_mem_mb"] = round(used, 1)
                if total > 0:
                    out["sys_gpu_mem_pct"] = round(100.0 * used / total, 1)
                out["sys_gpu_util"] = round(util, 1)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return out


def config_hash(config: dict[str, Any]) -> str:
    """Short stable SHA-256 hash of a run's canonical config for duplicate detection."""
    canon = json.dumps(config or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_to_jsonable)
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:12]


def registry_record(meta: dict[str, Any], summary: dict[str, Any], rel_dir: str) -> dict[str, Any]:
    """Build a canonical registry.jsonl record from meta.json + summary.json."""
    summary_metrics = {k: v for k, v in summary.items() if k not in ("status", "elapsed_s")}
    return {
        "run_id": meta.get("run_id") or Path(rel_dir).name,
        "dir": rel_dir,
        "experiment": meta.get("experiment"),
        "tags": meta.get("tags", {}),
        "config_hash": meta.get("config_hash"),
        "started_at": meta.get("started_at"),
        "status": summary.get("status", "ok"),
        "verdict": meta.get("verdict"),
        "baseline": meta.get("baseline"),
        "note": meta.get("note"),
        "git_commit": (meta.get("git_commit") or "")[:10],
        "git_dirty": meta.get("git_dirty"),
        "elapsed_s": summary.get("elapsed_s"),
        "host": meta.get("host"),
        "summary": summary_metrics,
    }


class Run:
    """A single tracked run. Use as a context manager.

    Args:
        experiment: experiment name; runs are grouped by it on disk and in the browser.
        config: the full resolved config (any JSON-serializable dict).
        tags: free-form labels, e.g. {"stage": "S1", "step": "S1.1"}.
        root: runs directory (default: ``EVIDA_ROOT`` env var, else ``<repo>/runs``).
        repo: project root used for git info and code snapshots (default: git top-level of cwd).
        dims: names of the config/metric keys that form the experiment grid; the
            browser uses them as pivot dimensions. Defaults to the keys of
            ``config["grid"]`` when present, plus any keys passed via ``**context`` to ``log()``.
        snapshot: what to archive when the tree is dirty.
            - ``"untracked"`` (or ``None``, default): only untracked non-ignored files
              (tracked edits are already in ``git.diff``).
            - ``"all"`` or ``True``: every file git would track (tracked + untracked).
            - an iterable of paths relative to ``repo``.
            - ``False``: never create a snapshot.
        packages: package names whose versions are recorded.
        baseline: run_id of the baseline/parent run for automatic delta calculation.
        parent: alias for ``baseline``.
        verdict: optional scientific verdict (``accepted``, ``rejected``, ``closed``, ``shipped``).
        note: optional short human/agent note about the run.
        argv: override recorded command line (default: ``sys.argv``).
        dirty_ignore: extra path prefixes/globs ignored by git_dirty & git.diff
            (defaults to ``dirty_ignore`` from ``evida.toml`` if present).
        require_clean: raise ``RuntimeError`` before starting if the git tree is dirty.
        warn_dirty: print a warning to stderr on start if the git tree is dirty (default: True).
    """

    def __init__(
        self,
        experiment: str,
        config: dict[str, Any],
        tags: dict[str, Any] | None = None,
        root: str | Path | None = None,
        repo: str | Path | None = None,
        dims: Iterable[str] | None = None,
        snapshot: str | Iterable[str] | bool | None = "untracked",
        packages: Iterable[str] = DEFAULT_PACKAGES,
        baseline: str | None = None,
        parent: str | None = None,
        verdict: str | None = None,
        note: str | None = None,
        argv: list[str] | None = None,
        dirty_ignore: Iterable[str] | None = None,
        require_clean: bool = False,
        warn_dirty: bool = True,
    ):
        self.experiment = experiment
        self.config = config
        self.tags = dict(tags or {})
        self.repo = Path(repo).resolve() if repo else find_repo()
        if root is None:
            env_root = os.environ.get("EVIDA_ROOT")
            root = Path(env_root) if env_root else self.repo / "runs"
        else:
            root = Path(root)
        self._root = root
        self._lock = threading.Lock()

        if dirty_ignore is None:
            try:
                cfg = load_config(self.repo)
                self._dirty_ignore = list(cfg.dirty_ignore) if cfg.source else []
            except Exception:
                self._dirty_ignore = []
        else:
            self._dirty_ignore = list(dirty_ignore)

        commit = _git(self.repo, "rev-parse", "HEAD").strip()
        excludes = _git_exclude_pathspecs(self.repo, self._root, self._dirty_ignore)
        diff_args = ("diff", "HEAD", "--", ".", *excludes) if excludes else ("diff", "HEAD")
        diff = _git(self.repo, *diff_args)
        diff_files = [p for p in _git(self.repo, "diff", "--name-only", "HEAD", "--", ".", *excludes).splitlines() if p]
        untracked = [
            p for p in _git(self.repo, "ls-files", "--others", "--exclude-standard").splitlines()
            if p and not self._in_root(p) and not _matches_ignore(p, self._dirty_ignore)
        ]
        dirty_files = diff_files + untracked
        is_dirty = bool(diff.strip() or untracked)

        if is_dirty:
            preview = ", ".join(dirty_files[:3])
            extra = f" (+{len(dirty_files) - 3} more)" if len(dirty_files) > 3 else ""
            if require_clean:
                raise RuntimeError(
                    f"evida: git tree is dirty ({preview}{extra}); commit/stash changes or add to dirty_ignore"
                )
            if warn_dirty:
                print(f"evida: warning: git_dirty=True ({preview}{extra})", file=sys.stderr)

        exp_dir = root / _safe_segment(experiment)
        exp_dir.mkdir(parents=True, exist_ok=True)
        base_id = f"{datetime.now():%Y%m%d-%H%M%S}_{_safe_segment(experiment)}"
        for n in range(1, 1000):
            self.run_id = base_id if n == 1 else f"{base_id}-{n}"
            self.dir = exp_dir / self.run_id
            try:
                self.dir.mkdir()
                break
            except FileExistsError:
                continue
        self.artifacts = self.dir / "artifacts"
        self.artifacts.mkdir()
        self._registry = root / "registry.jsonl"
        self._rel_dir = str(self.dir.relative_to(root))
        self._t0 = time.time()
        self._finished = False
        self._last_summary: dict[str, Any] = {}
        self._context_keys: list[str] = []

        if dims is None and isinstance(config.get("grid"), dict):
            dims = [("seed" if k == "seeds" else k) for k in config["grid"]]
        self.meta: dict[str, Any] = {
            "format": FORMAT_VERSION,
            "run_id": self.run_id,
            "dir": self._rel_dir,
            "experiment": experiment,
            "tags": self.tags,
            "config_hash": config_hash(config),
            "dims": list(dims) if dims is not None else None,
            "context_keys": [],
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "baseline": baseline or parent,
            "verdict": verdict,
            "note": note,
            "git_commit": commit,
            "git_dirty": is_dirty,
            "git_untracked": untracked,
            "argv": list(sys.argv if argv is None else argv),
            "python": sys.version,
            "platform": platform.platform(),
            "host": platform.node(),
            "packages": _package_versions(packages),
        }
        _dump(self.dir / "config.json", config)
        _dump(self.dir / "meta.json", self.meta)
        if diff.strip():
            (self.dir / "git.diff").write_text(diff)
        if is_dirty and snapshot is not False:
            self._snapshot(snapshot, untracked)

    def _in_root(self, rel: str) -> bool:
        try:
            (self.repo / rel).resolve().relative_to(self._root.resolve())
            return True
        except ValueError:
            return False

    def _snapshot(self, spec: str | Iterable[str] | bool | None, untracked: list[str]) -> None:
        if spec is None or spec == "untracked":
            files = list(untracked)
        elif spec is True or spec == "all":
            files = [
                p for p in _git(self.repo, "ls-files", "--cached", "--others", "--exclude-standard").splitlines()
                if p and not _matches_ignore(p, self._dirty_ignore)
            ]
        else:
            files = list(spec)
        if not files:
            return
        total = 0
        added = 0
        snap_path = self.dir / "code_snapshot.tar.gz"
        with tarfile.open(snap_path, "w:gz") as tar:
            for rel in files:
                p = self.repo / rel
                if not p.exists() or self._in_root(rel) or "__pycache__" in p.parts:
                    continue
                if p.is_file():
                    size = p.stat().st_size
                    if size > SNAPSHOT_MAX_FILE or total + size > SNAPSHOT_MAX_TOTAL:
                        continue
                    total += size
                tar.add(p, arcname=rel, filter=lambda ti: None if "__pycache__" in ti.name else ti)
                added += 1
        if added == 0:
            snap_path.unlink(missing_ok=True)

    def log(self, metrics: dict[str, Any], **context: Any) -> None:
        """Append one metrics row; ``context`` holds grid coordinates, step, etc."""
        record = {**context, **metrics, "_t": round(time.time() - self._t0, 3)}
        line = json.dumps(record, ensure_ascii=False, default=_to_jsonable) + "\n"
        with self._lock:
            new_ctx = [k for k in context if k not in STEP_KEYS and k not in self._context_keys]
            if new_ctx:
                self._context_keys.extend(new_ctx)
                self.meta["context_keys"] = list(self._context_keys)
                _dump(self.dir / "meta.json", self.meta)
            with open(self.dir / "metrics.jsonl", "a") as f:
                f.write(line)

    def heartbeat(self) -> None:
        """Touch a heartbeat file so remote/long-running jobs stay marked running."""
        (self.dir / ".heartbeat").write_text(f"{int(time.time())}\n")

    def log_sys(self, **context: Any) -> dict[str, float]:
        """Log process RAM and NVIDIA GPU VRAM/utilization into metrics.jsonl."""
        stats = _sys_metrics()
        self.log(stats, **context)
        return stats

    def set_verdict(self, verdict: str | None, note: str | None = None,
                    baseline: str | None = None) -> None:
        """Update scientific verdict / note / baseline on this run."""
        with self._lock:
            self.meta["verdict"] = verdict
            if note is not None:
                self.meta["note"] = note
            if baseline is not None:
                self.meta["baseline"] = baseline
            _dump(self.dir / "meta.json", self.meta)
            if self._finished:
                append_registry(self._registry, registry_record(self.meta, self._last_summary, self._rel_dir))

    def finish(
        self,
        summary: dict[str, Any],
        status: str = "ok",
        verdict: str | None = None,
        note: str | None = None,
        elapsed_s: float | None = None,
    ) -> None:
        with self._lock:
            self._finished = True
            elapsed = round(time.time() - self._t0, 1) if elapsed_s is None else round(float(elapsed_s), 1)
            meta_changed = False
            if verdict is not None:
                self.meta["verdict"] = verdict
                meta_changed = True
            if note is not None:
                self.meta["note"] = note
                meta_changed = True
            if meta_changed:
                _dump(self.dir / "meta.json", self.meta)
            full = {"status": status, "elapsed_s": elapsed, **summary}
            _dump(self.dir / "summary.json", full)
            self._last_summary = full
            append_registry(self._registry, registry_record(self.meta, full, self._rel_dir))

    @classmethod
    def finalize(
        cls,
        run_dir: str | Path,
        summary: dict[str, Any] | None = None,
        status: str = "partial",
        verdict: str | None = None,
        note: str | None = None,
        root: str | Path | None = None,
    ) -> dict[str, Any]:
        """Cleanly close an interrupted/incomplete run directory and register it."""
        d = Path(run_dir).resolve()
        meta_path = d / "meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError(f"no meta.json in {d}")
        meta = json.loads(meta_path.read_text(errors="replace"))

        # Infer runs root: explicit > meta["dir"] depth > parent.
        if root is not None:
            runs_root = Path(root).resolve()
        elif meta.get("dir") and "/" in str(meta["dir"]):
            runs_root = d.parent.parent
        else:
            runs_root = d.parent

        # Compute elapsed_s from started_at -> newest file mtime (or last _t in metrics.jsonl).
        elapsed = 0.0
        metrics_path = d / "metrics.jsonl"
        inferred: dict[str, Any] = {}
        if metrics_path.is_file():
            last_t = None
            for line in metrics_path.read_text(errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    if isinstance(row.get("_t"), (int, float)):
                        last_t = float(row["_t"])
                    for k, v in row.items():
                        if k != "_t" and k not in STEP_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                            inferred[k] = v
            if last_t is not None:
                elapsed = round(last_t, 1)
        if elapsed == 0.0 and meta.get("started_at"):
            try:
                t0 = datetime.fromisoformat(meta["started_at"]).timestamp()
                newest = max((p.stat().st_mtime for p in d.iterdir() if p.is_file()), default=t0)
                elapsed = round(max(0.0, newest - t0), 1)
            except ValueError:
                pass

        meta_changed = False
        if verdict is not None:
            meta["verdict"] = verdict
            meta_changed = True
        if note is not None:
            meta["note"] = note
            meta_changed = True
        if meta_changed:
            _dump(meta_path, meta)

        full = {"status": status, "elapsed_s": elapsed, **(summary if summary is not None else inferred)}
        _dump(d / "summary.json", full)
        try:
            rel_dir = str(d.relative_to(runs_root))
        except ValueError:
            rel_dir = d.name
        rec = registry_record(meta, full, rel_dir)
        append_registry(runs_root / "registry.jsonl", rec)
        return rec

    def __enter__(self) -> "Run":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.finish({"error": f"{exc_type.__name__}: {exc}"}, status="failed")
        elif not self._finished:
            self.finish({})


def _parse_json_metrics(line: str) -> tuple[dict[str, Any] | None, bool]:
    s = line.strip()
    is_summary = False
    for prefix, summ in (("EVIDA_SUMMARY:", True), ("SUMMARY:", True),
                         ("EVIDA_METRIC:", False), ("METRIC:", False)):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
            is_summary = summ
            break
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict) and any(
                isinstance(v, (int, float)) and not isinstance(v, bool) for v in obj.values()
            ):
                return obj, is_summary
        except json.JSONDecodeError:
            pass
    return None, False


def record_run(
    experiment: str,
    summary: dict[str, Any],
    config: dict[str, Any] | None = None,
    tags: dict[str, Any] | None = None,
    status: str = "ok",
    verdict: str | None = None,
    baseline: str | None = None,
    note: str | None = None,
    elapsed_s: float = 0.0,
    root: str | Path | None = None,
    repo: str | Path | None = None,
    snapshot: str | Iterable[str] | bool | None = False,
) -> Run:
    """Record a completed run post-factum without modifying training code."""
    run = Run(
        experiment,
        config or {},
        tags=tags,
        root=root,
        repo=repo,
        snapshot=snapshot,
        baseline=baseline,
        verdict=verdict,
        note=note,
        warn_dirty=False,
    )
    run.finish(summary, status=status, elapsed_s=elapsed_s)
    return run


_DEFAULT_TEE = object()


def wrap_command(
    experiment: str,
    cmd: list[str],
    config: dict[str, Any] | None = None,
    tags: dict[str, Any] | None = None,
    baseline: str | None = None,
    verdict: str | None = None,
    note: str | None = None,
    metric_regex: str | None = None,
    metrics_json: str | Path | None = None,
    root: str | Path | None = None,
    repo: str | Path | None = None,
    snapshot: str | Iterable[str] | bool | None = "untracked",
    cwd: str | Path | None = None,
    require_clean: bool = False,
    tee_stream: Any = _DEFAULT_TEE,
) -> tuple[Run, int]:
    """Execute ``cmd`` inside a tracked Run, teeing stdout/stderr to stdout.log and parsing metrics."""
    if not cmd:
        raise ValueError("wrap_command requires a non-empty command")
    out_stream = sys.stdout if tee_stream is _DEFAULT_TEE else tee_stream
    run = Run(
        experiment,
        {"cmd": cmd, **(config or {})},
        tags=tags,
        root=root,
        repo=repo,
        snapshot=snapshot,
        baseline=baseline,
        verdict=verdict,
        note=note,
        argv=cmd,
        require_clean=require_clean,
    )
    rx = re.compile(metric_regex) if metric_regex else None
    summary: dict[str, Any] = {}
    proc: subprocess.Popen[str] | None = None

    def _forward(signum, _frame):
        if proc is not None and proc.poll() is None:
            proc.send_signal(signum)

    prev_int = signal.getsignal(signal.SIGINT)
    prev_term = signal.getsignal(signal.SIGTERM)
    try:
        signal.signal(signal.SIGINT, _forward)
        signal.signal(signal.SIGTERM, _forward)
    except ValueError:
        pass

    rc = 1
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            errors="replace",
        )
        run.meta["pid"] = proc.pid
        _dump(run.dir / "meta.json", run.meta)
        assert proc.stdout is not None
        with open(run.dir / "stdout.log", "w", buffering=1) as log_f:
            for line in proc.stdout:
                if out_stream is not None:
                    out_stream.write(line)
                    out_stream.flush()
                log_f.write(line)
                obj, is_summary = _parse_json_metrics(line)
                if obj is not None:
                    if is_summary:
                        summary.update(obj)
                    else:
                        run.log(obj)
                        for k, v in obj.items():
                            if k not in STEP_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                                summary[k] = v
                if rx is not None:
                    m = rx.search(line)
                    if m:
                        gd = m.groupdict()
                        parsed: dict[str, Any] = {}
                        if gd:
                            for k, v in gd.items():
                                try:
                                    parsed[k] = int(v) if re.fullmatch(r"[+-]?\d+", v) else float(v)
                                except (TypeError, ValueError):
                                    parsed[k] = v
                        elif m.lastindex and m.lastindex >= 2:
                            k, v = m.group(1), m.group(2)
                            try:
                                parsed[k] = float(v)
                            except ValueError:
                                parsed[k] = v
                        if parsed:
                            run.log(parsed)
                            summary.update(parsed)
                elif line.startswith(("RESULT:", "METRICS:")):
                    rest = line.split(":", 1)[1]
                    parsed = {k: float(v) for k, v in _KV_METRIC_RE.findall(rest)}
                    if parsed:
                        run.log(parsed)
                        summary.update(parsed)
        rc = proc.wait()
        proc.stdout.close()
    except OSError as e:
        summary["error"] = str(e)
        rc = 127
    finally:
        try:
            signal.signal(signal.SIGINT, prev_int)
            signal.signal(signal.SIGTERM, prev_term)
        except ValueError:
            pass
        if metrics_json:
            mp = Path(metrics_json)
            if not mp.is_absolute() and cwd:
                mp = Path(cwd) / mp
            if mp.is_file():
                try:
                    data = json.loads(mp.read_text(errors="replace"))
                    if isinstance(data, dict):
                        summary.update(data)
                except (OSError, json.JSONDecodeError):
                    pass
        if rc != 0:
            summary.setdefault("exit_code", rc)
        run.finish(summary, status="ok" if rc == 0 else "failed")
    return run, rc
