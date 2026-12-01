"""Project configuration: ``evida.toml`` in the project root (all keys optional).

    title = "my project"              # browser title
    lang = "en"                       # "en" | "ru"
    runs = "runs"                     # runs directory, relative to the project root
    docs = "docs"                     # markdown docs shown in the Docs tab ("" to disable)
    doc_order = ["plan", "log"]       # doc names (without .md) listed first
    prereg = ["docs/experiments"]     # files or directories for run pre-registrations
    prereg_tag = "step"               # tag matched against heading / filename
    summary_cols = ["bal_acc", "lb"]  # summary metrics shown in Runs & `evida ls`
    dirty_ignore = ["docs/", "thesis/"] # paths ignored by git_dirty / git.diff checks
    running_window_s = 600            # fallback mtime window for remote runs without PID check
    datasets = ["data"]               # folders browsable in the Data tab (run artifacts included)

    [sync]                            # optional button that refreshes runs from elsewhere
    label = "Pull from server"
    command = "scripts/remote.sh pull"   # run in the project root
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = "evida.toml"
LEGACY_CONFIG_NAME = "runboard.toml"


@dataclass
class Config:
    project: Path
    title: str
    lang: str = "en"
    runs: Path = Path("runs")
    docs: Path | None = None
    doc_order: list[str] = field(default_factory=list)
    prereg: list[Path] = field(default_factory=list)
    prereg_tag: str = "step"
    summary_cols: list[str] = field(default_factory=list)
    dirty_ignore: list[str] = field(default_factory=list)
    running_window_s: int = 600
    datasets: list[Path] = field(default_factory=list)
    sync_label: str | None = None
    sync_command: str | None = None
    source: Path | None = None  # the evida.toml that was loaded, if any


def find_config(start: Path) -> Path | None:
    for d in [start, *start.parents]:
        for name in (CONFIG_NAME, LEGACY_CONFIG_NAME):
            if (d / name).is_file():
                return d / name
    return None


def _as_list(val) -> list[str]:
    if not val:
        return []
    return [val] if isinstance(val, str) else list(val)


def load(project: str | Path | None = None) -> Config:
    """Load config for ``project`` (default: nearest evida.toml above cwd, else cwd)."""
    start = Path(project or Path.cwd()).resolve()
    path = find_config(start)
    root = path.parent if path else start
    raw = tomllib.loads(path.read_text(errors="replace")) if path else {}

    docs_raw = raw.get("docs", "docs")
    docs = (root / docs_raw) if docs_raw else None
    if docs is not None and not docs.is_dir():
        docs = None
    prereg = _as_list(raw.get("prereg"))
    ds = _as_list(raw.get("datasets", ["data"]))
    sync = raw.get("sync", {})
    lang = raw.get("lang", "en")
    try:
        win = max(10, int(raw.get("running_window_s", 600)))
    except (TypeError, ValueError):
        win = 600
    return Config(
        project=root,
        title=raw.get("title", root.name),
        lang=lang if lang in ("en", "ru") else "en",
        runs=root / raw.get("runs", "runs"),
        docs=docs,
        doc_order=list(raw.get("doc_order", [])),
        prereg=[root / p for p in prereg],
        prereg_tag=raw.get("prereg_tag", "step"),
        summary_cols=_as_list(raw.get("summary_cols")),
        dirty_ignore=_as_list(raw.get("dirty_ignore")),
        running_window_s=win,
        datasets=[root / d for d in ds],
        sync_label=sync.get("label") if sync.get("command") else None,
        sync_command=sync.get("command"),
        source=path,
    )


TEMPLATE = """\
# evida project config. All keys are optional.
title = "{title}"
lang = "en"              # "en" | "ru"
runs = "runs"            # where Run() writes run directories (grouped by experiment)
docs = "docs"            # markdown shown in the Docs tab, supports subfolders ("" to disable)
# doc_order = ["plan", "experiments"]
# prereg = ["docs/experiments"]        # directory (one .md per experiment) or file(s)
# prereg_tag = "step"
# summary_cols = ["val_acc", "loss"]   # metrics shown in the Runs table & `evida ls`
# dirty_ignore = ["docs/", "thesis/"]  # paths excluded from git_dirty & git.diff
# running_window_s = 600               # fallback timeout for remote runs without PID check
datasets = ["data"]      # folders shown in the Data tab; run artifacts are always included

# [sync]
# label = "Pull from server"
# command = "rsync -az server:project/runs/ runs/"
"""
