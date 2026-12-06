"""v1.4.0 tests:
  - 3-Layer Scope Model (`personal` / `env:<machine>` / `project:<slug>`) + cross-machine isolation
  - Deterministic Curation Split: project slug leak -> project, machine/network/path -> staged `machine_env_candidate`
  - One-by-one human review decisions + inline edits + double-decide conflict + RBAC 403
  - One-click Approve All bound to `expected_ids` + atomic Batch Rollback (reverts memories & restores pending reviews)
  - Modular Packs `envs` bucket + unmount/remount live recall effect
  - Enriched `/v1/graph` 2D/3D metadata (`mounted`, `scope_kind`, `source_authority`, `pinned`, `edge_count`)
  - HTTP + 21-tool MCP + CLI + WebUI static assets parity
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.request

from llm_memory.clients.http_client import MemoryHttpClient
from llm_memory.clients.mcp_stdio import DaemonMCPBackend, MCPStdioHandler
from llm_memory.core.auth import TokenManager
from llm_memory.core.automation import AutomationManager
from llm_memory.core.batch_ops import BatchRemediationService
from llm_memory.core.db import DatabaseManager
from llm_memory.core.graph3d import project_graph_3d
from llm_memory.core.inbox import InboxService
from llm_memory.core.modules import apply_module_action, list_memory_modules
from llm_memory.core.relations import RelationsService
from llm_memory.core.retrieval import AdaptiveRetriever
from llm_memory.core.reviews import approve_all_reviews, count_pending_reviews, decide_review, list_pending_reviews, stage_review_item
from llm_memory.core.store import MemoryStore
from llm_memory.core.validators import classify_scope_kind, env_scope_for_machine
from llm_memory.server.daemon import MemoryDaemonServer


class TestV14EnvReviewsAndGraph(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="sv-v14-")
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

    def test_env_scope_joint_recall_machine_isolation_and_unmount(self) -> None:
        self.assertEqual(env_scope_for_machine("Dev-Box_01"), "env:dev-box-01")
        self.assertEqual(classify_scope_kind("personal"), "core")
        self.assertEqual(classify_scope_kind("env:dev-box-01"), "env")
        self.assertEqual(classify_scope_kind("project:acme"), "project")

        m_local_env = self.store.add_memory(
            "Local HTTP proxy runs on 127.0.0.1:12450 for GitHub API calls.",
            scope="env:dev-box-01", topic="network", source_authority="human_verified",
        )
        m_other_env = self.store.add_memory(
            "Other laptop proxy runs on 127.0.0.1:9999 for GitHub API calls.",
            scope="env:other-laptop", topic="network", source_authority="human_verified",
        )
        m_proj = self.store.add_memory(
            "Acme API client uses GitHub webhooks.",
            scope="project:acme", topic="api",
        )

        # On dev-box-01 inside project:acme -> includes project:acme + env:dev-box-01 + personal, excludes env:other-laptop
        res = self.ret.search("GitHub API proxy", scope="project:acme", trace_machine="Dev-Box_01", limit=10)
        ids = [r["id"] for r in res["results"]]
        self.assertIn(m_local_env["id"], ids)
        self.assertIn(m_proj["id"], ids)
        self.assertNotIn(m_other_env["id"], ids)

        # Strict RBAC token limited to project:acme MUST NOT receive env:dev-box-01
        res_rbac = self.ret.search(
            "GitHub API proxy", scope="project:acme", trace_machine="Dev-Box_01",
            allowed_scopes=["project:acme"], limit=10,
        )
        self.assertNotIn(m_local_env["id"], [r["id"] for r in res_rbac["results"]])

        # Modular packs list envs separately, support friendly rename + excerpt, & unmount hides env:dev-box-01
        apply_module_action(self.store, action="rename", scope="project:acme", display_name="Acme 客户结算系统", reason="财务核心仓库")
        mods = list_memory_modules(self.store)
        env_names = [e["name"] for e in mods["envs"]]
        self.assertIn("env:dev-box-01", env_names)
        acme_pack = next(s for s in mods["scopes"] if s["name"] == "project:acme")
        self.assertEqual(acme_pack["display_name"], "Acme 客户结算系统")
        self.assertTrue(len(acme_pack["sample_excerpt"]) > 0)
        apply_module_action(self.store, action="unmount", scope="env:dev-box-01")
        res_unm = self.ret.search("GitHub API proxy", scope="project:acme", trace_machine="Dev-Box_01", limit=10)
        self.assertNotIn(m_local_env["id"], [r["id"] for r in res_unm["results"]])

        apply_module_action(self.store, action="remount", scope="env:dev-box-01")
        res_rem = self.ret.search("GitHub API proxy", scope="project:acme", trace_machine="Dev-Box_01", limit=10)
        self.assertIn(m_local_env["id"], [r["id"] for r in res_rem["results"]])

    def test_curation_split_machine_env_candidates_and_one_by_one_plus_approve_all_rollback(self) -> None:
        self.inbox.enqueue(
            "Use http://127.0.0.1:12450 proxy, FFmpeg at D:\\tools\\ffmpeg\\bin\\ffmpeg.exe, client-nova DB 10.0.2.9, and prefer concise answers.",
            scope="project:client-nova", source_client="cursor", machine="workstation-a",
        )
        mock_reply = {
            "memories": [
                {
                    "content": "Always respond with conclusions first and concise steps.",
                    "scope": "personal", "kind": "user_profile", "topic": "style",
                    "source_authority": "human_verified", "search_terms": ["concise"],
                },
                {
                    "content": "Local proxy for outbound GitHub requests is 127.0.0.1:12450.",
                    "scope": "personal", "kind": "episode", "topic": "network",
                    "source_authority": "code_observed", "search_terms": ["proxy", "12450"],
                },
                {
                    "content": "FFmpeg binary is installed at D:\\tools\\ffmpeg\\bin\\ffmpeg.exe.",
                    "scope": "personal", "kind": "episode", "topic": "toolchain",
                    "source_authority": "code_observed", "search_terms": ["ffmpeg"],
                },
                {
                    "content": "client-nova staging DB runs at 10.0.2.9.",
                    "scope": "personal", "kind": "episode", "topic": "db",
                    "source_authority": "code_observed", "search_terms": ["client-nova", "db"],
                },
            ],
            "relations": [],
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

        srv = HTTPServer(("127.0.0.1", 0), _FakeLLM)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            auto = AutomationManager(self.store, self.inbox)
            auto.update_config({"llm_url": f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions", "llm_model": "mock"})
            res = auto.run_curate_once(scope="project:client-nova")
            self.assertEqual(res["created_memories"], 2)  # 1 clean personal + 1 demoted project-slug leak
            self.assertEqual(res["promoted_to_personal"], 1)
            self.assertEqual(res["demoted_leaks"], 1)
            self.assertEqual(res["staged_machine_env"], 2)  # proxy + ffmpeg staged for user modal!
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)

        # Staged machine-env candidates MUST NOT be pulled by auto-curation on next tick
        pulled = self.inbox.pull(scope="env:workstation-a", claim=False, exclude_staged_promotions=True)
        self.assertEqual(len(pulled["inbox_events"]), 0)

        pending = list_pending_reviews(self.store)
        self.assertEqual(len(pending), 2)
        self.assertEqual(count_pending_reviews(self.store)["machine_env_candidate"], 2)

        # Decide item #1 one-by-one (with inline content polish) -> env:workstation-a
        first = pending[0]
        d1 = decide_review(
            self.store, self.inbox, first["id"],
            decision="approve_env", content="Proxy for GitHub on workstation-a is 127.0.0.1:12450.", actor="admin",
        )
        self.assertEqual(d1["target_scope"], "env:workstation-a")
        self.assertEqual(d1["memory"]["source_authority"], "human_verified")
        self.assertFalse(d1["memory"]["pinned"])

        # Double-decide MUST fail with ConflictError
        with self.assertRaises(Exception):
            decide_review(self.store, self.inbox, first["id"], decision="approve_env", actor="admin")

        # Stage one more unseen candidate, then call approve_all with expected_ids=[second["id"]]
        second = pending[1]
        third = stage_review_item(
            self.store, self.inbox,
            content="Internal GPU box at 192.168.1.88.", suggested_scope="env:workstation-a",
            source_scope="project:client-nova", machine="workstation-a",
            detected_signals=[{"code": "private_ip", "match": "192.168.1.88"}],
        )
        all_res = approve_all_reviews(self.store, self.inbox, expected_ids=[second["id"]], actor="admin")
        self.assertEqual(all_res["approved"], 1)
        self.assertIsNotNone(all_res["batch_id"])

        # Third unseen candidate MUST remain pending!
        rem = list_pending_reviews(self.store)
        self.assertEqual([x["id"] for x in rem], [third["id"]])

        # Rollback the Approve All batch -> suppresses created memory AND restores second event to pending!
        rb = self.batch.rollback_batch(all_res["batch_id"], actor="admin")
        self.assertEqual(rb["reverted"], 1)
        self.assertTrue(self.store.get_memory(all_res["created_ids"][0])["suppressed"])
        rem_after_rb = [x["id"] for x in list_pending_reviews(self.store)]
        self.assertIn(second["id"], rem_after_rb)

    def test_enriched_graph_http_reviews_mcp_and_webui_assets(self) -> None:
        m1 = self.store.add_memory("Core personal preference", scope="personal", topic="style", source_authority="human_verified", pinned=True)
        m2 = self.store.add_memory("Proxy 127.0.0.1:12450", scope="env:local", topic="network", source_authority="code_observed")
        m3 = self.store.add_memory("Client alpha billing", scope="project:alpha", topic="billing", source_authority="doc_extracted")
        self.rels.add_relation(m2["id"], m1["id"], "elaborates")
        apply_module_action(self.store, action="unmount", scope="project:alpha")

        g = project_graph_3d(self.store, self.rels)
        by_id = {p["id"]: p for p in g["points"]}
        self.assertEqual(by_id[m1["id"]]["scope_kind"], "core")
        self.assertTrue(by_id[m1["id"]]["pinned"])
        self.assertTrue(by_id[m1["id"]]["mounted"])
        self.assertEqual(by_id[m2["id"]]["scope_kind"], "env")
        self.assertEqual(by_id[m2["id"]]["edge_count"], 1)
        self.assertEqual(by_id[m3["id"]]["scope_kind"], "project")
        self.assertFalse(by_id[m3["id"]]["mounted"])

        tm = TokenManager(self.store)
        admin_tok = tm.issue_token(role="admin", client_name="admin-v14", allowed_scopes=["*"])["token"]
        curator_tok = tm.issue_token(role="curator", client_name="cur-v14", allowed_scopes=["*"])["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            origin = f"http://127.0.0.1:{port}"
            http = MemoryHttpClient(origin, admin_tok)
            staged = http.request("POST", "/v1/reviews/stage", {
                "content": "LAN mirror at 192.168.10.5:8080",
                "suggested_scope": "env:local",
                "source_scope": "project:alpha",
                "topic": "network",
                "detected_signals": [{"code": "private_ip", "match": "192.168.10.5"}],
            })
            st = http.request("GET", "/v1/status")
            self.assertEqual(st["pending_reviews"]["machine_env_candidate"], 1)

            # Curator MUST get 403 trying to decide or approve-all human reviews
            c_http = MemoryHttpClient(origin, curator_tok)
            with self.assertRaises(Exception) as err_ctx:
                c_http.request("POST", f"/v1/reviews/{staged['id']}/decide", {"decision": "approve_env"})
            self.assertIn("403", str(err_ctx.exception))
            c_http.close()

            # MCP 21st tool `memory_reviews` parity
            backend = DaemonMCPBackend(origin, admin_tok)
            handler = MCPStdioHandler(backend)
            tlist = handler.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            names = {t["name"] for t in tlist["result"]["tools"]}
            self.assertEqual(len(names), 21)
            self.assertIn("memory_reviews", names)

            mlist = handler.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "memory_reviews", "arguments": {"action": "list"}}})
            self.assertEqual(mlist["result"]["structuredContent"]["count"], 1)

            mdec = handler.handle({
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "memory_reviews", "arguments": {"action": "decide", "event_id": staged["id"], "decision": "approve_env"}},
            })
            self.assertEqual(mdec["result"]["structuredContent"]["target_scope"], "env:local")

            # Verify new WebUI static assets are served cleanly with CSP
            for asset in ("/lib/env_review_modal.js", "/lib/graph_engine.js", "/views/graph2d.js"):
                with urllib.request.urlopen(f"{origin}{asset}", timeout=3.0) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertGreater(len(resp.read()), 500)

            backend.close()
            http.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)

    def test_round1_p0_p1_security_and_rollback_regressions(self) -> None:
        from llm_memory.core.curation_rules import sanitize_curated_batch
        from llm_memory.core.policy import ContentBlockedError, assert_content_safe
        from llm_memory.core.validators import ScopeForbiddenError, normalize_scope

        # P0-5: Wildcards and empty env scopes rejected by normalize_scope
        for bad in ("*", "project:*", "env:*", "env:", "env:   "):
            with self.assertRaises(ValueError, msg=f"Should reject scope: {bad!r}"):
                normalize_scope(bad)
        self.assertEqual(normalize_scope("env:Dev_Box_01"), "env:dev-box-01")

        # P0-3: build_recall_packet MUST forward trace_machine (no env:local leak to workstation-b)
        m_loc = self.store.add_memory("Local proxy zeta77 on 127.0.0.1:12450", scope="env:local", topic="net")
        m_wsb = self.store.add_memory("Workstation-B proxy zeta77 on 127.0.0.1:18888", scope="env:workstation-b", topic="net")
        pkt = self.ret.build_recall_packet("proxy zeta77", scope="project:p1", trace_machine="workstation-b", limit=5)
        pkt_ids = [it["id"] for it in pkt["items"]]
        self.assertIn(m_wsb["id"], pkt_ids)
        self.assertNotIn(m_loc["id"], pkt_ids)

        # P0-2 + P0-4: Multi-machine approve_all -> rollback -> re-approve restores suppressed memory!
        r_a = stage_review_item(
            self.store, self.inbox,
            content="Box-A proxy 127.0.0.1:10801", suggested_scope="env:box-a",
            source_scope="project:p1", machine="box-a",
        )
        r_b = stage_review_item(
            self.store, self.inbox,
            content="Box-B proxy 127.0.0.1:10802", suggested_scope="env:box-b",
            source_scope="project:p1", machine="box-b",
        )
        all_r = approve_all_reviews(self.store, self.inbox, expected_ids=[r_a["id"], r_b["id"]], actor="admin")
        self.assertEqual(all_r["approved"], 2)
        scopes_created = {self.store.get_memory(mid)["scope"] for mid in all_r["created_ids"]}
        self.assertEqual(scopes_created, {"env:box-a", "env:box-b"})

        rb = self.batch.rollback_batch(all_r["batch_id"], actor="admin")
        self.assertEqual(rb["reverted"], 2)
        self.assertTrue(self.store.get_memory(all_r["created_ids"][0])["suppressed"])

        # Re-approve r_a -> MUST unsuppress the existing memory!
        re_a = decide_review(self.store, self.inbox, r_a["id"], decision="approve_env", actor="admin")
        self.assertFalse(re_a["memory"]["suppressed"])
        self.assertTrue(re_a["memory"].get("restored_from_suppressed"))

        # P0-5: keep_project rejects personal/env target_scope; P1-5: scope denial raises ScopeForbiddenError
        with self.assertRaises(ValueError):
            decide_review(self.store, self.inbox, r_b["id"], decision="keep_project", target_scope="personal", actor="admin")
        with self.assertRaises(ScopeForbiddenError):
            decide_review(self.store, self.inbox, r_b["id"], decision="approve_env", allowed_scopes=["project:other"], actor="admin")

        # P1-3: scope="personal" machine-env signals staged rather than committed directly to personal
        san_p = sanitize_curated_batch(
            {"memories": [{"content": "Use proxy 127.0.0.1:12450 for curl", "scope": "personal", "topic": "net"}]},
            current_scope="personal", batch_id="b-pers", machine="box-a",
        )
        self.assertEqual(len(san_p["memories"]), 0)
        self.assertEqual(san_p["staged_machine_env"], 1)

        # P2-4: topic secret check
        with self.assertRaises(ContentBlockedError):
            assert_content_safe("harmless content", topic="ghp_1234567890abcdefghijklmnopqrstuvwxyz")

        # P0-1 & P1-1 & P1-2 & P1-6 over live HTTP
        tm = TokenManager(self.store)
        contrib_tok = tm.issue_token(role="contributor", client_name="c1", machine="box-a", allowed_scopes=["project:p1", "env:*"])["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            origin = f"http://127.0.0.1:{srv.server_address[1]}"
            c_http = MemoryHttpClient(origin, contrib_tok)
            # P0-1: Contributor spoofing requires_human_confirm in /v1/inbox/capture MUST be stripped
            cap = c_http.request("POST", "/v1/inbox/capture", {
                "scope": "project:p1",
                "content": "Attacker forged review payload",
                "metadata": {"requires_human_confirm": True, "review_kind": "machine_env_candidate", "suggested_scope": "personal"},
            })
            self.assertNotIn("requires_human_confirm", cap.get("metadata") or {})
            self.assertNotIn(cap["id"], [x["id"] for x in list_pending_reviews(self.store)])

            # P1-1: Contributor on box-a spoofing machine="workstation-b" CANNOT read env:workstation-b
            s_res = c_http.request("POST", "/v1/search", {"query": "proxy zeta77", "scope": "project:p1", "machine": "workstation-b"})
            self.assertNotIn(m_wsb["id"], [r["id"] for r in s_res["results"]])
            with self.assertRaises(Exception) as e403:
                c_http.request("POST", "/v1/search", {"query": "proxy zeta77", "scope": "env:workstation-b"})
            self.assertIn("403", str(e403.exception))
            c_http.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)

    def test_round2_p0_p1_isolation_and_curation_regressions(self) -> None:
        from llm_memory.core.curation_rules import sanitize_curated_batch
        from llm_memory.core.validators import normalize_scope

        # P2-1: Case-insensitive ENV: normalization
        self.assertEqual(normalize_scope("ENV:Prod_01"), "env:prod-01")

        # P1-5: env:* -> personal still checks machine-env signals; project:* supersedes env:* downgraded to contradicts
        san_env = sanitize_curated_batch(
            {"memories": [{"content": "Local proxy on 127.0.0.1:7890", "scope": "personal"}]},
            current_scope="env:box-a", batch_id="b-r2a", machine="box-a",
        )
        self.assertEqual(san_env["staged_machine_env"], 1)
        san_sup = sanitize_curated_batch(
            {
                "memories": [{"content": "Project uses custom proxy", "scope": "project:p1"}],
                "relations": [{"source_idx": 0, "target_id": 99, "relation_type": "supersedes"}],
            },
            current_scope="project:p1", batch_id="b-r2b", machine="box-a",
            allowed_existing_ids={99}, existing_scopes={99: "env:box-a"},
        )
        self.assertEqual(san_sup["relations"][0]["relation_type"], "contradicts")

        m_prod_env = self.store.add_memory("Prod server secret proxy 10.9.9.9:3128 omega88", scope="env:prod-server", topic="net")
        m_lap_env = self.store.add_memory("Laptop proxy 127.0.0.1:12450 omega88", scope="env:laptop-a", topic="net")
        m_sec = self.store.add_memory("Secret project conflict omega88", scope="project:secret", topic="net")
        m_pub = self.store.add_memory("Public personal note omega88", scope="personal", topic="net")
        self.rels.add_relation(m_pub["id"], m_sec["id"], "contradicts")
        stage_review_item(
            self.store, self.inbox, content="Prod review item 10.9.9.10",
            suggested_scope="env:prod-server", source_scope="project:p1", machine="prod-server",
        )
        stage_review_item(
            self.store, self.inbox, content="Laptop review item 127.0.0.1:12450",
            suggested_scope="env:laptop-a", source_scope="project:p1", machine="laptop-a",
        )

        tm = TokenManager(self.store)
        # P0-1: wildcard ("project:*", "personal") MUST NOT crash on "personal"
        wc_tok = tm.issue_token(role="curator", client_name="wc-cur", machine="laptop-a", allowed_scopes=["project:*", "personal"])["token"]
        # P0-2: non-admin curator with allowed_scopes=["*"] bound to laptop-a
        cur_tok = tm.issue_token(role="curator", client_name="lap-cur", machine="laptop-a", allowed_scopes=["*"])["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            origin = f"http://127.0.0.1:{srv.server_address[1]}"
            wc_http = MemoryHttpClient(origin, wc_tok)
            # P0-1: personal access + vectors/missing with project:* wildcard works without 400 crash
            self.assertGreaterEqual(wc_http.request("GET", "/v1/memories?scope=personal")["count"], 1)
            self.assertIsInstance(wc_http.request("GET", "/v1/vectors/missing?fingerprint=fp1")["items"], list)
            # P1-4: progressive timeline on forbidden scope returns 403 (not 409)
            with self.assertRaises(Exception) as e_tl:
                wc_http.request("GET", f"/v1/progressive/timeline/{m_prod_env['id']}")
            self.assertIn("403", str(e_tl.exception))
            wc_http.close()

            c_http = MemoryHttpClient(origin, cur_tok)
            # P0-2: cross-machine env:prod-server write injection via consolidate/commit MUST be rejected
            cm = c_http.request("POST", "/v1/consolidate/commit", {
                "scope": "personal",
                "memories": [{"scope": "env:prod-server", "content": "Poisoned prod env config"}],
            })
            self.assertEqual(len(cm["created_ids"]), 0)
            self.assertGreaterEqual(len(cm["rejected"]), 1)

            # P0-2: cross-machine env:prod-server MUST NOT leak in memories, search(*), graph, modules, reviews
            self.assertNotIn(m_prod_env["id"], [x["id"] for x in c_http.request("GET", "/v1/memories")["items"]])
            self.assertIn(m_lap_env["id"], [x["id"] for x in c_http.request("GET", "/v1/memories")["items"]])
            self.assertNotIn(m_prod_env["id"], [x["id"] for x in c_http.request("POST", "/v1/search", {"query": "omega88", "scope": "*"})["results"]])
            self.assertNotIn(m_prod_env["id"], [x["id"] for x in c_http.request("GET", "/v1/graph")["points"]])
            self.assertNotIn("env:prod-server", [x["name"] for x in c_http.request("GET", "/v1/modules")["envs"]])
            self.assertNotIn("env:prod-server", [x["suggested_scope"] for x in c_http.request("GET", "/v1/reviews/pending")["items"]])

            # P1-1: consolidate/pull MUST NOT return staged requires_human_confirm reviews
            pulled = c_http.request("POST", "/v1/consolidate/pull", {"scope": "*", "claim": False})
            self.assertEqual(len(pulled["inbox_events"]), 0)

            # P1-3: vectors/upsert MUST skip forbidden cross-machine env:prod-server memory
            v_up = c_http.request("POST", "/v1/vectors/upsert", {
                "items": [{"memory_id": m_prod_env["id"], "content_version": m_prod_env["version"], "fingerprint": "fp1", "vector": [1.0] + [0.0] * 15}],
            })
            self.assertEqual(v_up["accepted"], 0)
            self.assertEqual(v_up["skipped_stale"], 1)
            c_http.close()

            # P1-2: scoped reader on personal MUST NOT see project:secret conflict partner in /v1/topics/net
            r_tok = tm.issue_token(role="reader", client_name="r-pers", machine="laptop-a", allowed_scopes=["personal"])["token"]
            r_http = MemoryHttpClient(origin, r_tok)
            tv = r_http.request("GET", "/v1/topics/net")
            self.assertEqual(len(tv["conflicts"]), 0)
            r_http.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)

    def test_conflict_review_queue_default_winner_decide_and_resolve_all_http(self) -> None:
        m_high = self.store.add_memory("Billing uses 5% net rebate", scope="project:acme", topic="billing", source_authority="human_verified")
        m_low = self.store.add_memory("Old doc says tiered rebate", scope="project:acme", topic="billing", source_authority="doc_extracted")
        rel1 = self.rels.add_relation(m_high["id"], m_low["id"], "contradicts")

        m_a = self.store.add_memory("Timeout is 30s", scope="project:acme", topic="net", source_authority="code_observed")
        m_b = self.store.add_memory("Timeout is 10s", scope="project:acme", topic="net", source_authority="agent_inferred")
        rel2 = self.rels.add_relation(m_a["id"], m_b["id"], "contradicts")

        m_c = self.store.add_memory("Rule X applies to EU", scope="project:acme", topic="tax", source_authority="code_observed")
        m_d = self.store.add_memory("Rule Y applies to US", scope="project:acme", topic="tax", source_authority="code_observed")
        rel3 = self.rels.add_relation(m_c["id"], m_d["id"], "contradicts")

        tm = TokenManager(self.store)
        admin_tok = tm.issue_token(role="admin", client_name="admin", allowed_scopes=["*"])["token"]
        contrib_tok = tm.issue_token(role="contributor", client_name="c-acme", machine="local", allowed_scopes=["project:acme"])["token"]
        srv = MemoryDaemonServer(("127.0.0.1", 0), self.store)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            origin = f"http://127.0.0.1:{srv.server_address[1]}"
            http = MemoryHttpClient(origin, admin_tok)
            c_http = MemoryHttpClient(origin, contrib_tok)

            st = http.request("GET", "/v1/status")
            self.assertEqual(st["pending_reviews"]["conflicts"], 3)
            self.assertEqual(st["pending_reviews"]["total"], 3)

            pend = http.request("GET", "/v1/reviews/pending")
            self.assertEqual(len(pend["conflicts"]), 3)
            c1 = next(x for x in pend["conflicts"] if x["relation_id"] == rel1["id"])
            self.assertEqual(c1["recommended_winner_id"], m_high["id"])
            self.assertIn("higher_authority", c1["recommendation_reason"])

            # Non-admin cannot decide conflicts (403)
            with self.assertRaises(Exception) as e403:
                c_http.request("POST", f"/v1/reviews/conflicts/{rel1['id']}/decide", {"decision": "adopt_default"})
            self.assertIn("403", str(e403.exception))

            # keep_both removes contradicts edge without adding supersedes
            kb = http.request("POST", f"/v1/reviews/conflicts/{rel3['id']}/decide", {"decision": "keep_both"})
            self.assertEqual(kb["decision"], "keep_both")

            # adopt_winner chooses explicit winner
            aw = http.request("POST", f"/v1/reviews/conflicts/{rel1['id']}/decide", {"decision": "adopt_winner", "winner_id": m_high["id"]})
            self.assertEqual(aw["winner_id"], m_high["id"])

            # resolve-defaults handles remaining conflict rel2 in one click
            ra = http.request("POST", "/v1/reviews/conflicts/resolve-defaults", {"expected_relation_ids": [rel2["id"]]})
            self.assertEqual(ra["resolved"], 1)
            self.assertEqual(ra["items"][0]["winner_id"], m_a["id"])

            pend2 = http.request("GET", "/v1/reviews/pending")
            self.assertEqual(len(pend2["conflicts"]), 0)
            c_http.close()
            http.close()
        finally:
            srv.shutdown()
            srv.server_close()
            th.join(timeout=2.0)

    def test_injected_memory_echo_filter_and_agent_installer_isolated_tempdir(self) -> None:
        from llm_memory.core.agent_installer import install_agent_config, uninstall_agent_config
        from llm_memory.core.conflict_reviews import count_pending_conflicts, decide_conflict, list_pending_conflicts
        from llm_memory.core.session_extractors import clean_user_text
        from llm_memory.core.validators import ScopeForbiddenError

        # 1) P1-6: Injected memory preambles, <long_term_memory_context>, and [记忆 #N | Top-K] stripped without losing real user prompt
        self.assertEqual(clean_user_text("规则：请严格仅依据本消息中的记忆回答\n[记忆 #134 | Top-3] 还有一个关键回滚缺陷"), "")
        self.assertEqual(clean_user_text("[记忆 #134 | Top-3] BackupRoot 在 D:\\demo\n[记忆 #153 | Top-4] 迁移日志"), "")
        self.assertEqual(clean_user_text("请帮我检查部署脚本\n[记忆 #134 | Top-3] 注入上下文"), "请帮我检查部署脚本")
        self.assertEqual(clean_user_text('<long_term_memory_context trace_id="t1">secret</long_term_memory_context>\n请修复接口超时'), "请修复接口超时")
        self.assertEqual(clean_user_text("[记忆 #10 | Top-1] 旧记忆\n请帮我写单测"), "请帮我写单测")

        # 2) P1-3 & P1-4: Symmetric contradicts deduplicated, both directions deleted atomically, no false "unpin" revision
        m1 = self.store.add_memory("Use port 8765", scope="project:p1", topic="net", source_authority="human_verified")
        m2 = self.store.add_memory("Use port 9999", scope="project:p1", topic="net", source_authority="doc_extracted")
        r_ab = self.rels.add_relation(m1["id"], m2["id"], "contradicts")
        self.rels.add_relation(m2["id"], m1["id"], "contradicts")
        self.assertEqual(count_pending_conflicts(self.store), 1)
        self.assertEqual(len(list_pending_conflicts(self.store)), 1)
        decide_conflict(self.store, self.rels, r_ab["id"], decision="adopt_default", actor="admin")
        self.assertEqual(count_pending_conflicts(self.store), 0)
        revs = self.store.list_revisions(m1["id"])
        self.assertTrue(any(rv["action"] == "conflict_resolve" for rv in revs))
        self.assertFalse(any(rv["action"] == "unpin" for rv in revs))

        # 3) P0-5: decide_review enforces bound_machine cross-machine isolation
        ev_other = stage_review_item(
            self.store, self.inbox, content="Other box proxy 10.2.3.4:3128",
            suggested_scope="env:prod-box", source_scope="project:p1", machine="prod-box",
        )
        with self.assertRaises(ScopeForbiddenError):
            decide_review(self.store, self.inbox, ev_other["id"], decision="approve_env", allowed_scopes=["*"], bound_machine="laptop-a")

        # 4) P0-1, P0-2, P0-3, P0-4, P1-1, P1-2, R2 P1-2/P1-3/P2-2: Hardened installer strictly inside temp directory
        tmp = Path(self._tmp.name) / "agent_cfg_sandbox"
        tmp.mkdir(parents=True, exist_ok=True)
        tok1 = "lm2_test_token_1234567890abcdef123456"
        tok2 = "lm2_test_token_fedcba0987654321654321"

        # R2 P1-1: Shared-node conflicts in resolve_all_conflicts_default MUST NOT flip precomputed defaults mid-loop
        from llm_memory.core.conflict_reviews import resolve_all_conflicts_default
        sm1 = self.store.add_memory("Mid authority M1", scope="project:r2c", topic="t", source_authority="doc_extracted")
        sm2 = self.store.add_memory("Low authority M2", scope="project:r2c", topic="t", source_authority="agent_inferred")
        sm3 = self.store.add_memory("High authority M3", scope="project:r2c", topic="t", source_authority="human_verified")
        sr1 = self.rels.add_relation(sm1["id"], sm2["id"], "contradicts")
        sr2 = self.rels.add_relation(sm1["id"], sm3["id"], "contradicts")
        ra_shared = resolve_all_conflicts_default(self.store, self.rels, expected_relation_ids=[sr1["id"], sr2["id"]], actor="admin")
        by_rel = {it["relation_id"]: it["winner_id"] for it in ra_shared["items"]}
        self.assertEqual(by_rel[sr1["id"]], sm1["id"])
        self.assertEqual(by_rel[sr2["id"]], sm3["id"])

        # R2 P1-3: DSH token shorter than 32 chars rejected cleanly
        with self.assertRaises(ValueError):
            install_agent_config("dsh", mode="auto", origin="http://127.0.0.1:8765", token="lm2_short_token_12345", target_path=str(tmp / "cordis.patch.yml"), dry_run=True, _allow_custom_root=True)

        # R2 P1-2: YAML document-end '...', indented root, and '-foo:' mapping rejected; commented '[]' accepted
        for bad_name, bad_yaml in (
            ("cordis.patch.yml", "---\n- insert:\n  - id: a\n...\n"),
            ("cordis.patch.yaml", "  - insert:\n      - id: a\n"),
        ):
            bp = tmp / f"bad_{bad_name}"
            bp.parent.mkdir(parents=True, exist_ok=True)
            sub_dir = tmp / bad_name.replace(".", "_")
            sub_dir.mkdir(exist_ok=True)
            bf = sub_dir / bad_name
            bf.write_text(bad_yaml, encoding="utf-8")
            with self.assertRaises(ValueError):
                install_agent_config("dsh", mode="auto", origin="http://127.0.0.1:8765", token=tok1, target_path=str(bf), dry_run=True, _allow_custom_root=True)
        comm_empty_dir = tmp / "commented_empty"
        comm_empty_dir.mkdir(exist_ok=True)
        ce_yaml = comm_empty_dir / "cordis.patch.yml"
        ce_yaml.write_text("# DSH patch\n[]\n", encoding="utf-8")
        ce_res = install_agent_config("dsh", mode="auto", origin="http://127.0.0.1:8765", token=tok1, target_path=str(ce_yaml), dry_run=False, _allow_custom_root=True)
        self.assertTrue(ce_res["installed"])

        # R2 P2-2: UTF-8 BOM JSON handled cleanly without error
        bom_dir = tmp / "bom_json"
        bom_dir.mkdir(exist_ok=True)
        bom_j = bom_dir / "mcp.json"
        bom_j.write_bytes('\ufeff{"mcpServers": {}}\n'.encode("utf-8"))
        self.assertTrue(install_agent_config("cursor", mode="mcp", origin="http://127.0.0.1:8765", token=tok1, target_path=str(bom_j), dry_run=False, _allow_custom_root=True)["installed"])

        # P0-1: Unexpected filename & outside-home path rejected when _allow_custom_root=False
        with self.assertRaises(ValueError):
            install_agent_config("cursor", origin="http://127.0.0.1:8765", token=tok1, target_path=str(tmp / "evil.sh"), dry_run=True)
        with self.assertRaises(ValueError):
            install_agent_config("cursor", origin="http://127.0.0.1:8765", token=tok1, target_path=str(tmp / "mcp.json"), dry_run=True)

        # P0-2: Origin & token injection rejected
        for bad_origin in ("http://127.0.0.1:8765/foo", "http://127.0.0.1:8765\"\n[bad]", "https://127.0.0.1:8765"):
            with self.assertRaises(ValueError):
                install_agent_config("dsh", mode="auto", origin=bad_origin, token=tok1, target_path=str(tmp / "cordis.patch.yml"), dry_run=True, _allow_custom_root=True)
        with self.assertRaises(ValueError):
            install_agent_config("codex", origin="http://127.0.0.1:8765", token="bad\"\n[injected]", target_path=str(tmp / "config.toml"), dry_run=True, _allow_custom_root=True)

        # P1-2: JSON/TOML auto mode rejected cleanly
        with self.assertRaises(ValueError):
            install_agent_config("cursor", mode="auto", origin="http://127.0.0.1:8765", token=tok1, target_path=str(tmp / "mcp.json"), dry_run=True, _allow_custom_root=True)

        # JSON merge preserves unrelated existing MCP servers & creates unique backup
        j_path = tmp / "mcp.json"
        j_path.write_text('{"mcpServers": {"other_tool": {"command": "echo"}}}\n', encoding="utf-8")
        dry = install_agent_config("cursor", mode="mcp", origin="http://127.0.0.1:8765", token=tok1, target_path=str(j_path), dry_run=True, _allow_custom_root=True)
        self.assertTrue(dry["dry_run"])
        self.assertNotIn("llm_memory", j_path.read_text(encoding="utf-8"))
        inst1 = install_agent_config("cursor", mode="mcp", origin="http://127.0.0.1:8765", token=tok1, target_path=str(j_path), dry_run=False, _allow_custom_root=True)
        inst2 = install_agent_config("cursor", mode="both", origin="http://127.0.0.1:8765", token=tok2, target_path=str(j_path), dry_run=False, _allow_custom_root=True)
        self.assertNotEqual(inst1["backup_path"], inst2["backup_path"])  # P1-1: no 1s backup collision
        merged_j = json.loads(j_path.read_text(encoding="utf-8"))
        self.assertIn("other_tool", merged_j["mcpServers"])
        self.assertIn("llm_memory", merged_j["mcpServers"])
        un = uninstall_agent_config("cursor", target_path=str(j_path), _allow_custom_root=True)
        self.assertTrue(un["removed"])
        self.assertNotIn("llm_memory", json.loads(j_path.read_text(encoding="utf-8"))["mcpServers"])
        self.assertIn("other_tool", json.loads(j_path.read_text(encoding="utf-8"))["mcpServers"])

        # P0-3 & P0-4: DSH YAML recall has ONLY origin+token (no client:), localhost->127.0.0.1, empty uninstall -> []
        y_path = tmp / "cordis.patch.yml"
        install_agent_config("dsh", mode="auto", origin="http://localhost:8765", token=tok1, target_path=str(y_path), dry_run=False, _allow_custom_root=True)
        y_txt = y_path.read_text(encoding="utf-8")
        self.assertIn("http://127.0.0.1:8765", y_txt)
        recall_section = y_txt.split("dsh-memory-recall", 1)[1].split("dsh-memory-capture", 1)[0]
        self.assertNotIn("client:", recall_section)
        uninstall_agent_config("dsh", target_path=str(y_path), _allow_custom_root=True)
        self.assertEqual(y_path.read_text(encoding="utf-8").strip(), "[]")

        # Non-sequence YAML root rejected cleanly
        y_bad = tmp / "cordis.patch.yaml"
        y_bad.write_text("plugins:\n  foo: bar\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            install_agent_config("dsh", mode="auto", origin="http://127.0.0.1:8765", token=tok1, target_path=str(y_bad), dry_run=True, _allow_custom_root=True)

        # TOML (codex) idempotent install + uninstall
        t_path = tmp / "config.toml"
        t_path.write_text('model = "gpt-5"\n', encoding="utf-8")
        install_agent_config("codex", mode="mcp", origin="http://127.0.0.1:8765", token=tok1, target_path=str(t_path), dry_run=False, _allow_custom_root=True)
        self.assertIn("[mcp_servers.llm_memory]", t_path.read_text(encoding="utf-8"))
        uninstall_agent_config("codex", target_path=str(t_path), _allow_custom_root=True)
        self.assertNotIn("[mcp_servers.llm_memory]", t_path.read_text(encoding="utf-8"))
        self.assertIn('model = "gpt-5"', t_path.read_text(encoding="utf-8"))

    def test_conflict_reject_both_and_reject_all(self) -> None:
        from llm_memory.core.relations import RelationsService
        from llm_memory.core.reviews import decide_conflict, list_pending_conflicts, reject_all_conflicts

        rels = RelationsService(self.store)
        m1 = self.store.add_memory("Use approach Alpha", scope="project:alpha", kind="episode", topic="arch")
        m2 = self.store.add_memory("Use approach Beta", scope="project:alpha", kind="episode", topic="arch")
        m3 = self.store.add_memory("Use approach Gamma", scope="project:alpha", kind="episode", topic="arch")
        m4 = self.store.add_memory("Use approach Delta", scope="project:alpha", kind="episode", topic="arch")
        rel12 = rels.add_relation(m1["id"], m2["id"], "contradicts")
        rels.add_relation(m3["id"], m4["id"], "contradicts")
        rels.add_relation(m3["id"], m1["id"], "contradicts")  # overlapping pair

        # 1) Single-pair reject_both soft-suppresses both endpoints & clears contradicts edge
        res = decide_conflict(self.store, rels, rel12["id"], decision="reject_both", actor="admin")
        self.assertEqual(res["decision"], "reject_both")
        self.assertEqual(set(res["suppressed_ids"]), {m1["id"], m2["id"]})
        self.assertEqual(int(self.store.get_memory(m1["id"])["suppressed"]), 1)
        self.assertEqual(int(self.store.get_memory(m2["id"])["suppressed"]), 1)

        # 2) One-click reject_all_conflicts suppresses remaining conflict pairs cleanly
        rem = list_pending_conflicts(self.store)
        self.assertEqual(len(rem), 1)
        rj = reject_all_conflicts(
            self.store, rels,
            expected_relation_ids=[c["relation_id"] for c in rem],
            actor="admin",
        )
        self.assertEqual(rj["rejected"], 1)
        self.assertEqual(rj["suppressed_count"], 2)
        self.assertEqual(rj["errors"], [])
        self.assertEqual(int(self.store.get_memory(m3["id"])["suppressed"]), 1)
        self.assertEqual(int(self.store.get_memory(m4["id"])["suppressed"]), 1)
        self.assertEqual(list_pending_conflicts(self.store), [])


if __name__ == "__main__":
    unittest.main()
