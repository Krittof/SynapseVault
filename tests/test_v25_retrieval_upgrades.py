"""Regression tests for SynapseVault v2.5.0 retrieval upgrades:
- Temporal query intent & recency-decay bypass (`temporal_ops.py`, `rerank.py`)
- Speaker attribution, subject anchors & calibrated abstention (`lexical_norm.py`, `fidelity_gate.py`)
- Session diversity cap & optional local Cross-Encoder reranking (`rerank.py`, `retrieval.py`)
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from llm_memory.core.db import DatabaseManager
from llm_memory.core.fidelity_gate import apply_recall_packet_fidelity_gate
from llm_memory.core.lexical_norm import extract_all_subject_anchors, extract_dialogue_speaker
from llm_memory.core.rerank import apply_session_diversity, compute_temporal_multiplier
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore
from llm_memory.core.temporal_ops import parse_query_temporal_intent


class _StubCrossReranker:
    def rerank(self, query: str, docs: list[str], *, timeout_s: float = 0.85) -> list[float]:
        return [0.91 if "postgres" in d.lower() else 0.12 for d in docs]


class TestV25RetrievalUpgrades(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.db = DatabaseManager(Path(self._td.name) / "v25.sqlite3")
        self.store = MemoryStore(self.db)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_temporal_intent_and_decay_bypass(self) -> None:
        ti = parse_query_temporal_intent("When did we migrate the database in 2023?")
        self.assertEqual(ti["intent"], "range")
        self.assertTrue(ti["disable_recency_decay"])
        self.assertIsNotNone(ti["valid_from_us"])

        old_row = {"importance": 1.0, "hit_count": 0, "kind": "episode", "pinned": False, "event_time": 1_500_000_000.0}
        now_ep = datetime(2026, 12, 14, tzinfo=timezone.utc).timestamp()
        self.assertGreater(
            compute_temporal_multiplier(old_row, now_ep, disable_decay=True),
            compute_temporal_multiplier(old_row, now_ep, disable_decay=False),
        )

    def test_session_diversity_and_calibrated_abstention(self) -> None:
        items = [{"id": 1, "topic": "D1:1"}, {"id": 2, "topic": "D1:2"}, {"id": 3, "topic": "D1:3"}, {"id": 4, "topic": "D2:1"}]
        div = apply_session_diversity(items, 3, max_per_session=2)
        self.assertEqual([x["id"] for x in div], [1, 2, 4])

        self.assertEqual(extract_dialogue_speaker("[8 May, 2023] Melanie: Hey Caroline!"), "melanie")
        self.assertIn("caroline", extract_all_subject_anchors("Caroline's summer plans?"))

        pkt_bad = {
            "dynamic_packet": "Melanie: Hey Caroline!",
            "items": [{"id": 1, "content": "[8 May, 2023] Melanie: Hey Caroline! Nice weather.", "rerank_score": 0.40}],
        }
        res = apply_recall_packet_fidelity_gate(
            "What are Caroline's adoption plans?", pkt_bad, strict_subject=True, calibrated_abstention=True
        )
        self.assertEqual(res["abstention_type"], "wrong_subject")
        self.assertEqual(res["dynamic_packet"], "")

    def test_optional_cross_reranker_tier2(self) -> None:
        self.store.add_memory("Redis cache runs on port 6379.", scope="personal", kind="episode", topic="cache")
        self.store.add_memory("Postgres pool uses PgBouncer with max 25 connections.", scope="personal", kind="episode", topic="db")
        ret = AdaptiveRetriever(self.store, cross_reranker=_StubCrossReranker())
        out = ret.search("database connection pool cache", scope="personal", limit=2, mmr=False)
        self.assertEqual(out["tier"], "tier2_hybrid_rerank")
        self.assertIn("Postgres", out["results"][0]["content"])


if __name__ == "__main__":
    unittest.main()
