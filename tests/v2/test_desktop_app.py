"""Tests for SynapseVault desktop app: icon assets, /v1/daemon/shutdown RBAC, tray helpers, and Desktop shortcut."""

from __future__ import annotations

import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request

from llm_memory.clients.desktop_app import (
    default_icon_path,
    default_png_icon_path,
    install_desktop_shortcut,
    launch_app,
    open_console_window,
    shortcut_status,
    uninstall_desktop_shortcut,
)
from llm_memory.clients.tray_win import tray_mutex_name
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


def _http_req(url: str, *, method: str = "GET", token: str = "", body: dict | None = None) -> tuple[int, bytes, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5) as resp:
            return resp.status, resp.read(), resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "")


class TestDesktopApp(unittest.TestCase):
    def test_icon_assets_valid_png_and_multisize_ico(self) -> None:
        ico = default_icon_path()
        png = default_png_icon_path()
        self.assertTrue(ico.is_file(), f"Missing {ico}")
        self.assertTrue(png.is_file(), f"Missing {png}")

        png_bytes = png.read_bytes()
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

        ico_bytes = ico.read_bytes()
        reserved, ico_type, count = struct.unpack("<HHH", ico_bytes[:6])
        self.assertEqual(reserved, 0)
        self.assertEqual(ico_type, 1)
        self.assertGreaterEqual(count, 4)

    def test_tray_mutex_name_deterministic_per_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            a = tray_mutex_name(Path(td) / "vault-a")
            b = tray_mutex_name(Path(td) / "vault-b")
            self.assertTrue(a.startswith("Local\\SynapseVaultTray_"))
            self.assertEqual(a, tray_mutex_name(Path(td) / "vault-a"))
            self.assertNotEqual(a, b)

    def test_desktop_shortcut_install_and_uninstall_cross_platform(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            data_dir = base / "data"
            data_dir.mkdir()
            desk = base / "desktop"
            desk.mkdir()

            for plat, expected_ext in (("linux", ".desktop"), ("macos", ".command")):
                st0 = shortcut_status(desktop_dir=desk, platform_name=plat)
                self.assertFalse(st0["installed"])
                st1 = install_desktop_shortcut(
                    data_dir, host="127.0.0.1", port=8775,
                    python_exe="/usr/bin/python3", desktop_dir=desk, platform_name=plat,
                )
                self.assertTrue(st1["installed"])
                self.assertTrue(st1["path"].endswith(expected_ext))
                txt = Path(st1["path"]).read_text(encoding="utf-8")
                self.assertIn("llm_memory.clients.cli", txt)
                self.assertIn("launch", txt)
                self.assertIn("8775", txt)
                st2 = uninstall_desktop_shortcut(desktop_dir=desk, platform_name=plat)
                self.assertFalse(st2["installed"])

            # Security: reject injection via host, port, or newline-laden name
            with self.assertRaises(ValueError):
                install_desktop_shortcut(data_dir, host="127.0.0.1; id", port=8775, desktop_dir=desk, platform_name="macos")
            with self.assertRaises(ValueError):
                install_desktop_shortcut(data_dir, host="127.0.0.1", port=99999, desktop_dir=desk, platform_name="linux")
            st_inj = install_desktop_shortcut(
                data_dir, host="127.0.0.1", port=8775, name="Synapse\nExec=evil",
                python_exe="/usr/bin/python3", desktop_dir=desk, platform_name="linux",
            )
            txt_inj = Path(st_inj["path"]).read_text(encoding="utf-8")
            self.assertEqual(txt_inj.count("\nExec="), 1)
            uninstall_desktop_shortcut(name="Synapse\nExec=evil", desktop_dir=desk, platform_name="linux")

            if os.name == "nt":
                st_win = install_desktop_shortcut(
                    data_dir, host="127.0.0.1", port=8775,
                    desktop_dir=desk, platform_name="windows",
                )
                self.assertTrue(st_win["installed"])
                self.assertTrue(st_win["path"].endswith(".lnk"))
                self.assertGreater(Path(st_win["path"]).stat().st_size, 100)
                st_rm = uninstall_desktop_shortcut(desktop_dir=desk, platform_name="windows")
                self.assertFalse(st_rm["installed"])

    def test_launch_app_starts_daemon_tray_and_opens_browser(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            with (
                mock.patch("llm_memory.clients.desktop_app.ensure_daemon_running", return_value={"started": True, "running": True}) as m_d,
                mock.patch("llm_memory.clients.desktop_app.ensure_tray_running", return_value={"supported": True, "started": True, "running": True}) as m_t,
                mock.patch(
                    "llm_memory.clients.desktop_app.open_console_window",
                    return_value={"opened": True, "mode": "standalone_app", "browser": "chrome"},
                ) as m_open,
            ):
                res = launch_app(data_dir, host="127.0.0.1", port=8775, open_browser=True, with_tray=True)
                self.assertTrue(res["ok"])
                self.assertTrue(res["opened"])
                self.assertEqual(res["window"]["mode"], "standalone_app")
                m_d.assert_called_once()
                m_t.assert_called_once()
                m_open.assert_called_once_with("http://127.0.0.1:8775/", data_dir=data_dir.resolve())

    def test_open_console_window_uses_isolated_profile_and_app_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            with (
                mock.patch("llm_memory.clients.desktop_app.focus_existing_console_window", return_value=False),
                mock.patch("llm_memory.clients.desktop_app.find_app_browser", return_value=("chrome", "/fake/chrome")),
                mock.patch("llm_memory.clients.desktop_app._spawn_gui") as m_spawn,
            ):
                res = open_console_window("http://127.0.0.1:8775/", data_dir=data_dir)
                self.assertTrue(res["opened"])
                self.assertEqual(res["mode"], "standalone_app")
                self.assertEqual(res["browser"], "chrome")
                cmd = m_spawn.call_args[0][0]
                self.assertEqual(cmd[0], "/fake/chrome")
                self.assertIn("--app=http://127.0.0.1:8775/", cmd)
                self.assertIn(f"--user-data-dir={data_dir.resolve() / 'webui-profile-chrome'}", cmd)
                self.assertIn("--disable-sync", cmd)
                self.assertIn("--disable-extensions", cmd)

            if os.name == "nt":
                with (
                    mock.patch("llm_memory.clients.desktop_app.focus_existing_console_window", return_value=True),
                    mock.patch("llm_memory.clients.desktop_app._spawn_gui") as m_spawn2,
                ):
                    res2 = open_console_window("http://127.0.0.1:8775/", data_dir=data_dir)
                    self.assertEqual(res2["mode"], "focused_existing")
                    m_spawn2.assert_not_called()

    def test_daemon_shutdown_rbac_and_static_favicon(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = DatabaseManager(Path(td) / "m.sqlite3")
            store = MemoryStore(db)
            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            tm = TokenManager(store)
            admin_tok = tm.issue_token(role="admin", client_name="admin")["token"]
            contrib_tok = tm.issue_token(role="contributor", client_name="c1")["token"]
            port = srv.server_address[1]
            origin = f"http://127.0.0.1:{port}"
            th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
            th.start()
            try:
                code, raw, ctype = _http_req(f"{origin}/assets/synapsevault.ico")
                self.assertEqual(code, 200)
                self.assertIn("icon", ctype)
                self.assertGreater(len(raw), 1000)

                code, _, _ = _http_req(f"{origin}/v1/daemon/shutdown", method="POST", token=contrib_tok, body={})
                self.assertEqual(code, 403)

                code, raw, _ = _http_req(f"{origin}/v1/daemon/shutdown", method="POST", token=admin_tok, body={})
                self.assertEqual(code, 200)
                payload = json.loads(raw.decode("utf-8"))
                self.assertTrue(payload["ok"])
                self.assertFalse(payload["data"]["stopping"])  # embedded mode (_allow_restart=False)

                code, _, _ = _http_req(f"{origin}/v1/config/shortcut", token=contrib_tok)
                self.assertEqual(code, 403)
                code, raw, _ = _http_req(f"{origin}/v1/config/shortcut", token=admin_tok)
                self.assertEqual(code, 200)
                sc_payload = json.loads(raw.decode("utf-8"))
                self.assertTrue(sc_payload["ok"])
                self.assertIn("installed", sc_payload["data"])
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()
                th.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
