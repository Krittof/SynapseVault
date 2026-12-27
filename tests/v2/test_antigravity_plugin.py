"""Tests for the Antigravity plugin bundle (plugins/antigravity/synapsevault)
and `hook-inject --format antigravity-json` PreInvocation contract + per-turn dedup."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from llm_memory.clients.hook_inject import (
    _DEDUP_MAX_ENTRIES,
    _DEDUP_MAX_ITEMS_PER_CONV,
    _filter_new_items,
    _get_conv_dedup_state,
    _load_dedup_cache,
    _memory_item_sig,
    _parse_invocation_num,
    _save_conv_dedup_state,
)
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
                "PINNED GUARDRAIL: Never force-push directly to main branch.",
                scope="personal",
                pinned=True,
                topic="git-policy",
                search_terms=["force-push", "main"],
            )
            alembic_mem = store.add_memory(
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
            dedup_file = plugin_data / "synapsevault_hook_dedup.json"

            def run_hook(payload: dict, *, target_origin: str = origin, extra_args: list[str] | None = None) -> dict:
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
                        *(extra_args or []),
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
                # 1. Turn 1 (invocationNum=0) -> injects PINNED + alembic memory
                p1 = {
                    "conversationId": "conv-ag-1",
                    "invocationNum": 0,
                    "lastUserInput": "How should we run alembic migrations before deploy?",
                    "workspacePaths": [str(base)],
                    "hookEventName": "PreInvocation",
                }
                r1 = run_hook(p1)
                steps1 = r1.get("injectSteps") or []
                self.assertEqual(len(steps1), 1)
                sys_msg1 = steps1[0]["systemMessage"]["systemMessage"]
                self.assertIn("<long_term_memory_context", sys_msg1)
                self.assertIn("Never force-push directly to main branch", sys_msg1)
                self.assertIn("alembic upgrade head", sys_msg1)

                # 2. Subsequent invocation within Turn 1 -> fast-exit {}
                for inv in (1, 2, "2", 2.0):
                    self.assertEqual(run_hook(dict(p1, invocationNum=inv)), {})

                # 3. invocationNum > 0 fast-exit even when conversationId is empty
                self.assertEqual(
                    run_hook({"conversationId": "", "invocationNum": 1, "lastUserInput": p1["lastUserInput"], "workspacePaths": [str(base)]}),
                    {},
                )

                # 4. Turn 2 -> skips already-injected PINNED, injects only Redis
                p2 = {
                    "conversationId": "conv-ag-1",
                    "invocationNum": 0,
                    "lastUserInput": "What port does production Redis cache use?",
                    "workspacePaths": [str(base)],
                    "hookEventName": "PreInvocation",
                }
                r2 = run_hook(p2)
                sys_msg2 = r2["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("6379", sys_msg2)
                self.assertNotIn("Never force-push directly to main branch", sys_msg2)
                self.assertNotIn("alembic upgrade head", sys_msg2)

                # 5. Turn 3 matching ONLY previously injected memories -> {}
                p3 = {
                    "conversationId": "conv-ag-1",
                    "invocationNum": 0,
                    "lastUserInput": "Remind me about alembic deploy migrations",
                    "workspacePaths": [str(base)],
                    "hookEventName": "PreInvocation",
                }
                self.assertEqual(run_hook(p3), {})

                # 6. Version bump re-injects even on repeated prompt (new initialNumSteps)
                store.correct_memory(
                    alembic_mem["id"],
                    "Always run database migrations with alembic upgrade head --sql dry-run before deploying API.",
                    expected_version=int(alembic_mem["version"]),
                )
                p4 = {
                    "conversationId": "conv-ag-1",
                    "invocationNum": 0,
                    "initialNumSteps": 12,
                    "lastUserInput": p3["lastUserInput"],
                    "workspacePaths": [str(base)],
                    "hookEventName": "PreInvocation",
                }
                r4 = run_hook(p4)
                sys_msg4 = r4["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("--sql dry-run", sys_msg4)
                self.assertIn("v2", sys_msg4)
                self.assertNotIn("Never force-push directly to main branch", sys_msg4)
                self.assertEqual(run_hook(dict(p4)), {})

                # 6b. Turn 2+ budget preservation: limit=1 is NOT stolen by already-injected PINNED
                store.add_memory(
                    "Kafka broker uses SASL_SSL on port 9093.",
                    scope="personal",
                    search_terms=["kafka", "sasl_ssl", "9093"],
                )
                r_lim = run_hook(
                    {
                        "conversationId": "conv-ag-1",
                        "invocationNum": 0,
                        "initialNumSteps": 18,
                        "lastUserInput": "What port does Kafka SASL_SSL broker use?",
                        "workspacePaths": [str(base)],
                    },
                    extra_args=["--limit", "1"],
                )
                self.assertIn("9093", r_lim["injectSteps"][0]["systemMessage"]["systemMessage"])
                self.assertNotIn("Never force-push", r_lim["injectSteps"][0]["systemMessage"]["systemMessage"])

                # 7. Multi-conversation isolation
                r_other = run_hook(dict(p2, conversationId="conv-ag-2"))
                other_msg = r_other["injectSteps"][0]["systemMessage"]["systemMessage"]
                self.assertIn("Never force-push directly to main branch", other_msg)
                self.assertIn("6379", other_msg)

                # 8. Legacy cache format compatibility & corrupt cache healing
                legacy_query = "Legacy turn redis cache port check"
                legacy_hash = hashlib.sha256(legacy_query.encode("utf-8")).hexdigest()[:24]
                dedup_file.write_text(json.dumps({"conv-legacy": legacy_hash, "conv-keep": "deadbeef"}), encoding="utf-8")
                self.assertEqual(
                    run_hook({"conversationId": "conv-legacy", "invocationNum": 0, "lastUserInput": legacy_query, "workspacePaths": [str(base)]}),
                    {},
                )
                r_leg = run_hook({"conversationId": "conv-legacy", "invocationNum": 0, "lastUserInput": p2["lastUserInput"], "workspacePaths": [str(base)]})
                self.assertIn("6379", r_leg["injectSteps"][0]["systemMessage"]["systemMessage"])
                self.assertEqual(json.loads(dedup_file.read_text(encoding="utf-8"))["conv-keep"], "deadbeef")

                dedup_file.write_text("{corrupt json!!!", encoding="utf-8")
                r_heal = run_hook(dict(p2, conversationId="conv-heal"))
                self.assertIn("6379", r_heal["injectSteps"][0]["systemMessage"]["systemMessage"])

                # 9. Daemon offline & no default memory_v2.sqlite3 -> fail-closed {} with exit 0
                r_off = run_hook(
                    dict(p2, conversationId="conv-offline", lastUserInput="Offline check query for migrations"),
                    target_origin="http://127.0.0.1:1",
                )
                self.assertEqual(r_off, {})
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()

    def test_invocation_num_signature_and_state_caps(self) -> None:
        self.assertEqual(_parse_invocation_num(0), 0)
        self.assertEqual(_parse_invocation_num("3"), 3)
        self.assertEqual(_parse_invocation_num(2.0), 2)
        for bad in (True, None, "abc", float("nan"), float("inf"), 1.5):
            self.assertIsNone(_parse_invocation_num(bad))

        base_item = {"id": 10, "version": 1, "content": "short text", "full_len": 10, "contradiction_hints": []}
        mid, sig0 = _memory_item_sig(base_item)
        self.assertEqual(mid, "10")
        seen: dict[str, str] = {}
        new_hits, delta = _filter_new_items([base_item], seen)
        seen.update(delta)
        self.assertEqual(len(new_hits), 1)
        self.assertEqual(_filter_new_items([base_item], seen)[0], [])

        new_hits, delta = _filter_new_items([dict(base_item, contradiction_hints=[5, 2])], seen)
        seen.update(delta)
        self.assertEqual(len(new_hits), 1)
        self.assertEqual(_filter_new_items([dict(base_item, contradiction_hints=[2, 5])], seen)[0], [])

        trunc_item = {"id": 20, "version": 1, "content": "abc", "full_len": 100, "contradiction_hints": []}
        full_item = {"id": 20, "version": 1, "content": "a" * 100, "full_len": 100, "contradiction_hints": []}
        new_hits, delta = _filter_new_items([trunc_item], seen)
        seen.update(delta)
        self.assertEqual(len(new_hits), 1)
        new_hits, delta = _filter_new_items([full_item], seen)
        seen.update(delta)
        self.assertEqual(len(new_hits), 1)
        self.assertEqual(_filter_new_items([trunc_item], seen)[0], [])

        no_id = {"version": 1, "content": "orphan item"}
        new_hits, _ = _filter_new_items(["bad-non-dict", no_id], seen)  # type: ignore[list-item]
        self.assertEqual(new_hits, [no_id])
        self.assertNotEqual(sig0, seen["10"])

        with tempfile.TemporaryDirectory() as td:
            cache_path = Path(td) / "antigravity_hook_dedup.json"
            _save_conv_dedup_state(cache_path, "c-race", "q-1", {"7": "v1:h:t0"}, pinned_scope="project:demo")
            _save_conv_dedup_state(cache_path, "c-race", "q-2", {"7": "v1:h:t1", "8": "v1:h:t0"})
            q_r, m_r, is_leg, _, ps_r = _get_conv_dedup_state(_load_dedup_cache(cache_path), "c-race")
            self.assertEqual((q_r, is_leg, m_r["7"], m_r["8"], ps_r), ("q-2", False, "v1:h:t0", "v1:h:t0", ["project:demo"]))

            for i in range(_DEDUP_MAX_ENTRIES + 10):
                _save_conv_dedup_state(cache_path, f"c-{i}", f"q-{i}", {f"{i}": "v1:h:t0"})
            loaded = _load_dedup_cache(cache_path)
            self.assertEqual(len(loaded), _DEDUP_MAX_ENTRIES)
            self.assertNotIn("c-0", loaded)

            many = {str(i): "v1:h:t0" for i in range(_DEDUP_MAX_ITEMS_PER_CONV + 25)}
            _save_conv_dedup_state(cache_path, "c-big", "q-big", many)
            _, m_val, _, _, _ = _get_conv_dedup_state(_load_dedup_cache(cache_path), "c-big")
            self.assertEqual(len(m_val), _DEDUP_MAX_ITEMS_PER_CONV)
            self.assertNotIn("0", m_val)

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
