# SynapseVault

**English** | [简体中文](README.zh-CN.md) | [Beginner Quick-Start Guide](docs/BEGINNER_GUIDE.md) | [新手保姆级引导](docs/BEGINNER_GUIDE.zh-CN.md)

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/core%20deps-0%20(stdlib%20only)-10b981)](#architecture--memory-pipeline)
[![OS: Windows | Linux | macOS](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-38bdf8)](#cross-platform-compatibility)
[![License: MIT](https://img.shields.io/badge/license-MIT-818cf8)](LICENSE)

**SynapseVault** (`llm-memory-local`) is an ultra-lightweight, local-first, **zero-dependency Python 3.11+ standard-library** unified long-term memory library for multi-Agent AI workflows.

Stop repeating your preferences, architecture decisions, and debugging lessons every time you switch between **Cursor**, **Claude Code**, **OpenAI Codex**, **Antigravity**, **DeepSeek Harness (`dsh`)**, or any MCP-compatible AI assistant.

---

## Multi-Tier Adaptive Memory Retrieval

SynapseVault ships with a **3-Tier Adaptive Retrieval Engine** so you can start with zero hardware/API requirements and scale up seamlessly whenever needed:

| Tier | Mode | Runtime Requirements | Memory / VRAM | Retrieval Strategy | Best For |
| --- | --- | --- | --- | --- | --- |
| **Tier 0** *(Default)* | Zero-Model Lexical + Relational | Pure Python 3.11+ stdlib (SQLite WAL + FTS5) | `~17–25 MB` RAM · **`0 MB` VRAM** | NFKC + CJK 2-gram + BM25 + 3× bilingual `search_terms` + clause MaxSim + 1-hop relations | Everyday local use, laptops without GPUs, 100% offline privacy |
| **Tier 1A** *(Optional)* | Cloud / Remote Embedding Hybrid | Any OpenAI-compatible `/v1/embeddings` API | `~20–28 MB` RAM · **`0 MB` VRAM** | Tier 0 + Cosine Vector Search fused via **RRF** + Query Vector LRU Cache + **620–750 ms** timeout fallback to Tier 0 | Fuzzy semantic phrasing & cross-concept matching without local GPU |
| **Tier 1B** *(Optional)* | Local On-Demand GGUF Embedding | Local `llama-server` + `.gguf` embedding model | **`0 MB` idle VRAM** (spawns on backfill, exits immediately) | Batch-syncs local vectors on demand, then serves Tier 1 Hybrid RRF offline | 100% offline semantic search on machines with a local GPU/CPU |

---

## Memory Algorithm Overview & Flowcharts

### 1. Memory Lifecycle (Capture → Filter → Curate → Store)

1. **Multi-Channel Capture (Read-Only / Event / MCP)**: Raw turns enter via MCP `memory_capture`, native `dsh` bridge, manual selection, or the opt-in read-only incremental session watcher.
2. **Safety Policy & Idempotency**: Every item passes secret/credential & user `blocked_terms` screening and 5-tuple deduplication before entering the **Staging Inbox**.
3. **Distillation & Curation**: Either manually in WebUI, via a `curator`-role Agent, or via the opt-in Cloud/Local LLM Auto-Curator, noisy chat logs are distilled into concise atomic memories (`user_profile`, `episode`, `transient`), enriched with bilingual `search_terms` and directed 1-hop typed relations (`depends_on`, `related`, `supersedes`, `contradicts`, `elaborates`).
4. **Atomic Persistence & Integrity**: Stored in a single local SQLite WAL database with optimistic version locking (CAS), full revision history, and anti-resurrection tombstones on permanent `forget`.

### 2. Multi-Tier Retrieval & Ranking Pipeline

1. **Query Normalization & Fast Abstention**: Small talk (`hi`, `thanks`, `你好`) abstains immediately (`0` noise injected). Substantive queries are normalized via NFKC, CJK 2-gram tokenization, and exact identifier extraction (ports, error codes, file names).
2. **Tier 0 Scoring**: Combines FTS5 **BM25**, **3× weighted bilingual `search_terms`**, **clause-level MaxSim**, **dual-scope joint recall** (`project:<slug>` boosted `1.15×` + `personal` baseline), and **1-hop relation expansion**.
3. **Tier 1 Hybrid Race + Fail-Closed Fallback**: When Tier 1A/1B vectors exist, query embeddings check an in-memory **LRU cache** first; live embedding calls race against a strict **620–750 ms deadline** and fuse via **Reciprocal Rank Fusion (RRF)**. Any timeout or network error falls back cleanly to Tier 0.
4. **Negative-Control Guard & Safe Framing**: Suppressed and forgotten memories are strictly excluded (`0%` leak rate). Final hits are wrapped in `<long_term_memory_context>` explicitly marked as untrusted historical reference data.

```mermaid
flowchart TD
  subgraph Ingest["1. Capture & Curation Pipeline"]
    SRC["Agents & Local Logs\n(Cursor / Claude / Codex / dsh / Antigravity)"] -->|"MCP / Hook / Strictly Read-Only Scan"| POL["Secret & Blocked-Term Policy\n+ 5-Tuple Idempotency"]
    POL --> INBOX["Staging Inbox (SQLite)"]
    INBOX -->|"WebUI / Curator Agent / Opt-In LLM Auto-Curator"| DISTILL["Distilled Memories + Bilingual search_terms\n+ 1-Hop Typed Relations"]
    DISTILL --> DB[("SQLite WAL + FTS5\n+ Optional Vector Cache")]
  end

  subgraph Recall["2. Multi-Tier Adaptive Retrieval Pipeline"]
    Q["Incoming User Query\n(MCP / Hook / Host Recall)"] --> ABST{"Small-Talk\nAbstention?"}
    ABST -->|"Yes"| EMPTY["Return Empty (0 Noise)"]
    ABST -->|"No"| NORM["NFKC + CJK 2-gram + Identifier Split"]
    NORM --> T0["Tier 0 Core\nBM25 + 3x search_terms + Clause MaxSim\n+ Dual-Scope (Project 1.15x + Personal)"]
    NORM --> T1{"Tier 1A/1B\nVectors Active?"}
    T1 -->|"Yes (<= 750ms Race + LRU)"| VEC["Cosine Vector Search"]
    T1 -->|"No / Timeout Fallback"| RRF["RRF Fusion & 1-Hop Relation Expansion"]
    T0 --> RRF
    VEC --> RRF
    RRF --> GUARD["Exclude Suppressed/Forgotten\nWrap Untrusted Reference Context"]
    GUARD --> OUT["Inject Concise Top-K Context (~60 tokens)"]
  end

  DB -.-> T0
  DB -.-> VEC
```

---

## Scope of Applicability

### Ideal Use Cases
- **Multi-Agent Developers**: Switching daily between Cursor, Claude Code, Codex, Antigravity, and DeepSeek Harness while keeping one unified memory of preferences, environment paths, and project decisions.
- **Lightweight / No-GPU Machines**: Runs at `~17–25 MB` RAM and `0 MB` VRAM by default — no Docker, no heavy vector DB, no resident local LLM required.
- **Privacy-First & Offline Workflows**: Strict `127.0.0.1` loopback binding, local SQLite storage, DPAPI / `0600` credential encryption, automatic secret blocking, and zero telemetry.
- **Long-Term Engineering Memory**: Remembering coding style, toolchain quirks, port assignments, debugging pitfalls, and cross-project conventions across weeks and months.

### Non-Goals & Boundaries
- **Not a Full-Codebase or Large-PDF RAG Engine**: SynapseVault is optimized for distilled, high-signal facts and decisions (dozens to thousands of atomic memories), not indexing 100k-line raw source trees or multi-hundred-page raw documents.
- **Single-Machine Loopback Only (Track 1)**: Binds strictly to `127.0.0.1` and does not expose public internet endpoints or multi-device cloud sync out of the box.
- **Curation Quality Matters for Tier 0**: Tier 0 achieves `97.7%–100%` bilingual recall when memories are distilled with clean facts and bilingual `search_terms`. Dumping raw uncurated chat logs directly without curation works best with Tier 1A/1B embeddings or the opt-in LLM Auto-Curator enabled.

---

## Measured Benchmarks (Tier 0 Zero-Model · 0 MB VRAM)

| Metric | Baseline | SynapseVault (Tier 0) | Improvement |
| --- | --- | --- | --- |
| **Context Tokens** (4 real multi-Agent sessions) | `27,502` user-only tokens (`1.75M` full raw JSONL) | **`59.6` avg tokens** per top-3 injection (max `97`) | **99.78% saved** (`461×` smaller) |
| **Retrieval Latency** | `233.2 ms` brute-force scan across 40 local logs | **`4.94 ms`** P95 in-process (`6.34 ms` P50 @ 1,000 memories) | **`47×` faster** (`37×` @ 1k scale) |
| **Real-World Recall** (12 cross-Agent queries) | `0%` cold start · `58.3%` naive keyword search | **`100.0%` Recall@1** (`12/12`, MRR `1.000`) | **+41.7 pp** over naive search |
| **Bilingual Stress Recall** (44 queries + 1,000 memories) | `63.6%` R@1 / `68.2%` R@5 naive search | **`97.7%` R@1 / `100.0%` R@5** (`0` leaks) | **+34.1 pp R@1 / +31.8 pp R@5** |
| **Idle Footprint** | Heavy resident embedding / vector DB containers | **`~17–25 MB` RAM · `0 MB` VRAM** | Pure stdlib SQLite WAL + FTS5 |

---

## Key Features

- **3 Connection Modes for Every Agent (User-Selectable)**:
  - **Mode A (Automatic Per-Turn Injection)**: Native host bridge for `dsh`; real fail-closed `hook-inject` CLI for Claude Code (`UserPromptSubmit`), Cursor (`beforeSubmitPrompt`), and generic prompt hooks.
  - **Mode B (Standard MCP Tools)**: 12-tool zero-dependency MCP stdio server (`memory_search`, `memory_capture`, `memory_consolidate_pull/commit`, `memory_relate`, etc.).
  - **Mode A + B Together**: Automatic per-turn recall + full MCP read/write/curation tools.
- **Strictly Read-Only Multi-Agent Session Scanner**: Auto-discovers local logs from Antigravity, Codex, DeepSeek Harness (`.jsonl.zstd` & `projcache`), Cursor (`agent-transcripts/*.jsonl` & read-only `state.vscdb`), Claude Code, plus persistent custom scan folders (`.jsonl`, `.json`, `.md`, `.txt`).
- **Opt-In Full-Auto Loop**: Background incremental read-only watcher + OpenAI-compatible Cloud/Local LLM Auto-Curator (disabled by default for zero idle overhead).
- **Zero-CDN Bilingual Web Console (`ZH` / `EN`)**: Agent Mount Manager, Memory Search/Edit/History, Dynamic Topics, Inbox Curation, 2D Knowledge Graph, and an interactive 4-step Quick-Start Guide.

---

## Quick Start (3 Steps)

> First time setting up MCP or local AI memory? Follow the step-by-step **[Beginner Quick-Start Guide](docs/BEGINNER_GUIDE.md)** ([中文版](docs/BEGINNER_GUIDE.zh-CN.md)).

```bash
# 1. Clone and start loopback daemon (Python 3.11+, zero pip install required)
git clone https://github.com/Krittof/SynapseVault.git
cd SynapseVault
python -m llm_memory.clients.cli daemon --port 8775

# 2. In a second terminal, fetch your local admin token
python -m llm_memory.clients.cli token bootstrap
```

3. Open **`http://127.0.0.1:8775/`**, paste the `lm2_...` token, open **Agent Mounts**, choose **Mode A / Mode B / Mode A+B**, click **Connect**, and paste the auto-filled snippet into your Agent.

---

## One-Click Agent Deploy & Mount Prompt

Copy and paste the prompt below directly into **Cursor**, **Claude Code**, **Codex**, **Antigravity**, or **DeepSeek Harness (`dsh`)** to let your AI assistant deploy, verify, and mount SynapseVault automatically:

````markdown
Help me deploy and mount SynapseVault (https://github.com/Krittof/SynapseVault) locally on my machine. Follow these steps strictly:

1. **Environment check**: Verify Python >= 3.11 (`python --version` or `python3 --version`) and capture the absolute path of the Python executable.
2. **Clone & verify**: Clone `https://github.com/Krittof/SynapseVault.git` into a dedicated folder (do not scatter files into system directories), then run `python -m unittest discover -s tests/v2 -v` to confirm all tests pass.
3. **Start loopback daemon**: Check if `http://127.0.0.1:8775/v1/health` is already live. If not, start the loopback daemon (`python -m llm_memory.clients.cli daemon --port 8775`, or register auto-start via `deploy/install.ps1` on Windows / `deploy/install.sh` on Linux/macOS after asking me).
4. **Issue least-privilege token**: Issue a scoped token for THIS client (`python -m llm_memory.clients.cli token issue --role contributor --client <client-name> --machine local --scopes "*"`; add `--allow-dsh-host` if mounting `dsh`). Never echo raw tokens back in chat logs unnecessarily.
5. **Non-destructive mount**: Back up my existing client config before editing, then **merge** (never overwrite other MCP servers or settings!) the SynapseVault config using absolute paths for both `python` and `PYTHONPATH`:
   - Choose my preferred mode (ask me first if unclear): **Mode A** (Auto-Inject hook via `hook-inject` / `dsh` host bridge), **Mode B** (Standard MCP `llm_memory.clients.mcp_stdio`), or **Mode A + B** (recommended).
   - Also append the short Auto-Recall / Auto-Capture rule snippet to my client's rules file (`AGENTS.md` / `CLAUDE.md` / `.cursor/rules/llm-memory.mdc` / Global Rules) if I approve.
6. **Verify & report**: Verify `/v1/health`, run a quick smoke check via `hook-inject` or `memory_status`, and tell me the WebUI URL (`http://127.0.0.1:8775/`) plus how to retrieve the admin token (`python -m llm_memory.clients.cli token bootstrap`). Do NOT modify or delete any of my historical chat logs.
````

### Common Deployment Pitfalls & Fixes

| Pitfall / Symptom | Root Cause | Solution |
| --- | --- | --- |
| `No module named llm_memory` when MCP / Hook launches | IDE spawns `python` outside the repo directory without `PYTHONPATH`. | Set `PYTHONPATH` to the **absolute repo path** in `env`, or run `pip install --no-deps -e .` once inside the repo. |
| `python` not found or wrong Python (< 3.11) in MCP subprocess | GUI IDEs often do not inherit your shell `PATH` / conda / pyenv. | Always use the **absolute path** to your Python 3.11+ executable (auto-filled in WebUI templates). |
| Daemon fails to start (`Another llm-memory daemon instance is already running` or port in use) | An instance already owns `daemon.lock`, or another service uses `8775`. | Check `http://127.0.0.1:8775/v1/health` first; if another app uses `8775`, switch to `--port 8776` and update `--origin` in client configs. |
| `HTTP 401 Unauthorized` or `HTTP 403 client_unmounted` | Wrong/revoked token, or the Agent toggle was paused in WebUI. | Re-issue a scoped token for `401`; for `403 client_unmounted`, simply flip the Agent's switch back **ON** in **Agent Mounts** (no re-paste needed). |
| PowerShell blocks `deploy\install.ps1` (`ExecutionPolicy`) | Windows default script execution restriction. | Run `powershell -ExecutionPolicy Bypass -File .\deploy\install.ps1 -Port 8775 -RegisterTask`. |
| Linux / macOS `Permission denied` on `deploy/install.sh` | Executable bit not set after checkout/download. | Run `chmod +x ./deploy/install.sh && ./deploy/install.sh --port 8775 --register-service`. |
| Existing MCP servers disappeared after agent edit | Agent overwrote `mcp.json` / `settings.json` / `config.toml` instead of merging. | Restore the `.bak` backup and merge only the `llm-memory-local` block into `mcpServers` / `hooks`. |
| `dsh` `.jsonl.zstd` logs show fewer turns on a clean Python 3.11–3.13 machine | Pure stdlib falls back to `session_projcache/*.json` when `zstandard` is absent. | Optional: install `pip install zstandard` (or use Python 3.14+ stdlib `compression.zstd`) to stream-decompress full multi-frame `.zstd` logs. |

---

## Cross-Platform Compatibility

| OS | Daemon & Core | Credential Protection | Auto-Start Script | Verified |
| --- | --- | --- | --- | --- |
| **Windows 10 / 11** | Python 3.11+ stdlib, `msvcrt` lock | Windows DPAPI (`.dpapi`) | `.\deploy\install.ps1 -Port 8775 -RegisterTask` (`conhost --headless`) | Full 36-test suite PASS |
| **Linux (Ubuntu / Debian / Arch)** | Python 3.11+ stdlib, `fcntl` lock | `0600` atomic file permissions | `./deploy/install.sh --port 8775 --register-service` (`systemd --user`) | Full 36-test suite PASS (WSL2 Ubuntu 24.04) |
| **macOS (Apple Silicon / Intel)** | Python 3.11+ stdlib, `fcntl` lock, `resource` RSS | `0600` atomic file permissions | `./deploy/install.sh --port 8775 --register-service` (`launchd`) | POSIX paths, `launchd` plist & `install.sh` syntax verified |

---

## Verification & Benchmarks

```bash
# Full 36-test suite (architecture guards, RBAC, MCP, hooks, scanners, automation)
python -m unittest discover -s tests/v2 -v

# Bilingual Tier 0 Recall@5 benchmark
python -m eval.benchmark_v2
```

---

## Future Roadmap

- **Self-Created Detached Multi-Vaults with Per-Agent ACL**: Create physically separate SQLite memory libraries at custom paths/drives, bind each library to specific allowed Agents, and enforce per-library offline locks. See **[docs/ROADMAP_MULTI_VAULT.md](docs/ROADMAP_MULTI_VAULT.md)**.

## Security & Contributing

- Security model & reporting: **[SECURITY.md](SECURITY.md)**
- Architecture guardrails & contribution guide: **[CONTRIBUTING.md](CONTRIBUTING.md)**
- License: **[MIT](LICENSE)**
