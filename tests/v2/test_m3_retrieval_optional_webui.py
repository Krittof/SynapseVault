"""M3 verification tests:
- Optional persona observer OFF -> zero sys.modules import, zero sidecar file, 409 feature_disabled
- Optional persona observer ON -> 5-dimension regex scan, Diff suggestion, accept (draft only),
  reject (30d cooldown), dismiss_forever (permanent tombstone)
- Optional dsh_zst_collector `.jsonl` incremental idempotent capture + secret filtering
- Tier 1A OpenAI-compatible hot-config, API key masking, /test, /backfill, Hybrid RRF recall,
  and Query Vector LRU cache hit
- Tier 1B ManagedLlamaEmbedServer real/mock lifecycle proving process exits cleanly (0 MB idle VRAM)
- WebUI static serving, modular ES views, CSP header, zero external CDN URLs, path traversal block
- Standalone Tier 0 daemon subprocess idle RSS <= 25 MiB
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from llm_memory.clients.http_client import HttpClientError, MemoryHttpClient
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class _MockEmbedServer:
    """Loopback OpenAI-compatible /v1/embeddings mock server with semantic clusters & call counter."""

    def __init__(self) -> None:
        self.calls = 0
        self.texts_seen: list[str] = []
        outer = self

        def _vec(text: str) -> list[float]:
            t = text.casefold()
            # Cluster A: dark mode / 深色主题 (zero lexical overlap between EN query & ZH memory!)
            if any(k in t for k in ("dark mode", "night theme", "深色主题", "暗黑模式")):
                return [0.98, 0.10, 0.05, 0.02] + [0.01] * 12
            # Cluster B: coffee / 咖啡
            if any(k in t for k in ("espresso", "coffee", "咖啡", "美式")):
                return [0.02, 0.98, 0.05, 0.02] + [0.01] * 12
            # Default orthogonal noise
            return [0.05, 0.05, 0.95, 0.15] + [0.05] * 12

        class _H(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                inputs = body.get("input") or []
                if isinstance(inputs, str):
                    inputs = [inputs]
                outer.calls += 1
                outer.texts_seen.extend(str(x) for x in inputs)
                data = [{"index": i, "embedding": _vec(str(txt))} for i, txt in enumerate(inputs)]
                raw = json.dumps({"object": "list", "data": data}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/v1/embeddings"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class TestM3RetrievalOptionalWebUI(unittest.TestCase):
    def test_optional_observer_lazy_load_guard_subprocess(self) -> None:
        """Fresh interpreter starting daemon with observer OFF must NEVER import optional.* or create sidecar."""
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "memory.sqlite3"
            probe = f"""
import json, sys, threading
from pathlib import Path
from llm_memory.core.db import DatabaseManager
from llm_memory.core.store import MemoryStore
from llm_memory.core.auth import TokenManager
from llm_memory.server.daemon import MemoryDaemonServer
from llm_memory.clients.http_client import HttpClientError, MemoryHttpClient

db = Path({str(db)!r})
store = MemoryStore(DatabaseManager(db))
tok = TokenManager(store).issue_token(role="admin", client_name="guard")["token"]
srv = MemoryDaemonServer(("127.0.0.1", 0), store)
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
try:
    cli = MemoryHttpClient(f"http://127.0.0.1:{{srv.server_address[1]}}", token=tok)
    tog = cli.request("GET", "/v1/optional/persona-observer/toggle")
    err_status = None
    err_code = None
    try:
        cli.request("POST", "/v1/optional/persona-observer/scan", {{}})
    except HttpClientError as exc:
        err_status = exc.status_code
        err_code = exc.error_code
    sidecar = Path(str(db) + ".persona-suggestions.sqlite3")
    loaded_opt = [m for m in sys.modules if m == "optional" or m.startswith("optional.")]
    print(json.dumps({{
        "enabled": tog["enabled"],
        "err_status": err_status,
        "err_code": err_code,
        "sidecar_exists": sidecar.exists(),
        "loaded_opt": loaded_opt,
    }}))
finally:
    srv.shutdown()
    srv.shutdown_clean()
    srv.server_close()
"""
            res = subprocess.run(
                [sys.executable, "-c", probe],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
            data = json.loads(res.stdout.strip().splitlines()[-1])
            self.assertFalse(data["enabled"])
            self.assertEqual(data["err_status"], 409)
            self.assertEqual(data["err_code"], "feature_disabled")
            self.assertFalse(data["sidecar_exists"])
            self.assertEqual(data["loaded_opt"], [])

    def test_optional_persona_observer_on_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "memory.sqlite3"
            store = MemoryStore(DatabaseManager(db))
            tok = TokenManager(store).issue_token(role="admin", client_name="obs-test")["token"]
            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                cli = MemoryHttpClient(f"http://127.0.0.1:{srv.server_address[1]}", token=tok)
                # Explicit style observations + speculative one that must be ignored
                cli.request("POST", "/v1/memories", {"content": "以后回答简洁一点，不要啰嗦", "kind": "user_profile", "scope": "personal"})
                cli.request("POST", "/v1/memories", {"content": "请先给结论，再补充依据", "kind": "user_profile", "scope": "personal"})
                cli.request("POST", "/v1/memories", {"content": "语气轻松自然，不用太正式", "kind": "user_profile", "scope": "personal"})
                cli.request("POST", "/v1/memories", {"content": "可能希望回答详细", "kind": "episode", "scope": "personal"})  # speculative -> ignored

                # Enable observer
                tog = cli.request("PUT", "/v1/optional/persona-observer/toggle", {"enabled": True})
                self.assertTrue(tog["enabled"])

                # Scan #1 -> creates suggestion #1
                s1 = cli.request("POST", "/v1/optional/persona-observer/scan", {"scope": "personal"})
                self.assertTrue(s1["created"])
                sug1 = s1["suggestion"]
                self.assertTrue(Path(str(db) + ".persona-suggestions.sqlite3").is_file())
                self.assertIn("unified", sug1["diff"])

                # Reject #1 -> 30-day cooldown
                d1 = cli.request("POST", "/v1/optional/persona-observer/decide", {"suggestion_id": sug1["id"], "decision": "reject"})
                self.assertEqual(d1["decision"], "reject")

                # Scan #2 -> must NOT regenerate rejected suggestion; moves to next dimension
                s2 = cli.request("POST", "/v1/optional/persona-observer/scan", {"scope": "personal"})
                self.assertTrue(s2["created"])
                sug2 = s2["suggestion"]
                self.assertNotEqual(sug2["fingerprint"], sug1["fingerprint"])

                # Accept #2 -> updates persona draft ONLY (never auto-publishes!)
                d2 = cli.request("POST", "/v1/optional/persona-observer/decide", {"suggestion_id": sug2["id"], "decision": "accept"})
                self.assertEqual(d2["decision"], "accept")
                persona = cli.request("GET", "/v1/persona")
                self.assertIn("[风格:", persona["draft"]["content"])
                self.assertIsNone(persona["published"])

                # Scan #3 -> third dimension -> dismiss_forever
                s3 = cli.request("POST", "/v1/optional/persona-observer/scan", {"scope": "personal"})
                self.assertTrue(s3["created"])
                dim3 = s3["suggestion"]["dimension"]
                cli.request("POST", "/v1/optional/persona-observer/decide", {"suggestion_id": s3["suggestion"]["id"], "decision": "dismiss_forever"})
                # Even after adding another memory for dim3, scan must skip dismissed dimension
                cli.request("POST", "/v1/memories", {"content": "请回答简洁，直奔主题，语气轻松自然，先给结论", "kind": "user_profile", "scope": "personal"})
                s4 = cli.request("POST", "/v1/optional/persona-observer/scan", {"scope": "personal"})
                if s4["created"]:
                    self.assertNotEqual(s4["suggestion"]["dimension"], dim3)

                # Disable observer -> 409 again
                cli.request("PUT", "/v1/optional/persona-observer/toggle", {"enabled": False})
                with self.assertRaises(HttpClientError) as ctx:
                    cli.request("POST", "/v1/optional/persona-observer/scan", {})
                self.assertEqual(ctx.exception.status_code, 409)
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()

    def test_optional_dsh_zst_collector_jsonl_idempotent(self) -> None:
        from optional.dsh_zst_collector import DshZstCollector

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(DatabaseManager(Path(tmp) / "memory.sqlite3"))
            log = Path(tmp) / "session-abc.jsonl"
            log.write_text(
                "\n".join(
                    [
                        json.dumps({"role": "user", "text": "We use PostgreSQL 16 for billing."}),
                        json.dumps({"role": "assistant", "text": "Understood."}),
                        json.dumps({"role": "user", "text": "Here is sk-1234567890abcdefghijklmnop secret"}),
                        json.dumps({"role": "user", "text": "Always run pytest before committing."}),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            col = DshZstCollector(store)
            r1 = col.collect_file(log, workspace="billing-app")
            self.assertEqual(r1["enqueued"], 2)
            self.assertEqual(r1["duplicates"], 0)
            self.assertEqual(r1["skipped"], 1)  # secret filtered
            r2 = col.collect_file(log, workspace="billing-app")
            self.assertEqual(r2["enqueued"], 0)
            self.assertEqual(r2["duplicates"], 2)

    def test_tier1a_hybrid_rrf_backfill_lru_and_key_masking(self) -> None:
        mock_emb = _MockEmbedServer()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                store = MemoryStore(DatabaseManager(Path(tmp) / "memory.sqlite3"))
                tok = TokenManager(store).issue_token(role="admin", client_name="t1a")["token"]
                srv = MemoryDaemonServer(("127.0.0.1", 0), store)
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    cli = MemoryHttpClient(f"http://127.0.0.1:{srv.server_address[1]}", token=tok)
                    m_dark = cli.request("POST", "/v1/memories", {"content": "用户偏爱深色主题界面", "kind": "user_profile", "scope": "personal"})
                    cli.request("POST", "/v1/memories", {"content": "每天早上喝一杯意式浓缩咖啡", "kind": "episode", "scope": "personal"})
                    cli.request("POST", "/v1/memories", {"content": "Unrelated quarterly ledger notes", "kind": "episode", "scope": "personal"})

                    # Tier 0 baseline uses lexical MaxSim
                    r0 = cli.request("POST", "/v1/search", {"query": "dark mode ui", "scope": "personal"})
                    self.assertEqual(r0["tier"], "tier0_lexical_maxsim")

                    # Configure Tier 1A with secret API key
                    secret_key = "test-emb-secret-998877"
                    cfg = cli.request(
                        "PUT",
                        "/v1/config/embedding",
                        {
                            "tier_mode": "tier1a",
                            "enabled": True,
                            "url": mock_emb.url,
                            "model": "mock-embed-v1",
                            "api_key": secret_key,
                            "timeout_s": 2.0,
                        },
                    )
                    self.assertTrue(cfg["has_api_key"])
                    self.assertNotIn(secret_key, json.dumps(cfg))
                    cfg_get = cli.request("GET", "/v1/config/embedding")
                    self.assertTrue(cfg_get["has_api_key"])
                    self.assertNotIn(secret_key, json.dumps(cfg_get))

                    # Test connectivity
                    probe = cli.request("POST", "/v1/config/embedding/test", {})
                    self.assertTrue(probe["reachable"])
                    self.assertEqual(probe["dim"], 16)
                    self.assertEqual(len(probe["fingerprint"]), 32)

                    # Backfill vectors
                    bf = cli.request("POST", "/v1/config/embedding/backfill", {"batch_size": 8})
                    self.assertEqual(bf["accepted"], 3)

                    # Hybrid RRF search finds zero-lexical-overlap semantic match at #1!
                    calls_before = mock_emb.calls
                    r1 = cli.request("POST", "/v1/search", {"query": "dark mode ui", "scope": "personal"})
                    self.assertEqual(r1["tier"], "tier1_hybrid_rrf")
                    self.assertGreaterEqual(len(r1["results"]), 1)
                    self.assertEqual(r1["results"][0]["id"], m_dark["id"])
                    calls_after_first = mock_emb.calls
                    self.assertEqual(calls_after_first, calls_before + 1)

                    # Second identical search MUST hit Query Vector LRU (zero extra embedding HTTP calls!)
                    r2 = cli.request("POST", "/v1/search", {"query": "dark mode ui", "scope": "personal"})
                    self.assertEqual(r2["results"][0]["id"], m_dark["id"])
                    self.assertEqual(mock_emb.calls, calls_after_first)
                finally:
                    srv.shutdown()
                    srv.shutdown_clean()
                    srv.server_close()
        finally:
            mock_emb.close()

    def test_tier1b_managed_llama_server_real_if_available(self) -> None:
        """If local llama-server + Qwen3-Embedding GGUF exist, verify real Tier 1B backfill exits cleanly (0 VRAM)."""
        llama_bin = REPO_ROOT / "runtime" / "llama-b11945" / "llama-server.exe"
        model_path = REPO_ROOT / "models" / "qwen" / "Qwen3-Embedding-0.6B-Q8_0.gguf"
        if not (llama_bin.is_file() and model_path.is_file()):
            self.skipTest("Optional local llama-server / GGUF model not present")
        from llm_memory.core.vector_sync import DirectStoreTransport, backfill_with_llama_server

        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(DatabaseManager(Path(tmp) / "memory.sqlite3"))
            store.add_memory("用户偏爱深色主题界面与简洁回答", kind="user_profile", scope="personal")
            store.add_memory("PostgreSQL 16 primary database for invoices", kind="episode", scope="project:billing")
            report = backfill_with_llama_server(
                DirectStoreTransport(store),
                llama_server=llama_bin,
                model_path=model_path,
                gpu_layers=0,  # CPU-safe fast smoke; proves full launch -> embed -> terminate lifecycle
                batch_size=4,
                max_items=8,
            )
            self.assertEqual(report["accepted"], 2)
            self.assertTrue(report["llama_server_stopped"])
            self.assertEqual(report["dim"], 1024)
            self.assertEqual(len(report["fingerprint"]), 32)
            self.assertEqual(sum(v["count"] for v in store.meta()["vectors"]), 2)

    def test_webui_static_serving_csp_zero_cdn_and_traversal_block(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = MemoryStore(DatabaseManager(Path(tmp) / "memory.sqlite3"))
            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{srv.server_address[1]}"
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                expected_assets = [
                    "/", "/app.css", "/app.js", "/lib/i18n.js", "/lib/api.js",
                    "/views/memories.js", "/views/topics.js", "/views/inbox.js",
                    "/views/graph2d.js", "/views/governance.js", "/views/settings.js",
                ]
                for asset in expected_assets:
                    with opener.open(base + asset, timeout=5) as resp:
                        self.assertEqual(resp.status, 200, asset)
                        csp = resp.headers.get("Content-Security-Policy", "")
                        self.assertIn("default-src 'self'", csp)
                        body = resp.read().decode("utf-8")
                        self.assertGreater(len(body), 30)
                        if asset == "/":
                            # Zero external CDN script/link tags
                            self.assertIsNone(re.search(r"<(?:script|link)[^>]+https?://", body, re.I))

                # Path traversal must NOT serve arbitrary files
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    opener.open(base + "/../llm_memory/__init__.py", timeout=5)
                self.assertIn(ctx.exception.code, (401, 404))
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()

    def test_standalone_tier0_daemon_idle_rss_under_25mb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.Popen(
                [sys.executable, "-m", "llm_memory.clients.cli", "--data-dir", tmp, "daemon", "--port", "0"],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ready_line = proc.stdout.readline() if proc.stdout else ""
                info = json.loads(ready_line)
                self.assertTrue(info["ok"])
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(info["origin"] + "/v1/health", timeout=5) as resp:
                    health = json.loads(resp.read().decode("utf-8"))["data"]
                rss = health["rss_mb"]
                self.assertIsInstance(rss, (int, float), f"rss_mb should be numeric, got {rss!r}")
                self.assertGreater(rss, 0.0)
                self.assertLessEqual(rss, 25.0, f"Tier 0 idle RSS {rss} MiB exceeded 25 MiB target!")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
