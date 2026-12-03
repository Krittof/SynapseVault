"""v1.2.0 tests: Source Authority Tiers, Bi-Temporal Supersedes Folding,
Conflict-Safe MMR Protection (Day 1 code=A -> Day 2 human=B -> Day 3 doc=C),
and Modular Memory Packs (Core vs Project/Topic unmount/remount/archive/forget)."""

from __future__ import annotations

import io
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from llm_memory.clients.http_client import MemoryHttpClient
from llm_memory.clients.mcp_stdio import DaemonMCPBackend, MCPStdioHandler
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager, SCHEMA_VERSION, _migrate_to_v2, _migrate_to_v3
from llm_memory.core.modules import apply_module_action, list_memory_modules
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


class TestV12AuthorityConflictsAndModules(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.db_path = self.tmp_path / "memory.sqlite3"
        self.store = MemoryStore(DatabaseManager(self.db_path))
        self.rels = RelationsService(self.store)
        self.ret = AdaptiveRetriever(self.store, relations=self.rels)

    def tearDown(self) -> None:
        self.ret.close()
        self._tmp.cleanup()

    def test_lossless_v3_to_v4_migration(self) -> None:
        legacy_db = self.tmp_path / "legacy_v3.sqlite3"
        conn = sqlite3.connect(str(legacy_db))
        conn.row_factory = sqlite3.Row
        _migrate_to_v2(conn)
        _migrate_to_v3(conn)
        conn.execute("INSERT OR REPLACE INTO library_meta(key, value) VALUES('schema_version', '3')")
        conn.execute(
            "INSERT INTO memories(scope, kind, content, search_terms, topic, source_client, machine, "
            "session_ref, content_sha256, version, status, suppressed, suppressed_revision, pinned, importance, "
            "updated_rev, created_at, updated_at) "
            "VALUES('personal', 'episode', 'legacy v3 fact', '[]', 'ops', 'cli', 'local', '', 'abc', "
            "1, 'active', 0, 0, 1, 1.5, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
        conn.close()

        upgraded = MemoryStore(DatabaseManager(legacy_db))
        self.assertEqual(upgraded.meta()["schema_version"], SCHEMA_VERSION)
        items = upgraded.list_memories(scope="personal")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_authority"], "agent_inferred")
        self.assertTrue(items[0]["pinned"])

    def test_abc_truth_conflict_authority_supersedes_and_conflict_mmr_protection(self) -> None:
        """Exact user scenario:
        - Day 1: Agent observes code -> billing discount logic is A (code_observed)
        - Day 2: Human confirms via chat -> billing discount logic is B (human_verified), supersedes A
        - Day 3: Agent reads spec doc -> billing discount logic is C (doc_extracted), contradicts B
        - Distractors fill the pool so MMR would normally collapse B & C under limit=3!
        """
        now = time.time()
        day1 = now - 3 * 86400.0
        day2 = now - 2 * 86400.0

        m_a = self.store.add_memory(
            "Billing settlement discount rule in checkout.py is formula A (flat 5 percent).",
            scope="project:acme",
            topic="billing",
            source_client="cursor",
            source_authority="code_observed",
            valid_from=day1,
            search_terms=["billing discount", "settlement rule"],
        )
        m_b = self.store.add_memory(
            "Billing settlement discount rule confirmed by owner is formula B (tiered 10 percent).",
            scope="project:acme",
            topic="billing",
            source_client="manual",
            source_authority="human_verified",
            valid_from=day2,
            search_terms=["billing discount", "settlement rule"],
        )
        m_c = self.store.add_memory(
            "Billing settlement discount rule written in spec.md is formula C (coupon stacked).",
            scope="project:acme",
            topic="billing",
            source_client="claude-code",
            source_authority="doc_extracted",
            valid_from=now - 3600.0,
            search_terms=["billing discount", "settlement rule"],
        )
        # Add distractors on same topic so MMR candidate pool > limit=3
        for idx in range(3):
            self.store.add_memory(
                f"Billing settlement invoice export audit step {idx} uses CSV UTF-8 encoding.",
                scope="project:acme",
                topic="billing",
                source_authority="agent_inferred",
                search_terms=["billing"],
            )

        # Day 2 supersedes Day 1; Day 3 contradicts Day 2
        self.rels.add_relation(m_b["id"], m_a["id"], "supersedes", confirmed=True)
        self.rels.add_relation(m_c["id"], m_b["id"], "contradicts", confirmed=True)

        # 1. Default recall at Day 4 (tight limit=3 with MMR ON):
        #    - A is automatically folded out because active B supersedes A
        #    - B (human_verified) ranks #1 above C (doc_extracted)
        #    - C survives MMR duplicate suppression because C --contradicts--> B
        #    - Both B and C carry explicit contradiction_hints & [CONFLICT] in recall packet!
        res = self.ret.search(
            "billing settlement discount rule",
            scope="project:acme",
            limit=3,
            mmr=True,
            mmr_lambda=0.65,
        )
        ids = [r["id"] for r in res["results"]]
        self.assertNotIn(m_a["id"], ids, "Superseded memory A must be folded out by default")
        self.assertEqual(ids[0], m_b["id"], "human_verified B must outrank doc_extracted C")
        self.assertIn(m_c["id"], ids, "Conflicting memory C must survive MMR to surface conflict to LLM")
        self.assertEqual(res["superseded_filtered"], 1)

        by_id = {r["id"]: r for r in res["results"]}
        self.assertIn(m_c["id"], by_id[m_b["id"]].get("contradiction_hints") or [])
        self.assertIn(m_b["id"], by_id[m_c["id"]].get("contradiction_hints") or [])

        # Recall packet must expose auth= and [CONFLICT with=...]
        pkt = self.ret.build_recall_packet("billing settlement discount rule", scope="project:acme", limit=3)
        self.assertIn("auth=human_verified", pkt["dynamic_packet"])
        self.assertIn("auth=doc_extracted", pkt["dynamic_packet"])
        self.assertIn("[CONFLICT with=", pkt["dynamic_packet"])
        self.assertNotIn("formula A", pkt["dynamic_packet"])

        # 2. Bi-temporal safety: querying as_of Day 1 (before B was valid) STILL recovers A!
        hist = self.ret.search(
            "billing settlement discount rule",
            scope="project:acme",
            limit=5,
            as_of=day1 + 3600.0,
        )
        hist_ids = [r["id"] for r in hist["results"]]
        self.assertIn(m_a["id"], hist_ids, "Bi-temporal as_of before B must still return A")
        self.assertNotIn(m_b["id"], hist_ids)

        # 3. Explicit include_superseded=True exposes A for audit
        audit = self.ret.search(
            "billing settlement discount rule",
            scope="project:acme",
            limit=10,
            mmr=False,
            include_superseded=True,
        )
        self.assertIn(m_a["id"], [r["id"] for r in audit["results"]])

    def test_authority_ranking_even_without_explicit_edges(self) -> None:
        """Even if nobody linked A/B/C yet, human_verified > code_observed > doc_extracted > agent_inferred."""
        txt = "Payment retry backoff window policy for checkout API"
        m_inf = self.store.add_memory(f"{txt} is 5s.", scope="project:pay", source_authority="agent_inferred")
        m_doc = self.store.add_memory(f"{txt} is 10s.", scope="project:pay", source_authority="doc_extracted")
        m_code = self.store.add_memory(f"{txt} is 15s.", scope="project:pay", source_authority="code_observed")
        m_hum = self.store.add_memory(f"{txt} is 30s.", scope="project:pay", source_authority="human_verified")

        res = self.ret.search(txt, scope="project:pay", limit=4, mmr=False)
        ordered = [r["id"] for r in res["results"]]
        self.assertEqual(ordered, [m_hum["id"], m_code["id"], m_doc["id"], m_inf["id"]])

    def test_modular_memory_packs_unmount_remount_archive_and_core_protection(self) -> None:
        """Finished client project/topic can be modularly unmounted, archived, or forgotten
        without ever touching Core (`personal`) memories."""
        core_m = self.store.add_memory(
            "Core personal habit: always run pytest before pushing code.",
            scope="personal",
            kind="user_profile",
            source_authority="human_verified",
            pinned=True,
        )
        client_m = self.store.add_memory(
            "Client Alpha special deployment uses legacy nginx-1.18 proxy port 9091.",
            scope="project:client-alpha",
            topic="alpha-migration",
            pinned=True,
        )

        # Before unmount: both core and client-alpha are recalled in project:client-alpha
        pkt1 = self.ret.build_recall_packet("nginx proxy port pytest", scope="project:client-alpha", limit=5, max_guaranteed=2)
        ids1 = [it["id"] for it in pkt1["items"]]
        self.assertIn(client_m["id"], ids1)
        self.assertIn(core_m["id"], ids1)

        # 1. Modular Unmount of finished project:client-alpha (zero data deleted!)
        u_res = apply_module_action(self.store, action="unmount", scope="project:client-alpha", reason="client done")
        self.assertFalse(u_res["mounted"])

        # Immediately excluded from BOTH dynamic search AND pinned guaranteed slots; Core still works!
        pkt2 = self.ret.build_recall_packet("nginx proxy port pytest", scope="project:client-alpha", limit=5, max_guaranteed=2)
        ids2 = [it["id"] for it in pkt2["items"]]
        self.assertNotIn(client_m["id"], ids2)
        self.assertIn(core_m["id"], ids2)

        mods = list_memory_modules(self.store)
        self.assertEqual(mods["core"]["name"], "personal")
        self.assertTrue(mods["core"]["mounted"])
        alpha_mod = [s for s in mods["scopes"] if s["name"] == "project:client-alpha"][0]
        self.assertFalse(alpha_mod["mounted"])
        self.assertEqual(alpha_mod["active"], 1)

        # 2. One-click Remount brings client-alpha back instantly
        apply_module_action(self.store, action="remount", scope="project:client-alpha")
        pkt3 = self.ret.build_recall_packet("nginx proxy port", scope="project:client-alpha", limit=5, max_guaranteed=2)
        self.assertIn(client_m["id"], [it["id"] for it in pkt3["items"]])

        # 3. Topic-level unmount works independently too
        apply_module_action(self.store, action="unmount", topic="alpha-migration")
        s_after_topic = self.ret.search("nginx proxy port", scope="project:client-alpha", limit=5)
        self.assertNotIn(client_m["id"], [r["id"] for r in s_after_topic["results"]])
        apply_module_action(self.store, action="remount", topic="alpha-migration")

        # 4. Core protection guardrail: batch forget on whole `personal` scope MUST fail closed
        with self.assertRaises(ValueError):
            apply_module_action(self.store, action="forget", scope="personal")

        # 5. Batch permanent forget on finished client project succeeds with tombstones; core untouched
        f_res = apply_module_action(self.store, action="forget", scope="project:client-alpha", reason="contract ended")
        self.assertEqual(f_res["affected"], 1)
        self.assertEqual(self.store.get_memory(core_m["id"])["status"], "active")
        self.assertEqual(self.store.get_memory(client_m["id"])["status"], "forgotten")

    def test_http_and_mcp_parity_for_authority_pin_and_modules(self) -> None:
        tm = TokenManager(self.store)
        admin_tok = tm.issue_token(role="admin", client_name="admin-test")["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        port = int(srv.server_address[1])
        th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        th.start()
        try:
            origin = f"http://127.0.0.1:{port}"
            backend = DaemonMCPBackend(origin, admin_tok)
            handler = MCPStdioHandler(backend)

            # tools/list should expose 20 tools including memory_pin, memory_module, memory_reclassify & memory_batch
            tlist = handler.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            tool_names = [t["name"] for t in tlist["result"]["tools"]]
            self.assertEqual(len(tool_names), 20)
            self.assertIn("memory_pin", tool_names)
            self.assertIn("memory_module", tool_names)

            # Add via MCP with explicit source_authority
            r_add = handler.handle({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {
                    "name": "memory_add",
                    "arguments": {
                        "content": "Client Beta uses Redis DB 7 for session locks.",
                        "scope": "project:client-beta",
                        "topic": "beta-ops",
                        "source_authority": "human_verified",
                    },
                },
            })
            mem_data = r_add["result"]["structuredContent"]
            self.assertEqual(mem_data["source_authority"], "human_verified")

            # Pin via MCP
            r_pin = handler.handle({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "memory_pin", "arguments": {"memory_id": mem_data["id"], "pinned": True, "importance": 2.0}},
            })
            self.assertTrue(r_pin["result"]["structuredContent"]["pinned"])

            # Verify HTTP /v1/memories filters by source_authority & pinned
            http = MemoryHttpClient(origin, admin_tok)
            listed = http.request("GET", "/v1/memories?scope=*&source_authority=human_verified&pinned=true")
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["items"][0]["id"], mem_data["id"])

            # Verify hook-inject renders auth=human_verified
            from llm_memory.clients.cli import _run_cli

            buf = io.StringIO()
            with patch.dict("os.environ", {"LLM_MEMORY_TOKEN": admin_tok}, clear=False), patch("sys.stdout", buf):
                rc = _run_cli([
                    "hook-inject", "--origin", origin, "--format", "text",
                    "--prompt", "Redis session locks", "--cwd", "/tmp/client-beta",
                ])
            self.assertEqual(rc, 0)
            self.assertIn("auth=human_verified", buf.getvalue())

            # Unmount project:client-beta via MCP memory_module -> hook-inject returns empty for client-beta
            r_unm = handler.handle({
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "memory_module", "arguments": {"action": "unmount", "scope": "project:client-beta"}},
            })
            self.assertFalse(r_unm["result"]["structuredContent"]["mounted"])

            buf2 = io.StringIO()
            with patch.dict("os.environ", {"LLM_MEMORY_TOKEN": admin_tok}, clear=False), patch("sys.stdout", buf2):
                rc2 = _run_cli([
                    "hook-inject", "--origin", origin, "--format", "text",
                    "--prompt", "Redis session locks", "--cwd", "/tmp/client-beta",
                ])
            self.assertEqual(rc2, 0)
            self.assertNotIn("Redis DB 7", buf2.getvalue())

            http.close()
            backend.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
