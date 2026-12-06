# SynapseVault Full User & Operations Manual (v1.3.0)

[简体中文版](USER_MANUAL.zh-CN.md) | [Beginner Quick-Start Guide](BEGINNER_GUIDE.md) | [Back to README](../README.md)

This manual covers daily operations for **SynapseVault (`llm-memory-local`) v1.3.0**, including management UI locations, CLI subcommands, all 20 MCP tools, full-auto global promotion & leak guardrails, single-item reclassify/promote & two-phase bulk remediation with rollback, adaptive dynamic cutoff injection, 4-tier source authority, modular project/topic packs, and encrypted hot backups.

---

> [!IMPORTANT]
> **Daemon Required for Automatic Injection**: Agents cannot perform automatic memory recall or injection unless the local SynapseVault daemon is running (hooks fail closed silently when stopped). Enable **Background Autostart on Login** in the Web Console login modal or **Settings -> Startup & Background Daemon** (no admin required, headless, `~17–25 MB` RAM, `0 MB` VRAM).

## 1. Management UI Locations & How to Open Them

SynapseVault ships with **two local-only management interfaces** bound strictly to `127.0.0.1` (zero external CDNs, zero telemetry):

### 1.1 Built-In Web Console UI (Default — Recommended)
- **Source location**: `ui/web-console/` (`index.html`, `app.js`, and 7 native ES module views under `ui/web-console/views/` — **zero build step, no Node.js required**).
- **How it is served**: Automatically served by the Python loopback daemon; you do **not** run a separate frontend server.
- **How to open**:
  1. Start the local daemon (skip if already registered as a login auto-start service):
     ```bash
     python -m llm_memory.clients.cli daemon --port 8775
     ```
  2. In a second terminal, fetch the local bootstrap admin token (`lm2_...`):
     ```bash
     python -m llm_memory.clients.cli token bootstrap
     ```
  3. Open **`http://127.0.0.1:8775/`** in any browser (replace `8775` if you started with a custom `--port`), paste the `lm2_...` token, and click **Connect**.
  4. Use the top-right buttons anytime to toggle **English / 中文** or open **`? Quick Guide`**.

#### Web Console 7-Tab Overview

| Tab | Module | Key Capabilities |
| :--- | :--- | :--- |
| **⚡ Agent Mounts** | `ui/web-console/views/agents.js` | Generate copy-ready configs for Cursor, Claude, Codex, Antigravity, `dsh`, or custom Agents; switch Mode A / B / A+B; toggle client access live; strictly read-only historical session scan & selective import |
| **🧠 Memories** | `ui/web-console/views/memories.js` | Bilingual search, filter by scope/kind/client, inspect revision history, CAS-locked edit, soft suppress/restore, permanent forget (tombstone) |
| **🗂 Topics** | `ui/web-console/views/topics.js` | Browse memories grouped dynamically by topic |
| **📥 Inbox & Curation** | `ui/web-console/views/inbox.js` | Review captured/imported raw drafts, curate into official memories, or skip |
| **🕸 2D Graph** | `ui/web-console/views/graph2d.js` | Interactive 2D graph of memory nodes and 1-hop typed relations (`depends_on`, `related`, `supersedes`, `contradicts`, `elaborates`) |
| **🔐 Governance & Tokens** | `ui/web-console/views/governance.js` | Issue/revoke 4-tier RBAC `scoped_tokens`; include/exclude sources by machine or client; manage global Persona Core & `blocked_terms`; copy MCP templates |
| **⚙ 3-Tier & Settings** | `ui/web-console/views/settings.js` | **Custom Recall Injection Budget** (`lean` / `balanced` / `deep` / custom `1–15` items + per-client overrides + live token estimate); Tier 0 / 1A / 1B embedding setup & backfill; opt-in Auto-Watcher & LLM Auto-Curator; encrypted hot backup create/verify; optional Persona Observer toggle |

### 1.2 Decoupled 3D Semantic Star Map Desktop Viewer (Optional)
- **Source location**: `ui/desktop-3d/` (standalone Electron viewer; closing the window never stops the background daemon or MCP sessions).
- **How to open** (requires Node.js):
  ```bash
  cd ui/desktop-3d
  npm install
  npm start
  ```
  Connect it to `http://127.0.0.1:8775` with your token to explore the 3D semantic star map.

---

## 2. Local Data Directory & File Layout

Default OS data directories (overridable anywhere on the command line via `--data-dir <dir>` or `--db <sqlite-file>`):

| OS | Default Data Directory |
| :--- | :--- |
| **Windows** | `%LOCALAPPDATA%\llm-memory-local\` |
| **macOS** | `~/Library/Application Support/llm-memory-local/` |
| **Linux** | `${XDG_DATA_HOME:-~/.local/share}/llm-memory-local/` |

Key files stored locally:
- `memory_v2.sqlite3` (+ `-wal` / `-shm`): Single-file SQLite vault (Schema v3: memories, revision chains, tombstones, relations, inbox, token SHA-256 hashes, `recall_traces`, optional vector cache).
- `admin_token.dpapi` (Windows DPAPI) or `admin_token.txt` (POSIX `0600`): Bootstrap local admin token.
- `embed_config.dpapi/.json` & `automation_config.dpapi/.json`: Protected optional embedding and automation settings (API keys are write-only, never echoed).
- `connection.json` & `daemon.lock`: Active origin metadata and single-instance OS file lock.

---

## 3. Complete CLI Command Reference

Invoke via `python -m llm_memory.clients.cli <subcommand>` (or `synapsevault <subcommand>` after `pip install --no-deps -e .`):

### 3.1 Daemon, MCP, Status & Prompt Hooks
```bash
# Start loopback HTTP daemon (also serves Web Console UI at http://127.0.0.1:8775/)
python -m llm_memory.clients.cli daemon --port 8775

# Start 16-tool standard MCP stdio server (normally spawned by your Agent/IDE)
python -m llm_memory.clients.cli mcp --origin http://127.0.0.1:8775 --token-file <path>

# Inspect vault counts, schema_version, global_revision, and vector coverage
python -m llm_memory.clients.cli status

# Fail-closed prompt hook helper (inherits live server recall_budget when --limit is omitted)
python -m llm_memory.clients.cli hook-inject --origin http://127.0.0.1:8775 --format text --prompt "your query" --cwd "/path/to/repo"
```

### 3.2 4-Tier RBAC Scoped Tokens
```bash
# Retrieve or create bootstrap local admin token (for WebUI sign-in)
python -m llm_memory.clients.cli token bootstrap

# Issue a least-privilege token (role: admin | curator | contributor | reader)
python -m llm_memory.clients.cli token issue --role contributor --client cursor --machine local --scopes "*"

# List tokens (metadata only; plaintext is never stored)
python -m llm_memory.clients.cli token list

# Immediately revoke a token
python -m llm_memory.clients.cli token revoke tok_xxxxxxxxxxxx
```

### 3.3 Search, Capture, Guardrail Pinning & Custom Recall Budgets (v1.1.1)
```bash
# Search vault (MMR on by default; supports --no-mmr, --mmr-lambda, and bi-temporal --as-of)
python -m llm_memory.clients.cli search "Redis pool" --scope project:shop --limit 5

# Capture a raw note into Staging Inbox (<5 ms, secret-screened)
python -m llm_memory.clients.cli capture "Use Decimal half-up rounding for tax calculations" --scope project:shop --client cli

# Pin / unpin a critical guardrail memory and optionally set importance / source_authority
python -m llm_memory.clients.cli pin 12 --importance 2.0 --authority human_verified
python -m llm_memory.clients.cli pin 12 --unpin

# Modular Memory Packs: unmount/remount/archive/forget finished client scopes or topics (v1.2.0)
python -m llm_memory.clients.cli module list
python -m llm_memory.clients.cli module unmount --scope project:client-alpha --reason "client finished"
python -m llm_memory.clients.cli module remount --scope project:client-alpha
python -m llm_memory.clients.cli module unmount --topic alpha-migration
python -m llm_memory.clients.cli module suppress --scope project:client-alpha
python -m llm_memory.clients.cli module forget --scope project:client-alpha --reason "contract ended"

# Show or tune global & per-client recall injection budgets (live, zero client restart)
python -m llm_memory.clients.cli budget show
python -m llm_memory.clients.cli budget set --preset lean          # 3 items / 900 chars
python -m llm_memory.clients.cli budget set --preset balanced      # 4 items / 1400 chars
python -m llm_memory.clients.cli budget set --preset deep          # 8 items / 3200 chars
python -m llm_memory.clients.cli budget set --client cursor --preset lean
python -m llm_memory.clients.cli budget set --client claude-code --limit 10 --guaranteed 2 --max-chars 4000
python -m llm_memory.clients.cli budget set --client cursor --clear-client
```

### 3.4 Persisted Recall Traces & Read-Only Markdown Mirror
```bash
# Inspect persisted recall audit traces (filter by client, scope, channel, or memory ID)
python -m llm_memory.clients.cli traces --limit 20
python -m llm_memory.clients.cli traces --client cursor --memory-id 12

# Export deterministic read-only YAML-frontmatter Markdown tree + INDEX.md (Obsidian / Git-diff friendly)
python -m llm_memory.clients.cli export-md --out ./memory-mirror
python -m llm_memory.clients.cli export-md --out ./memory-mirror --scope project:shop
```

### 3.5 Optional Vector Backfill, Encrypted Hot Backups & Migration
```bash
# Tier 1A: Backfill missing vectors via an OpenAI-compatible embedding API
python -m llm_memory.clients.cli backfill --embed-url https://api.example.com/v1/embeddings --embed-model text-embedding-3-small

# Tier 1B: On-demand local llama-server GGUF backfill (spawns, syncs, exits -> 0 MB idle VRAM)
python -m llm_memory.clients.cli backfill --llama-server /path/to/llama-server --model /path/to/embed.gguf

# Encrypted hot backup, verification, and restore (passphrase via LLM_MEMORY_BACKUP_PASSPHRASE env var)
python -m llm_memory.clients.cli backup create --out ./backups/vault.llmmem.bak --mode passphrase
python -m llm_memory.clients.cli backup verify ./backups/vault.llmmem.bak
python -m llm_memory.clients.cli backup restore ./backups/vault.llmmem.bak --target ./restored.sqlite3

# Lossless read-only migration from legacy v1 SQLite
python -m llm_memory.clients.cli migrate --v1-db /path/to/old.sqlite3
```

---

## 4. Complete 20-Tool MCP Reference

| Category | Tool Name | Purpose | Min Role |
| :--- | :--- | :--- | :--- |
| **3-Layer Progressive Disclosure** | `memory_index` | **Layer 1**: compact ~15–20 token shortlist (ID, version, title, score) | `reader` |
| | `memory_timeline` | **Layer 2**: chronological siblings + 1-hop typed relations around an ID | `reader` |
| | `memory_get` | **Layer 3**: batch fetch full content, relations, and optional revision history | `reader` |
| **Search, Status & Audit** | `memory_search` | Full search (supports `mmr`, `mmr_lambda`, bi-temporal `as_of`) | `reader` |
| | `memory_status` | Vault counts, revision, pause state, vector coverage, RSS | `reader` |
| | `memory_traces` | Query persisted `recall_traces` by client, scope, channel, or `memory_id` | `reader` |
| **Capture & Curation** | `memory_capture` | Enqueue raw session notes into Staging Inbox (default Agent write path) | `contributor` |
| | `memory_consolidate_pull` | Pull secret-scrubbed Staging Inbox packet with `claim_token` | `curator` |
| | `memory_consolidate_commit` | Atomically commit distilled memories, relations, and inbox IDs | `curator` |
| | `memory_relate` | Add a directed 1-hop typed relation edge between two active memories | `curator` |
| **Admin Governance** | `memory_add` | Directly insert an official memory (supports `source_authority`, `pinned`, `importance`) | `admin` |
| | `memory_correct` | Update an active memory with CAS optimistic version lock + revision log | `admin` |
| | `memory_pin` | Pin/unpin a guardrail slot or update `importance` / `source_authority` | `admin` |
| | `memory_module` | List Core vs Project/Topic packs, or `unmount`/`remount`/`suppress`/`restore`/`forget` | `reader` (list) / `admin` (write) |
| | `memory_reclassify` | In-place move/reclassify (`scope`/`kind`/`topic`/`authority`) or promote to global `personal` | `admin` |
| | `memory_batch` | Two-phase bulk remediation (`dry_run` → `confirm_token`), list batches, or 1-click rollback | `admin` |
| | `memory_suppress` | Soft-suspend (`suppress`) or restore (`restore`) a memory | `admin` |
| | `memory_forget` | Permanently forget a memory and write an anti-resurrection tombstone | `admin` |
| **Vector Sync** | `memory_vectors_missing` | List active memories missing vectors for a logical fingerprint | `curator` |
| | `memory_vectors_upsert` | Batch upsert L2-normalized float32 vectors into `embedding_cache` | `curator` |

---

## 5. Post-Mortem Audit & Governance Workflow (SOP)

Whenever an Agent acts on stale or incorrect memory:

1. **Trace the exact injection**: Grab the `trace_id` or `[#id vN]` tag from the injected block, or run:
   ```bash
   python -m llm_memory.clients.cli traces --client cursor --limit 10
   ```
   Verify the exact memory `#id`, version, match channel, score, and whether MMR/degradation triggered.
2. **Remediate cleanly** (in WebUI **🧠 Memories** or via CLI/MCP):
   - **Fact evolved**: Use **Correct** (CAS version bump preserves full `memory_revisions` history).
   - **Temporarily mute**: Use **Suppress** (reversible anytime).
   - **Wrong / never resurface**: Use **Forget** (writes an anti-resurrection tombstone so future read-only scans never re-import it).
3. **Protect critical rules**: Pin must-not-miss project rules (`pin <id>`) and ensure `max_guaranteed >= 1` in your recall budget.

---

## 6. Operations & Troubleshooting Checklist

| Symptom | Fix |
| :--- | :--- |
| Cannot open `http://127.0.0.1:8775/` | 1. Verify `http://127.0.0.1:8775/v1/health` responds `"status": "ok"`;<br>2. Ensure `127.0.0.1` and `localhost` bypass any system HTTP proxy;<br>3. Check if the daemon was launched on a different `--port`. |
| `Another llm-memory daemon instance is already running` | An instance already owns `daemon.lock`. Check `/v1/health` before starting another process. |
| `HTTP 401 Unauthorized` | Token is invalid or revoked; issue a fresh token in **🔐 Governance & Tokens** or via `token issue`. |
| `HTTP 403 client_unmounted` | That Agent's switch was paused in **⚡ Agent Mounts**; toggle it back ON to resume immediately. |
| Need an instant global kill-switch | Toggle global pause in the WebUI header or call `POST /v1/pause {"paused": true}`. |
| Moving your vault to a new machine | Run `backup create --mode passphrase`, transfer the encrypted `.bak` file, and run `backup restore` on the new machine. |
