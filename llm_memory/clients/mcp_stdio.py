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
import threading
from typing import Any
import urllib.parse

from .. import __version__
from ..core.platform_paths import DEFAULT_HOST, DEFAULT_PORT, default_db_path, default_token_path, load_protected_text, resolve_data_dir
from .http_client import MemoryHttpClient

MAX_LINE = 4 * 1024 * 1024

from .mcp_tools import TOOLS

class DaemonMCPBackend:
    """Translates the 21 MCP tool calls into REST calls via `MemoryHttpClient`,
    falling back directly to local SQLite (Tier 0) for core read/capture tools when the daemon is stopped."""

    def __init__(self, origin: str, token: str, *, timeout_s: float = 20.0, data_dir: str | None = None) -> None:
        self.client = MemoryHttpClient(origin, token, timeout_s=timeout_s)
        self._origin = origin
        self._token = token
        self._handshake_lock = threading.Lock()
        self._handshake_sent = False
        self._closed = False
        self._handshake_probe: MemoryHttpClient | None = None
        self.data_dir = data_dir
        self._direct_store: Any = None
        self._direct_retriever: Any = None
        self._direct_relations: Any = None
        self._direct_inbox: Any = None
        self._direct_prog: Any = None

    def notify_initialized(self) -> None:
        """Fire-and-forget authenticated /v1/status handshake on MCP initialize so the daemon marks this token Live."""
        if not self._token:
            return
        with self._handshake_lock:
            if self._closed or self._handshake_sent:
                return
            self._handshake_sent = True

        def _probe() -> None:
            probe: MemoryHttpClient | None = None
            try:
                probe = MemoryHttpClient(self._origin, self._token, timeout_s=1.0)
                with self._handshake_lock:
                    if self._closed:
                        return
                    self._handshake_probe = probe
                probe.request("GET", "/v1/status")
            except Exception:
                with self._handshake_lock:
                    if not self._closed:
                        self._handshake_sent = False
            finally:
                with self._handshake_lock:
                    if self._handshake_probe is probe:
                        self._handshake_probe = None
                if probe is not None:
                    try:
                        probe.close()
                    except Exception:
                        pass

        threading.Thread(target=_probe, name="mcp-init-handshake", daemon=True).start()

    def close(self) -> None:
        probe: MemoryHttpClient | None = None
        with self._handshake_lock:
            self._closed = True
            probe = self._handshake_probe
            self._handshake_probe = None
        if probe is not None:
            try:
                probe.close()
            except Exception:
                pass
        self.client.close()
        if self._direct_retriever is not None:
            try:
                self._direct_retriever.close()
            except Exception:
                pass

    def _ensure_direct(self) -> bool:
        if self._direct_store is not None:
            return True
        db_path = default_db_path(resolve_data_dir(self.data_dir))
        if not db_path.is_file():
            return False
        from ..core.db import DatabaseManager
        from ..core.inbox import InboxService
        from ..core.progressive import ProgressiveDisclosureService
        from ..core.relations import RelationsService
        from ..core.retrieval import AdaptiveRetriever
        from ..core.store import MemoryStore

        store = MemoryStore(DatabaseManager(db_path))
        rels = RelationsService(store)
        ret = AdaptiveRetriever(store, relations=rels)
        self._direct_store = store
        self._direct_relations = rels
        self._direct_retriever = ret
        self._direct_inbox = InboxService(store, rels)
        self._direct_prog = ProgressiveDisclosureService(store, ret, rels)
        return True

    def _call_direct(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if not self._ensure_direct():
            raise ConnectionError("SynapseVault daemon is unreachable and no local SQLite vault was found")
        st = self._direct_store
        if name == "memory_status":
            out = st.meta()
            out.update({"version": __version__, "offline_direct_db": True})
            return out
        if name == "memory_search":
            res = self._direct_retriever.search(
                str(args.get("query") or ""),
                scope=args.get("scope", "personal"),
                limit=int(args.get("limit", 5)),
                include_personal=bool(args.get("include_personal", True)),
            )
            res["offline_direct_db"] = True
            return res
        if name == "memory_index":
            res = self._direct_prog.index(
                str(args.get("query") or ""),
                scope=args.get("scope", "personal"),
                limit=int(args.get("limit", 12)),
                include_personal=bool(args.get("include_personal", True)),
            )
            res["offline_direct_db"] = True
            return res
        if name == "memory_timeline":
            return self._direct_prog.timeline(int(args["memory_id"]), window=int(args.get("window", 3)))
        if name == "memory_get":
            return self._direct_prog.details(list(args.get("ids") or []))
        if name == "memory_capture":
            return self._direct_inbox.enqueue(
                str(args.get("content") or ""),
                scope=str(args.get("scope") or "personal"),
                source_client=str(args.get("source_client") or "mcp-offline"),
                machine=str(args.get("machine") or "local"),
            )
        if name == "memory_module" and str(args.get("action") or "list").strip().lower() == "list":
            from ..core.modules import list_modules

            return list_modules(st)
        raise ConnectionError(f"Daemon offline; tool '{name}' requires the local daemon to be running")

    def call(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._call_http(name, args)
        except Exception as exc:
            msg = str(exc).lower()
            is_conn = isinstance(exc, (ConnectionError, TimeoutError, OSError)) or any(
                k in msg for k in ("connection refused", "10061", "timed out", "urlopen error", "failed to establish")
            )
            if is_conn and name in ("memory_search", "memory_status", "memory_capture", "memory_index", "memory_timeline", "memory_get", "memory_module"):
                return self._call_direct(name, args)
            raise

    def _call_http(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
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
            self.backend.notify_initialized()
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
    parser.add_argument("--data-dir", default=None, help="Local data directory for Direct-DB offline fallback")
    args = parser.parse_args(argv)

    origin = args.hub or args.origin or os.environ.get("LLM_MEMORY_ORIGIN") or f"http://{DEFAULT_HOST}:{DEFAULT_PORT}"
    data_dir = args.data_dir or os.environ.get("LLM_MEMORY_DATA_DIR") or None
    token = os.environ.get("LLM_MEMORY_TOKEN", "").strip()
    if not token:
        tf = args.token_file or os.environ.get("LLM_MEMORY_TOKEN_FILE")
        if tf:
            token = load_protected_text(Path(tf)) or ""
        else:
            token = (load_protected_text(default_token_path(resolve_data_dir(data_dir))) or "").strip()
    if not token and not default_db_path(resolve_data_dir(data_dir)).is_file():
        sys.stderr.write("Missing LLM_MEMORY_TOKEN or --token-file\n")
        return 1

    backend = DaemonMCPBackend(origin, token, data_dir=data_dir)
    try:
        serve_stdio(MCPStdioHandler(backend))
    finally:
        backend.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
