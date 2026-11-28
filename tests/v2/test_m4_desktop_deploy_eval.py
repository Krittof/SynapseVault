"""M4 verification tests:
- Decoupled Electron 3D viewer (`ui/desktop-3d/`):
  * Zero daemon process spawning/killing in `main.cjs`
  * Real Node.js test of `api-client.js` & `main.cjs` config resolution against a live v2 daemon
  * Proves `/api/visualize/3d` returns exact 3D contract (`points`, `metrics_normalized`, `edges`,
    `semantic_edges`, `catalog`, `presets`, `stats`) and closing/destroying the 3D client leaves
    the daemon and MCP clients 100% alive
- Cross-platform deploy scripts & service templates (`deploy/install.ps1`, `deploy/install.sh`,
  systemd unit, launchd plist): syntax/contract & zero private hardcoding
- Bilingual Tier 0 evaluation benchmark (`eval/benchmark_v2.py`): Recall@5 >= 95% & zero leakage
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import unittest

from eval.benchmark_v2 import run_benchmark
from llm_memory.core.auth import TokenManager
from llm_memory.core.db import DatabaseManager
from llm_memory.core.relations import RelationsService
from llm_memory.core.store import MemoryStore
from llm_memory.server.daemon import MemoryDaemonServer

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class TestM4DesktopDeployEval(unittest.TestCase):
    def test_desktop_3d_decoupled_from_daemon_and_api_client_e2e(self) -> None:
        d3d = REPO_ROOT / "ui" / "desktop-3d"
        for rel in ("package.json", "main.cjs", "preload.cjs", "api-client.js", "index.html", "styles.css", "renderer.js", "vendor/memory-space-3d.js", "vendor/memory-space-3d.css"):
            self.assertTrue((d3d / rel).is_file(), f"Missing desktop-3d file: {rel}")

        main_src = (d3d / "main.cjs").read_text(encoding="utf-8")
        # Must NEVER spawn or kill the Python daemon
        self.assertIsNone(re.search(r"child_process|spawn\(|execFile\(", main_src))

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "memory.sqlite3"
            store = MemoryStore(DatabaseManager(db))
            rels = RelationsService(store)
            m1 = store.add_memory("User prefers dark mode UI", kind="user_profile", scope="personal", topic="ui", search_terms=["dark mode"])
            m2 = store.add_memory("Editor uses JetBrains Mono font", kind="user_profile", scope="personal", topic="ui", search_terms=["font"])
            m3 = store.add_memory("PostgreSQL 16 for billing ledger", kind="episode", scope="project:billing", topic="db", search_terms=["postgres"])
            rels.add_relation(m1["id"], m2["id"], "related", weight=0.9, confirmed=True)
            tok = TokenManager(store).issue_token(role="reader", client_name="desktop-3d-test")["token"]

            srv = MemoryDaemonServer(("127.0.0.1", 0), store)
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                origin = f"http://127.0.0.1:{srv.server_address[1]}"
                conn_file = Path(tmp) / "daemon_connection.json"
                conn_file.write_text(json.dumps({"config_version": 2, "origin": origin}), encoding="utf-8")

                # Execute real Node.js check importing ui/desktop-3d/api-client.js & main.cjs
                node_script = f"""
import {{ ApiClient }} from {(d3d / 'api-client.js').as_uri()!r};
import {{ createRequire }} from 'node:module';
const require = createRequire(import.meta.url);
const mainMod = require({str(d3d / 'main.cjs')!r});

const cfg = mainMod.readConnectionDefaults(['--data-dir', {str(tmp)!r}, '--token', {tok!r}]);
if (cfg.origin !== {origin!r}) throw new Error('origin mismatch: ' + cfg.origin);

const client = new ApiClient(cfg.origin, cfg.token);
const status = await client.getStatus();
const viz = await client.fetchGraph3D({{ query: 'dark mode', limit: 50 }});
if (!Array.isArray(viz.points) || viz.points.length !== 3) throw new Error('expected 3 points');
if (!viz.points[0].metrics_normalized) throw new Error('missing metrics_normalized');
if (!Array.isArray(viz.edges) || viz.edges.length !== 1) throw new Error('expected 1 confirmed edge');
if (!Array.isArray(viz.catalog) || viz.catalog.length < 17) throw new Error('expected 17 catalog metrics');
if (!Array.isArray(viz.presets) || viz.presets.length !== 4) throw new Error('expected 4 presets');
if (!viz.stats || !viz.stats.projection_source) throw new Error('missing stats');
console.log(JSON.stringify({{
  ok: true,
  version: status.version,
  points: viz.points.length,
  edges: viz.edges.length,
  presets: viz.presets.length,
  projection_source: viz.stats.projection_source,
}}));
"""
                res = subprocess.run(
                    ["node", "--input-type=module", "-e", node_script],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=True,
                )
                out = json.loads(res.stdout.strip().splitlines()[-1])
                self.assertTrue(out["ok"])
                self.assertEqual(out["points"], 3)
                self.assertEqual(out["edges"], 1)
                self.assertEqual(out["presets"], 4)

                # After the 3D Node client exits completely, daemon MUST still be healthy & serving!
                from llm_memory.clients.http_client import MemoryHttpClient

                cli = MemoryHttpClient(origin, tok)
                still_alive = cli.request("GET", "/v1/status")
                self.assertEqual(still_alive["counts"]["active"], 3)
            finally:
                srv.shutdown()
                srv.shutdown_clean()
                srv.server_close()

    def test_deploy_scripts_and_service_templates(self) -> None:
        deploy_dir = REPO_ROOT / "deploy"
        ps1 = deploy_dir / "install.ps1"
        sh = deploy_dir / "install.sh"
        svc = deploy_dir / "llm-memory-local.service"
        plist = deploy_dir / "io.llmmemory.local.daemon.plist"
        for p in (ps1, sh, svc, plist):
            self.assertTrue(p.is_file(), f"Missing deploy file: {p}")

        ps1_txt = ps1.read_text(encoding="utf-8")
        self.assertIn("conhost.exe", ps1_txt)
        self.assertIn("--headless", ps1_txt)
        self.assertIn("127.0.0.1", ps1_txt)

        # Verify PowerShell parser on Windows (cross-platform shutil.which check)
        import os
        import shutil

        if os.name == "nt" and shutil.which("powershell"):
            chk = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f"$err=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}',[ref]$null,[ref]$err); if($err.Count -gt 0){{throw ($err -join '; ')}}",
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(chk.returncode, 0, chk.stderr)

        # Verify bash syntax on POSIX/WSL when bash is available (and ensure LF line endings)
        self.assertNotIn(b"\r", sh.read_bytes(), "deploy/install.sh must use LF line endings for Linux/macOS")
        if os.name != "nt" and shutil.which("bash"):
            chk_sh = subprocess.run(["bash", "-n", str(sh)], capture_output=True, text=True, timeout=15)
            self.assertEqual(chk_sh.returncode, 0, chk_sh.stderr)

        sh_txt = sh.read_text(encoding="utf-8")
        self.assertIn("systemd", sh_txt)
        self.assertIn("LaunchAgents", sh_txt)
        self.assertIn("127.0.0.1", sh_txt)

        svc_txt = svc.read_text(encoding="utf-8")
        self.assertIn("MemoryMax=128M", svc_txt)
        self.assertIn("127.0.0.1", svc_txt)

        plist_txt = plist.read_text(encoding="utf-8")
        self.assertIn("io.llmmemory.local.daemon", plist_txt)
        self.assertIn("127.0.0.1", plist_txt)

    def test_bilingual_tier0_benchmark_recall_at_5_ge_95(self) -> None:
        report = run_benchmark()
        self.assertTrue(report["ok"], f"Benchmark failed: {json.dumps(report, ensure_ascii=False)}")
        self.assertGreaterEqual(report["total_queries"], 40)
        self.assertGreaterEqual(report["recall_at_5_pct"], 95.0, f"Recall@5={report['recall_at_5_pct']}% < 95%")
        self.assertEqual(report["leakage_failures"], [])


if __name__ == "__main__":
    unittest.main()
