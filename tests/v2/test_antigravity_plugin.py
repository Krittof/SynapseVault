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

                # 4. Daemon offline & no default memory_v2.sqlite3 -> fail-closed {} with exit 0
                r_off = run_hook(
                    dict(p2, lastUserInput="Offline check query for migrations"),
                    target_origin="http://127.0.0.1:1",
                )
                self.assertEqual(r_off, {})
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()

    def test_direct_db_offline_fallback_and_workbuddy_installer(self) -> None:
        from llm_memory.clients.mcp_stdio import DaemonMCPBackend
        from llm_memory.core.agent_installer import detect_agent_config_target, install_agent_config
        from llm_memory.core.platform_paths import default_db_path

        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            # 1. Seed standard memory_v2.sqlite3 with NO daemon running + real scoped token
            from llm_memory.core.auth import AuthError, TokenManager
            from llm_memory.core.platform_paths import default_token_path, save_protected_text

            db_path = default_db_path(base)
            store = MemoryStore(DatabaseManager(db_path))
            store.add_memory(
                "Offline direct SQLite recall works without a running daemon.",
                scope="personal",
                search_terms=["offline", "sqlite", "direct"],
            )
            issued = TokenManager(store).issue_token(
                role="contributor",
                client_name="antigravity-offline",
                machine="local",
                allowed_scopes=["personal", "project:*"],
            )
            save_protected_text(default_token_path(base), issued["token"])

            # 2. hook-inject against unreachable port -> authenticated offline SQLite fallback
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "PLUGIN_DATA": str(base / "pd")}
            proc = subprocess.run(
                [
                    sys.executable, "-m", "llm_memory.clients.cli",
                    "--data-dir", str(base),
                    "hook-inject", "--origin", "http://127.0.0.1:1",
                    "--format", "antigravity-json",
                ],
                input=json.dumps({
                    "conversationId": "conv-offline-1",
                    "lastUserInput": "Does offline sqlite direct recall work?",
                    "workspacePaths": [str(base)],
                }),
                text=True, capture_output=True, encoding="utf-8", env=env, timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout.strip())
            self.assertEqual(len(out.get("injectSteps") or []), 1)
            self.assertIn("Offline direct SQLite recall", out["injectSteps"][0]["systemMessage"]["systemMessage"])

            # 2b. hook-inject with invalid token -> fail-closed {}
            proc_bad = subprocess.run(
                [
                    sys.executable, "-m", "llm_memory.clients.cli",
                    "--data-dir", str(base),
                    "hook-inject", "--origin", "http://127.0.0.1:1",
                    "--format", "antigravity-json",
                ],
                input=json.dumps({
                    "conversationId": "conv-offline-bad",
                    "lastUserInput": "Does offline sqlite direct recall work?",
                    "workspacePaths": [str(base)],
                }),
                text=True, capture_output=True, encoding="utf-8",
                env={**env, "LLM_MEMORY_TOKEN": "lm2_invalid_token_12345678901234567890"},
                timeout=10,
            )
            self.assertEqual(proc_bad.returncode, 0, proc_bad.stderr)
            self.assertEqual(json.loads(proc_bad.stdout.strip()), {})

            # 3. MCP backend against unreachable port -> authenticated direct SQLite search/index/timeline/get/module/capture
            backend = DaemonMCPBackend("http://127.0.0.1:1", issued["token"], timeout_s=0.3, data_dir=str(base))
            try:
                st = backend.call("memory_status", {})
                self.assertTrue(st.get("offline_direct_db"))
                sr = backend.call("memory_search", {"query": "offline sqlite", "scope": "personal"})
                self.assertTrue(sr.get("offline_direct_db"))
                self.assertGreaterEqual(len(sr.get("results", [])), 1)
                mid = int(sr["results"][0]["id"])
                idx = backend.call("memory_index", {"query": "offline sqlite", "scope": "personal"})
                self.assertTrue(idx.get("offline_direct_db"))
                self.assertGreaterEqual(idx.get("count", 0), 1)
                tl = backend.call("memory_timeline", {"memory_id": mid, "window": 2})
                self.assertEqual(tl["anchor"]["id"], mid)
                det = backend.call("memory_get", {"memory_ids": [mid], "include_revisions": True})
                self.assertEqual(det["count"], 1)
                mods = backend.call("memory_module", {"action": "list"})
                self.assertIn("core", mods)
                cap = backend.call("memory_capture", {"content": "Captured offline note", "scope": "personal"})
                self.assertEqual(cap.get("status"), "pending")
                self.assertIn("id", cap)
            finally:
                backend.close()

            # 3b. MCP offline backend with invalid token -> AuthError (denied)
            bad_backend = DaemonMCPBackend("http://127.0.0.1:1", "lm2_dummy_invalid_token_1234567890", timeout_s=0.3, data_dir=str(base))
            try:
                with self.assertRaises(AuthError):
                    bad_backend.call("memory_search", {"query": "offline sqlite", "scope": "personal"})
            finally:
                bad_backend.close()

            # 4. WorkBuddy backup-first installer in isolated WORKBUDDY_HOME
            wb_home = base / "wb_home"
            wb_home.mkdir()
            old_wb = os.environ.get("WORKBUDDY_HOME")
            os.environ["WORKBUDDY_HOME"] = str(wb_home)
            try:
                res = install_agent_config(
                    "workbuddy",
                    origin="http://127.0.0.1:8775",
                    token="lm2_test_token_1234567890",
                    dry_run=False,
                )
                self.assertFalse(res.get("dry_run"))
                self.assertTrue((wb_home / "mcp.json").is_file())
                det = detect_agent_config_target("workbuddy")
                self.assertTrue(det["already_configured"])
            finally:
                if old_wb is None:
                    os.environ.pop("WORKBUDDY_HOME", None)
                else:
                    os.environ["WORKBUDDY_HOME"] = old_wb


if __name__ == "__main__":
    unittest.main()
