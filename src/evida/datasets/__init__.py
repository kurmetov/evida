"""Dataset discovery, readers, statistics, graphs, and hygiene audit.

Pickle-based formats (.pkl, .pickle, .pt, .pth, .joblib) are never loaded:
unpickling executes arbitrary code.
"""

from .audit import audit_table
from .common import (
    EDGE_COLUMNS,
    FORMATS,
    HIST_BINS,
    MAX_COUNT_ROWS,
    MAX_GRAPH_EDGES,
    MAX_LIST_FILES,
    MAX_SCAN_ROWS,
    SKIP_DIRS,
    UNIQUE_CAP,
    DatasetError,
    LRU,
    detect,
    file_key,
    list_datasets,
    to_json_rows,
)
from .graphs import (
    Graph,
    attach_node_attrs,
    graph_capable,
    graph_sample,
    graph_summary,
    load_graph,
)
from .tables import (
    TableSource,
    TableSummary,
    edge_columns,
    inspect_file,
    members,
    open_table,
    page,
    read_columns,
    summarize_table,
)

__all__ = [
    "DatasetError",
    "EDGE_COLUMNS",
    "FORMATS",
    "Graph",
    "HIST_BINS",
    "LRU",
    "MAX_COUNT_ROWS",
    "MAX_GRAPH_EDGES",
    "MAX_LIST_FILES",
    "MAX_SCAN_ROWS",
    "SKIP_DIRS",
    "TableSource",
    "TableSummary",
    "UNIQUE_CAP",
    "attach_node_attrs",
    "audit_table",
    "detect",
    "edge_columns",
    "file_key",
    "graph_capable",
    "graph_sample",
    "graph_summary",
    "inspect_file",
    "list_datasets",
    "load_graph",
    "members",
    "open_table",
    "page",
    "read_columns",
    "summarize_table",
    "to_json_rows",
]
