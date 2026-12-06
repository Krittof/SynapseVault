"""Tests for MCP initialize auto-handshake & multi-target (GUI + CLI + multi-profile) installer."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from llm_memory.clients.mcp_stdio import DaemonMCPBackend, MCPStdioHandler
from llm_memory.core.agent_installer import (
    detect_agent_config_target,
    install_agent_config,
    uninstall_agent_config,
)
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


class TestMCPHandshakeAndMultiTargetInstaller(unittest.TestCase):
    def test_mcp_initialize_updates_token_last_used_at_without_tool_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = MemoryStore(DatabaseManager(root / "memory.sqlite3"))
            tm = TokenManager(store)
            issued = tm.issue_token(role="contributor", client_name="cursor")
            tok_id = issued["token_id"]
            tok_secret = issued["token"]

            # Confirm last_used_at starts as None
            row0 = next(t for t in tm.list_tokens() if t["token_id"] == tok_id)
            self.assertIsNone(row0["last_used_at"])

            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            origin = f"http://127.0.0.1:{srv.server_address[1]}"
            backend = DaemonMCPBackend(origin, tok_secret, data_dir=str(root))
            try:
                handler = MCPStdioHandler(backend)
                t0 = time.monotonic()
                resp = handler.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertIsNotNone(resp)
                self.assertIn("result", resp)
                self.assertLess(elapsed_ms, 500.0)

                # Poll briefly for background daemon thread to complete GET /v1/status
                seen = None
                for _ in range(30):
                    row = next(r for r in tm.list_tokens() if r["token_id"] == tok_id)
                    if row["last_used_at"]:
                        seen = row["last_used_at"]
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(seen, "MCP initialize handshake should mark token last_used_at Live")
            finally:
                backend.close()
                srv.shutdown()
                srv.server_close()

    def test_mcp_initialize_offline_is_non_blocking_and_never_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backend = DaemonMCPBackend("http://127.0.0.1:1", "lm2_offline_dummy_token_1234567890", data_dir=tmp)
            try:
                handler = MCPStdioHandler(backend)
                t0 = time.monotonic()
                resp = handler.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                self.assertIsNotNone(resp)
                self.assertIn("result", resp)
                self.assertLess(elapsed_ms, 500.0)
            finally:
                backend.close()

    def test_cursor_both_mode_installs_and_uninstalls_companion_hooks_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp_p = root / "mcp.json"
            hooks_p = root / "hooks.json"
            # Pre-populate existing user hook to verify preservation
            hooks_p.write_text(
                json.dumps({
                    "version": 1,
                    "hooks": {
                        "beforeSubmitPrompt": [{"command": "echo user-existing-hook"}],
                        "afterAgentResponse": [{"command": "echo keep-me"}],
                    },
                }),
                encoding="utf-8",
            )
            tok1 = "lm2_cursor_tok_1_abcdefghijklmnopqrstuvwxyz"
            tok2 = "lm2_cursor_tok_2_abcdefghijklmnopqrstuvwxyz"

            dry = install_agent_config(
                "cursor", origin="http://127.0.0.1:8775", token=tok1, mode="both",
                target_path=str(mcp_p), dry_run=True, _allow_custom_root=True,
            )
            self.assertEqual(Path(dry["companion_hooks_path"]).resolve(), hooks_p.resolve())
            self.assertIn("hook_inject", dry["companion_hooks_block"])

            # Write twice to verify idempotency (no duplicate hook entries)
            inst1 = install_agent_config(
                "cursor", origin="http://127.0.0.1:8775", token=tok1, mode="both",
                target_path=str(mcp_p), dry_run=False, _allow_custom_root=True,
            )
            self.assertTrue(inst1["installed"])
            self.assertTrue(inst1["companion_hooks_backup_path"])
            install_agent_config(
                "cursor", origin="http://127.0.0.1:8775", token=tok2, mode="both",
                target_path=str(mcp_p), dry_run=False, _allow_custom_root=True,
            )

            hooks_obj = json.loads(hooks_p.read_text(encoding="utf-8"))
            bsp = hooks_obj["hooks"]["beforeSubmitPrompt"]
            self.assertEqual(len(bsp), 2)
            self.assertEqual(bsp[0]["command"], "echo user-existing-hook")
            self.assertIn("llm_memory.clients.hook_inject", bsp[1]["command"])
            self.assertEqual(bsp[1]["env"]["LLM_MEMORY_TOKEN"], tok2)
            self.assertEqual(hooks_obj["hooks"]["afterAgentResponse"], [{"command": "echo keep-me"}])

            # Uninstall removes both mcp.json entry and SynapseVault hook while preserving user hooks
            un = uninstall_agent_config("cursor", target_path=str(mcp_p), _allow_custom_root=True)
            self.assertTrue(un["removed"])
            self.assertTrue(un["companion_hooks_removed"])
            hooks_after = json.loads(hooks_p.read_text(encoding="utf-8"))
            self.assertEqual(hooks_after["hooks"]["beforeSubmitPrompt"], [{"command": "echo user-existing-hook"}])
            self.assertEqual(hooks_after["hooks"]["afterAgentResponse"], [{"command": "echo keep-me"}])

    def test_dsh_sync_all_targets_writes_both_web_and_desktop_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            web_p = fake_home / ".dsh" / "profiles" / "web" / "cordis.patch.yml"
            desk_p = fake_home / ".dsh" / "profiles" / "desktop" / "cordis.patch.yml"
            web_p.parent.mkdir(parents=True)
            desk_p.parent.mkdir(parents=True)
            web_p.write_text("- insert: []\n", encoding="utf-8")
            desk_p.write_text("- insert: []\n", encoding="utf-8")

            tok = "lm2_dsh_multi_profile_token_1234567890abcdef"
            with patch.object(Path, "home", return_value=fake_home), patch.dict(os.environ, {"DSH_HOME": ""}, clear=False):
                det = detect_agent_config_target("dsh")
                labels = {t["label"] for t in det["all_targets"]}
                self.assertIn("DSH profile:web", labels)
                self.assertIn("DSH profile:desktop", labels)

                res = install_agent_config(
                    "dsh", origin="http://127.0.0.1:8775", token=tok, mode="auto",
                    dry_run=False, sync_all_targets=True,
                )
                self.assertTrue(res["installed"])
                self.assertEqual(len(res.get("additional_targets") or []), 1)
                self.assertIn("dsh-memory-recall", web_p.read_text(encoding="utf-8"))
                self.assertIn("dsh-memory-recall", desk_p.read_text(encoding="utf-8"))

                # Multi-target uninstall removes BOTH web and desktop profiles cleanly
                un = uninstall_agent_config("dsh", sync_all_targets=True)
                self.assertTrue(un["removed"])
                self.assertEqual(len(un.get("additional_targets") or []), 1)
                self.assertNotIn("dsh-memory-recall", web_p.read_text(encoding="utf-8"))
                self.assertNotIn("dsh-memory-recall", desk_p.read_text(encoding="utf-8"))

    def test_claude_never_touches_settings_json_and_cursor_corrupt_hooks_resilience(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "home"
            (fake_home / ".claude").mkdir(parents=True)
            settings_p = fake_home / ".claude" / "settings.json"
            settings_p.write_text('{"permissions": {}}\n', encoding="utf-8")
            cli_p = fake_home / ".claude.json"
            cli_p.write_text("{}\n", encoding="utf-8")

            with patch.object(Path, "home", return_value=fake_home), patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": "", "APPDATA": ""}, clear=False):
                det = detect_agent_config_target("claude")
                paths = [t["target_path"] for t in det["all_targets"]]
                self.assertTrue(any(Path(p).name == ".claude.json" for p in paths))
                self.assertFalse(any(Path(p).name == "settings.json" for p in paths))

            # Corrupt hooks.json must fail install BEFORE touching mcp.json, and must NOT block mcp.json uninstall
            mcp_p = Path(tmp) / "mcp.json"
            hooks_p = Path(tmp) / "hooks.json"
            tok = "lm2_cursor_tok_corrupt_test_1234567890abcd"
            install_agent_config(
                "cursor", origin="http://[::1]:8775", token=tok, mode="mcp",
                target_path=str(mcp_p), dry_run=False, _allow_custom_root=True,
            )
            hooks_p.write_text("{ // jsonc comment breaking strict json\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                install_agent_config(
                    "cursor", origin="http://[::1]:8775", token=tok, mode="both",
                    target_path=str(mcp_p), dry_run=False, _allow_custom_root=True,
                )
            un = uninstall_agent_config("cursor", target_path=str(mcp_p), _allow_custom_root=True)
            self.assertTrue(un["removed"])
            self.assertIn("companion_hooks_warning", un)
            self.assertNotIn("llm_memory", json.loads(mcp_p.read_text(encoding="utf-8")).get("mcpServers", {}))


if __name__ == "__main__":
    unittest.main()
