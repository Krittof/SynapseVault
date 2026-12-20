"""Focused tests for Track 1 selective v4.2 backport (zero Track 2 Pro imports)."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from llm_memory.core.authority import assemble_recall_packet_entries
from llm_memory.core.curation_rules import CURATOR_SYSTEM_PROMPT, is_echo_restatement, sanitize_curated_batch
from llm_memory.core.lexical import is_deictic_low_info_query, is_small_talk
from llm_memory.core.session_extractors_qoder import canonicalize_qoder_client, collect_qoder_files, extract_qoder_turns


class TestV42SelectiveBackport(unittest.TestCase):
    def test_01_lexical_deictic_and_tech_symbols(self) -> None:
        self.assertFalse(is_small_talk("C?"))
        self.assertFalse(is_small_talk("R?"))
        self.assertTrue(is_small_talk("继续"))
        self.assertFalse(is_deictic_low_info_query("继续"))
        self.assertTrue(is_deictic_low_info_query("这些是什么"))
        self.assertTrue(is_deictic_low_info_query("what is this?"))

    def test_02_authority_preserves_guaranteed_and_zero_rerank_score(self) -> None:
        g_row = {
            "id": 1, "version": 1, "suppressed_revision": 0, "scope": "personal",
            "kind": "user_profile", "topic": "safety", "source_authority": "human_verified",
            "content": "Hard rule", "machine": "local", "source_client": "manual",
        }
        d_row = {**g_row, "score": 0.9, "rerank_score": 0.0, "cosine": 0.7, "lexical_score": 1.2, "clause_maxsim": 0.8}
        _, kept, kept_g = assemble_recall_packet_entries(
            [g_row], [d_row], {1: d_row}, None,
            include_pinned=True, eff_limit=5, eff_chars=2400, max_item_chars=400, notice="<n>",
        )
        self.assertEqual(len(kept_g), 1)
        self.assertEqual(kept[0]["slot_type"], "guaranteed")
        self.assertEqual(kept[0]["rerank_score"], 0.0)
        self.assertEqual(kept[0]["cosine"], 0.7)

    def test_03_anti_echo_prompt_and_sanitizer(self) -> None:
        self.assertIn("source_inbox_ids", CURATOR_SYSTEM_PROMPT)
        self.assertTrue(is_echo_restatement("用户要求修复重启丢索引的问题"))
        out = sanitize_curated_batch(
            {
                "memories": [
                    {"content": "用户要求修复缓存", "scope": "personal", "kind": "episode", "topic": "c", "source_inbox_ids": [1]},
                    {"content": "Use single-flight lock on cold miss.", "scope": "personal", "kind": "episode", "topic": "c", "source_inbox_ids": [2]},
                ],
                "relations": [{"source_idx": 0, "target_idx": 1, "relation_type": "related"}],
            },
            current_scope="personal",
            batch_id="b-t1",
        )
        self.assertEqual(len(out["memories"]), 1)
        self.assertEqual(out["memories"][0]["source_inbox_ids"], [2])
        self.assertEqual(out["relations"], [])

    def test_04_qoder_collector_and_streaming_cursor(self) -> None:
        self.assertEqual(canonicalize_qoder_client("qoder-cn"), "qoder")
        with tempfile.TemporaryDirectory(prefix="sv_t1_q_") as tmp:
            root = Path(tmp) / "qoder_home"
            proj = root / "projects" / "demo"
            proj.mkdir(parents=True)
            (proj / "subagents").mkdir()
            (proj / "subagents" / "skip.jsonl").write_text('{"type":"user","content":"no"}\n', encoding="utf-8")
            p = proj / "main.jsonl"
            line1 = json.dumps({"type": "user", "uuid": "u1", "cwd": "/w/demo", "message": {"role": "user", "content": "first"}}) + "\n"
            p.write_bytes(line1.encode("utf-8"))
            self.assertEqual([f.name for f in collect_qoder_files([root])], ["main.jsonl"])
            _t, ws, turns, off, ph, _sid = extract_qoder_turns(p)
            self.assertEqual(ws, "demo")
            self.assertEqual(turns, [("u1", "first")])
            line2 = json.dumps({"type": "user", "uuid": "u2", "message": {"role": "user", "content": "second"}}) + "\n"
            p.write_bytes((line1 + line2).encode("utf-8"))
            _t2, _ws2, turns2, _off2, _ph2, _sid2 = extract_qoder_turns(p, start_offset=off, expected_prefix_hash=ph, expected_hash_len=min(off, 512))
            self.assertEqual(turns2, [("u2", "second")])


if __name__ == "__main__":
    unittest.main()
