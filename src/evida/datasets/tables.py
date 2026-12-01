"""Table & array readers, column statistics, and leak-free paging."""

from __future__ import annotations

import csv
import json
import math
import re
import statistics
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import (
    EDGE_COLUMNS,
    HIST_BINS,
    MAX_COUNT_ROWS,
    MAX_SCAN_ROWS,
    UNIQUE_CAP,
    DatasetError,
    _need,
    _open_text,
    _scalar,
    detect,
)

_INT_RE = re.compile(r"^[+-]?\d+$")
_ARRAY_CHUNK = 4096


@dataclass
class TableSource:
    columns: list[str]
    rows: Iterator[list[Any]]
    total: int | None = None  # exact row count when the format stores it

    def close(self) -> None:
        close_fn = getattr(self.rows, "close", None)
        if callable(close_fn):
            close_fn()

    def __enter__(self) -> "TableSource":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def _parse(v: str) -> Any:
    """CSV cell -> int / float / str / None (empty)."""
    if v == "":
        return None
    if _INT_RE.match(v):
        try:
            return int(v)
        except ValueError:
            return v
    try:
        x = float(v)
        return None if math.isnan(x) else x
    except ValueError:
        return v


def _csv_source(path: Path, gz: bool, delimiter: str | None) -> TableSource:
    # Read header in a scoped with-block so peeking `.columns` never leaks a file descriptor.
    with _open_text(path, gz) as f:
        sample = f.read(65536)
        f.seek(0)
        if delimiter is None:
            try:
                delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
        reader = csv.reader(f, delimiter=delimiter)
        header = next(reader, [])
        try:
            has_header = csv.Sniffer().has_header(sample)
        except csv.Error:
            has_header = True

    if not has_header and header:
        columns = [f"col{i}" for i in range(len(header))]
        skip_first = False
    else:
        columns = header
        skip_first = bool(header)

    def rows():
        with _open_text(path, gz) as f:
            r = csv.reader(f, delimiter=delimiter)
            if skip_first:
                next(r, None)
            for row in r:
                yield [_parse(v) for v in row]

    return TableSource(columns, rows())


def _records_source(records: Iterator[dict], peek: int = 1000) -> TableSource:
    buf, cols = [], {}
    try:
        for rec in records:
            if not isinstance(rec, dict):
                rec = {"value": rec}
            buf.append(rec)
            for k in rec:
                cols.setdefault(k, None)
            if len(buf) >= peek:
                break
    except BaseException:
        close_fn = getattr(records, "close", None)
        if callable(close_fn):
            close_fn()
        raise
    columns = list(cols)

    def rows():
        try:
            for rec in buf:
                yield [_scalar(rec.get(c)) for c in columns]
            for rec in records:
                if not isinstance(rec, dict):
                    rec = {"value": rec}
                yield [_scalar(rec.get(c)) for c in columns]
        finally:
            close_fn = getattr(records, "close", None)
            if callable(close_fn):
                close_fn()

    return TableSource(columns, rows())


def _jsonl_records(path: Path, gz: bool) -> Iterator[dict]:
    with _open_text(path, gz) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue


def _load_json(path: Path, gz: bool) -> Any:
    with _open_text(path, gz) as f:
        return json.load(f)


def _is_node_link(obj: Any) -> bool:
    return isinstance(obj, dict) and isinstance(obj.get("nodes"), list) and (
        isinstance(obj.get("links"), list) or isinstance(obj.get("edges"), list)
    )


def _json_table(obj: Any, member: str | None = None) -> TableSource:
    if _is_node_link(obj):
        key = "links" if "links" in obj else "edges"
        part = obj["nodes"] if member == "nodes" else obj[key]
        return _records_source(iter(part))
    if isinstance(obj, list):
        return _records_source(iter(obj))
    if isinstance(obj, dict) and obj and all(isinstance(v, list) for v in obj.values()):
        n = max(len(v) for v in obj.values())
        cols = list(obj)
        return TableSource(cols, ([_scalar(obj[c][i] if i < len(obj[c]) else None) for c in cols] for i in range(n)), n)
    if isinstance(obj, dict):  # a single object: key/value table
        return TableSource(["key", "value"], ([k, _scalar(v)] for k, v in obj.items()), len(obj))
    return TableSource(["value"], iter([[_scalar(obj)]]), 1)


def _arrow_source(path: Path, fmt: str) -> TableSource:
    _need("pyarrow", fmt)
    if fmt == "parquet":
        import pyarrow.parquet as pq
        pf = pq.ParquetFile(path)
        columns = pf.schema_arrow.names

        def rows():
            for batch in pf.iter_batches(batch_size=16384):
                for rec in batch.to_pylist():
                    yield [_scalar(rec[c]) for c in columns]

        return TableSource(columns, rows(), pf.metadata.num_rows)
    import pyarrow.feather as feather
    table = feather.read_table(path, memory_map=True)
    columns = table.column_names

    def rows():
        for batch in table.to_batches(max_chunksize=16384):
            for rec in batch.to_pylist():
                yield [_scalar(rec[c]) for c in columns]

    return TableSource(columns, rows(), table.num_rows)


def _array_source(arr: Any, name: str = "value") -> TableSource:
    # Slice in chunks instead of calling arr.tolist() on an entire mmap array.
    if arr.ndim == 0:
        return TableSource([name], iter([[_scalar(arr.item())]]), 1)
    n = int(arr.shape[0])
    if arr.ndim == 1:
        def rows1():
            for i in range(0, n, _ARRAY_CHUNK):
                for v in arr[i: i + _ARRAY_CHUNK].tolist():
                    yield [_scalar(v)]
        return TableSource([name], rows1(), n)
    flat = arr.reshape(n, -1)
    cols = [f"{name}[{i}]" for i in range(flat.shape[1])]

    def rows2():
        for i in range(0, n, _ARRAY_CHUNK):
            for row in flat[i: i + _ARRAY_CHUNK].tolist():
                yield [_scalar(v) for v in row]

    return TableSource(cols, rows2(), n)


def _numpy_load(path: Path, fmt: str):
    np = _need("numpy", fmt)
    try:
        return np.load(path, mmap_mode="r" if fmt == "npy" else None, allow_pickle=False)
    except ValueError as e:  # object arrays need pickle
        raise DatasetError(f"{path.name}: {e} (object arrays are not loaded: they need pickle)") from None


def open_table(path: Path, member: str | None = None, *, _preloaded: Any = None) -> TableSource:
    fmt, kind, gz = detect(path)
    if kind == "unsafe":
        raise DatasetError(f"{fmt} files are not loaded: unpickling can execute arbitrary code")
    if fmt in ("csv", "tsv"):
        return _csv_source(path, gz, "\t" if fmt == "tsv" else None)
    if fmt == "jsonl":
        return _records_source(_jsonl_records(path, gz))
    if fmt == "json":
        obj = _preloaded if _preloaded is not None else _load_json(path, gz)
        return _json_table(obj, member)
    if fmt in ("parquet", "arrow"):
        return _arrow_source(path, fmt)
    if fmt == "npy":
        return _array_source(_numpy_load(path, fmt))
    if fmt == "npz":
        with _numpy_load(path, fmt) as z:
            keys = list(z.keys())
            if not keys:
                raise DatasetError("empty npz")
            key = member if member in keys else keys[0]
            arr = z[key]
        return _array_source(arr, key)
    if fmt in ("graphml", "gexf", "gml", "edgelist", "mtx"):
        from .graphs import load_graph
        g = load_graph(path)
        cols = ["source", "target"]
        return TableSource(cols, ([g.ids[s], g.ids[d]] for s, d in zip(g.src, g.dst)), len(g.src))
    raise DatasetError(f"unsupported format: {path.suffix}")


def read_columns(path: Path, member: str | None = None) -> list[str]:
    """Return column names without leaking any underlying file handle."""
    with open_table(path, member) as src:
        return list(src.columns)


def members(path: Path) -> list[str]:
    """Sub-datasets of a container file (npz arrays, node-link nodes/edges)."""
    fmt, _, gz = detect(path)
    if fmt == "npz":
        with _numpy_load(path, fmt) as z:
            return list(z.keys())
    if fmt == "json":
        try:
            if _is_node_link(_load_json(path, gz)):
                return ["edges", "nodes"]
        except (OSError, json.JSONDecodeError):
            pass
    return []


def inspect_file(path: Path, member: str | None = None) -> tuple[list[str], bool, TableSource | None]:
    """Inspect a dataset in a single read (avoids triple-parsing JSON/NPZ)."""
    fmt, kind, gz = detect(path)
    if kind == "unsafe":
        raise DatasetError(f"{fmt} files are not loaded: unpickling can execute arbitrary code")
    if kind == "graph":
        return [], True, None
    if fmt == "json":
        obj = _load_json(path, gz)
        is_nl = _is_node_link(obj)
        mems = ["edges", "nodes"] if is_nl else []
        src = _json_table(obj, member)
        is_g = is_nl or edge_columns(src.columns) is not None
        return mems, is_g, src
    if fmt == "npz":
        with _numpy_load(path, fmt) as z:
            keys = list(z.keys())
            if not keys:
                raise DatasetError("empty npz")
            key_set = set(keys)
            is_g = "edge_index" in key_set or {"row", "col"} <= key_set or {"src", "dst"} <= key_set
            key = member if member in keys else keys[0]
            arr = z[key]
        return keys, is_g, _array_source(arr, key)
    src = open_table(path, member)
    is_g = kind == "table" and edge_columns(src.columns) is not None
    return [], is_g, src


def edge_columns(columns: list[str]) -> tuple[str, str] | None:
    low = {c.lower(): c for c in columns}
    for a, b in EDGE_COLUMNS:
        if a in low and b in low:
            return low[a], low[b]
    return None


def _col_stats(values: list[Any], total_scanned: int) -> dict:
    non_null = [v for v in values if v is not None]
    missing = total_scanned - len(non_null)
    nums = [v for v in non_null if isinstance(v, (int, float)) and not isinstance(v, bool)]
    uniq: set = set()
    capped = False
    for v in non_null:
        if len(uniq) >= UNIQUE_CAP:
            capped = True
            break
        uniq.add(v if not isinstance(v, float) else round(v, 12))
    st: dict[str, Any] = {
        "count": len(non_null), "missing": missing,
        "unique": len(uniq), "unique_capped": capped,
    }
    if non_null and len(nums) >= 0.95 * len(non_null):
        st["type"] = "int" if all(isinstance(v, int) for v in nums) else "float"
        lo, hi = min(nums), max(nums)
        mean = statistics.fmean(nums)
        st.update(
            min=lo, max=hi, mean=mean,
            std=statistics.pstdev(nums) if len(nums) > 1 else 0.0,
            median=statistics.median(nums),
        )
        if st["type"] == "int" and len(uniq) <= 12 and not capped:
            st["top"] = Counter(nums).most_common(12)
        else:
            width = (hi - lo) / HIST_BINS if hi > lo else 1.0
            counts = [0] * HIST_BINS
            for v in nums:
                counts[min(int((v - lo) / width), HIST_BINS - 1) if hi > lo else 0] += 1
            st["hist"] = {"lo": lo, "hi": hi, "counts": counts}
    else:
        st["type"] = "bool" if non_null and all(isinstance(v, bool) for v in non_null) else "str"
        st["top"] = [[str(k), c] for k, c in Counter(str(v) for v in non_null).most_common(8)]
    return st


@dataclass
class TableSummary:
    columns: list[str]
    stats: dict[str, dict]
    rows_scanned: int
    total_rows: int | None
    total_exact: bool
    preview: list[list[Any]] = field(default_factory=list)


def summarize_table(src: TableSource, preview: int = 50) -> TableSummary:
    cols = src.columns
    buckets: list[list[Any]] = [[] for _ in cols]
    head, n = [], 0
    try:
        for row in src.rows:
            if n < MAX_SCAN_ROWS:
                for i in range(len(cols)):
                    buckets[i].append(row[i] if i < len(row) else None)
            if n < preview:
                head.append(row[: len(cols)])
            n += 1
            if n >= MAX_SCAN_ROWS and src.total is not None:
                break
            if n >= MAX_COUNT_ROWS:
                break
    finally:
        src.close()
    scanned = min(n, MAX_SCAN_ROWS)
    total, exact = (src.total, True) if src.total is not None else (n, n < MAX_COUNT_ROWS)
    stats = {c: _col_stats(buckets[i], scanned) for i, c in enumerate(cols)}
    return TableSummary(cols, stats, scanned, total, exact, head)


def page(src: TableSource, offset: int, limit: int) -> list[list[Any]]:
    out = []
    try:
        for i, row in enumerate(src.rows):
            if i >= offset + limit:
                break
            if i >= offset:
                out.append(row[: len(src.columns)])
    finally:
        src.close()
    return out
