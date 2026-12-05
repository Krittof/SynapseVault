"""Tests for the Antigravity plugin bundle (plugins/antigravity/synapsevault)
and `hook-inject --format antigravity-json` PreInvocation contract + per-turn dedup."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PLUGIN_DIR = REPO_ROOT / "plugins" / "antigravity" / "synapsevault"


class TestAntigravityPlugin(unittest.TestCase):
    def test_plugin_bundle_structure_and_manifests(self) -> None:
        self.assertTrue(PLUGIN_DIR.is_dir(), f"Missing plugin dir: {PLUGIN_DIR}")

        manifest = json.loads((PLUGIN_DIR / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "synapsevault")
        self.assertTrue(manifest.get("description"))
        self.assertEqual(len(manifest.get("suggestedPrompts", [])), 3)
        self.assertTrue((PLUGIN_DIR / manifest["logo"]).is_file())

        mcp_cfg = json.loads((PLUGIN_DIR / "mcp_config.json").read_text(encoding="utf-8"))
        srv = mcp_cfg["mcpServers"]["synapsevault"]
        self.assertIn("llm_memory.clients.mcp_stdio", srv["args"])

        hooks_cfg = json.loads((PLUGIN_DIR / "hooks.json").read_text(encoding="utf-8"))
        pre_hooks = hooks_cfg["synapsevault-recall"]["PreInvocation"]
        self.assertGreaterEqual(len(pre_hooks), 1)
        self.assertIn("--format antigravity-json", pre_hooks[0]["command"])

        rules_txt = (PLUGIN_DIR / "rules" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertFalse(rules_txt.startswith("---"), "Plugin rules/AGENTS.md must not contain YAML frontmatter")
        self.assertIn("memory_search", rules_txt)

        skill_txt = (PLUGIN_DIR / "skills" / "synapsevault-memory" / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill_txt.startswith("---"))
        self.assertIn("name: synapsevault-memory", skill_txt)

    def test_hook_inject_antigravity_preinvocation_dedup_and_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            db_path = base / "vault.sqlite3"
            store = MemoryStore(DatabaseManager(db_path))
            store.add_memory(
                "Always run database migrations with alembic upgrade head before deploying API.",
                scope="personal",
                search_terms=["alembic", "migrations", "deploy"],
            )
            store.add_memory(
                "Production Redis cache runs on port 6379 with TLS enabled.",
                scope="personal",
                search_terms=["redis", "cache", "6379"],
            )
            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            tok = srv.tokens.issue_token(role="contributor", client_name="antigravity")["token"]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            origin = f"http://127.0.0.1:{srv.server_port}"

            plugin_data = base / "plugin_data"
            plugin_data.mkdir()

            def run_hook(payload: dict, *, target_origin: str = origin) -> dict:
                env = {
                    **os.environ,
                    "PYTHONPATH": str(REPO_ROOT),
                    "LLM_MEMORY_TOKEN": tok,
                    "PLUGIN_DATA": str(plugin_data),
                }
                proc = subprocess.run(
                    [
                        sys.executable, "-m", "llm_memory.clients.cli",
                        "--data-dir", str(base),
                        "hook-inject", "--origin", target_origin,
                        "--format", "antigravity-json",
                    ],
                    input=json.dumps(payload, ensure_ascii=False),
                    text=True,
                    capture_output=True,
                    encoding="utf-8",
                    env=env,
                    timeout=10,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                return json.loads(proc.stdout.strip())

            try:
                # 1. First turn -> injects matching memory via Antigravity injectSteps contract
                p1 = {
                    "conversationId": "conv-ag-1",
                    "invocationNum": 1,
                    "lastUserInput": "How should we run alembic migrations before deploy?",
                    "workspacePaths": [str(base)],
                    "hookEventName": "PreInvocation",
                }
                r1 = run_hook(p1)
                steps1 = r1.get("injectSteps") or []
                self.assertEqual(len(steps1), 1)
                sys_msg = steps1[0]["systemMessage"]["systemMessage"]
                self.assertIn("<long_term_memory_context", sys_msg)
                self.assertIn("alembic upgrade head", sys_msg)

                # 2. Second invocation within the SAME user turn -> deduplicated ({})
                p1_step2 = dict(p1, invocationNum=2)
                r1_dup = run_hook(p1_step2)
                self.assertEqual(r1_dup, {})

                # 3. Next user turn (new lastUserInput) -> injects fresh recall for Redis
                p2 = {
                    "conversationId": "conv-ag-1",
                    "invocationNum": 3,
                    "lastUserInput": "What port does production Redis cache use?",
                    "workspacePaths": [str(base)],
                    "hookEventName": "PreInvocation",
                }
                r2 = run_hook(p2)
                steps2 = r2.get("injectSteps") or []
                self.assertEqual(len(steps2), 1)
                self.assertIn("6379", steps2[0]["systemMessage"]["systemMessage"])

                # 4. Daemon offline -> fail-closed {} with exit 0
                r_off = run_hook(
                    dict(p2, lastUserInput="Offline check query for migrations"),
                    target_origin="http://127.0.0.1:1",
                )
                self.assertEqual(r_off, {})
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
