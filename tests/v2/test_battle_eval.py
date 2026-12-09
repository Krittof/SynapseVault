"""Fast deterministic smoke tests for the SynapseVault Head-to-Head Battle & Scale Benchmark Suite."""

from __future__ import annotations

import unittest

from eval.battle.run_battle import format_markdown_table, run_battle
from eval.battle.scale_bench import run_scale_suite


class TestBattleEvalSuite(unittest.TestCase):
    def test_single_seed_battle_runner_and_core_guarantees(self) -> None:
        summary = run_battle(seeds=[1])
        self.assertEqual(summary["meta"]["seeds"], [1])
        self.assertEqual(summary["meta"]["total_questions"], 60)
        self.assertIn("synapsevault_tier0", summary["agg"])
        self.assertIn("bm25_bigram", summary["agg"])
        self.assertIn("bare_rag_tfidf", summary["agg"])

        sv = summary["agg"]["synapsevault_tier0"]
        bm25 = summary["agg"]["bm25_bigram"]
        self.assertEqual(sv["privacy_leaks_total"], 0)
        self.assertEqual(sv["misled_total"], 0)
        self.assertGreaterEqual(sv["structured_5cat_acc"], 0.90)
        self.assertGreater(sv["acc_mean"], bm25["acc_mean"])

        md = format_markdown_table(summary)
        self.assertIn("SynapseVault Tier 0", md)

    def test_scale_bench_smoke(self) -> None:
        res = run_scale_suite([40])
        self.assertEqual(len(res["points"]), 1)
        pt = res["points"][0]
        self.assertEqual(pt["n_memories"], 40)
        self.assertGreaterEqual(pt["recall_at_5"], 0.95)
        self.assertGreater(pt["writes_per_sec"], 0.0)


if __name__ == "__main__":
    unittest.main()
