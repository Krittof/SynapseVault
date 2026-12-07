"""Regression tests for the v2.4 Full-Repo Audit & Remediation Plan (Phases 1-3)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from llm_memory.clients.http_client import HttpClientError, MemoryHttpClient
from llm_memory.clients.mcp_stdio import DaemonMCPBackend
from llm_memory.core.agent_installer import install_agent_config
from llm_memory.core.auth import AuthError, TokenManager
from llm_memory.core.conflict_reviews import decide_conflict
from llm_memory.core.continuity import record_handoff
from llm_memory.core.db import DatabaseManager
from llm_memory.core.governance import save_governance
from llm_memory.core.inbox import InboxService
from llm_memory.core.platform_paths import default_db_path
from llm_memory.core.policy import ContentBlockedError
from llm_memory.core.recall_trace import RecallTraceService
from llm_memory.core.reflect_apply import apply_reflection_plan
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.session_scanner import import_selected_sessions
from llm_memory.core.store import MemoryStore
from llm_memory.core.validators import ScopeForbiddenError
from llm_memory.server.daemon import MemoryDaemonServer


class TestV24AuditRemediation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = default_db_path(self.root)
        self.db = DatabaseManager(self.db_path)
        self.store = MemoryStore(self.db)
        self.rels = RelationsService(self.store)
        self.inbox = InboxService(self.store, self.rels)
        self.tm = TokenManager(self.store)
        self.traces = RecallTraceService(self.db)
        self.retriever = AdaptiveRetriever(self.store, relations=self.rels, trace_store=self.traces)

    def tearDown(self) -> None:
        self.retriever.close()
        self._tmp.cleanup()

    def test_p0_1_offline_direct_db_auth_scope_safety_and_traces(self) -> None:
        self.store.add_memory("Personal offline rule for testing.", scope="personal", search_terms=["personal", "offline"])
        sec = self.store.add_memory("Secret project beta note.", scope="project:beta", search_terms=["beta", "secret"])
        tok = self.tm.issue_token(role="contributor", client_name="agent-a", allowed_scopes=["personal"])

        backend = DaemonMCPBackend("http://127.0.0.1:1", tok["token"], timeout_s=0.3, data_dir=str(self.root))
        try:
            # Scope-isolated search + trace recording
            sr = backend.call("memory_search", {"query": "personal offline", "scope": "personal"})
            self.assertTrue(sr.get("offline_direct_db"))
            self.assertIsNotNone(sr.get("trace_id"))
            tr = self.traces.get_trace(sr["trace_id"])
            self.assertIsNotNone(tr)
            assert tr is not None
            self.assertEqual(tr["channel"], "mcp_offline")

            # Forbidden scope rejected
            with self.assertRaises(AuthError):
                backend.call("memory_search", {"query": "beta", "scope": "project:beta"})

            # Secret capture rejected offline
            with self.assertRaises(ContentBlockedError):
                backend.call("memory_capture", {"content": "my key is sk-proj-1234567890abcdefghijklmnop", "scope": "personal"})

            # Non-admin source_client locked to token's client_name
            cap = backend.call("memory_capture", {"content": "Normal offline capture note", "scope": "personal", "source_client": "spoofed"})
            self.assertEqual(cap["source_client"], "agent-a")

            # Unmounted agent immediately blocked offline
            save_governance(self.store, {"clients": {"agent-a": {"included": False}}})
            with self.assertRaises(AuthError) as ctx:
                backend.call("memory_search", {"query": "personal", "scope": "personal"})
            self.assertEqual(ctx.exception.error_code, "client_unmounted")
        finally:
            backend.close()

    def test_p0_3_inbox_pull_and_atomic_commit_guards(self) -> None:
        ev_alpha = self.inbox.enqueue("Alpha event", scope="project:alpha", source_client="a")
        ev_beta = self.inbox.enqueue("Beta event", scope="project:beta", source_client="b")
        ev_confirm = self.inbox.enqueue(
            "Needs confirm",
            scope="project:alpha",
            source_client="a",
            metadata={"requires_human_confirm": True},
            _allow_reserved_metadata=True,
        )

        # pull() with scope outside allowed_scopes returns empty
        pack_denied = self.inbox.pull(scope="project:beta", allowed_scopes=["project:alpha"])
        self.assertFalse(pack_denied["has_work"])
        self.assertEqual(pack_denied["inbox_events"], [])

        # commit() rejects cross-scope inbox_ids and leaves zero memories created (atomic rollback)
        with self.assertRaises(ScopeForbiddenError):
            self.inbox.commit(
                {"memories": [{"content": "Should rollback", "scope": "project:alpha"}], "inbox_ids": [ev_beta["id"]]},
                default_scope="project:alpha",
                allowed_scopes=["project:alpha"],
            )
        self.assertEqual(len(self.store.list_memories(scope="project:alpha")), 0)

        # commit() rejects requires_human_confirm inbox events
        with self.assertRaises(ScopeForbiddenError):
            self.inbox.commit(
                {"memories": [], "skip_inbox_ids": [ev_confirm["id"]]},
                default_scope="project:alpha",
                allowed_scopes=["project:alpha"],
            )

        # commit() refuses marking inbox_ids if all provided memories failed
        res_fail = self.inbox.commit(
            {"memories": [{"content": "sk-proj-1234567890abcdefghijklmnop", "scope": "project:alpha"}], "inbox_ids": [ev_alpha["id"]]},
            default_scope="project:alpha",
            allowed_scopes=["project:alpha"],
        )
        self.assertEqual(res_fail["inbox_consolidated"], 0)
        self.assertEqual(len(res_fail["rejected"]), 1)

        # reclaim_stale_claims resets old claimed rows back to pending
        tok, claimed = self.inbox.claim_events([ev_alpha["id"]])
        self.assertEqual(claimed, [ev_alpha["id"]])
        with self.db.write() as conn:
            conn.execute("UPDATE inbox_events SET updated_at='2020-01-01T00:00:00.000Z' WHERE id=?", (ev_alpha["id"],))
        reclaimed = self.inbox.reclaim_stale_claims(max_age_s=600)
        self.assertEqual(reclaimed, 1)

    def test_p0_5_handoff_safety_and_human_verified_protection(self) -> None:
        with self.assertRaises(ContentBlockedError):
            record_handoff(
                self.store, self.rels,
                scope="project:demo",
                content="Deploy token sk-proj-1234567890abcdefghijklmnop",
                is_human_verified=True,
            )

        hv = record_handoff(
            self.store, self.rels,
            scope="project:demo",
            content="Human verified milestone plan for demo.",
            actor="admin",
            is_human_verified=True,
        )
        self.assertEqual(hv["handoff"]["source_authority"], "human_verified")

        # Non-admin agent cannot get human_verified or supersede human_verified handoff
        ag = record_handoff(
            self.store, self.rels,
            scope="project:demo",
            content="Agent draft next step for demo.",
            actor="user",
            is_human_verified=False,
        )
        self.assertEqual(ag["handoff"]["source_authority"], "agent_inferred")
        self.assertEqual(ag["superseded_ids"], [])

    def test_p0_2_p0_4_p0_6_daemon_dsh_unmount_trace_and_privacy(self) -> None:
        m_pers = self.store.add_memory("Vulkan backend preferred for embeddings.", scope="personal", search_terms=["Vulkan", "embeddings"])
        m_beta = self.store.add_memory("Beta secret architecture.", scope="project:beta", search_terms=["Vulkan", "beta"])

        tok_dsh_a = self.tm.issue_token(role="contributor", client_name="dsh-gui", allowed_scopes=["personal", "project:alpha"], allow_dsh_host=True)
        tok_dsh_b = self.tm.issue_token(role="contributor", client_name="dsh-cli", allowed_scopes=["personal"], allow_dsh_host=True)
        tok_admin = self.tm.issue_token(role="admin", client_name="admin-test", allowed_scopes=["*"], allow_dsh_host=True)

        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        origin = f"http://127.0.0.1:{srv.server_address[1]}"
        cli_a = MemoryHttpClient(origin, tok_dsh_a["token"], timeout_s=5.0)
        cli_b = MemoryHttpClient(origin, tok_dsh_b["token"], timeout_s=5.0)
        cli_adm = MemoryHttpClient(origin, tok_admin["token"], timeout_s=5.0)
        try:
            # P0-4: out-of-scope workspace rejected BEFORE creating source_sessions row
            with self.assertRaises(HttpClientError) as e_sc:
                cli_a.request("POST", "/api/source/session", {
                    "session_id": "s-forbid", "client": "gui", "first_live_seq": 0, "next_seq": 0,
                    "workspace": "D:\\code\\beta",
                })
            self.assertEqual(e_sc.exception.status_code, 403)
            self.assertIsNone(self.store.get_source_session("s-forbid"))

            # P0-2: DSH host recall records trace + increments hit_count
            qres = cli_a.request("POST", "/api/host-recall/query", {
                "session_id": "s-ok", "message_id": "m-1", "query": "Vulkan embeddings",
            })
            self.assertTrue(len(qres.get("candidates") or []) >= 1)
            traces = srv.traces.list_traces(channel="dsh_host", limit=10)
            self.assertGreaterEqual(len(traces), 1)
            refreshed = self.store.get_memory(int(m_pers["id"]))
            assert refreshed is not None
            self.assertGreaterEqual(int(refreshed["hit_count"]), 1)

            # P0-4: token B cannot consume token A's nonce
            val_b = cli_b.request("POST", "/api/host-recall/validate", {
                "session_id": "s-ok", "nonce": qres["nonce"],
                "ids": [{"id": int(m_pers["id"]), "version": int(m_pers["version"])}],
            })
            self.assertFalse(val_b["allowed"])
            # Legitimate owner token A can still validate!
            val_a = cli_a.request("POST", "/api/host-recall/validate", {
                "session_id": "s-ok", "nonce": qres["nonce"],
                "ids": [{"id": int(m_pers["id"]), "version": int(m_pers["version"])}],
            })
            self.assertTrue(val_a["allowed"])

            # P0-6: wildcard trace denied to non-admin without '*'
            adm_sr = cli_adm.request("POST", "/v1/search", {"query": "Vulkan", "scope": "*", "limit": 5})
            wc_tid = adm_sr.get("trace_id")
            self.assertIsNotNone(wc_tid)
            with self.assertRaises(HttpClientError) as e_tr:
                cli_b.request("GET", f"/v1/traces/{wc_tid}")
            self.assertEqual(e_tr.exception.status_code, 403)

            # P0-4: unmounted client blocked on /api/* too
            save_governance(self.store, {"clients": {"dsh-gui": {"included": False}}})
            with self.assertRaises(HttpClientError) as e_unm:
                cli_a.request("POST", "/api/host-recall/query", {
                    "session_id": "s-ok", "message_id": "m-2", "query": "Vulkan embeddings",
                })
            self.assertEqual(e_unm.exception.status_code, 403)
            self.assertEqual(e_unm.exception.error_code, "client_unmounted")

            # Restart endpoint: admin allowed (returns restarting=False in embedded test server), non-admin forbidden
            rst = cli_adm.request("POST", "/v1/daemon/restart", {})
            self.assertIn("restarting", rst)
            self.assertFalse(rst["restarting"])
            with self.assertRaises(HttpClientError) as e_rst:
                cli_b.request("POST", "/v1/daemon/restart", {})
            self.assertEqual(e_rst.exception.status_code, 403)
        finally:
            cli_a.close()
            cli_b.close()
            cli_adm.close()
            srv.shutdown()
            srv.shutdown_clean()
            srv.server_close()
            t.join(timeout=3.0)

    def test_p1_p2_conflicts_reflect_scanner_relations_and_cursor_reconcile(self) -> None:
        # 1. conflict_reviews reject_both rejects persona and bumps suppressed_revision
        p_mem = self.store.add_memory("Persona tone rule", scope="personal", kind="persona")
        e_mem = self.store.add_memory("Episode fact A", scope="personal", kind="episode")
        e_mem2 = self.store.add_memory("Episode fact B", scope="personal", kind="episode")
        rel_p = self.rels.add_relation(p_mem["id"], e_mem["id"], "contradicts")
        with self.assertRaises(ValueError):
            decide_conflict(self.store, self.rels, rel_p["id"], decision="reject_both")

        rel_e = self.rels.add_relation(e_mem["id"], e_mem2["id"], "contradicts")
        dec = decide_conflict(self.store, self.rels, rel_e["id"], decision="reject_both")
        self.assertEqual(dec["decision"], "reject_both")
        r1 = self.store.get_memory(e_mem["id"])
        assert r1 is not None
        self.assertEqual(int(r1["suppressed_revision"]), 1)

        # 2. reflect_apply skips hit_count > 0 transients and protects merge winners
        t_hit = self.store.add_memory("Frequently recalled transient", scope="personal", kind="transient")
        with self.db.write() as conn:
            conn.execute("UPDATE memories SET hit_count=3 WHERE id=?", (t_hit["id"],))
        r_plan = apply_reflection_plan(self.store, self.rels, stale_transient_ids=[t_hit["id"]])
        self.assertEqual(r_plan["stale_suppressed"], 0)

        # 3. auto_inject=False stops recall_packet when respect_auto_inject=True
        save_governance(self.store, {"auto_inject": False})
        pkt = self.retriever.build_recall_packet("anything", scope="personal", respect_auto_inject=True)
        self.assertTrue(pkt.get("paused"))
        self.assertEqual(pkt.get("reason"), "auto_inject_disabled")
        save_governance(self.store, {"auto_inject": True})

        # 4. session_scanner incremental > 60 turns
        cdir = self.root / "custom_logs"
        cdir.mkdir()
        log_file = cdir / "long_session.jsonl"
        lines = [json.dumps({"role": "user", "content": f"Long session message number {i} for testing"}) for i in range(75)]
        log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        from llm_memory.core.session_scanner import discover_local_sessions

        found = discover_local_sessions(agent_filter="mybot", extra_roots=[{"agent": "mybot", "path": str(cdir)}], limit=10)
        self.assertEqual(len(found), 1)
        imp = import_selected_sessions(
            self.store, self.inbox, [found[0]["key"]],
            mode="inbox", extra_roots=[{"agent": "mybot", "path": str(cdir)}],
            incremental=True,
        )
        self.assertEqual(imp["enqueued"], 75)

        # 5. relations.get_neighbors handles >400 IDs cleanly
        adj = self.rels.get_neighbors(list(range(1, 520)))
        self.assertEqual(len(adj), 519)

        # 6. Cursor mode="both" -> mode="mcp" reconciles companion hooks.json
        cur_dir = self.root / ".cursor"
        cur_dir.mkdir()
        mcp_path = cur_dir / "mcp.json"
        hooks_path = cur_dir / "hooks.json"
        install_agent_config(
            "cursor", origin="http://127.0.0.1:8775", token="lm2_test_token_12345678901234567890",
            mode="both", target_path=str(mcp_path), dry_run=False, _allow_custom_root=True,
        )
        self.assertTrue(hooks_path.is_file())
        self.assertIn("hook_inject", hooks_path.read_text(encoding="utf-8"))
        install_agent_config(
            "cursor", origin="http://127.0.0.1:8775", token="lm2_test_token_12345678901234567890",
            mode="mcp", target_path=str(mcp_path), dry_run=False, _allow_custom_root=True,
        )
        self.assertNotIn("hook_inject", hooks_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
