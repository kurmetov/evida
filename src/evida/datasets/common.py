"""Shared constants, format detection, safe helpers, and thread-safe LRU cache."""

from __future__ import annotations

import gzip
import json
import math
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

MAX_SCAN_ROWS = 200_000  # rows used for column statistics / audit
MAX_COUNT_ROWS = 5_000_000  # beyond this the row count is reported as a lower bound
MAX_GRAPH_EDGES = 5_000_000
MAX_LIST_FILES = 5_000
UNIQUE_CAP = 10_000
HIST_BINS = 20

FORMATS: dict[str, tuple[str, str]] = {
    ".csv": ("csv", "table"), ".tsv": ("tsv", "table"), ".tab": ("tsv", "table"),
    ".jsonl": ("jsonl", "table"), ".ndjson": ("jsonl", "table"), ".json": ("json", "auto"),
    ".parquet": ("parquet", "table"), ".pq": ("parquet", "table"),
    ".feather": ("arrow", "table"), ".arrow": ("arrow", "table"), ".ipc": ("arrow", "table"),
    ".npy": ("npy", "array"), ".npz": ("npz", "auto"),
    ".graphml": ("graphml", "graph"), ".gexf": ("gexf", "graph"), ".gml": ("gml", "graph"),
    ".edgelist": ("edgelist", "graph"), ".edges": ("edgelist", "graph"), ".el": ("edgelist", "graph"),
    ".mtx": ("mtx", "graph"),
    ".pkl": ("pickle", "unsafe"), ".pickle": ("pickle", "unsafe"), ".pt": ("pickle", "unsafe"),
    ".pth": ("pickle", "unsafe"), ".joblib": ("pickle", "unsafe"),
}
EDGE_COLUMNS = [
    ("src", "dst"), ("source", "target"), ("from", "to"), ("u", "v"), ("head", "tail"),
    ("src_id", "dst_id"), ("source_id", "target_id"), ("node1", "node2"), ("sender", "receiver"),
]
SKIP_DIRS = {".git", "__pycache__", ".venv", "node_modules", ".pytest_cache"}


class DatasetError(Exception):
    """A dataset cannot be read (missing optional dependency, bad format, unsafe)."""


def detect(path: Path) -> tuple[str, str, bool]:
    """(format, kind, gzipped). kind: table | array | graph | auto | unsafe | unknown."""
    suffixes = [s.lower() for s in path.suffixes]
    gz = bool(suffixes) and suffixes[-1] == ".gz"
    ext = suffixes[-2] if gz and len(suffixes) > 1 else (suffixes[-1] if suffixes else "")
    fmt, kind = FORMATS.get(ext, ("unknown", "unknown"))
    return fmt, kind, gz


def list_datasets(roots: list[Path], project: Path) -> list[dict]:
    out, seen = [], set()
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*")):
            if len(out) >= MAX_LIST_FILES:
                return out
            if not p.is_file() or any(part in SKIP_DIRS or part.startswith(".") for part in p.relative_to(root).parts):
                continue
            fmt, kind, _ = detect(p)
            if fmt == "unknown" or p in seen:
                continue
            seen.add(p)
            out.append({"path": str(p.relative_to(project)), "size": p.stat().st_size, "format": fmt, "kind": kind})
    return out


def _open_text(path: Path, gz: bool):
    return gzip.open(path, "rt", newline="", errors="replace") if gz else open(path, newline="", errors="replace")


def _scalar(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if v is not None and not isinstance(v, (str, int, float, bool)):
        return str(v)
    return v


def _need(module: str, fmt: str):
    try:
        return __import__(module)
    except ImportError:
        raise DatasetError(f"{fmt} needs the optional package '{module}' (pip install {module})") from None


def to_json_rows(rows: list[list[Any]]) -> list[list[Any]]:
    return [[_scalar(v) for v in r] for r in rows]


class LRU:
    """Thread-safe bounded LRU cache."""

    def __init__(self, size: int):
        self.size = size
        self.data: OrderedDict = OrderedDict()
        self._lock = threading.RLock()

    def get(self, key, make):
        with self._lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
        val = make()
        with self._lock:
            if key in self.data:
                self.data.move_to_end(key)
                return self.data[key]
            self.data[key] = val
            if len(self.data) > self.size:
                self.data.popitem(last=False)
            return val


def file_key(path: Path, *extra) -> tuple:
    st = path.stat()
    return (str(path), st.st_mtime_ns, st.st_size, *extra)
