"""Layer 2: Thin loopback HTTP daemon shell, single-instance lock, auth/error middleware & router registry.

All domain routes are split across `routes_core.py`, `routes_inbox.py`, `routes_admin.py`,
and `routes_dsh_compat.py` so every file stays compact and Track 2 can add routes cleanly.
"""

from __future__ import annotations

from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import threading
import urllib.parse
from typing import Any, Callable

from .. import __version__
from ..core.auth import AuthError, TokenManager, TokenRecord
from ..core.automation import AutomationManager
from ..core.db import DatabaseManager
from ..core.inbox import InboxService
from ..core.platform_paths import (
    CONFIG_VERSION,
    DEFAULT_HOST,
    DEFAULT_PORT,
    default_connection_path,
    default_db_path,
    default_lock_path,
    default_token_path,
    load_protected_bytes,
    resolve_data_dir,
    save_protected_bytes,
    write_connection_info,
)
from ..core.policy import ContentBlockedError
from ..core.progressive import ProgressiveDisclosureService
from ..core.recall_trace import RecallTraceService
from ..core.relations import RelationsService
from ..core.retrieval import AdaptiveRetriever
from ..core.store import ConflictError, MemoryStore, NotFoundError
from ..core.updater import UpdateManager
from ..core.validators import ScopeForbiddenError
from .routes_admin import handle_admin_route
from .routes_core import handle_core_route
from .routes_dsh_compat import DshCompatBridge, handle_dsh_compat_route
from .routes_inbox import handle_inbox_route
from .routes_reflect import handle_reflect_route
from .routes_update import handle_update_route, respawn_daemon_process

MAX_BODY_BYTES = 8 * 1024 * 1024
WEB_CONSOLE_DIR = Path(__file__).resolve().parent.parent.parent / "ui" / "web-console"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


_STATIC_MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def rss_mb() -> float | None:
    """Best-effort current process private/resident memory in MiB (zero external deps)."""
    try:
        rss_anon: float | None = None
        vm_rss: float | None = None
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("RssAnon:"):
                    rss_anon = round(int(line.split()[1]) / 1024.0, 2)
                elif line.startswith("VmRSS:"):
                    vm_rss = round(int(line.split()[1]) / 1024.0, 2)
        if rss_anon is not None:
            return rss_anon
        if vm_rss is not None:
            return vm_rss
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class _PMC_EX(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]

            pmc = _PMC_EX()
            pmc.cb = ctypes.sizeof(pmc)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC_EX), ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            h = k32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                return round(pmc.PrivateUsage / (1024.0 * 1024.0), 2)
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            import resource

            return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024.0 * 1024.0), 2)
        except Exception:
            pass
    return None


class SingleInstanceLock:
    """Cross-platform non-blocking OS file lock preventing duplicate daemon instances."""

    def __init__(self, lock_path: str | Path) -> None:
        self.lock_path = Path(lock_path).expanduser().resolve()
        self._fh: Any = None

    def acquire(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                if os.path.getsize(self.lock_path) == 0:
                    fh.write(b"0" * 32)
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fh.seek(0)
            fh.truncate()
            fh.write(f"{os.getpid()}\n".encode("ascii"))
            fh.flush()
            self._fh = fh
        except OSError:
            fh.close()
            raise RuntimeError(f"Another llm-memory daemon instance is already running (lock: {self.lock_path})") from None

    def release(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass


def _embed_config_path(db_path: Path) -> Path:
    suffix = ".dpapi" if os.name == "nt" else ".json"
    return db_path.parent / f"embed_config{suffix}"


def default_embed_config() -> dict[str, Any]:
    return {
        "config_version": CONFIG_VERSION,
        "enabled": False,
        "tier_mode": "tier0",
        "url": "",
        "model": "",
        "dim": 0,
        "model_sha256": "api",
        "pooling": "api",
        "api_key": "",
        "timeout_s": 0.65,
        "llama_server": "",
        "model_path": "",
        "gpu_layers": 99,
        "resident_local": False,
    }


def load_embed_config(db_path: Path) -> dict[str, Any]:
    cfg = default_embed_config()
    raw = load_protected_bytes(_embed_config_path(db_path))
    if not raw:
        return cfg
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            return cfg
        for k in cfg:
            if k in parsed and parsed[k] is not None:
                cfg[k] = parsed[k]
        cfg["config_version"] = CONFIG_VERSION
        cfg["dim"] = int(cfg["dim"] or 0)
        cfg["gpu_layers"] = int(cfg["gpu_layers"] if cfg["gpu_layers"] is not None else 99)
        cfg["timeout_s"] = max(0.1, min(float(cfg["timeout_s"] or 0.65), 10.0))
        if cfg["tier_mode"] not in ("tier0", "tier1a", "tier1b"):
            cfg["tier_mode"] = "tier0"
        return cfg
    except Exception:
        return cfg


def save_embed_config(db_path: Path, cfg: dict[str, Any]) -> None:
    cfg_copy = dict(cfg)
    cfg_copy["config_version"] = CONFIG_VERSION
    save_protected_bytes(_embed_config_path(db_path), json.dumps(cfg_copy, ensure_ascii=False, indent=2).encode("utf-8"))


@dataclass
class RequestContext:
    server: MemoryDaemonServer
    method: str
    path: str
    qs: dict[str, list[str]]
    token: TokenRecord
    read_json: Callable[[], dict[str, Any]]


RouteResult = tuple[int, dict[str, Any]] | None
RouteHandler = Callable[[RequestContext], RouteResult]


class MemoryDaemonServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def server_bind(self) -> None:
        # Avoid HTTPServer's blocking socket.getfqdn(host) reverse-DNS lookup on macOS / offline hosts
        from socketserver import TCPServer

        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def __init__(
        self,
        address: tuple[str, int],
        store: MemoryStore,
        *,
        retriever: AdaptiveRetriever | None = None,
        web_console_dir: Path | None = None,
    ) -> None:
        host, port = address
        if host not in LOOPBACK_HOSTS:
            raise ValueError(f"Track 1 daemon MUST bind strictly to loopback (127.0.0.1), got '{host}'")
        self.store = store
        self.relations = RelationsService(store)
        self.inbox = InboxService(store, self.relations)
        self.tokens = TokenManager(store)
        self.traces = RecallTraceService(store.db)
        self.embed_config = load_embed_config(store.db_path)
        live_prov = None
        if self.embed_config.get("enabled") or os.environ.get("LLM_MEMORY_EMBED_URL", "").strip():
            from ..core.embedder import create_embedding_provider, provider_from_env

            live_prov = create_embedding_provider(self.embed_config) or provider_from_env()
        self.retriever = (
            retriever
            if retriever is not None
            else AdaptiveRetriever(store, relations=self.relations, embedding_provider=live_prov, trace_store=self.traces)
        )
        if self.retriever.trace_store is None:
            self.retriever.trace_store = self.traces
        self.progressive = ProgressiveDisclosureService(store, self.retriever, self.relations)
        from ..core.batch_ops import BatchRemediationService

        self.batch = BatchRemediationService(store, self.relations)
        self.dsh = DshCompatBridge(store, self.retriever, self.inbox)
        self.automation = AutomationManager(store, self.inbox, retriever=self.retriever)
        self.updater = UpdateManager(store.db_path.parent, current_version=__version__)
        self._restart_requested = False
        self._allow_restart = False
        self.web_console_dir = web_console_dir if web_console_dir is not None else WEB_CONSOLE_DIR
        self._observer_lock = threading.Lock()
        self._optional_plugins: dict[str, Any] = {}
        self.routers: list[RouteHandler] = [
            handle_dsh_compat_route, handle_core_route, handle_inbox_route,
            handle_admin_route, handle_reflect_route, handle_update_route,
        ]
        super().__init__((host, port), _DaemonHandler)

    def public_embed_config(self) -> dict[str, Any]:
        cfg = self.embed_config
        prov = self.retriever.embedding_provider
        return {
            "config_version": cfg.get("config_version", CONFIG_VERSION),
            "enabled": bool(cfg.get("enabled")),
            "tier_mode": cfg.get("tier_mode", "tier0"),
            "url": cfg.get("url") or "",
            "model": cfg.get("model") or "",
            "dim": int(cfg.get("dim") or (prov._dim if prov else 0)),
            "model_sha256": cfg.get("model_sha256") or "api",
            "pooling": cfg.get("pooling") or "api",
            "timeout_s": float(cfg.get("timeout_s") or 0.65),
            "has_api_key": bool(cfg.get("api_key")),
            "llama_server": cfg.get("llama_server") or "",
            "model_path": cfg.get("model_path") or "",
            "gpu_layers": int(cfg.get("gpu_layers", 99)),
            "resident_local": bool(cfg.get("resident_local", False)),
            "active_tier": "tier1_hybrid_rrf" if prov else "tier0_zero_model",
            "active_fingerprint": (prov._fingerprint if prov else ""),
        }

    def request_restart(self) -> bool:
        if not self._allow_restart:
            return False
        self._restart_requested = True
        threading.Timer(0.6, self.shutdown).start()
        return True

    def shutdown_clean(self) -> None:
        for obj in (self.updater, self.automation):
            try:
                obj.stop()
            except Exception:
                pass
        try:
            self.retriever.close()
        except Exception:
            pass


class _DaemonHandler(BaseHTTPRequestHandler):
    server: MemoryDaemonServer
    server_version = f"LLMMemoryLocal/{__version__}"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _send_error_json(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"ok": False, "error": code, "message": message})

    def _serve_static(self, path: str) -> bool:
        web_dir = self.server.web_console_dir
        if not web_dir.is_dir():
            return False
        rel = "index.html" if path in ("/", "/index.html") else path.lstrip("/")
        if ".." in rel or "\\" in rel or rel.startswith(("v1/", "api/")):
            return False
        target = (web_dir / rel).resolve()
        try:
            target.relative_to(web_dir.resolve())
        except ValueError:
            return False
        if not target.is_file():
            return False
        ctype = _STATIC_MIME.get(target.suffix.lower(), "application/octet-stream")
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:;",
        )
        self.end_headers()
        self.wfile.write(body)
        return True

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise ValueError("Invalid Content-Length") from None
        if length < 0 or length > MAX_BODY_BYTES:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _dispatch(self, method: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/v1/health", "/healthz") and method == "GET":
            ddir = self.server.store.db_path.parent
            tok_cmd = "python -m llm_memory.clients.cli token bootstrap" if ddir.resolve() == resolve_data_dir(None).resolve() else f'python -m llm_memory.clients.cli --data-dir "{ddir}" token bootstrap'
            self._send_json(200, {"ok": True, "data": {"status": "ok", "version": __version__, "rss_mb": rss_mb(), "token_cmd": tok_cmd}})
            return
        if method == "GET" and not path.startswith(("/v1/", "/api/")):
            if self._serve_static(path):
                return

        auth_hdr = self.headers.get("Authorization") or ""
        bearer = auth_hdr[7:].strip() if auth_hdr.startswith("Bearer ") else None
        try:
            tok = self.server.tokens.authenticate(bearer)
        except AuthError as exc:
            self._send_error_json(exc.status_code, exc.error_code, str(exc))
            return

        # Enforce Agent Mount Manager: unmounted non-admin clients are immediately blocked on /v1/*
        if path.startswith("/v1/") and tok.role != "admin":
            from ..core.governance import is_record_included, load_governance

            if not is_record_included(load_governance(self.server.store), source_client=tok.client_name, machine=tok.machine):
                self._send_error_json(
                    403,
                    "client_unmounted",
                    f"Agent '{tok.client_name}' is currently unmounted. Re-enable it in the Agent Mount Manager.",
                )
                return

        ctx = RequestContext(server=self.server, method=method, path=path, qs=qs, token=tok, read_json=self._read_json)
        try:
            for router in self.server.routers:
                result = router(ctx)
                if result is not None:
                    self._send_json(result[0], result[1])
                    return
            self._send_error_json(404, "not_found", f"Route not found: {method} {path}")
        except AuthError as exc:
            self._send_error_json(exc.status_code, exc.error_code, str(exc))
        except ContentBlockedError as exc:
            self._send_error_json(422, "content_blocked", str(exc))
        except NotFoundError as exc:
            self._send_error_json(404, "not_found", str(exc))
        except ConflictError as exc:
            self._send_error_json(409, "conflict", str(exc))
        except ScopeForbiddenError as exc:
            self._send_error_json(403, "scope_forbidden", str(exc))
        except PermissionError as exc:
            self._send_error_json(409, "locked", str(exc))
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            self._send_error_json(400, "bad_request", str(exc))
        except Exception as exc:
            if type(exc).__name__ == "BackupError":
                self._send_error_json(400, "backup_error", str(exc))
            else:
                self._send_error_json(500, "internal_error", "Internal server error")

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")


def run_daemon(
    *,
    data_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    token_path: str | Path | None = None,
    print_ready: bool = True,
) -> int:
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"Refusing non-loopback bind host: {host}")
    ddir = resolve_data_dir(data_dir)
    actual_db = Path(db_path).expanduser().resolve() if db_path else default_db_path(ddir)
    actual_tok = Path(token_path).expanduser().resolve() if token_path else default_token_path(ddir)
    lock = SingleInstanceLock(default_lock_path(ddir))
    lock.acquire()

    store = MemoryStore(DatabaseManager(actual_db))
    TokenManager(store).ensure_bootstrap_admin_token(actual_tok)
    server = MemoryDaemonServer((host, int(port)), store)
    bound_host, bound_port = server.server_address[:2]
    write_connection_info(ddir, host=str(bound_host), port=int(bound_port), db_path=actual_db, token_path=actual_tok, pid=os.getpid())

    def _on_sig(_sig: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_sig)
            except (ValueError, OSError):
                pass

    if print_ready:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": True,
                    "origin": f"http://{bound_host}:{bound_port}",
                    "db_path": str(actual_db),
                    "connection_file": str(default_connection_path(ddir)),
                    "webui_token_cmd": "python -m llm_memory.clients.cli token bootstrap",
                    "pid": os.getpid(),
                    "version": __version__,
                },
                ensure_ascii=False,
            ) + "\n"
        )
        sys.stdout.flush()

    server._allow_restart = True
    server.updater.start_background()
    try:
        server.serve_forever(poll_interval=0.5)
    finally:
        server.shutdown_clean()
        server.server_close()
        lock.release()
    if server._restart_requested:
        respawn_daemon_process(data_dir=ddir, db_path=actual_db, host=str(bound_host), port=int(bound_port), token_path=actual_tok)
    return 0
