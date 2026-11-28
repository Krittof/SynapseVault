"""M4 Tests: Cross-platform session scanners (Cursor JSONL & SQLite, custom roots, generic JSON/MD),
Incremental Read-Only Auto-Watcher, and OpenAI-compatible Cloud/Local LLM Auto-Curator."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from llm_memory.clients.http_client import MemoryHttpClient
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager
from llm_memory.core.inbox import InboxService
from llm_memory.core.session_scanner import discover_local_sessions, import_selected_sessions
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


class _MockChatLLMServer:
    def __init__(self) -> None:
        self.calls = 0
        outer = self

        class _H(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                return

            def do_POST(self) -> None:
                outer.calls += 1
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                msgs = body.get("messages") or []
                user_msg = msgs[-1].get("content", "") if msgs else ""
                if "Reply with only OK" in user_msg:
                    reply = "OK"
                else:
                    parsed_in = json.loads(user_msg)
                    ev_ids = [e["id"] for e in parsed_in.get("inbox_events") or []]
                    reply = json.dumps(
                        {
                            "memories": [
                                {
                                    "content": "用户项目后端统一使用 PostgreSQL 16 并开启严格类型检查",
                                    "kind": "episode",
                                    "topic": "backend-stack",
                                    "search_terms": ["PostgreSQL 16", "postgres", "数据库", "strict typing"],
                                }
                            ],
                            "skip_inbox_ids": ev_ids[1:] if len(ev_ids) > 1 else [],
                        },
                        ensure_ascii=False,
                    )
                resp = json.dumps({"choices": [{"message": {"role": "assistant", "content": reply}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp)))
                self.end_headers()
                self.wfile.write(resp)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/v1"
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def close(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()


class TestM4AutomationAndScanners(unittest.TestCase):
    def test_cursor_jsonl_and_vscdb_and_generic_custom_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) Cursor agent-transcripts/*.jsonl
            cur_home = root / "cursor_home"
            tr_dir = cur_home / "projects" / "d-myapp" / "agent-transcripts" / "11111111-2222"
            tr_dir.mkdir(parents=True)
            (tr_dir / "11111111-2222.jsonl").write_text(
                json.dumps({
                    "role": "user",
                    "message": {
                        "content": [{"type": "text", "text": "<timestamp>2026-11-28</timestamp>\n<user_query>\n帮我把支付服务迁移到 PostgreSQL 16\n</user_query>"}]
                    },
                }) + "\n",
                encoding="utf-8",
            )
            # Subagent jsonl must be ignored
            sub_dir = tr_dir / "subagents"
            sub_dir.mkdir()
            (sub_dir / "sub1.jsonl").write_text(json.dumps({"role": "user", "content": "subagent internal"}) + "\n", encoding="utf-8")

            # 2) Cursor globalStorage/state.vscdb (read-only SQLite fallback)
            cur_vsc = root / "cursor_vsc_only"
            gs = cur_vsc / "globalStorage"
            gs.mkdir(parents=True)
            vscdb = gs / "state.vscdb"
            conn = sqlite3.connect(str(vscdb))
            conn.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value TEXT)")
            conn.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                ("composerData:cid-99", json.dumps({"composerId": "cid-99", "name": "修复登录超时", "lastUpdatedAt": 1795800000000})),
            )
            conn.execute(
                "INSERT INTO cursorDiskKV VALUES (?, ?)",
                ("bubbleId:cid-99:b1", json.dumps({"type": 1, "text": "登录接口超时阈值改成 10 秒"})),
            )
            conn.commit()
            conn.close()

            # 3) Custom Windsurf/Markdown + JSON folder
            custom_dir = root / "windsurf_logs"
            custom_dir.mkdir()
            (custom_dir / "notes.md").write_text("## User\n前端全部使用暗色主题\n## Assistant\n收到\n", encoding="utf-8")
            (custom_dir / "chat.json").write_text(
                json.dumps({"title": "构建约定", "cwd": "/repo/portal", "messages": [{"role": "user", "content": "CI 默认跑单元测试"}]}),
                encoding="utf-8",
            )

            # Verify Cursor JSONL + SQLite + Custom via extra_roots
            old_cur = os.environ.get("CURSOR_HOME")
            os.environ["CURSOR_HOME"] = str(cur_home)
            try:
                cur_sessions = discover_local_sessions(
                    agent_filter="cursor",
                    extra_roots=[{"agent": "cursor", "path": str(cur_vsc)}],
                    limit=20,
                )
                titles = [s["title"] for s in cur_sessions]
                self.assertTrue(any("PostgreSQL 16" in t for t in titles), titles)
                self.assertTrue(any("修复登录超时" in t for t in titles), titles)
                self.assertFalse(any("subagent internal" in t for t in titles), titles)

                ws_sessions = discover_local_sessions(
                    agent_filter="windsurf",
                    extra_roots=[{"agent": "windsurf", "path": str(custom_dir)}],
                    limit=20,
                )
                self.assertEqual(len(ws_sessions), 2)
                ws_titles = [s["title"] for s in ws_sessions]
                self.assertIn("构建约定", ws_titles)
                self.assertTrue(any("暗色主题" in t for t in ws_titles))
            finally:
                if old_cur is None:
                    os.environ.pop("CURSOR_HOME", None)
                else:
                    os.environ["CURSOR_HOME"] = old_cur

    def test_incremental_watch_and_cloud_llm_auto_curate_api(self) -> None:
        mock_llm = _MockChatLLMServer()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                custom_agent_dir = root / "my_agent_logs"
                custom_agent_dir.mkdir()
                log_file = custom_agent_dir / "session1.jsonl"
                log_file.write_text(
                    "\n".join([
                        json.dumps({"role": "user", "cwd": "/work/backend", "text": "我们后端统一采用 PostgreSQL 16 和严格类型检查"}),
                        json.dumps({"role": "user", "cwd": "/work/backend", "text": "好的谢谢"}),
                    ]) + "\n",
                    encoding="utf-8",
                )

                store = MemoryStore(DatabaseManager(root / "memory.sqlite3"))
                admin_tok = TokenManager(store).issue_token(role="admin", client_name="admin")["token"]
                srv = MemoryDaemonServer(("127.0.0.1", 0), store)
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    cli = MemoryHttpClient(f"http://127.0.0.1:{srv.server_address[1]}", token=admin_tok)

                    # Configure extra_scan_roots + LLM API key (never echoed!)
                    secret_key = "test-curator-secret-556677"
                    cfg = cli.request(
                        "PUT",
                        "/v1/config/automation",
                        {
                            "auto_watch_enabled": False,
                            "watch_agents": ["windsurf"],
                            "extra_scan_roots": [{"agent": "windsurf", "path": str(custom_agent_dir)}],
                            "llm_curate_enabled": False,
                            "llm_url": mock_llm.url,
                            "llm_model": "mock-curator-v1",
                            "llm_api_key": secret_key,
                        },
                    )
                    self.assertTrue(cfg["has_llm_api_key"])
                    self.assertNotIn(secret_key, json.dumps(cfg))
                    self.assertFalse(cfg["worker_running"])  # zero background thread when both OFF

                    # Discover exposes detected_roots + extra_scan_roots
                    disc = cli.request("GET", "/v1/sessions/discover?agent=windsurf")
                    self.assertEqual(len(disc["sessions"]), 1)
                    self.assertEqual(len(disc["extra_scan_roots"]), 1)

                    # Test LLM connectivity
                    probe = cli.request("POST", "/v1/config/automation/test-llm", {})
                    self.assertTrue(probe["reachable"])
                    self.assertEqual(probe["reply_preview"], "OK")

                    # Incremental watch #1 -> enqueues 2 turns
                    w1 = cli.request("POST", "/v1/config/automation/run-now", {"action": "watch"})["watch"]
                    self.assertEqual(w1["enqueued"], 2)

                    # Incremental watch #2 with no new turns -> enqueues 0
                    w2 = cli.request("POST", "/v1/config/automation/run-now", {"action": "watch"})["watch"]
                    self.assertEqual(w2["enqueued"], 0)

                    # Append 1 new turn -> watch #3 enqueues ONLY +1 turn!
                    with log_file.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps({"role": "user", "cwd": "/work/backend", "text": "记得每天自动备份数据库"}) + "\n")
                    w3 = cli.request("POST", "/v1/config/automation/run-now", {"action": "watch"})["watch"]
                    self.assertEqual(w3["enqueued"], 1)

                    # Run LLM Auto-Curator -> distills inbox into official memory + skips chitchat!
                    cur = cli.request("POST", "/v1/config/automation/run-now", {"action": "curate"})["curate"]
                    self.assertEqual(cur["created_memories"], 1)
                    self.assertGreaterEqual(cur["consolidated"], 1)

                    # Distilled memory is immediately searchable by bilingual search_terms!
                    found = cli.request("POST", "/v1/search", {"query": "strict typing postgres", "scope": "project:backend"})
                    self.assertGreaterEqual(len(found["results"]), 1)
                    self.assertIn("PostgreSQL 16", found["results"][0]["content"])

                    # Real CLI hook-inject test (Claude text format + Cursor JSON format + fail-closed offline)
                    import subprocess, sys
                    env = dict(os.environ)
                    env["LLM_MEMORY_TOKEN"] = admin_tok
                    base_url = f"http://127.0.0.1:{srv.server_address[1]}"
                    r_txt = subprocess.run(
                        [sys.executable, "-m", "llm_memory.clients.cli", "hook-inject", "--origin", base_url, "--format", "text"],
                        input=json.dumps({"prompt": "postgres strict typing", "cwd": "/work/backend"}),
                        capture_output=True, text=True, encoding="utf-8", env=env, timeout=10,
                    )
                    self.assertEqual(r_txt.returncode, 0)
                    self.assertIn("<long_term_memory_context", r_txt.stdout)
                    self.assertIn("PostgreSQL 16", r_txt.stdout)

                    r_cur = subprocess.run(
                        [sys.executable, "-m", "llm_memory.clients.cli", "hook-inject", "--origin", base_url, "--format", "cursor-json"],
                        input=json.dumps({"prompt": "postgres strict typing", "cwd": "/work/backend"}),
                        capture_output=True, text=True, encoding="utf-8", env=env, timeout=10,
                    )
                    self.assertEqual(r_cur.returncode, 0)
                    cur_obj = json.loads(r_cur.stdout)
                    self.assertIn("PostgreSQL 16", cur_obj.get("additionalContext", ""))

                    # Fail-closed when daemon origin is unreachable -> exit 0, never stalls client!
                    r_off = subprocess.run(
                        [sys.executable, "-m", "llm_memory.clients.cli", "hook-inject", "--origin", "http://127.0.0.1:1", "--format", "cursor-json", "--timeout", "0.2"],
                        input=json.dumps({"prompt": "hello"}),
                        capture_output=True, text=True, encoding="utf-8", env=env, timeout=10,
                    )
                    self.assertEqual(r_off.returncode, 0)
                    self.assertEqual(json.loads(r_off.stdout), {})
                finally:
                    srv.shutdown()
                    srv.shutdown_clean()
                    srv.server_close()
        finally:
            mock_llm.close()


if __name__ == "__main__":
    unittest.main()
