"""Layer 3: Zero-dependency standard 21-tool MCP stdio server for SynapseVault.

Reuses `MemoryHttpClient` (Keep-Alive), supporting `--origin http://127.0.0.1:8775`
(Track 1 default) or `--hub https://...` (future Track 2 Remote Hub).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any
import urllib.parse

from .. import __version__
from ..core.platform_paths import DEFAULT_HOST, DEFAULT_PORT, load_protected_text
from .http_client import MemoryHttpClient

MAX_LINE = 4 * 1024 * 1024

from .mcp_tools import TOOLS

class DaemonMCPBackend:
    """Translates the 21 MCP tool calls into REST calls via `MemoryHttpClient`."""

    def __init__(self, origin: str, token: str, *, timeout_s: float = 20.0) -> None:
        self.client = MemoryHttpClient(origin, token, timeout_s=timeout_s)

    def close(self) -> None:
        self.client.close()

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        c = self.client
        if name == "memory_search":
            return c.request("POST", "/v1/search", args)
        if name == "memory_status":
            return c.request("GET", "/v1/status")
        if name == "memory_capture":
            return c.request("POST", "/v1/inbox/capture", args)
        if name == "memory_consolidate_pull":
            return c.request("POST", "/v1/consolidate/pull", args)
        if name == "memory_consolidate_commit":
            return c.request("POST", "/v1/consolidate/commit", args)
        if name == "memory_relate":
            return c.request("POST", "/v1/relations", args)
        if name == "memory_add":
            return c.request("POST", "/v1/memories", args)
        if name == "memory_correct":
            mid = int(args["memory_id"])
            return c.request("POST", f"/v1/memories/{mid}/correct", {k: v for k, v in args.items() if k != "memory_id"})
        if name == "memory_suppress":
            mid, action = int(args["memory_id"]), args["action"]
            if action not in ("suppress", "restore"):
                raise ValueError("action must be 'suppress' or 'restore'")
            return c.request("POST", f"/v1/memories/{mid}/{action}", {})
        if name == "memory_forget":
            return c.request("POST", f"/v1/memories/{int(args['memory_id'])}/forget", {"reason": args.get("reason", "")})
        if name == "memory_vectors_missing":
            return c.request("POST", "/v1/vectors/missing", args)
        if name == "memory_vectors_upsert":
            return c.request("POST", "/v1/vectors/upsert", {"items": args.get("items", [])})
        if name == "memory_index":
            return c.request("POST", "/v1/progressive/index", args)
        if name == "memory_timeline":
            mid = int(args["memory_id"])
            win = int(args.get("window", 3))
            return c.request("GET", f"/v1/progressive/timeline/{mid}?window={win}")
        if name == "memory_get":
            return c.request("POST", "/v1/progressive/details", args)
        if name == "memory_traces":
            q = {k: str(v) for k, v in args.items() if v is not None and str(v) != ""}
            qs = ("?" + urllib.parse.urlencode(q)) if q else ""
            return c.request("GET", f"/v1/traces{qs}")
        if name == "memory_pin":
            mid = int(args["memory_id"])
            return c.request("POST", f"/v1/memories/{mid}/pin", {k: v for k, v in args.items() if k != "memory_id"})
        if name == "memory_module":
            act = str(args.get("action") or "list").strip().lower()
            if act == "list":
                return c.request("GET", "/v1/modules")
            return c.request("POST", "/v1/modules/action", args)
        if name == "memory_reclassify":
            mid = int(args["memory_id"])
            ep = "promote" if str(args.get("mode") or "reclassify") == "promote" else "reclassify"
            return c.request("POST", f"/v1/memories/{mid}/{ep}", {k: v for k, v in args.items() if k not in ("memory_id", "mode")})
        if name == "memory_batch":
            act = str(args.get("action") or "list").strip().lower()
            if act == "list":
                return c.request("GET", "/v1/batches")
            if act == "rollback":
                bid = str(args.get("batch_id") or "").strip()
                if not bid:
                    raise ValueError("batch_id is required for rollback")
                return c.request("POST", f"/v1/batches/{urllib.parse.quote(bid, safe='')}/rollback", {})
            return c.request("POST", "/v1/memories/batch", args)
        if name == "memory_reviews":
            act = str(args.get("action") or "list")
            if act == "list":
                q: dict[str, Any] = {"limit": args.get("limit", 50)}
                if args.get("review_kind"):
                    q["review_kind"] = args["review_kind"]
                return c.request("GET", f"/v1/reviews/pending?{urllib.parse.urlencode(q)}")
            if act == "approve_all":
                return c.request("POST", "/v1/reviews/approve-all", {
                    k: args[k] for k in ("expected_ids", "review_kind", "target_scope") if k in args
                })
            if act == "decide":
                eid = int(args["event_id"])
                return c.request("POST", f"/v1/reviews/{eid}/decide", {
                    k: args[k] for k in ("decision", "target_scope", "content", "topic", "kind", "search_terms") if k in args
                })
            raise ValueError(f"Unsupported memory_reviews action: {act}")
        raise ValueError(f"Unknown tool: {name}")


class MCPStdioHandler:
    def __init__(self, backend: DaemonMCPBackend) -> None:
        self.backend = backend

    def handle(self, request: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        if "id" not in request:
            return None
        ident, method, params = request["id"], request["method"], request.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0", "id": ident,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "llm-memory-local", "version": __version__},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": ident, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": ident, "result": {"tools": TOOLS}}
        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "Invalid params"}}
            targs = params.get("arguments") or {}
            if not isinstance(targs, dict):
                return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32602, "message": "arguments must be object"}}
            try:
                data = self.backend.call(params["name"], targs)
                return {
                    "jsonrpc": "2.0", "id": ident,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                        "structuredContent": data,
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0", "id": ident,
                    "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
                }
        return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve_stdio(handler: MCPStdioHandler, source: Any = None, sink: Any = None) -> None:
    inp = source if source is not None else sys.stdin.buffer
    out = sink if sink is not None else sys.stdout
    while True:
        raw = inp.readline(MAX_LINE + 1)
        if not raw or len(raw) > MAX_LINE:
            break
        line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, (bytes, bytearray)) else str(raw).strip()
        if not line:
            continue
        try:
            resp = handler.handle(json.loads(line))
        except json.JSONDecodeError:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if resp is not None:
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DSHMemory v2 (llm-memory-local) standard MCP stdio server")
    parser.add_argument("--origin", default=None, help=f"Loopback daemon origin (default http://{DEFAULT_HOST}:{DEFAULT_PORT})")
    parser.add_argument("--hub", default=None, help="Optional HTTPS remote Hub base URL (forward-compatible slot)")
    parser.add_argument("--token-file", default=None, help="Path to Scoped Token file (supports .dpapi on Windows)")
    args = parser.parse_args(argv)

    origin = args.hub or args.origin or os.environ.get("LLM_MEMORY_ORIGIN") or f"http://{DEFAULT_HOST}:{DEFAULT_PORT}"
    token = os.environ.get("LLM_MEMORY_TOKEN", "").strip()
    if not token:
        tf = args.token_file or os.environ.get("LLM_MEMORY_TOKEN_FILE")
        if tf:
            token = load_protected_text(Path(tf)) or ""
    if not token:
        sys.stderr.write("Missing LLM_MEMORY_TOKEN or --token-file\n")
        return 1

    backend = DaemonMCPBackend(origin, token)
    try:
        serve_stdio(MCPStdioHandler(backend))
    finally:
        backend.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
