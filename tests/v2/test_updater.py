"""Tests for GitHub Release update checker, backup-first self-upgrader (git + archive),
automatic rollback on broken imports, and admin-only /v1/update/* HTTP routes."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile

from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.core.update_apply import UpdateBlockedError, apply_update, detect_install_mode
from llm_memory.core.updater import UpdateManager, is_newer, parse_version
from llm_memory.server.daemon import MemoryDaemonServer


def _make_dummy_db(path: Path) -> None:
    conn = sqlite3.connect(str(path))
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('keep')")
    conn.commit()
    conn.close()


def _make_zipball(version: str, *, extra_files: dict[str, str] | None = None, init_code: str | None = None) -> bytes:
    buf = io.BytesIO()
    prefix = f"Krittof-SynapseVault-abc1234/"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{prefix}pyproject.toml", f'[project]\nname = "synapsevault"\nversion = "{version}"\n')
        zf.writestr(
            f"{prefix}llm_memory/__init__.py",
            init_code if init_code is not None else f'__version__ = "{version}"\n',
        )
        for rel, content in (extra_files or {}).items():
            zf.writestr(f"{prefix}{rel}", content)
    return buf.getvalue()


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


class TestUpdater(unittest.TestCase):
    def test_version_parsing_and_comparison(self) -> None:
        self.assertTrue(is_newer("v2.0.1", "2.0.0"))
        self.assertTrue(is_newer("2.1.0", "2.0.9"))
        self.assertTrue(is_newer("2.0.0", "2.0.0-rc1"))
        self.assertFalse(is_newer("2.0.0", "2.0.0"))
        self.assertFalse(is_newer("1.9.9", "2.0.0"))
        self.assertIsNone(parse_version("not-a-version"))

    def test_manager_check_config_skip_and_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            calls = []

            def fake_fetch(url: str, _timeout: float) -> dict:
                calls.append(url)
                return {
                    "tag_name": "v2.1.0",
                    "name": "SynapseVault v2.1.0",
                    "html_url": "https://github.com/Krittof/SynapseVault/releases/tag/v2.1.0",
                    "published_at": "2026-12-05T00:00:00Z",
                    "body": "- Added auto update",
                    "draft": False,
                    "prerelease": False,
                }

            mgr = UpdateManager(root, current_version="2.0.0", fetch_json=fake_fetch)
            self.assertTrue(mgr.is_check_due())
            st = mgr.check_now()
            self.assertTrue(st["available"])
            self.assertEqual(st["latest_version"], "2.1.0")
            self.assertFalse(st["skipped"])
            self.assertFalse(mgr.is_check_due())

            # Skip version & disable auto_check
            st2 = mgr.update_config({"auto_check": False, "interval_h": 12, "skipped_version": "v2.1.0"})
            self.assertTrue(st2["skipped"])
            self.assertFalse(st2["auto_check"])
            self.assertEqual(st2["interval_h"], 12)

            # Reload from disk preserves state
            mgr2 = UpdateManager(root, current_version="2.0.0", fetch_json=fake_fetch)
            self.assertEqual(mgr2.summary()["latest_version"], "2.1.0")
            self.assertTrue(mgr2.summary()["skipped"])
            self.assertFalse(mgr2.public_status()["auto_check"])

            # Network failure does not crash and records last_error
            def fail_fetch(_url: str, _timeout: float) -> dict:
                raise OSError("offline")

            mgr3 = UpdateManager(root, current_version="2.0.0", fetch_json=fail_fetch)
            err_st = mgr3.check_now()
            self.assertIn("OSError", err_st["last_error"])

    def test_archive_upgrade_backup_security_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            app_dir = base / "app"
            (app_dir / "llm_memory").mkdir(parents=True)
            (app_dir / "pyproject.toml").write_text('[project]\nname="synapsevault"\nversion="2.0.0"\n', encoding="utf-8")
            (app_dir / "llm_memory" / "__init__.py").write_text('__version__ = "2.0.0"\n', encoding="utf-8")
            db_path = base / "data" / "vault.sqlite3"
            db_path.parent.mkdir(parents=True)
            _make_dummy_db(db_path)

            self.assertEqual(detect_install_mode(app_dir), "archive")

            # Reject path traversal zipball
            bad_buf = io.BytesIO()
            with zipfile.ZipFile(bad_buf, "w") as zf:
                zf.writestr("top/../evil.txt", "boom")
            with self.assertRaises(UpdateBlockedError):
                apply_update(
                    app_dir, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                    current_version="2.0.0", db_path=db_path, work_dir=base / "upd",
                    dry_run=False, downloader=lambda _u: bad_buf.getvalue(),
                )

            # Broken syntax in new release triggers automatic rollback
            broken_zip = _make_zipball("2.1.0", init_code='__version__ = "2.1.0"\ndef broken(:\n')
            with self.assertRaises(RuntimeError):
                apply_update(
                    app_dir, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                    current_version="2.0.0", db_path=db_path, work_dir=base / "upd",
                    dry_run=False, downloader=lambda _u: broken_zip,
                )
            self.assertIn("2.0.0", (app_dir / "llm_memory" / "__init__.py").read_text(encoding="utf-8"))

            # Valid archive dry_run + apply
            good_zip = _make_zipball("2.1.0", extra_files={"README.txt": "hello 2.1"})
            plan = apply_update(
                app_dir, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                current_version="2.0.0", db_path=db_path, work_dir=base / "upd",
                dry_run=True, downloader=lambda _u: good_zip,
            )
            self.assertFalse(plan["applied"])
            self.assertEqual(plan["mode"], "archive")

            res = apply_update(
                app_dir, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                current_version="2.0.0", db_path=db_path, work_dir=base / "upd",
                dry_run=False, downloader=lambda _u: good_zip,
            )
            self.assertTrue(res["applied"])
            self.assertTrue(Path(res["db_backup_path"]).is_file())
            self.assertTrue(Path(res["code_backup_path"]).is_file())
            self.assertIn("2.1.0", (app_dir / "llm_memory" / "__init__.py").read_text(encoding="utf-8"))

    def test_git_upgrade_dirty_guard_and_fast_forward(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            remote = base / "remote.git"
            work = base / "work"
            db_path = base / "data" / "vault.sqlite3"
            db_path.parent.mkdir(parents=True)
            _make_dummy_db(db_path)

            def git(args: list[str], cwd: Path) -> None:
                subprocess.run(["git", *args], cwd=str(cwd), check=True, capture_output=True)

            remote.mkdir()
            git(["init", "--bare"], remote)
            git(["clone", str(remote), str(work)], base)
            git(["config", "user.email", "ci@example.com"], work)
            git(["config", "user.name", "CI"], work)
            (work / "llm_memory").mkdir()
            (work / "llm_memory" / "__init__.py").write_text('__version__ = "2.0.0"\n', encoding="utf-8")
            git(["add", "."], work)
            git(["commit", "-m", "v2.0.0"], work)
            git(["tag", "v2.0.0"], work)
            git(["push", "-u", "origin", "HEAD", "--tags"], work)

            # Prepare v2.1.0 in a second clone and push tag to remote
            pub = base / "pub"
            git(["clone", str(remote), str(pub)], base)
            git(["config", "user.email", "ci@example.com"], pub)
            git(["config", "user.name", "CI"], pub)
            (pub / "llm_memory" / "__init__.py").write_text('__version__ = "2.1.0"\n', encoding="utf-8")
            git(["add", "."], pub)
            git(["commit", "-m", "v2.1.0"], pub)
            git(["tag", "v2.1.0"], pub)
            git(["push", "origin", "HEAD", "--tags"], pub)

            self.assertEqual(detect_install_mode(work), "git")

            # Dirty tracked file must be blocked
            (work / "llm_memory" / "__init__.py").write_text('__version__ = "2.0.0"  # dirty\n', encoding="utf-8")
            with self.assertRaises(UpdateBlockedError):
                apply_update(
                    work, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                    current_version="2.0.0", db_path=db_path, work_dir=base / "upd", dry_run=True,
                )
            git(["checkout", "--", "llm_memory/__init__.py"], work)

            # Clean dry_run + apply
            plan = apply_update(
                work, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                current_version="2.0.0", db_path=db_path, work_dir=base / "upd", dry_run=True,
            )
            self.assertEqual(plan["mode"], "git")
            self.assertFalse(plan["applied"])

            res = apply_update(
                work, repo="Krittof/SynapseVault", tag="v2.1.0", target_version="2.1.0",
                current_version="2.0.0", db_path=db_path, work_dir=base / "upd", dry_run=False,
            )
            self.assertTrue(res["applied"])
            self.assertTrue(Path(res["db_backup_path"]).is_file())
            self.assertIn("2.1.0", (work / "llm_memory" / "__init__.py").read_text(encoding="utf-8"))

    def test_http_update_routes_and_admin_rbac(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "vault.sqlite3"
            store = MemoryStore(DatabaseManager(db_path))
            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            srv.updater._fetch_json = lambda _u, _t: {
                "tag_name": "v9.9.9",
                "name": "v9.9.9",
                "html_url": "https://github.com/Krittof/SynapseVault/releases/tag/v9.9.9",
                "published_at": "2026-12-05T00:00:00Z",
                "body": "Test release",
                "draft": False,
                "prerelease": False,
            }
            admin_tok = srv.tokens.issue_token(role="admin", client_name="webui")["token"]
            contrib_tok = srv.tokens.issue_token(role="contributor", client_name="cursor")["token"]

            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            origin = f"http://127.0.0.1:{srv.server_port}"
            try:
                # Non-admin forbidden
                code, _ = _http_json(f"{origin}/v1/update/status", token=contrib_tok)
                self.assertEqual(code, 403)
                code, c_status = _http_json(f"{origin}/v1/status", token=contrib_tok)
                self.assertEqual(code, 200)
                self.assertNotIn("update", c_status["data"])

                # Admin check + /v1/status summary
                code, chk = _http_json(f"{origin}/v1/update/check", method="POST", token=admin_tok, body={})
                self.assertEqual(code, 200)
                self.assertTrue(chk["data"]["available"])
                self.assertEqual(chk["data"]["latest_version"], "9.9.9")

                code, a_status = _http_json(f"{origin}/v1/status", token=admin_tok)
                self.assertEqual(code, 200)
                self.assertTrue(a_status["data"]["update"]["available"])
                self.assertEqual(a_status["data"]["update"]["latest_version"], "9.9.9")

                # Update config via HTTP
                code, cfg = _http_json(
                    f"{origin}/v1/update/config",
                    method="PUT",
                    token=admin_tok,
                    body={"auto_check": False, "skipped_version": "9.9.9"},
                )
                self.assertEqual(code, 200)
                self.assertTrue(cfg["data"]["skipped"])
                self.assertFalse(cfg["data"]["auto_check"])
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
