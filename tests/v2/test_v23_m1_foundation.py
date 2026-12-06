"""Tests for SynapseVault v2.3 M1 foundation:
- Composite `reflect_apply` atomic rollback (batch_rollback.py)
- Polarity contradiction fix (`不允许` vs `允许`)
- Fair guaranteed slot allocation + slot borrowing + 2nd guaranteed slot protection
- Single-source Playbook truncation-to-expand cue
- Auto-Curator Top-K historical context retrieval without polluting hit_count
"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from llm_memory.core.authority import assemble_recall_packet_entries, format_recall_line
from llm_memory.core.automation import AutomationManager
from llm_memory.core.batch_ops import BatchRemediationService, record_external_batch
from llm_memory.core.inbox import InboxService
from llm_memory.core.lexical import detect_contradictions
from llm_memory.core.relations import RelationsService
from llm_memory.core.rerank import select_guaranteed_slots
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore


class TestV23M1Foundation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "v23_m1.sqlite3"
        self.store = MemoryStore(self.db_path)
        self.rels = RelationsService(self.store)
        self.inbox = InboxService(self.store, self.rels)
        self.batch = BatchRemediationService(self.store, self.rels)
        self.ret = AdaptiveRetriever(self.store, relations=self.rels)

    def tearDown(self) -> None:
        self.ret.close()
        self._tmp.cleanup()

    def test_reflect_apply_composite_rollback(self) -> None:
        src1 = self.store.add_memory("Old duplicate note A", scope="project:demo", kind="episode", topic="ops")
        src2 = self.store.add_memory("Old duplicate note B", scope="project:demo", kind="episode", topic="ops")
        merged = self.store.add_memory("Merged canonical note AB", scope="project:demo", kind="episode", topic="ops")
        rel1 = self.rels.add_relation(merged["id"], src1["id"], "supersedes")
        rel2 = self.rels.add_relation(merged["id"], src2["id"], "supersedes")
        self.store.set_suppressed(src1["id"], True)
        self.store.set_suppressed(src2["id"], True)

        before_state = {
            "created_memory_ids": [merged["id"]],
            "suppressed_before": [
                {"id": src1["id"], "prev_suppressed": 0},
                {"id": src2["id"], "prev_suppressed": 0},
            ],
            "created_relations": [
                {"relation_id": rel1["id"], "created_new": True, "prev_confirmed": 1},
                {"relation_id": rel2["id"], "created_new": True, "prev_confirmed": 1},
            ],
        }
        record_external_batch(
            self.store,
            batch_id="reflect-test-001",
            action="reflect_apply",
            actor="admin",
            after_ids=[merged["id"]],
            before_state=before_state,
        )
        rb = self.batch.rollback_batch("reflect-test-001", actor="admin")
        self.assertGreaterEqual(rb["reverted"], 5)
        self.assertEqual(int(self.store.get_memory(merged["id"])["suppressed"]), 1)
        self.assertEqual(int(self.store.get_memory(src1["id"])["suppressed"]), 0)
        self.assertEqual(int(self.store.get_memory(src2["id"])["suppressed"]), 0)
        self.assertEqual(self.rels.list_relations(memory_id=merged["id"]), [])

    def test_polarity_contradiction_neg_substring_fix(self) -> None:
        items = [
            {"id": 1, "content": "本项目允许后台自动清理缓存目录"},
            {"id": 2, "content": "本项目不允许后台自动清理缓存目录"},
        ]
        detect_contradictions(items)
        self.assertIn(2, items[0].get("contradiction_hints") or [])
        self.assertIn(1, items[1].get("contradiction_hints") or [])

    def test_fair_guaranteed_slots_and_borrowing(self) -> None:
        rows = [
            {"id": 1, "scope": "personal", "kind": "user_profile", "pinned": True, "importance": 2.0, "updated_at": "2026-12-01"},
            {"id": 2, "scope": "project:alpha", "kind": "episode", "pinned": True, "importance": 1.5, "updated_at": "2026-12-02"},
            {"id": 3, "scope": "project:alpha", "kind": "episode", "pinned": True, "importance": 1.2, "updated_at": "2026-12-03"},
        ]
        # With cap=2 inside project:alpha, both top project-pinned (#2) and top global-pinned (#1) are guaranteed
        picked = select_guaranteed_slots(rows, project_scope="project:alpha", max_guaranteed=2)
        self.assertEqual([r["id"] for r in picked], [2, 1])

        # When project has no pinned rows, global borrows the slot
        picked_borrow = select_guaranteed_slots([rows[0]], project_scope="project:alpha", max_guaranteed=2)
        self.assertEqual([r["id"] for r in picked_borrow], [1])

    def test_second_guaranteed_preserved_and_playbook_expand_hint(self) -> None:
        g1 = {
            "id": 10, "version": 1, "suppressed_revision": 0, "scope": "personal", "kind": "user_profile",
            "topic": "guardrail", "source_authority": "human_verified", "content": "G" * 260,
        }
        g2 = {
            "id": 11, "version": 1, "suppressed_revision": 0, "scope": "project:alpha", "kind": "episode",
            "topic": "contract", "source_authority": "human_verified", "content": "P" * 260,
        }
        long_pb = {
            "id": 12, "version": 1, "suppressed_revision": 0, "scope": "personal", "kind": "episode",
            "topic": "playbook", "source_authority": "human_verified", "content": "Step1 -> Step2 -> " + ("X" * 500),
        }
        line_pb = format_recall_line(long_pb, slot_type="dynamic", max_item_chars=360)
        self.assertIn("topic=playbook", line_pb)
        self.assertIn("memory_get(memory_ids=[12])", line_pb)

        lines, kept, kept_g = assemble_recall_packet_entries(
            [g1, g2], [long_pb], {10: g1, 11: g2, 12: long_pb}, None,
            include_pinned=True, eff_limit=5, eff_chars=900, max_item_chars=360, notice="NOTICE",
        )
        self.assertEqual(len(kept_g), 2)
        self.assertEqual({x["id"] for x in kept_g}, {10, 11})
        self.assertTrue(any(x["id"] == 10 and x["full_len"] == 260 for x in kept))

    def test_auto_curator_topk_context_beyond_15_without_hit_pollution(self) -> None:
        old = self.store.add_memory(
            "PostgreSQL connection pool uses pgbouncer transaction mode on port 6432",
            scope="project:shop", kind="episode", topic="db", search_terms=["pgbouncer", "6432"],
        )
        for i in range(20):
            self.store.add_memory(f"Unrelated frontend CSS tweak number {i}", scope="project:shop", kind="episode", topic="ui")

        mgr = AutomationManager(self.store, self.inbox, retriever=self.ret)
        ctx = mgr._select_curator_context(
            "project:shop", "env:local",
            [{"id": 999, "content": "Adjust pgbouncer port 6432 timeout settings"}],
        )
        ctx_ids = {int(m["id"]) for m in ctx}
        self.assertIn(old["id"], ctx_ids)
        # Verify hit_count was NOT incremented by internal curator lookup
        refreshed = self.store.get_memory(old["id"])
        self.assertEqual(int(refreshed.get("hit_count") or 0), 0)


if __name__ == "__main__":
    unittest.main()
