"""v1.3.0 tests:
  - Schema v4 -> v5 lossless migration (`batch_audit_log`)
  - Module A: Full-auto LLM curator global promotion vs project strong binding + deterministic leak guardrail + confirm mode + rollback
  - Module B: Single-item reclassify/promote & Two-Phase Bulk Remediation (`dry_run` -> `confirm_token` -> execute -> rollback)
  - Module C: Adaptive dynamic injection cutoff (0-hit noise drop, 1-hit lean drop, multi-hit expansion, conflict-pair exemption)
  - HTTP + 20-tool MCP end-to-end parity
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from llm_memory.clients.http_client import MemoryHttpClient
from llm_memory.clients.mcp_stdio import DaemonMCPBackend, MCPStdioHandler
from llm_memory.core.auth import TokenManager
from llm_memory.core.automation import AutomationManager
from llm_memory.core.batch_ops import BatchRemediationService
from llm_memory.core.db import DatabaseManager, SCHEMA_VERSION, _migrate_to_v2, _migrate_to_v3, _migrate_to_v4
from llm_memory.core.inbox import InboxService
from llm_memory.core.modules import promote_memory_to_global, reclassify_memory
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer


class TestV13AutoPromoteBatchAndAdaptive(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="sv-v13-")
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "memory.sqlite3"
        self.store = MemoryStore(DatabaseManager(self.db_path))
        self.rels = RelationsService(self.store)
        self.inbox = InboxService(self.store, self.rels)
        self.ret = AdaptiveRetriever(self.store, relations=self.rels)
        self.batch = BatchRemediationService(self.store, self.rels)

    def tearDown(self) -> None:
        self.ret.close()
        self._tmp.cleanup()

    def test_lossless_v4_to_v5_migration(self) -> None:
        legacy = self.root / "v4.sqlite3"
        conn = sqlite3.connect(str(legacy))
        conn.row_factory = sqlite3.Row
        _migrate_to_v2(conn)
        _migrate_to_v3(conn)
        _migrate_to_v4(conn)
        conn.execute("INSERT OR REPLACE INTO library_meta(key, value) VALUES('schema_version', '4')")
        conn.commit()
        conn.close()

        upgraded = MemoryStore(DatabaseManager(legacy))
        self.assertEqual(upgraded.meta()["schema_version"], SCHEMA_VERSION)
        with upgraded.db.read() as rconn:
            tbl = rconn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='batch_audit_log'").fetchone()
            self.assertIsNotNone(tbl)

    def test_module_a_auto_curate_promotion_leak_guardrail_confirm_mode_and_rollback(self) -> None:
        existing = self.store.add_memory(
            "Old client-acme billing logic uses formula A.",
            scope="project:client-acme", topic="billing", source_authority="code_observed",
        )
        self.inbox.enqueue(
            "User note: Docker BuildKit --mount=type=cache speeds up pip install; also client-acme uses 10.0.2.5:5000 registry; billing is formula B.",
            scope="project:client-acme", source_client="cursor",
        )

        # Fake OpenAI-compatible Chat Completions endpoint returning:
        # 0: clean generic Docker tip -> scope="personal" (should promote!)
        # 1: leaked client-acme private IP -> scope="personal" (guardrail MUST demote back to project:client-acme!)
        # 2: billing formula B -> scope="project:client-acme" + supersedes existing
        mock_reply = {
            "memories": [
                {
                    "content": "Docker BuildKit multi-stage builds with --mount=type=cache dramatically speed up pip installs.",
                    "scope": "personal",
                    "kind": "user_profile",
                    "topic": "docker",
                    "source_authority": "code_observed",
                    "search_terms": ["Docker", "BuildKit", "pip cache"],
                },
                {
                    "content": "client-acme docker compose pushes images to internal registry 10.0.2.5:5000.",
                    "scope": "personal",
                    "kind": "episode",
                    "topic": "docker",
                    "source_authority": "code_observed",
                    "search_terms": ["docker", "registry"],
                },
                {
                    "content": "Billing settlement logic confirmed by owner is formula B.",
                    "scope": "project:client-acme",
                    "kind": "episode",
                    "topic": "billing",
                    "source_authority": "human_verified",
                    "search_terms": ["billing", "formula B"],
                },
            ],
            "relations": [
                {"source_idx": 2, "target_id": existing["id"], "relation_type": "supersedes"},
            ],
            "skip_inbox_ids": [],
        }

        class _FakeLLM(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                body = json.dumps({"choices": [{"message": {"content": json.dumps(mock_reply)}}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        llm_srv = HTTPServer(("127.0.0.1", 0), _FakeLLM)
        llm_port = llm_srv.server_address[1]
        th = threading.Thread(target=llm_srv.serve_forever, daemon=True)
        th.start()
        try:
            auto = AutomationManager(self.store, self.inbox)
            auto.update_config({
                "llm_url": f"http://127.0.0.1:{llm_port}/v1/chat/completions",
                "llm_model": "mock-curator",
                "auto_promote_mode": "auto",
            })
            res = auto.run_curate_once(scope="project:client-acme")
            self.assertEqual(res["created_memories"], 3)
            self.assertEqual(res["promoted_to_personal"], 1)
            self.assertEqual(res["demoted_leaks"], 1)
            self.assertEqual(res["relations_added"], 1)
            self.assertEqual(len(res["batch_ids"]), 1)

            # Verify generic Docker tip landed in personal with pinned=False
            pers = self.store.list_memories(scope="personal")
            self.assertEqual(len(pers), 1)
            self.assertIn("BuildKit", pers[0]["content"])
            self.assertFalse(pers[0]["pinned"])
            self.assertEqual(pers[0]["source_authority"], "code_observed")

            # Verify leaked private IP entry was demoted into project:client-acme (NEVER leaked to personal!)
            proj = self.store.list_memories(scope="project:client-acme")
            self.assertTrue(any("10.0.2.5:5000" in m["content"] for m in proj))

            # Verify 1-click batch rollback suppresses the auto-curated batch cleanly
            bid = res["batch_ids"][0]
            rb = self.batch.rollback_batch(bid)
            self.assertEqual(rb["reverted"], 3)
            self.assertEqual(len(self.store.list_memories(scope="personal")), 0)

            # Verify `confirm` mode stages generic promotions into personal inbox instead of direct commit
            auto.update_config({"auto_promote_mode": "confirm"})
            self.inbox.enqueue("Another note: Python 3.12 tomllib parses TOML natively.", scope="project:client-beta", source_client="cursor")
            res2 = auto.run_curate_once(scope="project:client-beta")
            self.assertEqual(res2["staged_promotions"], 1)
            pending_personal = self.inbox.list_events(status="pending", scope="personal")
            self.assertEqual(len(pending_personal), 1)
            self.assertIn("BuildKit", pending_personal[0]["content"])
            auto.stop()
        finally:
            llm_srv.shutdown()
            llm_srv.server_close()
            th.join(timeout=2.0)

    def test_module_b_reclassify_promote_and_two_phase_batch_with_rollback(self) -> None:
        m1 = self.store.add_memory("Use npm install for frontend builds in repo alpha.", scope="project:alpha", topic="build")
        m2 = self.store.add_memory("Run npm test before pushing commits in repo alpha.", scope="project:alpha", topic="build")
        p_core = self.store.add_memory("Always answer concisely in Chinese.", scope="personal", kind="user_profile")

        # 1. Single-item reclassify preserves ID & updates scope/kind/authority
        rc = reclassify_memory(self.store, m1["id"], scope="project:alpha-v2", kind="user_profile", source_authority="human_verified")
        self.assertEqual(rc["id"], m1["id"])
        self.assertEqual(rc["scope"], "project:alpha-v2")
        self.assertEqual(rc["kind"], "user_profile")
        self.assertEqual(rc["source_authority"], "human_verified")
        # Move back for batch tests
        reclassify_memory(self.store, m1["id"], scope="project:alpha", kind="episode")

        # 2. One-click promote creates scrubbed global `personal` copy + elaborates edge
        pr = promote_memory_to_global(
            self.store, self.rels, m2["id"],
            content="Always run unit tests before pushing commits.", topic="engineering",
        )
        self.assertEqual(pr["promoted"]["scope"], "personal")
        self.assertFalse(pr["promoted"]["pinned"])
        self.assertEqual(pr["relation"]["relation_type"], "elaborates")

        # 3. Two-phase bulk `replace` (npm -> pnpm) + rollback
        dry = self.batch.preview_or_execute("replace", {"scope": "project:alpha"}, {"find": "npm", "replace": "pnpm"}, dry_run=True)
        self.assertEqual(dry["matched_count"], 2)
        self.assertTrue(dry["confirm_token"].startswith("btk_"))

        # Must reject execution without valid confirm_token
        with self.assertRaises(ValueError):
            self.batch.preview_or_execute("replace", {"scope": "project:alpha"}, {"find": "npm", "replace": "pnpm"}, dry_run=False)

        exe = self.batch.preview_or_execute(
            "replace", {"scope": "project:alpha"}, {"find": "npm", "replace": "pnpm"},
            dry_run=False, confirm_token=dry["confirm_token"],
        )
        self.assertEqual(exe["affected"], 2)
        self.assertIn("pnpm install", self.store.get_memory(m1["id"])["content"])

        rb = self.batch.rollback_batch(exe["batch_id"])
        self.assertEqual(rb["reverted"], 2)
        self.assertIn("npm install", self.store.get_memory(m1["id"])["content"])

        # 4. Bulk `move_scope` + rollback
        d_mv = self.batch.preview_or_execute("move_scope", {"scope": "project:alpha"}, {"target_scope": "project:beta"}, dry_run=True)
        e_mv = self.batch.preview_or_execute(
            "move_scope", {"scope": "project:alpha"}, {"target_scope": "project:beta"},
            dry_run=False, confirm_token=d_mv["confirm_token"],
        )
        self.assertEqual(e_mv["affected"], 2)
        self.assertEqual(self.store.get_memory(m1["id"])["scope"], "project:beta")
        self.batch.rollback_batch(e_mv["batch_id"])
        self.assertEqual(self.store.get_memory(m1["id"])["scope"], "project:alpha")

        # 5. Bulk `supersede` + rollback
        winner = self.store.add_memory("Repo alpha switched all scripts to pnpm.", scope="project:alpha", topic="build", source_authority="human_verified")
        d_sup = self.batch.preview_or_execute("supersede", {"scope": "project:alpha", "topic": "build"}, {"winner_id": winner["id"]}, dry_run=True)
        e_sup = self.batch.preview_or_execute(
            "supersede", {"scope": "project:alpha", "topic": "build"}, {"winner_id": winner["id"]},
            dry_run=False, confirm_token=d_sup["confirm_token"],
        )
        self.assertEqual(e_sup["affected"], 2)
        s_res = self.ret.search("npm install frontend build", scope="project:alpha", limit=5)
        self.assertNotIn(m1["id"], [r["id"] for r in s_res["results"]])
        self.batch.rollback_batch(e_sup["batch_id"])
        s_res2 = self.ret.search("npm install frontend build", scope="project:alpha", limit=5)
        self.assertIn(m1["id"], [r["id"] for r in s_res2["results"]])

        # 6. Hard safety guardrail: whole-personal batch forget MUST fail closed
        with self.assertRaises(ValueError):
            self.batch.preview_or_execute("forget", {"scope": "personal"}, {}, dry_run=True)
        self.assertEqual(self.store.get_memory(p_core["id"])["status"], "active")

    def test_module_c_adaptive_dynamic_injection_cutoff(self) -> None:
        # Seed 1 strong target + 5 weakly overlapping memories (sharing only generic word "service")
        strong = self.store.add_memory(
            "Kubernetes ingress TLS certificate renewal uses cert-manager ACME DNS-01 webhook service.",
            scope="project:infra", topic="k8s", source_authority="human_verified",
            search_terms=["cert-manager", "ACME", "TLS renewal"],
        )
        for i in range(5):
            self.store.add_memory(
                f"Legacy printer queue daemon #{i} service prints monthly PDF invoices on paper.",
                scope="project:infra", topic="misc",
            )

        # 1. Under deep limit=8, adaptive=True MUST inject ONLY the 1 strong hit (not pad 5 noisy printer rows!)
        pkt_one = self.ret.build_recall_packet(
            "Kubernetes cert-manager ACME TLS certificate renewal service",
            scope="project:infra", limit=8, adaptive=True, min_score=0.25, min_ratio_to_top=0.45,
        )
        self.assertEqual([it["id"] for it in pkt_one["items"]], [strong["id"]])
        self.assertGreaterEqual(pkt_one["adaptive_dropped"], 1)

        # 2. Unrelated query sharing only 1 weak coincidental token ("monthly") -> adaptive drops it to 0 items!
        pkt_zero = self.ret.build_recall_packet(
            "quantum astrophysics telescope monthly orbit calibration equation",
            scope="project:infra", limit=8, adaptive=True, min_score=0.25, min_ratio_to_top=0.45,
        )
        self.assertEqual(len(pkt_zero["items"]), 0)
        self.assertGreaterEqual(pkt_zero["adaptive_dropped"], 1)

        # 3. Rich multi-fact query (3 genuinely strong hits) -> adaptive expands cleanly to all 3!
        f1 = self.store.add_memory("GraphQL federation gateway schema uses Apollo Router v2.", scope="project:gql", topic="router", search_terms=["GraphQL federation"])
        f2 = self.store.add_memory("GraphQL federation auth validates JWT scopes at subgraph edge.", scope="project:gql", topic="auth", search_terms=["GraphQL federation"])
        f3 = self.store.add_memory("GraphQL federation tracing exports OTLP spans to Tempo.", scope="project:gql", topic="tracing", search_terms=["GraphQL federation"])
        pkt_multi = self.ret.build_recall_packet(
            "GraphQL federation gateway Apollo Router auth JWT and OTLP tracing",
            scope="project:gql", limit=8, adaptive=True, min_score=0.25, min_ratio_to_top=0.40,
        )
        multi_ids = {it["id"] for it in pkt_multi["items"]}
        self.assertTrue({f1["id"], f2["id"], f3["id"]}.issubset(multi_ids))

        # 4. Conflict-pair exemption: even if conflicting memory C scores low, it MUST survive adaptive cutoff alongside B!
        c_mem = self.store.add_memory(
            "Old wiki note claims certificate automation runs manually via cron script.",
            scope="project:infra", topic="k8s", source_authority="doc_extracted",
        )
        self.rels.add_relation(c_mem["id"], strong["id"], "contradicts", confirmed=True)
        pkt_conf = self.ret.build_recall_packet(
            "Kubernetes cert-manager ACME TLS certificate renewal service",
            scope="project:infra", limit=4, adaptive=True, min_score=0.25, min_ratio_to_top=0.60,
        )
        conf_ids = [it["id"] for it in pkt_conf["items"]]
        self.assertIn(strong["id"], conf_ids)
        self.assertIn(c_mem["id"], conf_ids)
        self.assertIn("[CONFLICT with=", pkt_conf["dynamic_packet"])

    def test_http_and_20_tool_mcp_parity_for_v13(self) -> None:
        tm = TokenManager(self.store)
        admin_tok = tm.issue_token(role="admin", client_name="admin-v13")["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        port = int(srv.server_address[1])
        th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        th.start()
        try:
            origin = f"http://127.0.0.1:{port}"
            backend = DaemonMCPBackend(origin, admin_tok)
            mcp = MCPStdioHandler(backend)

            tlist = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
            names = [t["name"] for t in tlist["result"]["tools"]]
            self.assertEqual(len(names), 21)
            self.assertIn("memory_reclassify", names)
            self.assertIn("memory_batch", names)

            m = self.store.add_memory("Old framework uses flask-1.0 in repo gamma.", scope="project:gamma", topic="web")
            r_prom = mcp.handle({
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {
                    "name": "memory_reclassify",
                    "arguments": {"memory_id": m["id"], "mode": "promote", "content": "Prefer FastAPI async routers for new services."},
                },
            })
            self.assertEqual(r_prom["result"]["structuredContent"]["promoted"]["scope"], "personal")

            r_dry = mcp.handle({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {
                    "name": "memory_batch",
                    "arguments": {"action": "replace", "filter": {"scope": "project:gamma"}, "params": {"find": "flask-1.0", "replace": "fastapi"}, "dry_run": True},
                },
            })
            tok = r_dry["result"]["structuredContent"]["confirm_token"]
            r_exec = mcp.handle({
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {
                    "name": "memory_batch",
                    "arguments": {"action": "replace", "filter": {"scope": "project:gamma"}, "params": {"find": "flask-1.0", "replace": "fastapi"}, "dry_run": False, "confirm_token": tok},
                },
            })
            bid = r_exec["result"]["structuredContent"]["batch_id"]
            self.assertIn("fastapi", self.store.get_memory(m["id"])["content"])

            r_rb = mcp.handle({
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "memory_batch", "arguments": {"action": "rollback", "batch_id": bid}},
            })
            self.assertEqual(r_rb["result"]["structuredContent"]["reverted"], 1)
            self.assertIn("flask-1.0", self.store.get_memory(m["id"])["content"])

            http = MemoryHttpClient(origin, admin_tok)
            b_list = http.request("GET", "/v1/batches")
            self.assertGreaterEqual(len(b_list["batches"]), 1)

            # Reviewer #1 P1 #6: HTTP force_confirm=True MUST NOT bypass confirm_token
            with self.assertRaises(Exception):
                http.request("POST", "/v1/memories/batch", {
                    "action": "suppress", "filter": {"scope": "project:gamma"}, "dry_run": False, "force_confirm": True,
                })

            # Reviewer #1 P1 #7: reader token MUST receive 403 on GET /v1/batches
            reader_tok = tm.issue_token(role="reader", client_name="reader-v13", allowed_scopes=["project:gamma"])["token"]
            r_http = MemoryHttpClient(origin, reader_tok)
            with self.assertRaises(Exception) as ctx_err:
                r_http.request("GET", "/v1/batches")
            self.assertIn("403", str(ctx_err.exception))
            r_http.close()

            http.close()
            backend.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)

    def test_review1_p0_p1_regressions(self) -> None:
        from llm_memory.core.authority import apply_adaptive_cutoff
        from llm_memory.core.curation_rules import has_project_leak

        # P0 #1: All whole-personal forget bypass attempts MUST fail closed
        self.store.add_memory("Evergreen personal habit", scope="personal", kind="user_profile")
        for bad_filt in (
            {"scope": "default"},
            {"scope": "personal", "ids": "all"},
            {"scope": "personal", "topic": "   "},
            {"scope": "personal", "session_ref_prefix": "   "},
        ):
            with self.assertRaises(ValueError, msg=f"Bypass allowed for {bad_filt}"):
                self.batch.preview_or_execute("forget", bad_filt, {}, dry_run=True)

        # P0 #3: Field-scoped rollback of move_scope MUST NOT clobber later v2 content edits
        m = self.store.add_memory("Initial v1 text", scope="project:p1", topic="ops")
        d = self.batch.preview_or_execute("move_scope", {"ids": [m["id"]]}, {"target_scope": "project:p2"}, dry_run=True)
        ex = self.batch.preview_or_execute("move_scope", {"ids": [m["id"]]}, {"target_scope": "project:p2"}, dry_run=False, confirm_token=d["confirm_token"])
        self.store.correct_memory(m["id"], "Updated v2 text after batch", expected_version=1)
        self.batch.rollback_batch(ex["batch_id"])
        after = self.store.get_memory(m["id"])
        self.assertEqual(after["scope"], "project:p1")
        self.assertEqual(after["content"], "Updated v2 text after batch")
        self.assertEqual(after["version"], 2)

        # P0 #2: Staged confirmation promotions MUST NOT be pulled by auto-curator on next tick
        from llm_memory.core.reviews import stage_review_item

        stage_review_item(
            self.store, self.inbox,
            content="Generic staged promotion waiting for human approval",
            suggested_scope="personal", source_scope="project:p1", review_kind="staged_promotion",
        )
        pulled = self.inbox.pull(scope="personal", claim=False, exclude_staged_promotions=True)
        self.assertEqual(len(pulled["inbox_events"]), 0)

        # P0 #5: Guaranteed slots survive apply_adaptive_cutoff even when all dynamic scores <= 0
        kept, dropped = apply_adaptive_cutoff(
            [{"id": 1, "slot_type": "guaranteed", "score": 1.0}, {"id": 2, "slot_type": "dynamic", "score": 0.0}],
            adaptive=True, min_score=0.25, min_ratio_to_top=0.45,
        )
        self.assertEqual([x["id"] for x in kept], [1])
        self.assertEqual(dropped, {2})

        # P1 #11: CJK-adjacent paths, forward-slash paths, snake_case slugs, and topic leaks caught
        self.assertIsNotNone(has_project_leak("路径：D:/ClientAcme/app.py 规范", "project:client-acme"))
        self.assertIsNotNone(has_project_leak("在/home/alice/repo中运行", "project:other"))
        self.assertIsNotNone(has_project_leak("generic content", "project:client-acme", topic="client_acme"))

        # P1 #12: Invalid regex raises ValueError (HTTP 400), not raw re.error (HTTP 500)
        with self.assertRaises(ValueError):
            self.batch.preview_or_execute("replace", {"scope": "project:p1"}, {"find": "[unclosed", "replace": "x", "regex": True}, dry_run=True)

    def test_review2_p0_p1_regressions(self) -> None:
        from llm_memory.core.authority import apply_adaptive_cutoff, protect_conflict_pairs
        from llm_memory.core.curation_rules import has_project_leak, sanitize_curated_batch

        # P0-1: Wildcard `allowed_scopes=["project:*"]` with `scope="*"` MUST NEVER leak `personal`!
        p_sec = self.store.add_memory("Top secret personal journal note xyz123", scope="personal", pinned=True)
        proj_ok = self.store.add_memory("Project beta cache note xyz123", scope="project:beta")
        s_res = self.ret.search("xyz123", scope="*", allowed_scopes=["project:*"], limit=10)
        s_ids = [r["id"] for r in s_res["results"]]
        self.assertIn(proj_ok["id"], s_ids)
        self.assertNotIn(p_sec["id"], s_ids, "Wildcard project:* MUST NOT leak personal memories!")
        p_res = self.ret.build_recall_packet("xyz123", scope="*", allowed_scopes=["project:*"], limit=10)
        self.assertNotIn(p_sec["id"], [it["id"] for it in p_res["items"]])

        # P1-2: CJK-adjacent private IP and internal hostname detected
        self.assertIsNotNone(has_project_leak("内网地址10.0.2.5端口5000", "project:other"))
        self.assertIsNotNone(has_project_leak("连接db.internal服务器", "project:other"))

        # P1-3: LLM auto-curator claiming human_verified CANNOT silently supersede existing human_verified OR cross-scope personal
        san = sanitize_curated_batch(
            {
                "memories": [{"content": "Use MySQL in repo beta", "scope": "project:beta", "source_authority": "human_verified"}],
                "relations": [{"source_idx": 0, "target_id": 10, "relation_type": "supersedes"}],
            },
            current_scope="project:beta", batch_id="b1",
            allowed_existing_ids={10}, human_verified_ids={10}, existing_scopes={10: "personal"},
        )
        self.assertEqual(san["relations"][0]["relation_type"], "contradicts")

        # P1-5: Tier 1 Hybrid RRF weak coincidental lexical hit (low clause_maxsim) dropped by adaptive cutoff
        kept_h, dropped_h = apply_adaptive_cutoff(
            [
                {"id": 1, "score": 1 / 61, "cosine": 0.85, "lexical_score": None},
                {"id": 2, "score": 1 / 61, "cosine": None, "lexical_score": 0.62, "clause_maxsim": 0.05},
            ],
            adaptive=True, min_score=0.25, min_ratio_to_top=0.45, tier="tier1_hybrid_rrf", min_cosine=0.42,
        )
        self.assertEqual([x["id"] for x in kept_h], [1])
        self.assertEqual(dropped_h, {2})

        # P2-2: Evicted item in protect_conflict_pairs MUST NOT inject orphan partner
        sel = [{"id": 1, "score": 0.9}, {"id": 2, "score": 0.8}, {"id": 3, "score": 0.7}]
        active = {i: {"id": i, "score": 0.5} for i in (1, 2, 3, 4, 5)}
        out = protect_conflict_pairs(sel, [], active, {1: {4}, 4: {1}, 3: {5}, 5: {3}}, limit=3)
        self.assertEqual([x["id"] for x in out], [1, 2, 4])

        # P2-3: Strict ReDoS guard blocks (a|aa)+$ and excessive quantifiers
        for evil in ("(a|aa)+$", "((a+))+$", ".*.*.*.*.*!$"):
            with self.assertRaises(ValueError):
                self.batch.preview_or_execute("replace", {"scope": "project:beta"}, {"find": evil, "replace": "x", "regex": True}, dry_run=True)


if __name__ == "__main__":
    unittest.main()
