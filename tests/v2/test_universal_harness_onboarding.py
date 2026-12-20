"""Tests for M1-M4 Universal Harness Onboarding:
- hook_inject.py direct __main__ execution, --format claude-json, nested stdin JSON
- auth.py client_name slug & reserved-name validation (while preserving preset IDs)
- automation_config.py normalize_roots strict vs non-strict safety
- session_extractors_generic.py 20MB cap, noise filtering, JSONL prioritization & .vscdb scan_hints
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from llm_memory.core.auth import TokenManager
from llm_memory.core.automation_config import load_automation_config, normalize_roots, save_automation_config
from llm_memory.core.db import DatabaseManager
from llm_memory.core.session_extractors_generic import collect_custom_agent_files, extract_generic_file
from llm_memory.core.session_scanner import discover_local_sessions
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


class TestUniversalHarnessOnboarding(unittest.TestCase):
    def test_hook_inject_direct_module_entrypoint_claude_json_and_nested_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = MemoryStore(DatabaseManager(root / "memory.sqlite3"))
            store.add_memory(
                scope="personal",
                kind="user_profile",
                content="Always enforce strict RFC 7807 error payloads in API handlers.",
                pinned=True,
                topic="api-standards",
            )
            tm = TokenManager(store)
            tok = tm.issue_token(role="contributor", client_name="trae")["token"]

            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            origin = f"http://127.0.0.1:{srv.server_address[1]}"
            repo_root = str(Path(__file__).resolve().parents[2])
            try:
                env = dict(os.environ)
                env["LLM_MEMORY_TOKEN"] = tok
                env["PYTHONPATH"] = repo_root

                # 1. Nested stdin JSON + direct `python -m llm_memory.clients.hook_inject` + `--format claude-json`
                nested_stdin = json.dumps({
                    "session_id": "sess-1",
                    "message": {"role": "user", "content": [{"type": "text", "text": "check RFC 7807 api standards"}]},
                })
                proc = subprocess.run(
                    [
                        sys.executable, "-m", "llm_memory.clients.hook_inject",
                        "--origin", origin, "--format", "claude-json", "--data-dir", str(root),
                    ],
                    input=nested_stdin,
                    capture_output=True,
                    text=True,
                    env=env,
                    cwd=repo_root,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout.strip())
                hso = out.get("hookSpecificOutput") or {}
                self.assertEqual(hso.get("hookEventName"), "UserPromptSubmit")
                self.assertIn("RFC 7807", hso.get("additionalContext", ""))

                # 2. Empty/too-short prompt -> returns valid empty JSON `{}` for claude-json
                proc_empty = subprocess.run(
                    [
                        sys.executable, "-m", "llm_memory.clients.hook_inject",
                        "--origin", origin, "--format", "claude-json", "--data-dir", str(root),
                    ],
                    input='{"query": "a"}',
                    capture_output=True,
                    text=True,
                    env=env,
                    cwd=repo_root,
                    check=False,
                )
                self.assertEqual(proc_empty.returncode, 0, proc_empty.stderr)
                self.assertEqual(json.loads(proc_empty.stdout.strip()), {})
            finally:
                srv.shutdown()
                srv.server_close()

    def test_auth_client_name_validation_preserves_presets_and_blocks_reserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(DatabaseManager(Path(tmp) / "memory.sqlite3"))
            tm = TokenManager(store)

            # Presets & custom slugs succeed
            for name in ("antigravity", "cursor", "claude", "codex", "dsh-cli", "workbuddy", "doubao", "trae", "qwen-office"):
                res = tm.issue_token(role="contributor", client_name=name)
                self.assertEqual(res["client_name"], name)

            # Admin can still use admin / local-admin
            self.assertEqual(tm.issue_token(role="admin", client_name="local-admin")["client_name"], "local-admin")

            # Reserved sentinels and invalid non-ASCII / punctuation slugs are rejected
            for bad in ("all", "custom", "default", "manual", "cli", "unknown", "mcp-offline", "admin", "local-admin", "-", "千问办公", "1bad"):
                with self.assertRaises(ValueError, msg=f"Expected ValueError for client_name={bad!r}"):
                    tm.issue_token(role="contributor", client_name=bad)

    def test_normalize_roots_strict_vs_non_strict_load_safety(self) -> None:
        home_str = str(Path.home())
        drive_root = str(Path(home_str).anchor)

        # Strict mode rejects drive root and home dir
        with self.assertRaises(ValueError):
            normalize_roots([{"agent": "trae", "path": drive_root}], strict=True)
        with self.assertRaises(ValueError):
            normalize_roots([{"agent": "trae", "path": home_str}], strict=True)

        # Non-strict mode skips bad roots without losing valid ones or wiping saved config
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "memory.sqlite3"
            valid_dir = str(Path(tmp) / "trae_logs")
            save_automation_config(db_path, {
                "auto_watch_enabled": True,
                "llm_api_key": "sk-keep-me",
                "extra_scan_roots": [
                    {"agent": "trae", "path": drive_root},
                    {"agent": "trae", "path": valid_dir},
                ],
            })
            loaded = load_automation_config(db_path)
            self.assertTrue(loaded["auto_watch_enabled"])
            self.assertEqual(loaded["llm_api_key"], "sk-keep-me")
            self.assertEqual(loaded["extra_scan_roots"], [{"agent": "trae", "path": valid_dir}])

    def test_custom_scanner_prioritizes_jsonl_skips_noise_and_emits_vscdb_hint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "qoder_app"
            root.mkdir()
            # Noise files/dirs that must be ignored
            (root / "package.json").write_text('{"name": "noise"}', encoding="utf-8")
            (root / "settings.json").write_text('{"theme": "dark"}', encoding="utf-8")
            cache_dir = root / "Cache"
            cache_dir.mkdir()
            (cache_dir / "junk.jsonl").write_text('{"role": "user", "content": "cached junk"}\n', encoding="utf-8")

            # Simulated VS Code state.vscdb -> triggers vscdb_detected hint
            gs_dir = root / "globalStorage"
            gs_dir.mkdir()
            (gs_dir / "state.vscdb").write_bytes(b"SQLite format 3\x00")

            # Real JSONL chat log + inline Chinese markdown transcript
            (root / "session1.jsonl").write_text(
                json.dumps({"sender": "user", "cwd": "/work/qoder-demo", "content": "使用 pnpm 管理 monorepo 依赖"}) + "\n",
                encoding="utf-8",
            )
            (root / "notes.md").write_text("用户：所有接口强制启用 mTLS 认证\n助手：好的。\n", encoding="utf-8")

            picked, hints = collect_custom_agent_files([root], limit=10)
            names = [p.name for _, p in picked]
            self.assertIn("session1.jsonl", names)
            self.assertIn("notes.md", names)
            self.assertNotIn("package.json", names)
            self.assertNotIn("junk.jsonl", names)
            self.assertTrue(any(h["code"] == "vscdb_detected" for h in hints))

            _, _, md_msgs = extract_generic_file(root / "notes.md")
            self.assertEqual(md_msgs, ["所有接口强制启用 mTLS 认证"])

            # End-to-end discover_local_sessions(..., include_hints=True) using a non-builtin custom slug
            sessions, _roots, scan_hints = discover_local_sessions(
                agent_filter="custom-vscdb",
                extra_roots=[{"agent": "custom-vscdb", "path": str(root)}],
                limit=20,
                include_hints=True,
            )
            self.assertEqual(len(sessions), 2)
            self.assertIn("custom-vscdb", scan_hints)
            self.assertEqual(scan_hints["custom-vscdb"][0]["code"], "vscdb_detected")


if __name__ == "__main__":
    unittest.main()
