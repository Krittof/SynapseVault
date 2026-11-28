"""Layer 3: Pure-stdlib Keep-Alive HTTP client shared by MCP stdio, CLI, and scripts.

Supports loopback `http://127.0.0.1:<port>` (Track 1 default) and HTTPS endpoints
(ready for Track 2 Remote Hub `--hub https://...`) without external dependencies.
"""

from __future__ import annotations

import http.client
import json
import ssl
import threading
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
        self.timeout_s = max(1.0, float(timeout_s))
        self._lock = threading.Lock()
        self._conn: http.client.HTTPConnection | None = None

    def _get_conn(self) -> http.client.HTTPConnection:
        if self._conn is None:
            if self.scheme == "https":
                ctx = ssl.create_default_context()
                self._conn = http.client.HTTPSConnection(self.host, self.port, timeout=self.timeout_s, context=ctx)
            else:
                self._conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout_s)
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
            last_exc: Exception | None = None
            for attempt in range(2):
                conn = self._get_conn()
                try:
                    conn.request(method.upper(), full_path, body=data, headers=headers)
                    resp = conn.getresponse()
                    raw = resp.read().decode("utf-8", errors="replace")
                    status = int(resp.status)
                    break
                except (http.client.HTTPException, ConnectionError, OSError) as exc:
                    last_exc = exc
                    try:
                        conn.close()
                    except Exception:
                        pass
                    self._conn = None
                    if attempt == 1:
                        raise RuntimeError(f"HTTP connection failed: {exc}") from None
            else:
                raise RuntimeError(f"HTTP connection failed: {last_exc}")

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
