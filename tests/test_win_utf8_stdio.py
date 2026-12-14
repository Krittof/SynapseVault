"""Regression tests for Windows non-UTF-8 (GBK/cp936) MCP stdio & CLI UTF-8 integrity."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore


class TestWinUtf8StdioAndCli(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.ddir = Path(self._td.name)
        db = DatabaseManager(self.ddir / "memory_v2.sqlite3")
        store = MemoryStore(db)
        store.add_memory("用户偏好界面简洁 ✓ UTF-8 完好", scope="personal", kind="user_profile", topic="ui")
        tok_path = self.ddir / "admin_token.dpapi"
        TokenManager(store).ensure_bootstrap_admin_token(tok_path)
        self.env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        self.env["PYTHONUTF8"] = "0"

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_mcp_stdio_utf8_bytes_under_pythonutf8_0(self) -> None:
        req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "memory_search", "arguments": {"query": "界面简洁", "limit": 5}},
        }
        proc = subprocess.run(
            [
                sys.executable, "-m", "llm_memory.clients.mcp_stdio",
                "--origin", "http://127.0.0.1:1",
                "--data-dir", str(self.ddir),
                "--token-file", str(self.ddir / "admin_token.dpapi"),
            ],
            input=(json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"),
            capture_output=True,
            env=self.env,
            cwd=str(Path(__file__).resolve().parents[1]),
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        decoded = proc.stdout.decode("utf-8")
        self.assertIn("用户偏好界面简洁 ✓ UTF-8 完好", decoded)

    def test_cli_utf8_json_under_pythonutf8_0(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "llm_memory.clients.cli", "--data-dir", str(self.ddir), "search", "界面简洁"],
            capture_output=True,
            env=self.env,
            cwd=str(Path(__file__).resolve().parents[1]),
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        decoded = proc.stdout.decode("utf-8")
        self.assertIn("用户偏好界面简洁 ✓ UTF-8 完好", decoded)


if __name__ == "__main__":
    unittest.main()
