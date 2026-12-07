"""Layer 3: Pure-stdlib Keep-Alive HTTP client shared by MCP stdio, CLI, and scripts.

Supports loopback `http://127.0.0.1:<port>` (Track 1 default) and HTTPS endpoints
(ready for Track 2 Remote Hub `--hub https://...`) without external dependencies.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
import time
import urllib.parse
from typing import Any


class HttpClientError(RuntimeError):
    """Structured error raised on HTTP >= 400 or invalid envelope."""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(f"HTTP {status_code} ({error_code}): {message}")
        self.status_code = int(status_code)
        self.error_code = error_code


class MemoryHttpClient:
    """Thread-safe pure-stdlib Keep-Alive JSON client for llm-memory daemon."""

    def __init__(self, base_url: str, token: str, *, timeout_s: float = 20.0) -> None:
        parsed = urllib.parse.urlsplit((base_url or "").strip().rstrip("/"))
        if parsed.scheme == "http":
            if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
                raise ValueError("Plain HTTP origin must be loopback; use HTTPS for remote Hub")
        elif parsed.scheme != "https":
            raise ValueError("Origin must use http://127.0.0.1:<port> or https://<host>")
        if not parsed.hostname:
            raise ValueError("Invalid base_url")
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.base_path = parsed.path.rstrip("/")
        self.token = (token or "").strip()
        if not self.token:
            raise ValueError("Bearer token is required")
        self.timeout_s = max(0.2, float(timeout_s))
        self._lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None

    def _get_conn(self, timeout_s: float | None = None) -> http.client.HTTPConnection:
        eff_timeout = max(0.05, float(timeout_s if timeout_s is not None else self.timeout_s))
        if self._conn is None:
            if self.scheme == "https":
                ctx = ssl.create_default_context()
                self._conn = http.client.HTTPSConnection(self.host, self.port, timeout=eff_timeout, context=ctx)
            else:
                self._conn = http.client.HTTPConnection(self.host, self.port, timeout=eff_timeout)
        elif self._conn.sock is not None:
            try:
                self._conn.sock.settimeout(eff_timeout)
            except OSError:
                pass
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        full_path = self.base_path + (path if path.startswith("/") else "/" + path)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
            "Connection": "keep-alive",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(data))

        with self._lock:
            deadline = time.monotonic() + self.timeout_s
            last_exc: Exception | None = None
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if attempt > 0 and remaining <= 0.05:
                    break
                reused = self._conn is not None
                conn = self._get_conn(timeout_s=max(0.05, remaining))
                got_response = False
                sent_request = False
                try:
                    if conn.sock is None:
                        conn.connect()
                    conn.request(method.upper(), full_path, body=data, headers=headers)
                    sent_request = True
                    resp = conn.getresponse()
                    got_response = True
                    raw = resp.read().decode("utf-8", errors="replace")
                    status = int(resp.status)
                    if resp.will_close:
                        try:
                            conn.close()
                        except Exception:
                            pass
                        self._conn = None
                    break
                except (TimeoutError, socket.timeout) as exc:
                    last_exc = exc
                    try:
                        conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    if not sent_request:
                        raise ConnectionError(f"HTTP connect timed out: {exc}") from None
                    raise TimeoutError(f"HTTP request timed out: {exc}") from None
                except (http.client.HTTPException, ConnectionError, OSError) as exc:
                    last_exc = exc
                    try:
                        conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    # Retry at most once ONLY when a reused keep-alive socket broke before response bytes.
                    if attempt == 0 and reused and not got_response and (deadline - time.monotonic()) > 0.05:
                        continue
                    if isinstance(exc, ConnectionError):
                        raise
                    raise ConnectionError(f"HTTP connection failed: {exc}") from None
            else:
                if isinstance(last_exc, ConnectionError):
                    raise last_exc
                raise ConnectionError(f"HTTP connection failed: {last_exc}")

        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            raise HttpClientError(status, "invalid_json", raw[:200]) from None

        if status >= 400 or not payload.get("ok"):
            raise HttpClientError(
                status,
                str(payload.get("error") or "error"),
                str(payload.get("message") or payload.get("error") or f"HTTP {status}"),
            )
        return payload.get("data", payload.get("result", {}))
