"""Tests for the WorkBuddy session extractor (v2 PR)."""

import unittest
from pathlib import Path

from llm_memory.core.session_extractors import extract_workbuddy


FIXTURE = Path(__file__).parent / "fixtures" / "workbuddy_sample.jsonl"


class WorkBuddyExtractorTest(unittest.TestCase):
    def test_extracts_user_turns_only(self):
        title, workspace, msgs = extract_workbuddy(FIXTURE)
        self.assertEqual(len(msgs), 2)
        self.assertIn("2.3", msgs[0])
        self.assertIn("研究报告文体", msgs[1])
        self.assertNotIn("好的，我先读取大纲", " ".join(msgs))

    def test_workspace_from_cwd(self):
        _, workspace, _ = extract_workbuddy(FIXTURE)
        self.assertEqual(workspace, "Cruis ship project Library")

    def test_max_msgs_cap(self):
        _, _, msgs = extract_workbuddy(FIXTURE, max_msgs=1)
        self.assertEqual(len(msgs), 1)

    def test_title_fallback(self):
        title, _, _ = extract_workbuddy(FIXTURE)
        self.assertTrue(title)


if __name__ == "__main__":
    unittest.main()
