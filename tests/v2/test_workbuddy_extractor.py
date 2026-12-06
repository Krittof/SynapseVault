"""Tests for the WorkBuddy session extractor & scanner integration."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from llm_memory.core.db import DatabaseManager
from llm_memory.core.inbox import InboxService
from llm_memory.core.session_extractors import extract_workbuddy, strip_workbuddy_injected
from llm_memory.core.session_scanner import discover_local_sessions, import_selected_sessions
from llm_memory.core.store import MemoryStore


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
        self.assertEqual(workspace, "sample-workspace")

    def test_max_msgs_cap_and_zero(self):
        _, _, msgs = extract_workbuddy(FIXTURE, max_msgs=1)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(extract_workbuddy(FIXTURE, max_msgs=0), ("", "", []))

    def test_title_fallback(self):
        title, _, _ = extract_workbuddy(FIXTURE)
        self.assertTrue(title)

    def test_no_circular_import_either_import_order(self):
        repo_root = str(Path(__file__).resolve().parents[2])
        for stmt in (
            "from llm_memory.core.session_extractors_workbuddy import extract_workbuddy, strip_workbuddy_injected",
            "from llm_memory.core.session_extractors import extract_workbuddy, strip_workbuddy_injected",
        ):
            proc = subprocess.run(
                [sys.executable, "-c", stmt],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"{stmt} failed: {proc.stderr}")

    def test_strips_workbuddy_injected_blocks_and_edge_cases(self):
        # Self-closing, hyphenated non-matching tag, and whitespace in closing tag
        self.assertEqual(strip_workbuddy_injected("<attached_files/>Please fix login"), "Please fix login")
        self.assertEqual(
            strip_workbuddy_injected("<system-reminder-extra>keep</system-reminder-extra> Please fix login"),
            "<system-reminder-extra>keep</system-reminder-extra> Please fix login",
        )
        self.assertEqual(
            strip_workbuddy_injected("<system-reminder>ctx</system-reminder > Please fix login"),
            "Please fix login",
        )

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "injected.jsonl"
            lines = [
                # Header/meta record carrying cwd before any message record
                json.dumps({"type": "summary", "cwd": "D:/work/demo-app"}),
                # Closed system-reminder + attached_files wrapping real prompt
                json.dumps({
                    "type": "message",
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "<system-reminder>internal prompt</system-reminder>\n"
                                "请帮我把接口超时改成 5 秒\n"
                                "<attached_files><file>a.py</file></attached_files>"
                            ),
                        }
                    ],
                }),
                # Pure injected tags -> should be skipped completely
                json.dumps({
                    "type": "message",
                    "role": "user",
                    "content": (
                        "<teammate-message from=\"bot\">ping</teammate-message>"
                        "<task-notification>done</task-notification>"
                        "<monitor-event>ok</monitor-event>"
                        "<panel_tabs>tab1</panel_tabs>"
                        "<user_references>@doc</user_references>"
                        "<message_quote>quoted</message_quote>"
                    ),
                }),
                # Unclosed tag in block 0 must NOT wipe block 1
                json.dumps({
                    "type": "message",
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "保留第一块\n<system-reminder>truncated at eof..."},
                        {"type": "text", "text": "保留第二块真实需求"},
                    ],
                }),
            ]
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")

            title, workspace, msgs = extract_workbuddy(p)
            self.assertEqual(workspace, "demo-app")
            self.assertEqual(len(msgs), 2)
            self.assertEqual(msgs[0], "请帮我把接口超时改成 5 秒")
            self.assertEqual(msgs[1], "保留第一块\n保留第二块真实需求")
            self.assertIn("接口超时", title)

    def test_scanner_discovery_filters_and_incremental_end_to_end_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            wb_home = root / "wb_home"
            proj_dir = wb_home / "projects" / "my-proj"
            proj_dir.mkdir(parents=True)

            # Valid depth-1 session
            valid_file = proj_dir / "11111111-aaaa-bbbb-cccc-000000000001.jsonl"
            valid_file.write_text(
                "\n".join([
                    json.dumps({
                        "type": "message",
                        "role": "user",
                        "cwd": "D://projects//synapse-demo",
                        "content": [{"type": "text", "text": "<system-reminder>ctx</system-reminder>前端统一使用 Vite 6 和 TypeScript 严格模式"}],
                    }),
                    json.dumps({
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "收到，已确认。"}],
                    }),
                ]) + "\n",
                encoding="utf-8",
            )

            # Should be skipped: Subagents/ (case-insensitive), tool-results/, rollback ndjson, depth-2 nested
            sub_dir = proj_dir / "Subagents"
            sub_dir.mkdir()
            (sub_dir / "sub.jsonl").write_text(valid_file.read_text(encoding="utf-8"), encoding="utf-8")

            tr_dir = wb_home / "projects" / "tool-results"
            tr_dir.mkdir()
            (tr_dir / "tr.jsonl").write_text(valid_file.read_text(encoding="utf-8"), encoding="utf-8")

            (proj_dir / "1111.file-rollback.ndjson").write_text("{}\n", encoding="utf-8")

            nested_dir = proj_dir / "nested"
            nested_dir.mkdir()
            (nested_dir / "deep.jsonl").write_text(valid_file.read_text(encoding="utf-8"), encoding="utf-8")

            # Extra root pointing directly to a projects dir
            extra_proj = root / "extra_projects" / "other-proj"
            extra_proj.mkdir(parents=True)
            extra_file = extra_proj / "22222222-aaaa-bbbb-cccc-000000000002.jsonl"
            extra_file.write_text(
                json.dumps({
                    "type": "message",
                    "role": "user",
                    "cwd": "/repo/extra-app",
                    "content": "后端服务端口固定为 8775",
                }) + "\n",
                encoding="utf-8",
            )

            old_wb = os.environ.get("WORKBUDDY_HOME")
            os.environ["WORKBUDDY_HOME"] = str(wb_home)
            try:
                sessions = discover_local_sessions(
                    agent_filter="workbuddy",
                    extra_roots=[{"agent": "workbuddy", "path": str(root / "extra_projects")}],
                    limit=20,
                )
                self.assertEqual(len(sessions), 2, sessions)
                workspaces = {s["workspace"] for s in sessions}
                self.assertEqual(workspaces, {"synapse-demo", "extra-app"})
                titles = " ".join(s["title"] for s in sessions)
                self.assertNotIn("system-reminder", titles)

                # End-to-end import into SQLite inbox + verify idempotent second import
                store = MemoryStore(DatabaseManager(root / "memory.sqlite3"))
                inbox = InboxService(store)
                keys = [s["key"] for s in sessions]
                res1 = import_selected_sessions(
                    store,
                    inbox,
                    keys,
                    extra_roots=[{"agent": "workbuddy", "path": str(root / "extra_projects")}],
                    incremental=True,
                )
                self.assertEqual(res1["sessions_imported"], 2)
                self.assertEqual(res1["enqueued"], 2)
                self.assertEqual(res1["blocked"], 0)

                # Second incremental import with no new turns -> 0 new enqueued
                res2 = import_selected_sessions(
                    store,
                    inbox,
                    keys,
                    extra_roots=[{"agent": "workbuddy", "path": str(root / "extra_projects")}],
                    incremental=True,
                )
                self.assertEqual(res2["enqueued"], 0)

                # Append a new turn and verify incremental mode imports ONLY the 1 new delta
                with valid_file.open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps({
                            "type": "message",
                            "role": "user",
                            "content": "新增规则：所有接口返回统一 RFC 7807 错误体",
                        }) + "\n"
                    )
                res3 = import_selected_sessions(
                    store,
                    inbox,
                    keys,
                    extra_roots=[{"agent": "workbuddy", "path": str(root / "extra_projects")}],
                    incremental=True,
                )
                self.assertEqual(res3["enqueued"], 1)
                self.assertEqual(res3["duplicates"], 0)
            finally:
                if old_wb is None:
                    os.environ.pop("WORKBUDDY_HOME", None)
                else:
                    os.environ["WORKBUDDY_HOME"] = old_wb


if __name__ == "__main__":
    unittest.main()
