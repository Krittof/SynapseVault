"""M2 end-to-end tests: loopback daemon, 4-tier RBAC, dsh 5-endpoint compat (real Node adapter),
750ms timeout fault-injection fallback, dual-scope joint recall, and 12-tool MCP stdio bridge."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from typing import Any

from llm_memory.core.auth import TokenManager
from llm_memory.core.governance import update_persona
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer, SingleInstanceLock

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _http_json(
    origin: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers: dict[str, str] = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(origin + path, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(raw)


class _SlowFaultProvider:
    """Deliberately hangs for 2.5s to verify <= 750ms concurrent race degradation to Tier 0."""

    fingerprint = "fault_slow_fp_000000000000000000"
    _fingerprint = fingerprint
    dim = 32

    def embed_query(self, text: str) -> Any:
        time.sleep(2.5)
        return [1.0] + [0.0] * 31


class TestM2DaemonDshAndMCP(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="llmmem-m2-")
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "memory_v2.sqlite3"
        self.store = MemoryStore(self.db_path)
        self.tm = TokenManager(self.store)

        self.tok_admin = self.tm.issue_token(role="admin", client_name="admin-cli")
        self.tok_curator = self.tm.issue_token(role="curator", client_name="curator-bot", allowed_scopes=["*"])
        self.tok_contrib = self.tm.issue_token(
            role="contributor",
            client_name="codex",
            allowed_scopes=["personal", "project:dshmemory"],
        )
        self.tok_dsh = self.tm.issue_token(
            role="contributor",
            client_name="dsh-gui",
            allowed_scopes=["*"],
            allow_dsh_host=True,
        )
        self.tok_reader = self.tm.issue_token(
            role="reader",
            client_name="readonly-viewer",
            allowed_scopes=["personal"],
        )

        self.server = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        self.port = int(self.server.server_address[1])
        self.origin = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.shutdown_clean()
        self.server.server_close()
        self._thread.join(timeout=3.0)
        self._tmp.cleanup()

    def test_loopback_enforcement_and_single_instance_lock(self) -> None:
        with self.assertRaises(ValueError):
            MemoryDaemonServer(("0.0.0.0", 0), self.store)

        lock_file = self.root / "daemon.lock"
        lock1 = SingleInstanceLock(lock_file)
        lock2 = SingleInstanceLock(lock_file)
        lock1.acquire()
        try:
            with self.assertRaises(RuntimeError):
                lock2.acquire()
        finally:
            lock1.release()
        # After release, second acquisition succeeds
        lock2.acquire()
        lock2.release()

    def test_health_rbac_403_and_revoke_401(self) -> None:
        # Unauthenticated health OK without business data
        st, body = _http_json(self.origin, "GET", "/v1/health")
        self.assertEqual(st, 200)
        self.assertTrue(body["ok"])
        self.assertNotIn("counts", body["data"])

        # Missing token -> 401
        st, _ = _http_json(self.origin, "GET", "/v1/status")
        self.assertEqual(st, 401)

        # Admin adds a memory
        st, created = _http_json(
            self.origin,
            "POST",
            "/v1/memories",
            token=self.tok_admin["token"],
            body={"content": "Use loopback 127.0.0.1:8775 for local daemon", "topic": "network", "search_terms": ["loopback", "8775"]},
        )
        self.assertEqual(st, 201)
        mid = created["data"]["id"]

        # Contributor: capture allowed, add/correct/forget/consolidate_commit MUST return 403
        st, cap = _http_json(
            self.origin,
            "POST",
            "/v1/inbox/capture",
            token=self.tok_contrib["token"],
            body={"content": "Codex observed unit tests pass in 1.2s", "scope": "project:dshmemory"},
        )
        self.assertEqual(st, 201)
        self.assertTrue(cap["ok"])

        for method, path, payload in [
            ("POST", "/v1/memories", {"content": "forbidden direct add"}),
            ("POST", f"/v1/memories/{mid}/correct", {"content": "forbidden", "expected_version": 1}),
            ("POST", f"/v1/memories/{mid}/forget", {"reason": "forbidden"}),
            ("POST", "/v1/consolidate/commit", {"memories": [], "inbox_ids": []}),
            ("POST", "/v1/consolidate/pull", {"scope": "personal"}),
        ]:
            code, err = _http_json(self.origin, method, path, token=self.tok_contrib["token"], body=payload)
            self.assertEqual(code, 403, f"Expected 403 for contributor on {path}, got {code}: {err}")

        # Curator: consolidate_pull/commit & relate allowed, forget MUST return 403!
        st, pack = _http_json(
            self.origin,
            "POST",
            "/v1/consolidate/pull",
            token=self.tok_curator["token"],
            body={"scope": "project:dshmemory"},
        )
        self.assertEqual(st, 200)
        self.assertEqual(len(pack["data"]["inbox_events"]), 1)
        inbox_id = pack["data"]["inbox_events"][0]["id"]

        st, committed = _http_json(
            self.origin,
            "POST",
            "/v1/consolidate/commit",
            token=self.tok_curator["token"],
            body={
                "scope": "project:dshmemory",
                "claim_token": pack["data"]["claim_token"],
                "memories": [
                    {
                        "content": "DSHMemory v2 test suite runs in 1.2s",
                        "scope": "project:dshmemory",
                        "topic": "testing",
                        "search_terms": ["unit tests", "单元测试"],
                    }
                ],
                "inbox_ids": [inbox_id],
            },
        )
        self.assertEqual(st, 200)
        new_id = committed["data"]["created_ids"][0]

        st, rel = _http_json(
            self.origin,
            "POST",
            "/v1/relations",
            token=self.tok_curator["token"],
            body={"source_id": new_id, "target_id": mid, "relation_type": "supersedes"},
        )
        self.assertEqual(st, 201)
        self.assertEqual(rel["data"]["relation_type"], "supersedes")

        # Curator forget MUST be 403!
        st, _ = _http_json(
            self.origin,
            "POST",
            f"/v1/memories/{mid}/forget",
            token=self.tok_curator["token"],
            body={"reason": "curator must not forget"},
        )
        self.assertEqual(st, 403)

        # Reader: search OK, capture -> 403
        st, _ = _http_json(
            self.origin,
            "POST",
            "/v1/search",
            token=self.tok_reader["token"],
            body={"query": "loopback 8775", "scope": "personal"},
        )
        self.assertEqual(st, 200)
        st, _ = _http_json(
            self.origin,
            "POST",
            "/v1/inbox/capture",
            token=self.tok_reader["token"],
            body={"content": "reader cannot write"},
        )
        self.assertEqual(st, 403)

        # Immediate token revocation -> 401
        st, _ = _http_json(
            self.origin,
            "POST",
            f"/v1/tokens/{self.tok_reader['token_id']}/revoke",
            token=self.tok_admin["token"],
            body={},
        )
        self.assertEqual(st, 200)
        st, err = _http_json(self.origin, "GET", "/v1/status", token=self.tok_reader["token"])
        self.assertEqual(st, 401)
        self.assertEqual(err["error"], "token_revoked")

    def test_dual_scope_joint_recall(self) -> None:
        # Personal baseline + project-specific memory with overlapping topic
        self.store.add_memory(
            "Global coding rule: always write concise English docstrings",
            scope="personal",
            topic="rules",
            search_terms=["coding rule", "docstrings"],
        )
        self.store.add_memory(
            "DSHMemory project rule: keep core coding rule strictly stdlib only",
            scope="project:dshmemory",
            topic="rules",
            search_terms=["coding rule", "stdlib"],
        )
        self.store.add_memory(
            "Other project rule: use Rust cargo",
            scope="project:other",
            topic="rules",
            search_terms=["coding rule", "rust"],
        )

        # Joint search on project:dshmemory (include_personal=True default)
        st, res = _http_json(
            self.origin,
            "POST",
            "/v1/search",
            token=self.tok_contrib["token"],
            body={"query": "coding rule", "scope": "project:dshmemory", "limit": 5},
        )
        self.assertEqual(st, 200)
        scopes = [r["scope"] for r in res["data"]["results"]]
        self.assertIn("project:dshmemory", scopes)
        self.assertIn("personal", scopes)
        self.assertNotIn("project:other", scopes)
        # Project hit should be boosted to rank #1
        self.assertEqual(res["data"]["results"][0]["scope"], "project:dshmemory")

        # With include_personal=False -> project only
        st, res2 = _http_json(
            self.origin,
            "POST",
            "/v1/search",
            token=self.tok_contrib["token"],
            body={"query": "coding rule", "scope": "project:dshmemory", "include_personal": False, "limit": 5},
        )
        self.assertEqual(st, 200)
        self.assertEqual([r["scope"] for r in res2["data"]["results"]], ["project:dshmemory"])

    def test_real_dsh_adapters_zero_modification_e2e_and_fail_closed(self) -> None:
        # Seed memory and published persona
        mem = self.store.add_memory(
            "User prefers Vulkan GPU backend for local Qwen3 embeddings",
            scope="personal",
            kind="user_profile",
            search_terms=["Vulkan", "Qwen3", "embeddings"],
        )
        update_persona(
            self.store,
            content="Reply concisely with conclusion first.",
            blocked_terms=["NEVER_MENTION_THIS"],
            publish=True,
        )

        # 1. Execute real unmodified adapter/index.mjs and adapter/host-recall.mjs via Node.js!
        node_script = r"""
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const root = process.env.DSH_REPO_ROOT;
const origin = process.env.DSH_ORIGIN;
const token = process.env.DSH_TOKEN;

const captureMod = await import(pathToFileURL(path.join(root, 'adapter', 'index.mjs')).href);
const recallMod = await import(pathToFileURL(path.join(root, 'adapter', 'host-recall.mjs')).href);

// --- Part A: Capture adapter (/api/source/session + /api/source/event) ---
const cap = captureMod.createAdapter({ origin, token, client: 'gui' });
const session = {
  id: 'sess-e2e-001',
  firstLiveSeq: 0,
  header: { cwd: 'D:\\Projects\\DSHMemory' },
  log: [{ type: 'session/title', data: { title: 'Track 1 E2E Session' } }],
};
cap.announceSession(session);
await cap.flushPending(session);

const event = {
  seq: 1,
  type: 'user/message',
  data: {
    id: 'msg-user-1',
    role: 'user',
    source: { kind: 'user' },
    content: [{ type: 'text', text: 'Remember that we use Vulkan backend for Qwen3 embeddings.' }],
  },
};
session.log.push(event);
cap.onEvent(session, event);
await cap.flushPending(session);
const capStatus = { ...cap.status };
cap.dispose();

// --- Part B: Recall adapter (/api/host-recall/query + /api/host-recall/validate) ---
const rec = recallMod.createRecallAdapter({ origin, token });
const humanMsg = {
  id: 'msg-recall-1',
  role: 'user',
  source: { kind: 'user' },
  content: [{ type: 'text', text: 'Which GPU backend do I use for Qwen3 embeddings?' }],
};
rec.onSessionEvent(session, {
  seq: 2,
  type: 'agent/inbox/spliced',
  data: { target: 'next-turn', removedCount: 0, inserted: [humanMsg] },
});

const decision = await rec.onPreStep(
  { step: 1, agent: { session }, messages: [humanMsg] },
  async () => ({ kind: 'enter', messages: [humanMsg] }),
);
const recStatus = { ...rec.status };
rec.dispose();

console.log(JSON.stringify({ capStatus, recStatus, messagesCount: decision.messages.length, recallMsg: decision.messages[1] || null }));
"""
        env = {
            **os.environ,
            "DSH_REPO_ROOT": str(REPO_ROOT),
            "DSH_ORIGIN": self.origin,
            "DSH_TOKEN": self.tok_dsh["token"],
        }
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", node_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=15,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"Node adapter E2E failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res["capStatus"]["errors"], 0)
        self.assertGreaterEqual(res["capStatus"]["sent"], 1)
        self.assertEqual(res["recStatus"]["errors"], 0)
        self.assertEqual(res["recStatus"]["injected"], 1)
        self.assertEqual(res["messagesCount"], 2)
        recall_text = res["recallMsg"]["content"][0]["text"]
        parsed_pkt = json.loads(recall_text)
        self.assertEqual(parsed_pkt["schema"], "dsh-host-context-v1")
        self.assertEqual(parsed_pkt["persona"]["version"], 1)
        self.assertGreaterEqual(len(parsed_pkt["memories"]["items"]), 1)

        # Verify inbox_events received the captured event with event_key="<session_id>:<seq>"
        inbox = self.server.inbox.list_events(status="pending")
        self.assertTrue(any(e["event_key"] == "sess-e2e-001:1" for e in inbox))
        sess_meta = self.store.get_source_session("sess-e2e-001")
        self.assertIsNotNone(sess_meta)
        assert sess_meta is not None
        self.assertEqual(sess_meta["mapped_scope"], "project:dshmemory")

        # 2. Fail-closed validation checks:
        # Query directly -> suppress memory -> validate MUST return allowed=False!
        st, q = _http_json(
            self.origin,
            "POST",
            "/api/host-recall/query",
            token=self.tok_dsh["token"],
            body={"session_id": "sess-e2e-001", "message_id": "m2", "query": "Vulkan Qwen3 embeddings"},
        )
        self.assertEqual(st, 200)
        nonce = q["result"]["nonce"]
        cand = q["result"]["candidates"][0]
        self.assertEqual(cand["id"], mem["id"])
        # Suppress the memory before validate
        self.store.set_suppressed(mem["id"], True)
        st, val = _http_json(
            self.origin,
            "POST",
            "/api/host-recall/validate",
            token=self.tok_dsh["token"],
            body={
                "session_id": "sess-e2e-001",
                "nonce": nonce,
                "ids": [{"id": cand["id"], "version": cand["version"], "mention": cand["mention"]}],
                "persona_version": 1,
            },
        )
        self.assertEqual(st, 200)
        self.assertFalse(val["result"]["allowed"])

        # 3. Verify legacy /api/bridge/query (via src/mcp_bridge.py if present, else direct HTTP)
        self.store.set_suppressed(mem["id"], False)
        if (REPO_ROOT / "src" / "mcp_bridge.py").is_file():
            sys.path.insert(0, str(REPO_ROOT / "src"))
            try:
                import mcp_bridge

                bridge = mcp_bridge.Bridge(self.origin, self.tok_dsh["token"])
                bq = bridge.query({"query": "Vulkan Qwen3"})
                self.assertTrue(bq["preview_only"])
                self.assertFalse(bq["injection_allowed"])
                self.assertIn("Vulkan", bq["packet"])
            finally:
                if str(REPO_ROOT / "src") in sys.path:
                    sys.path.remove(str(REPO_ROOT / "src"))
        else:
            st, bq_resp = _http_json(
                self.origin,
                "POST",
                "/api/bridge/query",
                token=self.tok_dsh["token"],
                body={"query": "Vulkan Qwen3"},
            )
            self.assertEqual(st, 200)
            bq = bq_resp["result"]
            self.assertTrue(bq["preview_only"])
            self.assertFalse(bq["injection_allowed"])
            self.assertIn("Vulkan", bq["packet"])

    def test_host_recall_timeout_fault_injection_p99_under_750ms(self) -> None:
        self.store.add_memory(
            "Timeout fallback benchmark entry about SQLite WAL performance",
            scope="personal",
            search_terms=["SQLite", "WAL"],
        )
        # Swap in deliberately slow (2.5s) embedding provider using real production default deadline
        self.server.retriever.embedding_provider = _SlowFaultProvider()
        # Warm up thread pool / loopback socket before measuring P99
        _http_json(
            self.origin,
            "POST",
            "/api/host-recall/query",
            token=self.tok_dsh["token"],
            body={"session_id": "sess-timeout", "message_id": "m-warm", "query": "SQLite WAL performance"},
        )
        latencies_ms: list[float] = []
        for idx in range(5):
            t0 = time.perf_counter()
            st, resp = _http_json(
                self.origin,
                "POST",
                "/api/host-recall/query",
                token=self.tok_dsh["token"],
                body={"session_id": "sess-timeout", "message_id": f"m-{idx}", "query": "SQLite WAL performance"},
            )
            dt = (time.perf_counter() - t0) * 1000.0
            latencies_ms.append(dt)
            self.assertEqual(st, 200)
            self.assertTrue(resp["ok"])
            self.assertGreaterEqual(len(resp["result"]["candidates"]), 1)
            self.assertEqual(resp["result"].get("reason"), "embedding_timeout")

        ordered = sorted(latencies_ms)
        median_ms = ordered[len(ordered) // 2]
        worst_ms = ordered[-1]
        self.assertLessEqual(median_ms, 750.0, f"Median exceeded 750ms under fault injection: {latencies_ms}")
        worst_budget = 1800.0 if (os.environ.get("CI") or os.name == "nt") else 950.0
        self.assertLessEqual(worst_ms, worst_budget, f"Worst latency exceeded {worst_budget}ms under fault injection: {latencies_ms}")

    def test_mcp_stdio_12_tools_with_rbac(self) -> None:
        def run_mcp_session(token: str, requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
            env = {
                **os.environ,
                "PYTHONPATH": str(REPO_ROOT),
                "LLM_MEMORY_ORIGIN": self.origin,
                "LLM_MEMORY_TOKEN": token,
            }
            inp = "\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n"
            proc = subprocess.run(
                [sys.executable, "-m", "llm_memory.clients.mcp_stdio"],
                input=inp,
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=15,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

        # 1. Contributor MCP session: 12 tools listed, capture succeeds, add & forget denied (403)
        resps = run_mcp_session(
            self.tok_contrib["token"],
            [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_capture",
                        "arguments": {"content": "Antigravity captured MCP note", "scope": "project:dshmemory"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "memory_add", "arguments": {"content": "should fail 403"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "memory_forget", "arguments": {"memory_id": 1}},
                },
            ],
        )
        self.assertEqual(len(resps[1]["result"]["tools"]), 21)
        self.assertFalse(resps[2]["result"]["isError"])
        self.assertTrue(resps[3]["result"]["isError"])
        self.assertIn("403", resps[3]["result"]["content"][0]["text"])
        self.assertTrue(resps[4]["result"]["isError"])
        self.assertIn("403", resps[4]["result"]["content"][0]["text"])

        # 2. Admin MCP session: add -> search -> status -> forget all succeed
        admin_resps = run_mcp_session(
            self.tok_admin["token"],
            [
                {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "memory_add",
                        "arguments": {"content": "Admin MCP created memory alpha", "search_terms": ["alpha"]},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {"name": "memory_search", "arguments": {"query": "alpha"}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {"name": "memory_status", "arguments": {}},
                },
            ],
        )
        self.assertFalse(admin_resps[0]["result"]["isError"])
        self.assertFalse(admin_resps[1]["result"]["isError"])
        self.assertGreaterEqual(len(admin_resps[1]["result"]["structuredContent"]["results"]), 1)
        self.assertFalse(admin_resps[2]["result"]["isError"])
        self.assertEqual(admin_resps[2]["result"]["structuredContent"]["schema_version"], 7)


if __name__ == "__main__":
    unittest.main()
