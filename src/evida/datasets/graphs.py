"""Graph readers, thread-safe CSR representation, summary stats, and ego sampling."""

from __future__ import annotations

import gzip
import json
import re
import statistics
import threading
import xml.etree.ElementTree as ET
from array import array
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .common import MAX_GRAPH_EDGES, DatasetError, _open_text, _scalar, detect
from .tables import (
    TableSource,
    _is_node_link,
    _load_json,
    _numpy_load,
    edge_columns,
    open_table,
    read_columns,
)

_GML_TOKEN = re.compile(r'"[^"]*"|\[|\]|[^\s\[\]"]+')
_XML_ENTITY_RE = re.compile(rb"<!(?:ENTITY|DOCTYPE)\b", re.IGNORECASE)


@dataclass
class Graph:
    ids: list[str]
    src: array
    dst: array
    directed: bool
    node_attrs: dict[str, list[Any]] = field(default_factory=dict)
    truncated: bool = False
    note: str = ""
    _csr: dict = field(default_factory=dict, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False, compare=False)

    @property
    def n(self) -> int:
        return len(self.ids)

    def clone(self) -> "Graph":
        with self._lock:
            csr_copy = dict(self._csr)
        return Graph(
            self.ids, self.src, self.dst, self.directed,
            dict(self.node_attrs), self.truncated, self.note, csr_copy,
        )

    def _build(self, key: str) -> tuple[array, array]:
        with self._lock:
            if key not in self._csr:
                a, b = (self.src, self.dst) if key == "out" else (self.dst, self.src)
                deg = array("l", [0]) * (self.n + 1)
                for x in a:
                    deg[x + 1] += 1
                for i in range(self.n):
                    deg[i + 1] += deg[i]
                nbr = array("l", [0]) * len(a)
                pos = array("l", deg)
                for x, y in zip(a, b):
                    nbr[pos[x]] = y
                    pos[x] += 1
                self._csr[key] = (deg, nbr)
            return self._csr[key]

    def neighbors(self, i: int, key: str) -> array:
        ptr, nbr = self._build(key)
        return nbr[ptr[i]: ptr[i + 1]]

    def degrees(self) -> tuple[list[int], list[int]]:
        out_d, in_d = [0] * self.n, [0] * self.n
        for s in self.src:
            out_d[s] += 1
        for d in self.dst:
            in_d[d] += 1
        return out_d, in_d


class _Builder:
    def __init__(self, directed: bool):
        self.index: dict[str, int] = {}
        self.ids: list[str] = []
        self.src, self.dst = array("l"), array("l")
        self.directed = directed
        self.attrs: dict[str, dict[int, Any]] = {}
        self.truncated = False

    def node(self, nid: Any, attrs: dict | None = None) -> int:
        k = str(nid)
        i = self.index.get(k)
        if i is None:
            i = self.index[k] = len(self.ids)
            self.ids.append(k)
        for a, v in (attrs or {}).items():
            self.attrs.setdefault(a, {})[i] = _scalar(v)
        return i

    def edge(self, u: Any, v: Any) -> bool:
        if len(self.src) >= MAX_GRAPH_EDGES:
            self.truncated = True
            return False
        self.src.append(self.node(u))
        self.dst.append(self.node(v))
        return True

    def graph(self, note: str) -> Graph:
        attrs = {a: [vals.get(i) for i in range(len(self.ids))] for a, vals in self.attrs.items()}
        return Graph(self.ids, self.src, self.dst, self.directed, attrs, self.truncated, note)


def _graph_from_table(src: TableSource, cols: tuple[str, str], directed: bool = True) -> Graph:
    b = _Builder(directed)
    i, j = src.columns.index(cols[0]), src.columns.index(cols[1])
    try:
        for row in src.rows:
            if i >= len(row) or j >= len(row) or row[i] is None or row[j] is None:
                continue
            if not b.edge(row[i], row[j]):
                break
    finally:
        src.close()
    return b.graph(f"edge list: {cols[0]} → {cols[1]}")


def _graph_edgelist(path: Path, gz: bool) -> Graph:
    b = _Builder(True)
    with _open_text(path, gz) as f:
        for line in f:
            t = line.split()
            if len(t) >= 2 and not t[0].startswith(("#", "%")):
                if not b.edge(t[0], t[1]):
                    break
    return b.graph("whitespace edge list (first two columns)")


def _graph_mtx(path: Path, gz: bool) -> Graph:
    with _open_text(path, gz) as f:
        header = f.readline().lower()
        symmetric = "symmetric" in header or "hermitian" in header
        b = _Builder(not symmetric)
        dims = None
        for line in f:
            if line.startswith("%") or not line.strip():
                continue
            t = line.split()
            if dims is None:
                if len(t) < 2:
                    raise DatasetError("malformed MatrixMarket dimensions line")
                dims = [int(x) for x in t[:3]]
                for k in range(1, max(dims[0], dims[1]) + 1):
                    b.node(k)
                continue
            if len(t) < 2:
                raise DatasetError("malformed MatrixMarket edge line")
            if not b.edge(int(t[0]), int(t[1])):
                break
    return b.graph("MatrixMarket coordinate" + (" (symmetric)" if symmetric else ""))


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _safe_xml_root(path: Path, gz: bool) -> ET.Element:
    with (gzip.open(path, "rb") if gz else open(path, "rb")) as f:
        raw = f.read()
    # Guard against XML entity expansion bombs (consistent with our no-pickle safety stance).
    if _XML_ENTITY_RE.search(raw[:65536]):
        raise DatasetError("XML DOCTYPE/ENTITY declarations are rejected for safety")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as e:
        raise DatasetError(f"malformed XML: {e}") from None


def _graph_graphml(path: Path, gz: bool) -> Graph:
    root = _safe_xml_root(path, gz)
    keys = {k.get("id"): k.get("attr.name") or k.get("id") for k in root.iter() if _strip_ns(k.tag) == "key"}
    g = next((e for e in root.iter() if _strip_ns(e.tag) == "graph"), None)
    if g is None:
        raise DatasetError("GraphML has no <graph> element")
    b = _Builder(g.get("edgedefault", "directed") == "directed")
    for e in g:
        tag = _strip_ns(e.tag)
        if tag == "node":
            b.node(e.get("id"), {keys.get(d.get("key"), d.get("key")): d.text for d in e if _strip_ns(d.tag) == "data"})
        elif tag == "edge":
            if not b.edge(e.get("source"), e.get("target")):
                break
    return b.graph("GraphML")


def _graph_gexf(path: Path, gz: bool) -> Graph:
    root = _safe_xml_root(path, gz)
    g = next((e for e in root.iter() if _strip_ns(e.tag) == "graph"), None)
    if g is None:
        raise DatasetError("GEXF has no <graph> element")
    b = _Builder(g.get("defaultedgetype", "undirected") == "directed")
    titles = {}
    for a in g.iter():
        if _strip_ns(a.tag) == "attribute":
            titles[a.get("id")] = a.get("title") or a.get("id")
    for e in g.iter():
        tag = _strip_ns(e.tag)
        if tag == "node":
            attrs = {"label": e.get("label")} if e.get("label") is not None else {}
            for av in e.iter():
                if _strip_ns(av.tag) == "attvalue":
                    attrs[titles.get(av.get("for"), av.get("for"))] = av.get("value")
            b.node(e.get("id"), attrs)
        elif tag == "edge":
            if not b.edge(e.get("source"), e.get("target")):
                break
    return b.graph("GEXF")


def _gml_parse(tokens: list[str], i: int = 0) -> tuple[list[tuple[str, Any]], int]:
    out = []
    while i < len(tokens):
        t = tokens[i]
        if t == "]":
            return out, i + 1
        if i + 1 >= len(tokens):
            raise DatasetError("malformed GML: unexpected end of tokens")
        key, val = t, tokens[i + 1]
        if val == "[":
            sub, i = _gml_parse(tokens, i + 2)
            out.append((key, sub))
        else:
            out.append((key, val.strip('"')))
            i += 2
    return out, i


def _graph_gml(path: Path, gz: bool) -> Graph:
    with _open_text(path, gz) as f:
        text = "\n".join(l for l in f if not l.lstrip().startswith("#"))
    items, _ = _gml_parse(_GML_TOKEN.findall(text))
    graph = next((v for k, v in items if k == "graph"), items)
    if not isinstance(graph, list):
        raise DatasetError("malformed GML: graph is not a block")
    directed = any(k == "directed" and v == "1" for k, v in graph)
    b = _Builder(directed)
    for k, v in graph:
        if k == "node" and isinstance(v, list):
            d = dict(x for x in v if not isinstance(x[1], list))
            b.node(d.pop("id", None), d)
    for k, v in graph:
        if k == "edge" and isinstance(v, list):
            d = dict(x for x in v if not isinstance(x[1], list))
            if not b.edge(d.get("source"), d.get("target")):
                break
    return b.graph("GML")


def _graph_node_link(obj: dict) -> Graph:
    b = _Builder(bool(obj.get("directed", False)))
    for nd in obj["nodes"]:
        nd = dict(nd)
        b.node(nd.pop("id", None), nd)
    for e in obj.get("links", obj.get("edges", [])):
        if not b.edge(e.get("source"), e.get("target")):
            break
    return b.graph("node-link JSON")


def _graph_npz(path: Path) -> Graph:
    with _numpy_load(path, "npz") as z:
        keys = set(z.keys())
        if "edge_index" in keys:
            ei = z["edge_index"]
            s, d = ei[0], ei[1]
        elif {"row", "col"} <= keys:
            s, d = z["row"], z["col"]
        elif {"src", "dst"} <= keys:
            s, d = z["src"], z["dst"]
        else:
            raise DatasetError("npz has no edge_index / row+col / src+dst arrays")
        b = _Builder(True)
        n = int(max(s.max(initial=-1), d.max(initial=-1))) + 1
        if "num_nodes" in keys:
            n = max(n, int(z["num_nodes"]))
        for k in range(n):
            b.node(k)
        for u, v in zip(s.tolist(), d.tolist()):
            if not b.edge(u, v):
                break
        for key in keys:  # per-node label arrays, e.g. y
            arr = z[key]
            if key not in ("edge_index", "row", "col", "src", "dst") and arr.ndim == 1 and arr.shape[0] == n:
                for k, v in enumerate(arr.tolist()):
                    b.attrs.setdefault(key, {})[k] = v
    return b.graph("NPZ edge arrays")


def graph_capable(path: Path) -> bool:
    fmt, kind, gz = detect(path)
    if kind == "graph":
        return True
    try:
        if fmt == "json":
            return _is_node_link(_load_json(path, gz))
        if fmt == "npz":
            with _numpy_load(path, fmt) as z:
                keys = set(z.keys())
            return "edge_index" in keys or {"row", "col"} <= keys or {"src", "dst"} <= keys
        if kind == "table":
            return edge_columns(read_columns(path)) is not None
    except (DatasetError, OSError, ValueError, json.JSONDecodeError):
        return False
    return False


def load_graph(path: Path) -> Graph:
    fmt, kind, gz = detect(path)
    if fmt == "graphml":
        return _graph_graphml(path, gz)
    if fmt == "gexf":
        return _graph_gexf(path, gz)
    if fmt == "gml":
        return _graph_gml(path, gz)
    if fmt == "edgelist":
        return _graph_edgelist(path, gz)
    if fmt == "mtx":
        return _graph_mtx(path, gz)
    if fmt == "npz":
        return _graph_npz(path)
    if fmt == "json":
        obj = _load_json(path, gz)
        if _is_node_link(obj):
            return _graph_node_link(obj)
    if kind in ("table", "auto"):
        src = open_table(path)
        cols = edge_columns(src.columns)
        if cols:
            return _graph_from_table(src, cols)
        src.close()
    raise DatasetError("not a graph: no recognised edge columns (e.g. src/dst, source/target, from/to)")


def attach_node_attrs(g: Graph, nodes: TableSource, id_col: str, max_attrs: int = 16) -> list[str]:
    """Join a node table (e.g. users.parquet with user_id) onto the graph's nodes."""
    try:
        if id_col not in nodes.columns:
            raise DatasetError(f"node table has no column '{id_col}'")
        idx = {k: i for i, k in enumerate(g.ids)}
        k = nodes.columns.index(id_col)
        names = [c for c in nodes.columns if c != id_col][:max_attrs]
        pos = [nodes.columns.index(c) for c in names]
        cols = {c: [None] * g.n for c in names}
        for row in nodes.rows:
            if k >= len(row):
                continue
            i = idx.get(str(row[k]))
            if i is not None:
                for c, p in zip(names, pos):
                    cols[c][i] = row[p] if p < len(row) else None
        g.node_attrs.update(cols)
        return names
    finally:
        nodes.close()


def graph_summary(g: Graph) -> dict:
    n, m = g.n, len(g.src)
    out_d, in_d = g.degrees()
    deg = [a + b for a, b in zip(out_d, in_d)]
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    self_loops = 0
    for s, d in zip(g.src, g.dst):
        if s == d:
            self_loops += 1
            continue
        rs, rd = find(s), find(d)
        if rs != rd:
            parent[rs] = rd
    sizes = Counter(find(i) for i in range(n))
    res: dict[str, Any] = {
        "nodes": n, "edges": m, "directed": g.directed, "self_loops": self_loops,
        "isolated": sum(1 for x in deg if x == 0), "components": len(sizes),
        "largest_component": max(sizes.values(), default=0),
        "density": (m / (n * (n - 1)) if g.directed else 2 * m / (n * (n - 1))) if n > 1 else 0.0,
        "degree": {"mean": statistics.fmean(deg) if deg else 0, "median": statistics.median(deg) if deg else 0,
                   "max": max(deg, default=0)},
        "truncated": g.truncated, "note": g.note, "attributes": list(g.node_attrs),
    }
    if m <= 2_000_000:
        if g.directed:
            pairs = set(zip(g.src, g.dst))
            res["duplicate_edges"] = m - len(pairs)
            nl = [(s, d) for s, d in pairs if s != d]
            res["reciprocity"] = (sum(1 for s, d in nl if (d, s) in pairs) / len(nl)) if nl else 0.0
        else:
            pairs = {(s, d) if s <= d else (d, s) for s, d in zip(g.src, g.dst)}
            res["duplicate_edges"] = m - len(pairs)
    bins = Counter(0 if x == 0 else x.bit_length() for x in deg)
    res["degree_hist"] = [{"lo": 0 if b == 0 else 1 << (b - 1), "hi": 0 if b == 0 else (1 << b) - 1, "count": bins[b]}
                          for b in range(max(bins, default=0) + 1)]
    if g.directed:
        res["in_degree_max"] = max(in_d, default=0)
        res["out_degree_max"] = max(out_d, default=0)
    return res


def graph_sample(g: Graph, node: str | None = None, hops: int = 2, max_nodes: int = 200,
                 max_edges: int = 3000) -> dict:
    """Ego network around ``node`` (default: highest-degree node) for drawing."""
    out_d, in_d = g.degrees()
    deg = [a + b for a, b in zip(out_d, in_d)]
    if g.n == 0:
        return {"center": None, "nodes": [], "edges": [], "truncated": False}
    lookup = {k: i for i, k in enumerate(g.ids)} if node is not None else {}
    center = lookup[node] if node in lookup else max(range(g.n), key=deg.__getitem__)
    order, seen = [center], {center: 0}
    q = deque([center])
    truncated = False
    while q:
        u = q.popleft()
        if seen[u] >= hops:
            continue
        nb = sorted(set(g.neighbors(u, "out")) | set(g.neighbors(u, "in")), key=lambda x: -deg[x])
        for v in nb:
            if v in seen:
                continue
            if len(order) >= max_nodes:
                truncated = True
                break
            seen[v] = seen[u] + 1
            order.append(v)
            q.append(v)
        if len(order) >= max_nodes and q:
            truncated = True
            break
    pos = {v: i for i, v in enumerate(order)}
    edges = []
    for u in order:
        for v in g.neighbors(u, "out"):
            if v in pos:
                edges.append([pos[u], pos[v]])
                if len(edges) >= max_edges:
                    truncated = True
                    break
        if len(edges) >= max_edges:
            break
    nodes = [{"id": g.ids[v], "deg": deg[v], "in": in_d[v], "out": out_d[v], "hop": seen[v],
              "attrs": {a: vals[v] for a, vals in g.node_attrs.items()}} for v in order]
    return {"center": g.ids[center], "nodes": nodes, "edges": edges, "truncated": truncated,
            "directed": g.directed}
