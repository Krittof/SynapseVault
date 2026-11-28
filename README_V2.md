# DSHMemory v2 (`llm-memory-local`)

**English** | [简体中文](README_V2.zh-CN.md)

**DSHMemory v2 (`llm-memory-local`)** is a cross-platform (Windows / Linux / macOS), loopback-only (`127.0.0.1:8775`), **pure Python 3.11+ standard-library** local unified memory vault for multi-Agent AI workflows (`DeepSeek Harness (dsh)`, `Antigravity`, `Codex`, `Claude Code`, `Cursor`, and any standard MCP stdio or HTTP client).

## Highlights

- **Zero Third-Party Core Dependencies**: `llm_memory/` runs strictly on Python 3.11+ stdlib (`sqlite3`, `http.server`, `urllib`, `hashlib`, `hmac`, `array`). Zero external pip packages required.
- **Ultra-Light Tier 0 Default**: Background loopback daemon idles under **25 MiB** private RAM with **0 MB VRAM** (zero resident embedding/LLM processes).
- **4-Layer Unidirectional Modular Architecture**:
  - Layer 0: `llm_memory/contracts.py` (5 `typing.Protocol` interfaces, stdlib-only)
  - Layer 1: `llm_memory/core/` (SQLite WAL `db.py`, `store.py`, `vector_cache.py`, `relations.py`, `inbox.py`, `policy.py`, `auth.py`, `governance.py`, `backup.py`, `platform_paths.py`, `lexical.py`, `retrieval.py`, `graph3d.py`, `embedder.py`, `vector_sync.py`)
  - Layer 2: `llm_memory/server/` (thin `daemon.py` shell + domain-split routers: `routes_core.py`, `routes_inbox.py`, `routes_admin.py`, `routes_dsh_compat.py`)
  - Layer 3: `llm_memory/clients/` (`http_client.py`, 12-tool `mcp_stdio.py`, unified `cli.py`)
  - Optional Plugins (`optional/`): strictly lazy-loaded; default OFF (`persona_observer`, `dsh_zst_collector`)
- **4-Tier Scoped Token Security**: `admin` / `curator` / `contributor` / `reader`. Tokens are stored strictly as SHA-256 hashes (`lm2_...`), bind `machine` identity server-side, enforce scope isolation (`personal` + `project:<slug>`), forbid `curator` from permanent `forget`, and support instant per-client revocation (`401`).
- **3-Tier Adaptive Retrieval + 750ms Race Fallback**:
  - **Tier 0** (default): NFKC + CJK 2-gram + BM25 + 3× bilingual `search_terms` boost + identifier channel + clause MaxSim + 1-hop relation expansion + dual-scope joint recall (`project:<slug>` 1.15× + `personal`).
  - **Tier 1A**: OpenAI-compatible `/v1/embeddings` API with hot switching, Query Vector LRU cache, and 620–750ms race fallback to Tier 0.
  - **Tier 1B**: On-demand `ManagedLlamaEmbedServer` (`llama-server --embeddings`) for local GGUF batch backfill; terminates immediately after backfill (`0 MB` idle VRAM).
- **Zero-Modification `dsh` Compatibility**: Preserves all 5 `/api/*` endpoints (`/api/source/session`, `/api/source/event`, `/api/host-recall/query`, `/api/host-recall/validate` fail-closed, `/api/bridge/query`) for existing `adapter/index.mjs` and `adapter/host-recall.mjs`.
- **Zero-CDN Bilingual WebUI + Decoupled Electron 3D Star Map**:
  - Built-in WebUI (`ui/web-console/`) served directly at `http://127.0.0.1:8775/` with ZH/EN toggle, `?` help popovers, and one-click MCP config/prompt copy.
  - Decoupled Electron 3D Semantic Star Map (`ui/desktop-3d/`) connects via `ApiClient(baseUrl, token)` without owning the daemon lifecycle — closing the 3D window never disconnects MCP or `dsh` clients.
- **Track 2 Forward-Compatible Frozen Schema**: `updated_rev`, `deleted_rev`, cross-platform logical vector fingerprint, 5-tuple Staging Inbox idempotency, and `config_version: 2`.

---

## Quick Start

### 1. Start the Loopback Daemon

```bash
# Default OS data dir, loopback 127.0.0.1:8775
python -m llm_memory.clients.cli daemon --port 8775

# Custom data directory
python -m llm_memory.clients.cli --data-dir /path/to/data daemon --port 8775
```

Open `http://127.0.0.1:8775/` in your browser to access the zero-CDN WebUI console.

### 2. Issue Scoped Tokens for Your Agents

```bash
# Contributor token for an IDE / coding agent (read + capture to Staging Inbox)
python -m llm_memory.clients.cli token issue --role contributor --client antigravity --machine workstation-1 --scopes "*"

# Curator token (can consolidate inbox & link relations, cannot permanently forget)
python -m llm_memory.clients.cli token issue --role curator --client codex --machine workstation-1 --scopes "*"

# DSH host adapter token (contributor + dsh host bridge)
python -m llm_memory.clients.cli token issue --role contributor --client dsh-cli --machine workstation-1 --allow-dsh-host
```

### 3. Connect Any MCP Agent (Antigravity / Codex / Claude Code / Cursor)

```json
{
  "mcpServers": {
    "llm-memory": {
      "command": "python",
      "args": [
        "-m", "llm_memory.clients.mcp_stdio",
        "--origin", "http://127.0.0.1:8775"
      ],
      "env": {
        "LLM_MEMORY_TOKEN": "<paste-your-scoped-token>"
      }
    }
  }
}
```

### 4. Lossless Read-Only Migration from v1.0

```bash
python -m llm_memory.clients.cli migrate --v1-db /path/to/v1/memory.sqlite3 --v2-db /path/to/v2/memory.sqlite3
```

The source v1 database is opened strictly read-only (`?mode=ro&immutable=1`) and is never modified. Re-running migration is idempotent.

### 5. Optional Decoupled 3D Star Map Viewer

```bash
cd ui/desktop-3d
npm install
npx electron . --origin http://127.0.0.1:8775 --token "<reader-or-admin-token>"
```

### 6. Background Auto-Start (Cross-Platform)

- **Windows 10/11**: `.\deploy\install.ps1 -Port 8775 -RegisterTask` (uses `conhost.exe --headless`, zero popup window)
- **Linux (`systemd --user`) & macOS (`launchd`)**: `./deploy/install.sh --port 8775 --register-service`

---

## Verification & Benchmarks

```bash
# Architecture guard + M1–M4 full test suite
python -m unittest discover -s tests/v2 -v

# Bilingual (ZH + EN) Tier 0 Recall@5 benchmark
python -m eval.benchmark_v2
```
