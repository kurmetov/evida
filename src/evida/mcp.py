"""Zero-dependency MCP (Model Context Protocol) server over stdio (JSON-RPC 2.0).

Exposes cross-project Hub queries and per-project R&D tools so any agent
(Claude Code, Antigravity, Cursor, etc.) can search past experiments, check
dead ends, compare runs, record verdicts, and audit datasets across all
registered research projects.

Run via: ``evida mcp`` (or ``evida mcp -C /path/to/project``).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .board import Board
from .config import load
from .hub import Hub

PROTOCOL_VERSION = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "hub_projects",
        "description": "List all registered evida research projects with active running counts, total runs, best metric, verdicts, and last activity.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "hub_search",
        "description": "Search runs, configs, notes, verdicts, and experiment docs across ALL registered research projects.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query (experiment, config key/value, note, tag, or doc text)"},
                "verdict": {"type": "string", "description": "Optional verdict filter: accepted, rejected, closed, shipped, none"},
                "status": {"type": "string", "description": "Optional status filter: ok, running, failed, incomplete, partial"},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["query"],
        },
    },
    {
        "name": "brief",
        "description": "Get a compact 1-call R&D context snapshot for a project: counts, best runs, active running jobs, recent runs, and closed/rejected directions with notes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "description": "Hub project slug (from hub_projects) or omit if default project is set"},
                "experiment": {"type": "string"},
                "metric": {"type": "string"},
                "n": {"type": "integer", "default": 5},
            },
        },
    },
    {
        "name": "list_runs",
        "description": "List/filter/sort runs in a project (supports config filter, free-text q, verdict, status, tag, sort).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "experiment": {"type": "string"},
                "status": {"type": "string"},
                "verdict": {"type": "string"},
                "tag": {"type": "array", "items": {"type": "string"}},
                "config": {"type": "object", "description": "Key-value pairs to match in config.json"},
                "q": {"type": "string"},
                "sort": {"type": "string"},
                "asc": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
    {
        "name": "show_run",
        "description": "Inspect one run in detail. Supports selectors: exact run_id, 'latest', 'latest:<exp>', 'best:<metric>', 'min:<metric>', or unique prefix.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "run": {"type": "string", "description": "run_id or selector"},
                "metrics_tail": {"type": "integer", "default": 0, "description": "Include last N rows of metrics.jsonl"},
                "log_bytes": {"type": "integer", "default": 0, "description": "Include tail bytes of stdout.log"},
            },
            "required": ["run"],
        },
    },
    {
        "name": "diff_runs",
        "description": "Compare two runs (config, scalar deltas, 95% CI over seeds/folds, per-class vectors and confusion matrix diff). Supports selectors like 'best:val_acc' and 'latest'.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "run_a": {"type": "string"},
                "run_b": {"type": "string"},
            },
            "required": ["run_a", "run_b"],
        },
    },
    {
        "name": "find_dup",
        "description": "Check whether a config was already tried in a project to avoid repeating experiments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "experiment": {"type": "string"},
                "config": {"type": "object", "description": "Config parameters to match"},
                "exact": {"type": "boolean", "default": False},
            },
            "required": ["config"],
        },
    },
    {
        "name": "set_verdict",
        "description": "Set scientific verdict (accepted/rejected/closed/shipped), note, or baseline on a run.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "run": {"type": "string"},
                "verdict": {"type": "string"},
                "note": {"type": "string"},
                "baseline": {"type": "string"},
            },
            "required": ["run", "verdict"],
        },
    },
    {
        "name": "prereg_and_link",
        "description": "Create a per-experiment pre-registration markdown file in docs/experiments/ and/or link an existing run_id to it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "exp_id": {"type": "string", "description": "Experiment id, e.g. E4"},
                "title": {"type": "string", "description": "Title (required when creating a new doc)"},
                "hypothesis": {"type": "string"},
                "prediction": {"type": "string"},
                "failure": {"type": "string"},
                "link_run": {"type": "string", "description": "Optional run selector to link into the doc"},
                "result": {"type": "string", "description": "Optional result text"},
            },
            "required": ["exp_id"],
        },
    },
    {
        "name": "audit",
        "description": "Run provenance audit (omit dataset_path) or dataset hygiene & leakage audit (pass dataset_path, optional compare_path).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string"},
                "dataset_path": {"type": "string"},
                "compare_path": {"type": "string"},
                "text_col": {"type": "string"},
                "label_col": {"type": "string"},
            },
        },
    },
]


class MCPServer:
    """Stateless JSON-RPC 2.0 dispatcher for evida Hub & Board tools."""

    def __init__(self, hub: Hub, default_project: str | Path | None = None):
        self.hub = hub
        self._default_board: Board | None = Board(load(default_project)) if default_project else None

    def _board(self, project: str | None) -> Board:
        if project:
            b = self.hub.board(project)
            if b is not None:
                return b
            raise LookupError(
                f"unknown project '{project}'; registered projects: {', '.join(self.hub.slugs()) or '(none)'}"
            )
        if self._default_board is not None:
            return self._default_board
        slugs = self.hub.slugs()
        if len(slugs) == 1:
            b = self.hub.board(slugs[0])
            if b is not None:
                return b
        raise LookupError(f"specify 'project' (one of: {', '.join(slugs) or 'none registered'})")

    def call_tool(self, name: str, args: dict[str, Any]) -> Any:
        if name == "hub_projects":
            return self.hub.projects()
        if name == "hub_search":
            return self.hub.search(
                args.get("query", ""),
                verdict=args.get("verdict"),
                status=args.get("status"),
                limit=int(args.get("limit", 30)),
            )

        b = self._board(args.get("project"))
        if name == "brief":
            return b.brief(experiment=args.get("experiment"), metric=args.get("metric"), n=int(args.get("n", 5)))
        if name == "list_runs":
            rows = b.runs(
                experiment=args.get("experiment"),
                status=args.get("status"),
                verdict=args.get("verdict"),
                tag=args.get("tag"),
                config_filter=args.get("config"),
                q=args.get("q"),
                sort=args.get("sort"),
                asc=bool(args.get("asc", False)),
            )
            lim = int(args.get("limit", 20))
            return rows[:lim] if lim > 0 else rows
        if name == "show_run":
            rid = b.resolve_run_id(args["run"])
            r = b.run(rid)
            if r is None:
                raise LookupError(f"run not found: {rid}")
            mt = int(args.get("metrics_tail", 0))
            if mt > 0:
                r["metrics"] = b.metrics(rid, tail=mt)
            lb = int(args.get("log_bytes", 0))
            if lb > 0:
                r["log_tail"] = b.log_tail(rid, tail=lb)
            return r
        if name == "diff_runs":
            a = b.resolve_run_id(args["run_a"])
            c = b.resolve_run_id(args["run_b"])
            res = b.compare([a, c])
            if res is None:
                raise LookupError(f"could not compare {a} and {c}")
            return res
        if name == "find_dup":
            return b.find_dup(args.get("config") or {}, experiment=args.get("experiment"), exact=bool(args.get("exact", False)))
        if name == "set_verdict":
            rid = b.resolve_run_id(args["run"])
            base = b.resolve_run_id(args["baseline"]) if args.get("baseline") else None
            vd = None if args.get("verdict") in ("none", "clear", "-") else args.get("verdict")
            res = b.set_verdict(
                rid, verdict=vd, note=args.get("note"), baseline=base,
                update_verdict=True, update_note="note" in args, update_baseline="baseline" in args,
            )
            if res is None:
                raise LookupError(f"run not found: {rid}")
            return res
        if name == "prereg_and_link":
            out: dict[str, Any] = {}
            if args.get("title"):
                out["created"] = b.create_prereg(
                    args["exp_id"], args["title"],
                    hypothesis=args.get("hypothesis"),
                    prediction=args.get("prediction"),
                    failure=args.get("failure"),
                )
            if args.get("link_run"):
                rid = b.resolve_run_id(args["link_run"])
                out["linked"] = b.link_run(rid, args["exp_id"], result=args.get("result"))
            return out
        if name == "audit":
            if args.get("dataset_path"):
                res = b.dataset_audit(
                    args["dataset_path"],
                    compare_rel=args.get("compare_path"),
                    text_col=args.get("text_col"),
                    label_col=args.get("label_col"),
                )
                if res is None:
                    raise LookupError(f"dataset not found: {args['dataset_path']}")
                return res
            return b.audit_provenance()
        raise ValueError(f"unknown tool: {name}")

    def handle(self, req: dict[str, Any]) -> dict[str, Any] | None:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}
        if method == "notifications/initialized" or (req_id is None and str(method).startswith("notifications/")):
            return None
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "evida", "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            name = params.get("name", "")
            arguments = params.get("arguments") or {}
            try:
                res = self.call_tool(name, arguments)
                payload = json.dumps(res, separators=(",", ":"), ensure_ascii=False)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": payload}]},
                }
            except Exception as e:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"isError": True, "content": [{"type": "text", "text": json.dumps({"error": str(e)})}]},
                }
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_stdio(self, stdin=None, stdout=None) -> None:
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as e:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {e}"}}
            else:
                resp = self.handle(req)
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out.flush()
