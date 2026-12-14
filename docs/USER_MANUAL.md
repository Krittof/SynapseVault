# SynapseVault Full User & Operations Manual (v2.5.0)

[简体中文版](USER_MANUAL.zh-CN.md) | [Beginner Quick-Start Guide](BEGINNER_GUIDE.md) | [Back to README](../README.md)

This manual covers daily operations for **SynapseVault (`llm-memory-local`) v2.5.0**, including the Web Console UI (with collapsible sidebar, live count badges, topbar refresh, and the **0-Token Reflection Hygiene card**), **step-by-step setup for all 7 supported Agents (Antigravity / Cursor / Claude / Codex / `dsh` / WorkBuddy / Doubao Desktop)**, **v2.5.0 retrieval upgrades (temporal intent routing, adaptive dense RRF, optional local Cross-Encoder reranking, session diversity, calibrated abstention, and Windows GBK UTF-8 stdio safety)**, **fair project/global guaranteed slots & gated Turn-1 rolling `handoff` continuity**, **single-source Playbook expand cues**, Direct-DB offline fallback, optional local embedding model links & one-sentence AI deploy prompt, CLI subcommands (including `handoff` / `reflect`), all 21 MCP tools, full-auto global promotion & leak guardrails, two-phase bulk remediation with rollback, modular project/topic packs, and encrypted hot backups.

---

> [!IMPORTANT]
> **Daemon Autostart & Direct-DB Offline Fallback (`v2.2.0`)**:
> - Starting in `v2.2.0`, MCP (`mcp_stdio`) and Hook (`hook_inject`) automatically fall back to **Direct-DB local SQLite** when the daemon is stopped (as long as `LLM_MEMORY_DATA_DIR` / `--data-dir` is set or default path is used).
> - Enabling **Background Autostart on Login** in the Web Console login modal or **Settings -> Startup & Background Daemon** (no admin required, headless, `~17–25 MB` RAM, `0 MB` VRAM) is still strongly recommended to keep the Web Console, scheduled LLM Auto-Curator, background vector sync, and sub-10ms warm recall always ready.

## 1. Management UI Locations & How to Open Them

SynapseVault ships with **two local-only management interfaces** bound strictly to `127.0.0.1` (zero external CDNs, zero telemetry):

### 1.1 Built-In Web Console UI (Default — Recommended)
- **Source location**: `ui/web-console/` (`index.html`, `app.js`, and 7 native ES module views under `ui/web-console/views/` — **zero build step, no Node.js required**).
- **How it is served**: Automatically served by the Python loopback daemon; you do **not** run a separate frontend server.
- **Preferred Way to Open (Desktop App Shortcut + System Tray — Recommended)**:
  1. **First-time setup** (creates the Desktop shortcut with the custom SynapseVault icon, starts the daemon + Windows system tray guard, and opens an isolated standalone app window with zero personal browser account data):
     ```bash
     python -m llm_memory.clients.cli app shortcut install
     python -m llm_memory.clients.cli app launch
     python -m llm_memory.clients.cli token bootstrap
     ```
     *(If you opened `http://127.0.0.1:8775/` manually on first launch, the login modal also has **"Create Desktop shortcut"** checked by default, or you can toggle it anytime under **Settings -> Startup, Desktop Shortcut & Background Daemon**.)*
  2. **Every day afterwards (replaces terminal commands & browser URLs)**:
     - Simply **double-click the `SynapseVault` Desktop shortcut** (or click the **SynapseVault** icon in the Windows system tray).
     - If the daemon is stopped, it starts automatically with zero black console window; if already running, it focuses the existing isolated app window (auto-detecting Edge → Chrome → Brave → Vivaldi → Chromium, falling back to your default browser).
     - Closing the window only closes the UI; right-click the system tray icon -> **Quit Completely** to cleanly stop both the daemon and the tray.
- **Alternative (Manual Browser Tab)**:
  - Run `python -m llm_memory.clients.cli daemon --port 8775`, fetch the token with `python -m llm_memory.clients.cli token bootstrap`, and open `http://127.0.0.1:8775/` in any browser.
  - Use the top-right buttons anytime to toggle **English / 中文** or open **`? Quick Guide`**.

#### Web Console 7-Tab & Sidebar Overview

- **Sidebar Polish (`v2.2.0`)**: The left navigation rail shows live badges for **🧠 Memories** (active count) and **📥 Inbox** (amber highlight when pending drafts > 0), includes a **`« Collapse` / `»`** toggle persisted in `localStorage` for compact 64px icon-rail mode on narrow screens, and shows version + `Offline-Ready` status in the footer.

| Tab | Module | Key Capabilities |
| :--- | :--- | :--- |
| **⚡ Agent Mounts** | `ui/web-console/views/agents.js` | Generate or 1-click write configs for Antigravity, Cursor, Claude, Codex, `dsh`, **WorkBuddy (Tencent)**, **Doubao Desktop**, or custom Agents; switch Mode A / B / A+B; toggle client access live; strictly read-only historical session scan & selective import |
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

## 3.6 Per-Agent Configuration Guide (All 7 Supported Clients)

> Prerequisite: run `pip install --no-deps -e .`, start the daemon, open `http://127.0.0.1:8775/`, and issue a scoped token per client in **⚡ Agent Mounts** (or use **⚡ 1-Click Auto-Write** where supported).

| Client | Recommended Mode | Verified Step-by-Step Setup |
| :--- | :--- | :--- |
| **Antigravity** | Bundled Plugin (Auto-Inject + MCP) | Copy `plugins/antigravity/synapsevault` to `~/.gemini/config/plugins/synapsevault` and enable **SynapseVault** in Customizations to activate `PreInvocation` auto-inject (with same-turn dedup), 21 MCP tools, and conflict rules. |
| **Cursor** | Hook Auto-Inject + MCP | Click **1-Click Auto-Write** in **⚡ Agent Mounts** (merges `~/.cursor/mcp.json` and `beforeSubmitPrompt` hook with automatic `.bak` backup) and restart Cursor. |
| **Claude Code / Desktop** | Hook Auto-Inject + MCP | Click **1-Click Auto-Write** in **⚡ Agent Mounts** (merges `UserPromptSubmit` hook and MCP JSON) and restart Claude. |
| **OpenAI Codex** | Standard MCP (TOML) + Hard-Trigger Rule | Auto-write `[mcp_servers.synapsevault]` into `~/.codex/config.toml`, then copy the Web Console's `AGENTS.md` hard-trigger snippet (`memory_index` ~15 tokens/item) into your global or project `AGENTS.md`. |
| **DeepSeek Harness (`dsh`)** | Native Host Bridge + MCP | Auto-write `cordis.patch.yml` (Web/Desktop profiles supported) to enable native `/api/host-recall/query` injection and standard MCP. |
| **WorkBuddy (Tencent)** | 1-Click `mcp.json` + UI Trust Confirm | 1. In **⚡ Agent Mounts**, select **WorkBuddy** and click **⚡ 1-Click Auto-Write** (safely merges `~/.workbuddy/mcp.json`).<br>2. Open WorkBuddy -> **Experts · Skills · Connectors -> Connectors -> Custom Connectors (top-right) -> MCP Service Management**.<br>3. Locate `llm_memory` and click **Trust** (one-time WorkBuddy security confirmation); once the green dot shows **`21/21 tools enabled`**, it is live. |
| **Doubao Desktop** | Custom Connector (`STDIO`) | 1. In **⚡ Agent Mounts**, select **Doubao Desktop** and issue a token.<br>2. Open Doubao Desktop -> **Work Mode -> Plugins -> `+ Add` (top-right) -> New Custom Connector**.<br>3. Set **Server Name** to `synapsevault` and **Transport** to **`STDIO`**.<br>4. Set **Command** to your Python executable (`python` or full `python.exe` path).<br>5. Under **Args**, click `+ Add` twice: `-m` and `llm_memory.clients.mcp_stdio`.<br>6. Under **Env**, click `+ Add` and set `LLM_MEMORY_TOKEN = <token>` (optionally add `LLM_MEMORY_DATA_DIR = <data-dir>` for Direct-DB offline fallback).<br>7. Click **Save** and switch to **Work Mode -> Local PC** to call all 21 MCP tools. *(Note: Doubao's local DB is encrypted; ask Doubao to call `memory_capture` in chat to save new facts.)* |

---

## 3.7 Optional Local Embedding Model (Tier 1B) — Download Links & One-Sentence AI Deploy

> **Note**: SynapseVault's default **Tier 0** (pure SQLite + FTS5 + bilingual MaxSim + MMR, `0 MB` VRAM) already achieves `97.73%` Recall@1 / `100.0%` Recall@5 with **no model download required**. Only enable Tier 1B if you want 100% offline semantic rescue for zero-lexical-overlap cross-lingual queries.
> Recommended model: **`Qwen3-Embedding-0.6B-Q8_0.gguf`** (~610 MiB / 639 MB, Apache-2.0, SHA-256: `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439`). Standard version releases intentionally **do not** attach the binary GGUF file (to keep releases lean and within self-upgrade limits). Download from any of these mirrors:

- **Mirror 1 (HuggingFace Official)**: `https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf`
- **Mirror 2 (HF-Mirror, fast in China)**: `https://hf-mirror.com/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf`
- **Mirror 3 (Dedicated GitHub Model Release)**: `https://github.com/Krittof/SynapseVault/releases/tag/models-qwen3-embedding-0.6b`
- **One-Command Verified Fetch**: `python deploy/fetch_local_model.py` (automatically tries `hf -> hf-mirror -> github`, resumable, honors `HTTPS_PROXY`; override with `--source hf-mirror`).

### One-Sentence AI Deploy Prompt (Paste into Any Coding Agent)

```text
Please set up Tier 1B local offline vector search for my SynapseVault installation: run `python deploy/fetch_local_model.py` (use `--source hf-mirror` if HuggingFace is slow) to download and SHA-256-verify Qwen3-Embedding-0.6B-Q8_0.gguf, install or locate llama.cpp's `llama-server` binary for my OS, configure both paths in SynapseVault Tier 1B settings, and run one `backfill` pass to verify vector coverage.
```

> Note: `Qwen3-Embedding-0.6B` is an embedding model only and cannot be used for LLM Auto-Curation (use a `>= 7B` local chat model or a low-cost cloud API such as `deepseek-chat`).

---

## 4. Complete 21-Tool MCP Reference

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
| | `memory_reviews` | List or resolve pending memory conflict (`contradicts`) and machine-env review items | `admin` |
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
| Garbled Chinese / Unicode output in Windows MCP stdio or CLI | Fixed in `v2.4.1+`: `mcp_stdio` writes UTF-8 directly to `sys.stdout.buffer` and CLI/daemon force UTF-8 `reconfigure` even under Windows `cp936`/GBK with `PYTHONUTF8=0`. |

---

## 7. What's New in v2.4.1 – v2.5.0 & Verified Benchmarks

- **Windows GBK / Non-UTF-8 Safety (`v2.4.1`)**: `mcp_stdio` writes strict UTF-8 bytes directly to `sys.stdout.buffer` (plus `reconfigure(encoding="utf-8", errors="replace")` in CLI/daemon and `"PYTHONUTF8": "1"` in generated stdio templates), preventing mojibake and `UnicodeEncodeError` on Chinese Windows.
- **Fast Vector & Lexical Shortlist (`v2.4.1`)**: `VectorCache` uses an in-memory LRU (`2048` entries) keyed by `(memory_id, fp, content_version)` with zero per-read SHA-256 hashing; `clause_maxsim_score` is deferred until after the lexical shortlist.
- **Temporal Intent Routing (`v2.5.0`, `temporal_ops.py`)**: Automatically detects historical/temporal queries (`when`, years, month+year, duration, `before`/`after`) and disables recency decay so older events are not penalized.
- **Adaptive Score-Aware Dense RRF & Session Diversity (`v2.5.0`)**: Automatically raises dense semantic weight when lexical overlap is low (`top_lex_msim < 0.35`) to improve conceptual/preference recall, and applies session-prefix diversity in Top-5 to prevent single-session crowding.
- **Optional Local Cross-Encoder Reranker & Calibrated Abstention (`v2.5.0`)**: Supports loopback `llama-server --reranking` (e.g. `bge-reranker-v2-m3-Q8_0`) via `reranker_local.py`, paired with `fidelity_gate.py` (speaker-prefix attribution + predicate grounding + Cross-Encoder abstention floor) to block false injections on unanswerable queries.

### Verified Local-Only Benchmark Summary (`$0` API Cost)

| Benchmark | Pipeline | Key Result |
| :--- | :--- | :--- |
| **ICLR 2025 `LongMemEval-S` (150-QA, `K=5`)** | `ours_tier0` (0-model CPU) | Recall@5 **`88.50%`** · Hit@5 `96.45%` · NDCG@5 `0.8537` |
| **ICLR 2025 `LongMemEval-S` (150-QA, `K=5`)** | `ours_hybrid_rerank` (local `Qwen3-Embed-0.6B` + `bge-reranker-v2-m3`) | Recall@5 **`89.95%`** · Hit@5 **`98.58%`** · NDCG@5 **`0.9022`** · `_abs` **`66.67%`** (vs `0.0%` BM25/Dense) |
| **LoCoMo-10 Full-Dialog (5,882 raw turns)** | `v2.5.0` Hybrid + Rerank + Abstention | Pos Hit@1/5/10 **`59.44% / 75.85% / 81.64%`** · Cat 5 False Inject **`56.28%`** (`-39.01 pp` vs baseline) |
