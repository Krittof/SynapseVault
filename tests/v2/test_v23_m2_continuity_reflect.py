"""Comprehensive tests for SynapseVault v2.3 M2:
- Schema v6 (`hook_seen_sessions`) atomic Turn-1 session detection (fail-closed when empty)
- 3-gate Turn-1 rolling handoff (project scope + 72h TTL + continuation OR clue overlap; Turn 2 silent)
- Rolling `record_handoff` auto-supersedes previous handoff
- Polarity + Identifier-gated reflection candidate scanning (opposite polarity -> conflict;
  identifier mismatch -> conflict; exact-identifier high-sim -> duplicate cluster; exemptions honored)
- Atomic `apply_reflection_plan` + 1-click `rollback_batch` restoring suppressed rows and deleting relations
- Controlled stale `transient` cleanup with dual recall_trace safety gate
- HTTP routes `/v1/reflect/preview`, `/v1/reflect/apply`, `/v1/handoff`
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from llm_memory.core.auth import TokenManager
from llm_memory.core.batch_ops import BatchRemediationService
from llm_memory.core.continuity import claim_first_turn, record_handoff
from llm_memory.core.recall_trace import RecallTraceService
from llm_memory.core.reflect_apply import apply_reflection_plan
from llm_memory.core.reflect_candidates import scan_reflection_candidates
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


class TestV23M2ContinuityAndReflect(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "v23_m2.sqlite3"
        self.store = MemoryStore(self.db_path)
        self.rels = RelationsService(self.store)
        self.traces = RecallTraceService(self.store.db)
        self.ret = AdaptiveRetriever(self.store, relations=self.rels, trace_store=self.traces)
        self.batch = BatchRemediationService(self.store, self.rels)

    def tearDown(self) -> None:
        self.ret.close()
        self._tmp.cleanup()

    def test_turn1_session_claim_and_rolling_handoff_gates(self) -> None:
        # Fail-closed when session_id is empty
        self.assertFalse(claim_first_turn(self.store, "", "project:alpha"))
        self.assertFalse(claim_first_turn(self.store, None, "project:alpha"))
        self.assertTrue(claim_first_turn(self.store, "sess-1", "project:alpha"))
        self.assertFalse(claim_first_turn(self.store, "sess-1", "project:alpha"))

        # Rolling handoff auto-supersedes previous handoff
        r1 = record_handoff(self.store, self.rels, scope="project:alpha", content="Phase 1 done; next: implement batch_rollback.py")
        r2 = record_handoff(self.store, self.rels, scope="project:alpha", content="M1 finished; next: implement reflect_candidates and Turn-1 handoff")
        self.assertIn(r1["handoff"]["id"], r2["superseded_ids"])

        # Gate 1: Turn 1 with continuation cue ("继续") injects ONLY the latest handoff (r2)
        pkt1 = self.ret.build_recall_packet("继续", scope="project:alpha", session_id="sess-continue")
        ids1 = [x["id"] for x in pkt1["items"]]
        self.assertIn(r2["handoff"]["id"], ids1)
        self.assertNotIn(r1["handoff"]["id"], ids1)

        # Turn 2 with same session_id does NOT re-inject handoff on small talk
        pkt2 = self.ret.build_recall_packet("继续", scope="project:alpha", session_id="sess-continue")
        self.assertNotIn(r2["handoff"]["id"], [x["id"] for x in pkt2["items"]])

        # Gate 2: Turn 1 with clue overlap ("reflect_candidates") triggers handoff!
        pkt_clue = self.ret.build_recall_packet("我们开始写 reflect_candidates 的测试", scope="project:alpha", session_id="sess-clue")
        self.assertIn(r2["handoff"]["id"], [x["id"] for x in pkt_clue["items"]])

        # Gate 3: Turn 1 with completely unrelated query skips handoff
        pkt_unrel = self.ret.build_recall_packet("帮我查一下今天的天气预报", scope="project:alpha", session_id="sess-unrelated")
        self.assertNotIn(r2["handoff"]["id"], [x["id"] for x in pkt_unrel["items"]])

        # Gate 4: Expired handoff (>72h) is skipped even on continuation cue
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=80)).isoformat().replace("+00:00", "Z")
        with self.store.db.write() as conn:
            conn.execute("UPDATE memories SET updated_at=? WHERE id=?", (old_ts, r2["handoff"]["id"]))
        pkt_old = self.ret.build_recall_packet("继续", scope="project:alpha", session_id="sess-expired")
        self.assertNotIn(r2["handoff"]["id"], [x["id"] for x in pkt_old["items"]])

    def test_reflection_polarity_identifier_gates_and_atomic_rollback(self) -> None:
        # 1) Opposite polarity -> conflict_candidates (NEVER duplicate_clusters)
        p1 = self.store.add_memory("本项目允许后台自动清理缓存目录", scope="project:demo", kind="episode", topic="cache", source_authority="agent_inferred")
        p2 = self.store.add_memory("本项目不允许后台自动清理缓存目录", scope="project:demo", kind="episode", topic="cache", source_authority="agent_inferred")

        # 2) Identifier mismatch (port 8765 vs 9000) -> conflict_candidates (NEVER merged!)
        n1 = self.store.add_memory("Local API backend service listens on loopback port 8765", scope="project:demo", kind="episode", topic="net", source_authority="agent_inferred")
        n2 = self.store.add_memory("Local API backend service listens on loopback port 9000", scope="project:demo", kind="episode", topic="net", source_authority="agent_inferred")

        # 3) True near-duplicate (same polarity + identical identifiers) -> duplicate_clusters
        d1 = self.store.add_memory("Local daemon binds strictly to 127.0.0.1:8775 for security", scope="project:demo", kind="episode", topic="sec", source_authority="agent_inferred")
        d2 = self.store.add_memory("Local daemon binds strictly to 127.0.0.1:8775 for local security", scope="project:demo", kind="episode", topic="sec", source_authority="code_observed")

        # 4) Stale transient (>30d, hit_count=0) + safety gate test
        st_tr = self.store.add_memory("Temporary debug log note for Tuesday", scope="project:demo", kind="transient", topic="debug", source_authority="agent_inferred")
        old_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat().replace("+00:00", "Z")
        with self.store.db.write() as conn:
            conn.execute("UPDATE memories SET created_at=?, updated_at=? WHERE id=?", (old_ts, old_ts, st_tr["id"]))

        # Before any recall_traces exist, stale transient gate MUST fail closed!
        pre_no_trace = scan_reflection_candidates(self.store, self.rels, scope="project:demo", stale_days=30)
        self.assertFalse(pre_no_trace["stale_transient_gate_ok"])
        self.assertEqual(pre_no_trace["stale_transients"], [])

        # Record 1 recall trace -> gate opens
        self.ret.search("daemon security", scope="project:demo", record_trace=True)
        pre = scan_reflection_candidates(self.store, self.rels, scope="project:demo", stale_days=30)
        self.assertTrue(pre["stale_transient_gate_ok"])
        self.assertEqual([t["id"] for t in pre["stale_transients"]], [st_tr["id"]])

        # Check conflict routing (both polarity and identifier mismatch)
        cf_pairs = {(min(c["source_id"], c["target_id"]), max(c["source_id"], c["target_id"])) for c in pre["conflict_candidates"]}
        self.assertIn((min(p1["id"], p2["id"]), max(p1["id"], p2["id"])), cf_pairs)
        self.assertIn((min(n1["id"], n2["id"]), max(n1["id"], n2["id"])), cf_pairs)

        # Check duplicate cluster picks higher-authority d2 over d1
        self.assertEqual(len(pre["duplicate_clusters"]), 1)
        self.assertEqual(pre["duplicate_clusters"][0]["winner_id"], d2["id"])
        self.assertEqual(pre["duplicate_clusters"][0]["duplicate_ids"], [d1["id"]])

        # Apply reflection plan -> verify mutations + 1-click atomic rollback!
        applied = apply_reflection_plan(
            self.store, self.rels,
            duplicate_merges=[{"winner_id": d2["id"], "duplicate_ids": [d1["id"]]}],
            conflict_pairs=[{"source_id": p1["id"], "target_id": p2["id"]}],
            stale_transient_ids=[st_tr["id"]],
            actor="admin",
        )
        self.assertIsNotNone(applied["batch_id"])
        self.assertEqual(applied["merged_count"], 1)
        self.assertEqual(applied["conflicts_linked"], 1)
        self.assertEqual(applied["stale_suppressed"], 1)
        self.assertEqual(int(self.store.get_memory(d1["id"])["suppressed"]), 1)
        self.assertEqual(int(self.store.get_memory(st_tr["id"])["suppressed"]), 1)

        rb = self.batch.rollback_batch(applied["batch_id"], actor="admin")
        self.assertGreaterEqual(rb["reverted"], 4)
        self.assertEqual(int(self.store.get_memory(d1["id"])["suppressed"]), 0)
        self.assertEqual(int(self.store.get_memory(st_tr["id"])["suppressed"]), 0)
        self.assertEqual(self.rels.list_relations(memory_id=p1["id"]), [])
        self.assertEqual(self.rels.list_relations(memory_id=d2["id"]), [])

    def test_http_reflect_and_handoff_routes(self) -> None:
        admin_tok = TokenManager(self.store).issue_token(role="admin", client_name="admin-cli")["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        origin = f"http://127.0.0.1:{srv.server_address[1]}"
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        t.start()
        try:
            headers = {"Authorization": f"Bearer {admin_tok}", "Content-Type": "application/json"}
            req1 = urllib.request.Request(
                f"{origin}/v1/handoff",
                data=json.dumps({"scope": "project:api", "content": "Finished M2 routes; next: run dual audit"}).encode("utf-8"),
                headers=headers, method="POST",
            )
            with urllib.request.urlopen(req1, timeout=5) as r1:
                d1 = json.loads(r1.read().decode("utf-8"))
                self.assertTrue(d1["ok"])
                self.assertEqual(d1["data"]["handoff"]["topic"], "handoff")

            req2 = urllib.request.Request(
                f"{origin}/v1/reflect/preview",
                data=json.dumps({"stale_days": 30}).encode("utf-8"),
                headers=headers, method="POST",
            )
            with urllib.request.urlopen(req2, timeout=5) as r2:
                d2 = json.loads(r2.read().decode("utf-8"))
                self.assertTrue(d2["ok"])
                self.assertIn("counts", d2["data"])

            # Restricted curator token MUST NOT exfiltrate other scopes via /v1/reflect/preview
            cur_tok = TokenManager(self.store).issue_token(
                role="curator", client_name="scoped-cur", allowed_scopes=["project:only-mine"],
            )["token"]
            req3 = urllib.request.Request(
                f"{origin}/v1/reflect/preview",
                data=json.dumps({"scope": "project:api", "stale_days": 30}).encode("utf-8"),
                headers={"Authorization": f"Bearer {cur_tok}", "Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req3, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2)

    def test_round1_audit_regressions(self) -> None:
        # 1) Cross-project session reuse gets Turn-1 handoff in BOTH project:alpha and project:beta
        ha = record_handoff(self.store, self.rels, scope="project:alpha", content="Alpha handoff: finish API")
        hb = record_handoff(self.store, self.rels, scope="project:beta", content="Beta handoff: finish UI")
        pa = self.ret.build_recall_packet("继续", scope="project:alpha", session_id="shared-sess")
        pb = self.ret.build_recall_packet("继续", scope="project:beta", session_id="shared-sess")
        self.assertIn(ha["handoff"]["id"], [x["id"] for x in pa["items"]])
        self.assertIn(hb["handoff"]["id"], [x["id"] for x in pb["items"]])

        # 2) batch_ops forbids permanent forget with stale_days / max_hit_count
        with self.assertRaises(ValueError):
            self.batch.preview_or_execute("forget", {"scope": "project:alpha", "stale_days": 30}, dry_run=True)

        # 3) winner_id in stale_transient_ids is skipped and NOT wiped out
        w = self.store.add_memory("Use local port 8775 for sync", scope="project:gamma", kind="transient", topic="net")
        d = self.store.add_memory("Use local port 8775 for local sync", scope="project:gamma", kind="transient", topic="net")
        res = apply_reflection_plan(
            self.store, self.rels,
            duplicate_merges=[{"winner_id": w["id"], "duplicate_ids": [d["id"]]}],
            stale_transient_ids=[w["id"]],
            actor="admin",
        )
        self.assertEqual(res["merged_count"], 1)
        self.assertEqual(res["stale_suppressed"], 0)
        self.assertEqual(int(self.store.get_memory(w["id"])["suppressed"]), 0)
        self.assertEqual(int(self.store.get_memory(d["id"])["suppressed"]), 1)

        # Rollback reverts exactly 2 items (1 suppressed source + 1 created relation), no double-revert!
        rb = self.batch.rollback_batch(res["batch_id"], actor="admin")
        self.assertEqual(rb["reverted"], 2)
        self.assertEqual(int(self.store.get_memory(d["id"])["suppressed"]), 0)


if __name__ == "__main__":
    unittest.main()
