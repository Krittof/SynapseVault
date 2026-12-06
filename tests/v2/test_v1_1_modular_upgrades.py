"""v1.1 modular upgrade tests: Layer 0 protocols, v2->v3 migration, MMR diversity reranking,
guaranteed guardrail slots, persisted recall_traces audit, 3-layer progressive disclosure,
bi-temporal `as_of`, gentle temporal decay, hook-inject provenance, and Markdown mirror export."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from typing import Any

from llm_memory.contracts import DiversityReranker, MemoryExporter, RecallTraceStore
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager, SCHEMA_VERSION, _migrate_to_v2
from llm_memory.core.export_md import MarkdownMirrorExporter
from llm_memory.core.progressive import ProgressiveDisclosureService
from llm_memory.core.recall_trace import RecallTraceService
from llm_memory.core.relations import RelationsService
from llm_memory.core.rerank import MMRDiversityReranker, compute_temporal_multiplier
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _http_json(
    origin: str, method: str, path: str, *, token: str, body: dict[str, Any] | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(origin + path, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=10.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8", errors="replace"))


class TestV11ModularUpgrades(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="llmmem-v11-")
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "vault_v11.sqlite3"
        self.db = DatabaseManager(self.db_path)
        self.store = MemoryStore(self.db)
        self.rels = RelationsService(self.store)
        self.traces = RecallTraceService(self.db)
        self.retriever = AdaptiveRetriever(self.store, relations=self.rels, trace_store=self.traces)
        self.progressive = ProgressiveDisclosureService(self.store, self.retriever, self.rels)

    def tearDown(self) -> None:
        self.retriever.close()
        self._tmp.cleanup()

    def test_v11_layer0_protocols_conformance(self) -> None:
        self.assertIsInstance(MMRDiversityReranker(), DiversityReranker)
        self.assertIsInstance(self.traces, RecallTraceStore)
        self.assertIsInstance(MarkdownMirrorExporter(), MemoryExporter)

    def test_lossless_schema_v2_to_v3_migration(self) -> None:
        legacy_db = self.root / "legacy_v2.sqlite3"
        conn = sqlite3.connect(str(legacy_db))
        conn.row_factory = sqlite3.Row
        _migrate_to_v2(conn)
        conn.execute("INSERT OR REPLACE INTO library_meta(key, value) VALUES('schema_version', '2')")
        conn.execute(
            """
            INSERT INTO memories(
                scope, kind, content, search_terms, topic, source_client, machine,
                session_ref, content_sha256, version, status, suppressed, suppressed_revision,
                valid_from, valid_until, updated_rev, created_at, updated_at
            ) VALUES('personal', 'episode', 'Legacy v2 fact survives v3 upgrade', '["legacy"]', 'ops',
                     'cursor', 'local', '', 'abc123', 1, 'active', 0, 0, NULL, NULL, 1,
                     '2026-01-01T00:00:00.000Z', '2026-01-01T00:00:00.000Z')
            """
        )
        conn.commit()
        conn.close()

        upgraded_store = MemoryStore(DatabaseManager(legacy_db))
        meta = upgraded_store.meta()
        self.assertEqual(meta["schema_version"], SCHEMA_VERSION)
        items = upgraded_store.list_memories(scope="personal")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["content"], "Legacy v2 fact survives v3 upgrade")
        self.assertFalse(items[0]["pinned"])
        self.assertEqual(items[0]["importance"], 1.0)
        self.assertEqual(items[0]["hit_count"], 0)
        self.assertIsNone(items[0]["event_time"])

    def test_mmr_preserves_parallel_facts_under_tight_top3_budget(self) -> None:
        # 3 near-duplicate paraphrases about Redis caching + 1 distinct parallel fact about Postgres pooling
        self.store.add_memory(
            "Backend deployment cache uses Redis 7 cluster on port 6379 with TLS enabled for session tokens.",
            scope="project:api",
            topic="cache",
            search_terms=["backend deployment", "Redis 7", "cache", "port 6379"],
        )
        self.store.add_memory(
            "Backend deployment cache cluster runs Redis 7 on port 6379 with TLS enabled for user sessions.",
            scope="project:api",
            topic="cache",
            search_terms=["backend deployment", "Redis 7", "cache", "port 6379"],
        )
        self.store.add_memory(
            "Backend deployment cache layer uses Redis 7 cluster port 6379 with TLS for session storage.",
            scope="project:api",
            topic="cache",
            search_terms=["backend deployment", "Redis 7", "cache", "port 6379"],
        )
        pg = self.store.add_memory(
            "Backend deployment PostgreSQL connection pool cap is 20 per worker via PgBouncer transaction mode.",
            scope="project:api",
            topic="database",
            search_terms=["backend deployment", "PostgreSQL", "PgBouncer", "pool"],
        )

        q = "backend deployment Redis cache port 6379 and PostgreSQL pool"
        no_mmr = self.retriever.search(q, scope="project:api", limit=3, mmr=False)
        with_mmr = self.retriever.search(q, scope="project:api", limit=3, mmr=True, mmr_lambda=0.65)

        self.assertFalse(no_mmr["mmr_applied"])
        self.assertTrue(with_mmr["mmr_applied"])
        no_mmr_ids = [r["id"] for r in no_mmr["results"]]
        mmr_ids = [r["id"] for r in with_mmr["results"]]
        self.assertNotIn(pg["id"], no_mmr_ids, "Without MMR, 3 near-duplicate Redis entries crowd out the parallel Postgres fact")
        self.assertIn(pg["id"], mmr_ids, "With MMR, the distinct parallel Postgres fact must be preserved in Top-3")

    def test_bitemporal_as_of_and_gentle_decay_exemption(self) -> None:
        t0 = 1_700_000_000.0
        t1 = 1_710_000_000.0
        t2 = 1_720_000_000.0

        old_fact = self.store.add_memory(
            "Payment gateway uses legacy REST v1 endpoint /v1/charge.",
            scope="project:pay",
            topic="gateway",
            search_terms=["payment gateway", "endpoint"],
            valid_from=t0,
            valid_until=t1,
            event_time=t0,
        )
        new_fact = self.store.add_memory(
            "Payment gateway migrated to GraphQL v2 endpoint /v2/graphql.",
            scope="project:pay",
            topic="gateway",
            search_terms=["payment gateway", "endpoint"],
            valid_from=t1,
            valid_until=None,
            event_time=t1,
        )

        past = self.retriever.search("payment gateway endpoint", scope="project:pay", as_of=(t0 + t1) / 2.0)
        present = self.retriever.search("payment gateway endpoint", scope="project:pay", as_of=t2)
        self.assertEqual([r["id"] for r in past["results"]], [old_fact["id"]])
        self.assertEqual([r["id"] for r in present["results"]], [new_fact["id"]])

        # Pinned and user_profile memories are immune to temporal decay; old transient notes decay gently
        now = time.time()
        old_iso = "2024-01-01T00:00:00.000Z"
        pinned_mult = compute_temporal_multiplier({"kind": "episode", "pinned": True, "updated_at": old_iso, "hit_count": 3}, now)
        profile_mult = compute_temporal_multiplier({"kind": "user_profile", "pinned": False, "updated_at": old_iso}, now)
        stale_transient_mult = compute_temporal_multiplier({"kind": "transient", "pinned": False, "updated_at": old_iso}, now)
        self.assertGreaterEqual(pinned_mult, 1.0)
        self.assertGreaterEqual(profile_mult, 1.0)
        self.assertLess(stale_transient_mult, 0.70)

    def test_guaranteed_slot_recall_traces_progressive_and_hook_inject_e2e(self) -> None:
        tm = TokenManager(self.store)
        admin_tok = tm.issue_token(role="admin", client_name="admin-cli")["token"]
        cursor_tok = tm.issue_token(role="contributor", client_name="cursor", allowed_scopes=["*"])["token"]

        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        port = int(srv.server_address[1])
        origin = f"http://127.0.0.1:{port}"
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        try:
            # Create a pinned project guardrail rule + regular memories
            st, rule_res = _http_json(
                origin, "POST", "/v1/memories", token=admin_tok,
                body={
                    "content": "HARD RULE: Never run destructive migrations against production billing DB without backup.",
                    "scope": "project:billing", "topic": "safety", "pinned": True, "importance": 2.0,
                    "search_terms": ["hard rule", "billing", "migration"],
                },
            )
            self.assertEqual(st, 201)
            rule_id = rule_res["data"]["id"]
            self.assertTrue(rule_res["data"]["pinned"])

            st, m2 = _http_json(
                origin, "POST", "/v1/memories", token=admin_tok,
                body={
                    "content": "Billing PDF exporter uses ReportLab template v3 on port 9100.",
                    "scope": "project:billing", "topic": "pdf", "search_terms": ["PDF exporter", "ReportLab", "9100"],
                },
            )
            self.assertEqual(st, 201)
            m2_id = m2["data"]["id"]

            # Query an unrelated subtopic ("PDF exporter"): guaranteed pinned rule MUST still appear!
            st, pkt = _http_json(
                origin, "POST", "/v1/recall-packet", token=cursor_tok,
                body={"query": "PDF exporter ReportLab", "scope": "project:billing", "limit": 3, "max_guaranteed": 1},
            )
            self.assertEqual(st, 200)
            pkt_data = pkt["data"]
            self.assertTrue(pkt_data["trace_id"].startswith("trc_"))
            self.assertEqual(len(pkt_data["guaranteed_items"]), 1)
            self.assertEqual(pkt_data["guaranteed_items"][0]["id"], rule_id)
            self.assertIn(f"[PINNED #{rule_id} v1", pkt_data["dynamic_packet"])
            self.assertIn(f"[#{m2_id} v1", pkt_data["dynamic_packet"])

            # Verify persisted recall_traces audit table + reverse lookup by memory_id
            st, tr_list = _http_json(origin, "GET", f"/v1/traces?memory_id={rule_id}&client=cursor", token=cursor_tok)
            self.assertEqual(st, 200)
            self.assertGreaterEqual(tr_list["data"]["count"], 1)
            tr_id = tr_list["data"]["traces"][0]["trace_id"]
            st, tr_one = _http_json(origin, "GET", f"/v1/traces/{tr_id}", token=cursor_tok)
            self.assertEqual(st, 200)
            self.assertEqual(tr_one["data"]["guaranteed_count"], 1)
            self.assertEqual(tr_one["data"]["source_client"], "cursor")

            # Verify hit_count incremented automatically
            reloaded = self.store.get_memory(rule_id)
            self.assertIsNotNone(reloaded)
            self.assertGreaterEqual(reloaded["hit_count"], 1)

            # Verify CLI hook-inject outputs trace_id, PINNED guardrail, and [#id vN] provenance
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "LLM_MEMORY_TOKEN": cursor_tok}
            proc = subprocess.run(
                [sys.executable, "-m", "llm_memory.clients.cli", "hook-inject", "--origin", origin, "--format", "text"],
                input=json.dumps({"prompt": "PDF exporter ReportLab", "cwd": "/work/billing"}),
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('trace_id="trc_', proc.stdout)
            self.assertIn(f"[PINNED #{rule_id} v1", proc.stdout)
            self.assertIn(f"[#{m2_id} v1", proc.stdout)

            # Verify 3-layer progressive disclosure + memory_traces over real MCP stdio
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "memory_index", "arguments": {"query": "PDF exporter", "scope": "project:billing"}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "memory_timeline", "arguments": {"memory_id": m2_id, "window": 2}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_get", "arguments": {"memory_ids": [rule_id, m2_id], "include_revisions": True}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "memory_traces", "arguments": {"memory_id": m2_id, "limit": 5}}},
            ]
            mcp_proc = subprocess.run(
                [sys.executable, "-m", "llm_memory.clients.mcp_stdio", "--origin", origin],
                input="\n".join(json.dumps(r) for r in reqs) + "\n",
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=15,
            )
            self.assertEqual(mcp_proc.returncode, 0, mcp_proc.stderr)
            resps = [json.loads(line) for line in mcp_proc.stdout.splitlines() if line.strip()]
            self.assertEqual(len(resps), 4)
            idx_out = resps[0]["result"]["structuredContent"]
            self.assertEqual(idx_out["layer"], "index")
            self.assertGreaterEqual(idx_out["count"], 1)
            self.assertNotIn("content", idx_out["entries"][0])
            tl_out = resps[1]["result"]["structuredContent"]
            self.assertEqual(tl_out["layer"], "timeline")
            self.assertEqual(tl_out["anchor"]["id"], m2_id)
            det_out = resps[2]["result"]["structuredContent"]
            self.assertEqual(det_out["layer"], "details")
            self.assertEqual(det_out["count"], 2)
            self.assertGreaterEqual(len(det_out["items"][0]["revisions"]), 1)
            tr_mcp = resps[3]["result"]["structuredContent"]
            self.assertGreaterEqual(tr_mcp["count"], 1)
        finally:
            srv.shutdown()
            srv.shutdown_clean()
            srv.server_close()
            t.join(timeout=3.0)

    def test_markdown_mirror_export_deterministic_and_readonly(self) -> None:
        m1 = self.store.add_memory("Use uv for Python environments.", scope="personal", kind="user_profile", topic="tooling", pinned=True)
        m2 = self.store.add_memory("Billing API listens on 9443.", scope="project:billing", kind="episode", topic="network")
        self.rels.add_relation(m2["id"], m1["id"], "related")
        rev_before = self.store.global_revision()

        out_dir = self.root / "md-mirror"
        report = MarkdownMirrorExporter(self.rels).export(self.store, str(out_dir))
        self.assertEqual(report["exported_count"], 2)
        self.assertEqual(self.store.global_revision(), rev_before)
        idx_text = (out_dir / "INDEX.md").read_text(encoding="utf-8")
        self.assertIn("SynapseVault Read-Only Markdown Mirror", idx_text)
        self.assertIn("project:billing", idx_text)
        mem_file = out_dir / "project_billing" / "episode" / f"mem-{m2['id']:05d}.md"
        self.assertTrue(mem_file.is_file())
        md = mem_file.read_text(encoding="utf-8")
        self.assertIn("scope: \"project:billing\"", md)
        self.assertIn("## Relations", md)

    def test_v11_ablation_benchmark_passes(self) -> None:
        from eval.benchmark_ablation import run_ablation

        report = run_ablation()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["bitemporal_accuracy_pct"], 100.0)
        self.assertEqual(report["baselines"]["synapsevault_v1_1_mmr_guardrail_trace"]["guardrail_adherence_pct"], 100.0)
        self.assertEqual(report["baselines"]["synapsevault_v1_1_mmr_guardrail_trace"]["multi_fact_coverage_pct"], 100.0)

    def test_custom_recall_budget_presets_client_overrides_and_raised_cap(self) -> None:
        # Seed 10 distinct memories in project:budget so we can verify >5 item deep injection!
        for idx in range(1, 11):
            self.store.add_memory(
                f"Architecture rule #{idx}: module_{idx} uses port {9000 + idx} with strict budget policy.",
                scope="project:budget",
                topic=f"mod_{idx}",
                search_terms=["architecture rule", "strict budget policy", f"module_{idx}"],
                pinned=(idx in (1, 2)),
            )

        tm = TokenManager(self.store)
        admin_tok = tm.issue_token(role="admin", client_name="admin-cli")["token"]
        cursor_tok = tm.issue_token(role="contributor", client_name="cursor", allowed_scopes=["*"])["token"]
        claude_tok = tm.issue_token(role="contributor", client_name="claude-code", allowed_scopes=["*"])["token"]

        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        origin = f"http://127.0.0.1:{srv.server_address[1]}"
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        try:
            # 1. Default global budget is balanced (limit=5, max_guaranteed=2)
            st, cur_cfg = _http_json(origin, "GET", "/v1/config/recall-budget", token=admin_tok)
            self.assertEqual(st, 200)
            self.assertEqual(cur_cfg["data"]["recall_budget"]["preset"], "balanced")
            self.assertEqual(cur_cfg["data"]["recall_budget"]["limit"], 5)

            # 2. Switch global budget to deep (limit=8, 2 pinned, 3200 chars) + give cursor lean override (limit=3)
            st, upd = _http_json(
                origin, "PUT", "/v1/config/recall-budget", token=admin_tok,
                body={
                    "preset": "deep",
                    "client_overrides": {"cursor": {"preset": "lean"}},
                },
            )
            self.assertEqual(st, 200)
            self.assertEqual(upd["data"]["recall_budget"]["limit"], 8)
            self.assertEqual(upd["data"]["recall_budget"]["client_overrides"]["cursor"]["limit"], 3)

            # 3. claude-code inherits global deep preset (8 items > old 5-item cap!)
            st, pkt_claude = _http_json(
                origin, "POST", "/v1/recall-packet", token=claude_tok,
                body={"query": "architecture rule strict budget policy", "scope": "project:budget"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(pkt_claude["data"]["budget"]["preset"], "deep")
            self.assertEqual(len(pkt_claude["data"]["items"]), 8)
            self.assertEqual(len(pkt_claude["data"]["guaranteed_items"]), 2)

            # 4. cursor gets its per-client lean override (3 items)
            st, pkt_cursor = _http_json(
                origin, "POST", "/v1/recall-packet", token=cursor_tok,
                body={"query": "architecture rule strict budget policy", "scope": "project:budget"},
            )
            self.assertEqual(st, 200)
            self.assertEqual(pkt_cursor["data"]["budget"]["preset"], "lean")
            self.assertEqual(len(pkt_cursor["data"]["items"]), 3)

            # 5. Explicit request override beats both client override and global preset (custom 10 items)
            st, pkt_explicit = _http_json(
                origin, "POST", "/v1/recall-packet", token=cursor_tok,
                body={"query": "architecture rule strict budget policy", "scope": "project:budget", "limit": 10, "max_chars": 4000},
            )
            self.assertEqual(st, 200)
            self.assertEqual(len(pkt_explicit["data"]["items"]), 10)

            # 6. Live CLI hook-inject without --limit automatically inherits server budget (8 items for claude-code)
            env = {**os.environ, "PYTHONPATH": str(REPO_ROOT), "LLM_MEMORY_TOKEN": claude_tok}
            proc = subprocess.run(
                [sys.executable, "-m", "llm_memory.clients.cli", "hook-inject", "--origin", origin, "--format", "text"],
                input=json.dumps({"prompt": "architecture rule strict budget policy", "cwd": "/work/budget"}),
                capture_output=True, text=True, encoding="utf-8", env=env, timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            injected_bullets = [ln for ln in proc.stdout.splitlines() if ln.startswith("- [")]
            self.assertEqual(len(injected_bullets), 8)

            # 7. Remove per-client override cleanly via null
            st, cleared = _http_json(
                origin, "PUT", "/v1/config/recall-budget", token=admin_tok,
                body={"client_overrides": {"cursor": None}},
            )
            self.assertEqual(st, 200)
            self.assertNotIn("cursor", cleared["data"]["recall_budget"]["client_overrides"])
        finally:
            srv.shutdown()
            srv.shutdown_clean()
            srv.server_close()
            t.join(timeout=3.0)


if __name__ == "__main__":
    unittest.main()
