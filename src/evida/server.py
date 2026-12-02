"""Thin HTTP server over Board (single project) or Hub (multi-project) and static browser assets.

Binds to 127.0.0.1 by default. All mutating POST endpoints require the custom
``X-Evida: 1`` header (and matching Origin/Host when Origin is sent) to
prevent cross-site request forgery from other browser tabs.
"""

from __future__ import annotations

import json
import math
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .board import SAFE_NAME, Board
from .config import Config
from .hub import Hub

STATIC = Path(__file__).parent / "static"
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


def _clean_json(v):
    if isinstance(v, float):
        return None if (math.isnan(v) or math.isinf(v)) else v
    if isinstance(v, dict):
        return {k: _clean_json(val) for k, val in v.items()}
    if isinstance(v, list):
        return [_clean_json(val) for val in v]
    return v


class Handler(BaseHTTPRequestHandler):
    board: Board | None
    hub: Hub | None

    def __init__(self, *args, board: Board | None = None, hub: Hub | None = None, **kwargs):
        self.board = board
        self.hub = hub
        super().__init__(*args, **kwargs)

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    def _send(self, body: bytes, ctype: str, status: HTTPStatus = HTTPStatus.OK) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status: HTTPStatus = HTTPStatus.OK) -> None:
        self._send(json.dumps(_clean_json(obj), ensure_ascii=False, allow_nan=False).encode(), "application/json; charset=utf-8", status)

    def _not_found(self) -> None:
        self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    def _read_json_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return {}
        if n <= 0 or n > (1 << 20):
            return {}
        try:
            obj = json.loads(self.rfile.read(n).decode("utf-8", errors="replace"))
            return obj if isinstance(obj, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _csrf_ok(self) -> bool:
        if self.headers.get("X-Evida") != "1":
            return False
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and host and urlparse(origin).netloc != host:
            return False
        return True

    def _dispatch_board_get(self, b: Board, route: list[str], q: dict[str, str], raw_q: dict[str, list[str]]):
        def qint(name: str, default: int) -> int:
            try:
                return int(q.get(name, default))
            except ValueError:
                return default

        def qint_opt(name: str) -> int | None:
            if name not in q:
                return None
            try:
                return int(q[name])
            except ValueError:
                return None

        if route == ["config"]:
            return b.client_config()
        if route == ["runs"]:
            return b.runs(
                experiment=q.get("exp"),
                status=q.get("status"),
                verdict=q.get("verdict"),
                tag=raw_q.get("tag"),
                q=q.get("q"),
                sort=q.get("sort"),
                asc=q.get("asc") in ("1", "true"),
            )
        if route == ["brief"]:
            return b.brief(experiment=q.get("exp"), metric=q.get("metric"), n=qint("n", 5))
        if route == ["compare"]:
            ids = [x.strip() for x in (q.get("ids") or "").split(",") if x.strip()]
            return b.compare(ids)
        if route == ["prereg"]:
            return b.prereg_registry()
        if route == ["provenance"]:
            return b.audit_provenance()
        if route == ["docs"]:
            return b.docs()
        if route == ["docs", "all"]:
            return b.docs_bundle(q.get("group"))
        if route == ["datasets"]:
            return b.datasets()
        if route == ["dataset"]:
            return b.dataset(q.get("path"), q.get("member"))
        if route == ["dataset", "rows"]:
            return b.dataset_rows(q.get("path"), q.get("member"), qint("offset", 0), qint("limit", 50))
        if route == ["dataset", "columns"]:
            return b.dataset_columns(q.get("path"))
        if route == ["dataset", "audit"]:
            return b.dataset_audit(q.get("path"), q.get("member"), q.get("compare"), q.get("text_col"), q.get("label_col"))
        if route == ["graph"]:
            return b.graph(
                q.get("path"), q.get("member"), q.get("node"), qint("hops", 2), qint("max_nodes", 200),
                q.get("nodes"), q.get("node_id"),
            )
        if len(route) >= 2 and route[0] == "doc":
            return b.doc("/".join(route[1:]))
        if len(route) == 2 and route[0] == "run":
            return b.run(route[1])
        if len(route) == 3 and route[0] == "run" and route[2] == "metrics":
            return b.metrics(route[1], offset=qint_opt("offset"))
        if len(route) == 3 and route[0] == "run" and route[2] == "log":
            return b.log_tail(route[1], offset=qint_opt("offset"), tail=qint("tail", 65536))
        if len(route) > 3 and route[0] == "run" and route[2] == "file":
            text = b.file(route[1], "/".join(route[3:]))
            return None if text is None else {"text": text}
        return None

    def _dispatch_board_post(self, b: Board, route: list[str]):
        if route == ["sync"]:
            return b.sync()
        if route == ["reindex"]:
            return b.reindex()
        if len(route) == 3 and route[0] == "run" and route[2] == "verdict":
            body = self._read_json_body()
            return b.set_verdict(
                route[1],
                verdict=body.get("verdict"),
                note=body.get("note"),
                baseline=body.get("baseline"),
                update_verdict="verdict" in body,
                update_note="note" in body,
                update_baseline="baseline" in body,
            )
        if len(route) == 3 and route[0] == "run" and route[2] == "close":
            body = self._read_json_body()
            return b.close_run(
                route[1],
                summary=body.get("summary") if isinstance(body.get("summary"), dict) else None,
                status=str(body.get("status") or "partial"),
                verdict=body.get("verdict"),
                note=body.get("note"),
            )
        return None

    def _handle_board_get(self, b: Board, route: list[str], q: dict[str, str], raw_q: dict[str, list[str]]) -> None:
        if route == ["docs", "download"]:
            res = b.docs_markdown(name=q.get("name"), group=q.get("group"))
            if res is None:
                return self._not_found()
            fname, text = res
            body = text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        res = self._dispatch_board_get(b, route, q, raw_q)
        return self._not_found() if res is None else self._json(res)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]
        raw_q = parse_qs(url.query)
        q = {k: v[-1] for k, v in raw_q.items()}

        if not parts or parts == ["index.html"]:
            return self._send((STATIC / "index.html").read_bytes(), STATIC_TYPES[".html"])
        if len(parts) == 2 and parts[0] == "static" and SAFE_NAME.match(parts[1]):
            p = (STATIC / parts[1]).resolve()
            if STATIC.resolve() in p.parents and p.is_file() and p.suffix in STATIC_TYPES:
                return self._send(p.read_bytes(), STATIC_TYPES[p.suffix])
            return self._not_found()

        # Hub mode: /api/config, /api/hub/..., and /p/<slug>/api/...
        if self.hub is not None:
            if parts == ["api", "config"]:
                return self._json(self.hub.client_config())
            if parts == ["api", "hub", "projects"]:
                return self._json(self.hub.projects())
            if parts == ["api", "hub", "overview"]:
                return self._json(self.hub.overview())
            if parts == ["api", "hub", "search"]:
                try:
                    lim = max(1, min(int(q.get("limit", 50)), 200))
                except ValueError:
                    lim = 50
                return self._json(self.hub.search(q.get("q", ""), verdict=q.get("verdict"), status=q.get("status"), limit=lim))
            if len(parts) >= 4 and parts[0] == "p" and parts[2] == "api" and SAFE_NAME.match(parts[1]):
                b = self.hub.board(parts[1])
                if b is None:
                    return self._not_found()
                return self._handle_board_get(b, parts[3:], q, raw_q)
            return self._not_found()

        if parts[0] != "api" or self.board is None:
            return self._not_found()
        return self._handle_board_get(self.board, parts[1:], q, raw_q)

    def do_POST(self) -> None:
        if not self._csrf_ok():
            return self._json({"error": "forbidden: missing X-Evida header or origin mismatch"}, HTTPStatus.FORBIDDEN)
        url = urlparse(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/") if p]

        if self.hub is not None:
            if parts == ["api", "hub", "projects"]:
                body = self._read_json_body()
                raw_path = body.get("path")
                if not isinstance(raw_path, str) or not raw_path.strip():
                    return self._json({"error": "path is required"}, HTTPStatus.BAD_REQUEST)
                try:
                    return self._json(self.hub.add_project(raw_path.strip()))
                except FileNotFoundError as e:
                    return self._json({"error": str(e)}, HTTPStatus.BAD_REQUEST)
            if parts == ["api", "hub", "projects", "remove"]:
                body = self._read_json_body()
                raw_path = body.get("path")
                if not isinstance(raw_path, str) or not raw_path.strip():
                    return self._json({"error": "path is required"}, HTTPStatus.BAD_REQUEST)
                if not self.hub.remove_project(raw_path.strip()):
                    return self._json(
                        {"error": "project is not in explicit registry (may come from scan roots or CLI)"},
                        HTTPStatus.BAD_REQUEST)
                return self._json({"removed": True})
            if len(parts) >= 4 and parts[0] == "p" and parts[2] == "api" and SAFE_NAME.match(parts[1]):
                b = self.hub.board(parts[1])
                if b is None:
                    return self._not_found()
                res = self._dispatch_board_post(b, parts[3:])
                return self._not_found() if res is None else self._json(res)
            return self._not_found()

        if len(parts) < 2 or parts[0] != "api" or self.board is None:
            return self._not_found()
        res = self._dispatch_board_post(self.board, parts[1:])
        return self._not_found() if res is None else self._json(res)


def make_server(cfg: Config, host: str = "127.0.0.1", port: int = 5050) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), partial(Handler, board=Board(cfg)))


def make_hub_server(hub: Hub, host: str = "127.0.0.1", port: int = 5050) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), partial(Handler, hub=hub))


__all__ = ["Board", "Handler", "Hub", "make_hub_server", "make_server"]
