"""Tests for cross-platform no-admin autostart manager and /v1/config/autostart RBAC."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from llm_memory.core.autostart import autostart_status, set_autostart
from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


def _http_json(url: str, *, method: str = "GET", token: str = "", body: dict | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, method=method, headers=headers, data=data)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestAutostart(unittest.TestCase):
    def test_cross_platform_enable_and_disable_in_tempdir(self) -> None:
        for plat, expected_substr in (
            ("windows", "WScript.Shell"),
            ("macos", "io.synapsevault.local.daemon"),
            ("linux", "[Desktop Entry]"),
        ):
            with tempfile.TemporaryDirectory() as td:
                base = Path(td)
                data_dir = base / "vault-data"
                data_dir.mkdir()
                st0 = autostart_status(base_dir=base, platform_name=plat)
                self.assertFalse(st0["enabled"])

                st1 = set_autostart(
                    True,
                    data_dir=data_dir,
                    host="127.0.0.1",
                    port=8775,
                    python_exe="/usr/bin/python3",
                    base_dir=base,
                    platform_name=plat,
                )
                self.assertTrue(st1["enabled"])
                target = Path(st1["path"])
                self.assertTrue(target.is_file())
                txt = target.read_text(encoding="utf-8")
                self.assertIn(expected_substr, txt)
                self.assertIn("8775", txt)

                st2 = set_autostart(False, data_dir=data_dir, base_dir=base, platform_name=plat)
                self.assertFalse(st2["enabled"])
                self.assertFalse(target.exists())

    def test_http_autostart_rbac(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = MemoryStore(DatabaseManager(Path(td) / "vault.sqlite3"))
            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            admin_tok = srv.tokens.issue_token(role="admin", client_name="webui")["token"]
            contrib_tok = srv.tokens.issue_token(role="contributor", client_name="cursor")["token"]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            origin = f"http://127.0.0.1:{srv.server_port}"
            try:
                code, _ = _http_json(f"{origin}/v1/config/autostart", token=contrib_tok)
                self.assertEqual(code, 403)
                code, _ = _http_json(f"{origin}/v1/config/autostart", method="PUT", token=contrib_tok, body={"enabled": True})
                self.assertEqual(code, 403)

                code, res = _http_json(f"{origin}/v1/config/autostart", token=admin_tok)
                self.assertEqual(code, 200)
                self.assertTrue(res["data"]["supported"])
                self.assertIn("path", res["data"])
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
