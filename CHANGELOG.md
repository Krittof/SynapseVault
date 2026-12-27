# Changelog

All notable changes to **SynapseVault** (`llm-memory-local`) are documented in this file.

## [2.5.2] - 2026-12-27

### Fixed & Optimized
- **Antigravity `PreInvocation` Session-Level Deduplication & Budget Preservation (`clients/hook_inject.py`, `clients/hook_dedup.py`)**:
  - Added immediate `{}` fast-exit when `invocationNum > 0` (including empty `conversationId` edge cases), eliminating redundant tool-loop hook work.
  - Added per-`conversationId` session-level memory deduplication keyed by `(id, version, contradiction_hints, truncated_flag)` so `PINNED` guardrails and previously injected memories no longer pile up repeatedly in persistent Antigravity conversation trajectories across turns.
  - Automatically sets `include_pinned=False` on Turn 2+ for already-delivered `(conversationId, scope)` pairs so previously injected `PINNED` items do not consume server-side `eff_limit` slots or `max_chars` character budget from newly matched dynamic memories.
  - Combines `invocationNum == 0` with `initialNumSteps` tracking so repeated identical prompts on a new turn still receive version-bumped (`v2+`) or newly conflicting memories, while preserving full backward compatibility with legacy `{conv_id: q_hash}` cache files and corrupt-file recovery.
  - Hardened concurrent cache updates against `full -> truncated` signature downgrades, skipped malformed non-dict hits safely, and added Windows `PermissionError` retry around atomic `os.replace`.
- **Tests (`tests/v2/test_antigravity_plugin.py`)**: Expanded end-to-end and unit coverage for `invocationNum > 0` fast-exit, cross-turn `PINNED` & dynamic deduplication, Turn 2+ `limit=1` budget preservation, repeated-prompt `v2` re-injection, conflict-hint changes, truncated-vs-full transitions, legacy/corrupt cache handling, and LRU state caps.

## [2.5.1] - 2026-12-20

### Added & Fixed
- **Built-in Read-Only Qoder / QoderCN Extractor (`core/session_extractors_qoder.py`, `core/session_scanner.py`)**: Scans `projects/*/*.jsonl` read-only while excluding `subagents`, `tool-results`, and `compression-v2`; supports Python 3.11-safe symlink/junction checks, `isMeta`/`isSidechain`/`toolUseResult`/`origin.kind` filtering, mixed text+`tool_result` blocks, `humanInput.text` fallback, partial trailing lines, late `ai-title` tail-reads, UUID + byte-offset/prefix-hash incremental cursors (safe across short-file appends and rotations), and `qoder`/`qoder-cn`/`qoder-cli` alias canonicalization. Never decrypts encrypted Qoder IDE logs.
- **Anti-Echo Curator Hygiene (`core/curation_rules.py`)**: Hardened `CURATOR_SYSTEM_PROMPT` against conversational restatement echoes with bad-vs-good examples, added per-output `source_inbox_ids`, and filtered echo restatements via `is_echo_restatement()` without leaving dangling relations.
- **Deictic & Technical Symbol Separation (`core/lexical.py`)**: Protected single-letter technical queries (`C?`, `R?`) from small-talk misclassification and added `is_deictic_low_info_query()` separate from continuation handoff cues.
- **Recall Packet Score & Guaranteed Slot Preservation (`core/authority.py`)**: Preserved `slot_type="guaranteed"` metadata on ID deduplication and forwarded `rerank_score` (including genuine `0.0`), `cosine`, `lexical_score`, and `clause_maxsim`.
- **Tests**: Migrated custom-harness onboarding coverage in `tests/v2/test_universal_harness_onboarding.py` to `custom-vscdb` and added `tests/test_v42_selective_backport.py`.

## [2.5.0] - 2026-12-14

### Added
- **Temporal Query Intent Routing (`core/temporal_ops.py`, `core/rerank.py`, `core/retrieval.py`)**: Pure-stdlib EN/ZH absolute & relative date parsing (`parse_absolute_date`, `resolve_relative_date`, `parse_query_temporal_intent`). Historical and time-range queries (`"when"`, `"2023"`, `"before/after"`, `"how long"`) automatically bypass recency-decay penalties.
- **Score-Aware Adaptive Dense RRF & Subject/Speaker Anchors (`core/retrieval.py`, `core/lexical_norm.py`)**: Automatically shifts hybrid RRF weight toward dense cosine similarity on low-lexical-overlap conceptual/preference queries, and adds proper-noun subject anchor & dialogue speaker prefix parsing (`extract_dialogue_speaker`, `extract_all_subject_anchors`).
- **Optional Local Cross-Encoder Reranker & Calibrated Abstention (`core/reranker_local.py`, `core/fidelity_gate.py`)**: Opt-in loopback `llama-server` Cross-Encoder reranking (`AdaptiveRetriever(..., cross_reranker=...)`, `tier2_hybrid_rerank`) and post-expansion protected-literal / speaker-predicate / rerank-floor calibrated abstention gate.
- **Session Diversity Cap (`core/rerank.py`)**: Added `apply_session_diversity()` to cap same-session turns in Top-K so cross-session multi-hop evidence surfaces cleanly.
- **Authoritative Benchmarks in `README.md` & `README.zh-CN.md`**: Published verified official **LongMemEval-S (150-QA stratified, `$0` local GPU)** results (**89.95% Recall@5 / 98.58% Hit@5 / 0.9022 NDCG@5 / 66.67% `_abs` abstention**, outperforming `naive_bm25` and `naive_dense`) alongside **LoCoMo-10** full-dialog results.

## [2.4.1] - 2026-12-14

### Fixed & Optimized
- **Windows Non-UTF-8 (GBK/cp936) MCP stdio / CLI / Daemon UTF-8 Hardening (`clients/mcp_stdio.py`, `clients/cli.py`, `server/daemon.py`)**:
  - `serve_stdio()` now writes UTF-8 encoded bytes directly to `sys.stdout.buffer` when `sink is None`, preventing Chinese/Unicode mojibake and `UnicodeEncodeError` when hosts launch MCP without `PYTHONUTF8=1`.
  - Added `reconfigure(encoding="utf-8", errors="replace")` at CLI and daemon entry points with subprocess `PYTHONUTF8=0` regression tests (`tests/test_win_utf8_stdio.py`).
- **Retrieval & VectorCache Fast-Path (`core/vector_cache.py`, `core/retrieval.py`)**:
  - Eliminated per-read SHA-256 hashing on cached vectors, checked in-memory LRU before SQLite in `VectorCacheStore.get_batch()`, and raised default LRU capacity to `2048`.
  - Deferred `clause_maxsim_score()` until after BM25+exact shortlisting (`pool = scored[:max(limit*4, 24)]`), reducing lexical CPU work on large vaults with identical ranking output.

## [2.4.0] - 2026-12-07

### Added
- **Full Desktop App Experience (`core/shortcut.py`, `clients/desktop_app.py`, `clients/tray_win.py`, `ui/web-console/assets/synapsevault.{ico,png}`)**:
  - Custom multi-resolution SynapseVault app icon (`.ico` 256/64/48/32/16 + transparent `.png` + Web Console favicon).
  - Pure-stdlib Windows system tray guard (`ctypes` Win32 `Shell_NotifyIconW`, zero third-party deps, single-instance mutex, `TaskbarCreated` recovery): left-click opens/focuses the console; right-click menu supports live status, Pause/Resume Injection, Start/Restart Daemon, and **Quit Completely** (`POST /v1/daemon/shutdown`).
  - Isolated standalone `--app` console window auto-detecting **Edge → Chrome → Brave → Vivaldi → Chromium** with per-browser isolated profiles (`webui-profile-<browser>`, zero personal browser accounts/bookmarks/extensions, focuses existing window on re-click, graceful default-browser fallback).
  - Cross-platform Desktop shortcut installer (`app shortcut install|uninstall|status`, Web Console Settings toggle `GET/PUT /v1/config/shortcut`, first-login modal checkbox, and `deploy/install.ps1` auto-install).
- **Web Console UX & Operations**:
  - One-click **`↻ Restart Daemon`** (`POST /v1/daemon/restart`, admin-only) in top bar and Settings with auto-reconnect polling.
  - Top bar **`⟳ Refresh`** button for standalone `--app` windows where browser chrome is hidden.
  - Batch-drain manual LLM inbox curation (`POST /v1/config/automation/run-now` `max_items=20`, looping up to 25 batches with live progress).
  - Outlier-resistant P5–P95 + tie-safe mid-rank PCA scaling and neighbor/mean-anchored Gaussian spread in `core/graph3d.py` so 2D/3D graphs stay evenly distributed even with unembedded memories.

### Security & Reliability
- **Full-Repo Audit Remediation (`test_v24_audit_remediation.py`)**:
  - Enforced real Bearer authentication, scope authorization, `machine_binding`, unmounted client blocking, and `recall_traces` auditing on Direct-DB offline fallback (`core/direct_services.py`).
  - Fixed `dsh` host recall audit trace recording (`record_trace=True, trace_client="dsh"`), unmounted `dsh` client enforcement, HTTP/1.1 `Connection: close` handling on unread/chunked bodies, and SQLite reentrant `SAVEPOINT` transactions.
  - Hardened `InboxService.pull()` `bound_machine` isolation and atomic `commit()` guards, `handoff` safety + `human_verified` protection, and `shortcut.py` / `autostart.py` shell/VBS/freedesktop escaping + macOS/Linux `WorkingDirectory`/`PYTHONPATH` autostart support.
  - Resolved Windows Desktop path via native `SHGetFolderPathW` (zero PowerShell console flash) and eliminated Settings autostart button blue-to-red flicker.

## [2.3.0] - 2026-12-06

### Added
- **0-Token Reflection Hygiene & Atomic Rollback (`reflect_candidates.py`, `reflect_apply.py`, `routes_reflect.py`, `lib/reflect_panel.js`)**:
  - Added polarity + exact-identifier gated reflection scanning (`POST /v1/reflect/preview`, CLI `synapsevault reflect`, and inline Web Console card on Inbox & Curation):
    - High-similarity opposite-polarity pairs or identifier-mismatched pairs (e.g. port `8765` vs `9000`) are routed to explicit `contradicts` edges (never merged).
    - High-similarity (`>= 0.80`) same-polarity, exact-identifier pairs form complete-linkage duplicate clusters with 0-token canonical merging (`supersedes` + soft-suppress), strictly exempting `pinned`, `persona`, `user_profile`, and `human_verified`.
    - Stale `transient` zero-hit cleanup gated on BOTH `recall_trace_enabled != '0'` AND `COUNT(*) FROM recall_traces > 0`, also exposed via `BatchRemediationService` (`max_hit_count`, `stale_days`, forbidden on permanent `forget`).
  - Extracted `llm_memory/core/batch_rollback.py` with atomic composite `reflect_apply` rollback (`POST /v1/batches/<id>/rollback`) restoring suppressed source rows and reverting created/updated relations cleanly.
- **Cross-Session Project Continuity & Rolling Handoffs (`continuity.py`, Schema v6->v7 `hook_seen_sessions`, `POST /v1/handoff`, CLI `handoff`)**:
  - Atomic SQLite-backed Turn-1 session detection (`PRIMARY KEY (session_id, scope)`, fail-closed when `session_id` is empty, works across daemon restarts and Direct-DB offline fallback).
  - 3-gate anti-poisoning Turn-1 handoff injection (active `project:<slug>` + 72h TTL + continuation intent OR `>= 1` clue token/identifier overlap; silent from Turn 2 onward).
  - `record_handoff()` creates rolling `kind='transient', topic='handoff'` cards and auto-supersedes prior active handoffs in the same project.
- **Fair Guaranteed Guardrail Quota & Single-Source Playbook Expand Cues**:
  - Upgraded `select_guaranteed_slots()` to fair project/global allocation with automatic slot borrowing (`balanced` preset updated to `limit=5, max_guaranteed=2, max_chars=1650`).
  - `format_recall_line()` and `hook_inject.py` include `topic=...` in provenance and append `memory_get(memory_ids=[#id])` expand cues when long Playbooks/memories exceed the per-item budget.
- **Auto-Curator Top-K Historical Context**:
  - Replaced `list_memories(limit=15)` in `AutomationManager` with Top-K historical retrieval (`record_trace=False` so `hit_count` is never polluted), stopping duplicate accumulation at ingest time.
- **Conflict Arbitration UX**:
  - Added single-pair **Reject Both (Soft-Suppress)** (`decision="reject_both"`) and 1-click **Reject All Conflicts** (`POST /v1/reviews/conflicts/reject-all`) to the Conflict Resolution modal.

### Fixed
- Eliminated accidental double `PROJECT_SCOPE_BOOST` multiplication (`1.3225x` -> `1.15x`) in `llm_memory/core/retrieval.py`.
- Fixed `detect_contradictions()` in `llm_memory/core/lexical.py` so negated substrings like `"不允许"` are no longer misclassified by `_POS_CUES` (`"允许"`).
- Fixed guaranteed slot #2 silent truncation/dropping in `llm_memory/core/authority.py` and prevented expand hints from overflowing `eff_chars`.
- Raised Auto-Curator `max_tokens` to `4096` (batch size `12`) in `llm_memory/core/automation.py` to prevent mid-JSON truncation on bilingual DeepSeek batches.

## [2.2.0] - 2026-12-06

### Added
- **WorkBuddy (Tencent) & Doubao Desktop Integration (7-Agent Support)**:
  - Added `workbuddy` (`~/.workbuddy/mcp.json` backup-first 1-click write/uninstall) and `doubao` (verified `STDIO` Custom Connector template) to `llm_memory/core/agent_installer.py`, `ui/web-console/views/agents.js`, and `ui/web-console/lib/snippets.js`.
  - Verified end-to-end live MCP throughput in both WorkBuddy (`21/21` tools enabled after Trust confirmation) and Doubao Desktop (`STDIO` connector in Work Mode -> Local PC).
- **Direct-DB Offline Fallback for MCP & Prompt Hooks**:
  - `llm_memory/clients/mcp_stdio.py` and `llm_memory/clients/hook_inject.py` now automatically fall back to direct local SQLite read/write when the loopback daemon (`127.0.0.1:8775`) is stopped, eliminating hard failures during daemon downtime.
- **Web Console Sidebar Polish & Autostart Modal Refresh**:
  - Added live count badges on **Memories** (active count) and **Inbox** (amber highlight when pending > 0), a persistent collapsible 64px icon-rail toggle (`« Collapse` / `»` in `localStorage`), and a compact version + `Offline-Ready` footer.
- **Updated Manuals & Local Model One-Sentence AI Deploy**:
  - Updated `docs/USER_MANUAL.md`, `docs/USER_MANUAL.zh-CN.md`, `README.md`, and `README.zh-CN.md` with verified step-by-step setup for all 7 Agents, Direct-DB offline fallback details, and `Qwen3-Embedding-0.6B-Q8_0.gguf` mirror links + one-sentence AI deploy prompt (no binary model attachment in standard releases).

## [2.1.1] - 2026-12-05

### Added
- **Bundled Antigravity Plugin (`plugins/antigravity/synapsevault`)**:
  - One-unit toggleable plugin bundling `PreInvocation` automatic recall (`hooks.json`), 21-tool MCP server (`mcp_config.json`), always-on conflict/authority rules (`rules/AGENTS.md`), progressive-disclosure skill (`skills/synapsevault-memory/SKILL.md`), and vector logo.
  - Added `--format antigravity-json` to `hook-inject` (`llm_memory/clients/hook_inject.py`) with per-turn `(conversationId, sha256(lastUserInput))` deduplication so autonomous multi-step tool loops do not re-inject duplicates, and fail-closed `{}` fallback when offline.
- **Codex Hard-Trigger `AGENTS.md` Rule Template & 5-Agent Injection Matrix**:
  - Upgraded the Codex rule template in `ui/web-console/lib/snippets.js` to use explicit hard triggers with lightweight `memory_index` (~15 tokens/item) so Codex recalls reliably even without a native per-turn prompt hook.
  - Documented the honest 5-Agent automatic recall & injection matrix and Antigravity plugin installation in `README.md` and `README.zh-CN.md`.
- **Web Console Login & Settings Polish**:
  - `/v1/health` dynamically returns the exact `token_cmd` matching the running daemon's `--data-dir`, and the login modal auto-fills it so custom-path installs always copy the right bootstrap command.
  - Added a **"Remember token in this browser"** (`localStorage`, default ON; auto-cleared on `401`) checkbox on the login modal so reopening the Web Console does not require re-entering the token.
  - Added a bilingual local model capability note (`>= 7B` recommended for local auto-curation) inside the LLM Auto-Curator settings card.
  - The automation card now shows a "Curator LLM: configured" status and a green "key saved" indicator, since the API key field is write-only.
- **One-Command Local Embedding Model (`deploy/fetch_local_model.py`)**:
  - Stdlib-only, resumable, SHA-256-verified download of `Qwen3-Embedding-0.6B` (Q8_0 GGUF, ~610 MiB, Apache-2.0) for Tier 1B, with selectable sources (`--source auto|hf|hf-mirror|github`, `--list-sources`) and a Settings-page hint. The model is hosted as a separate GitHub Release attachment (`models-qwen3-embedding-0.6b`, pre-release so it never counts as the update channel's "latest") and is intentionally not bundled in the repo or release archive.

## [2.1.0] - 2026-12-05

### Added
- **Opt-Out GitHub Release Auto-Check & Backup-First Self-Upgrade**:
  - Background update checker (`llm_memory/core/updater.py`) checks `api.github.com/repos/Krittof/SynapseVault/releases/latest` on startup (15s delay) and every 24 hours by default via a single anonymous GET (zero telemetry, zero memory/token upload). Configurable or disableable in Settings or via `SYNAPSEVAULT_DISABLE_UPDATE_CHECK=1`.
  - Fail-closed backup-first upgrader (`llm_memory/core/update_apply.py`) supporting both `git` checkouts (dirty-tree guard + `git merge --ff-only <tag>`) and plain source `archive` installs (path-traversal/symlink checks + overwritten-file zip backup). Every upgrade snapshots the SQLite vault via `sqlite3.backup()`, verifies package import in an isolated child interpreter, and automatically rolls back on failure.
  - Admin-only `/v1/update/status`, `/v1/update/check`, `/v1/update/config`, and `/v1/update/apply` (`dry_run` preview -> apply -> automatic daemon respawn) routes, plus cached `update` summary in `/v1/status`.
  - Web Console topbar **`↑ 新版本 vX.Y.Z`** pill (Light & Dark themes), two-phase Upgrade Modal with Release Notes & Skip Version, automatic reload polling after restart, and Settings toggle card (`ui/web-console/lib/update_panel.js`).

### Fixed
- Stabilized `test_host_recall_timeout_fault_injection_p99_under_750ms` on Windows CI runners by adding a socket/thread-pool warm-up call and accounting for Windows shared-VM scheduling jitter.

## [2.0.0] - 2026-12-03

> **Major Milestone Release (100% Backward-Compatible with v1.x)** — Lossless automatic SQLite migration (`v2 -> v5`), zero breaking changes to `/v1/*` HTTP or MCP interfaces, zero required third-party Python dependencies, and zero external CDN assets.

### Highlights & Architecture
- **3-Layer Scope Isolation (`personal` / `env:<machine>` / `project:<slug>`)**:
  - Dedicated machine-environment layer (`env:<machine>`) shares local proxies, toolchains, and LAN hosts across projects on the same machine while enforcing strict cross-machine isolation via `bound_machine` RBAC.
  - Friendly module display names (`display_name`), auto-detected `workspace_path`, sample excerpts, and in-place module rename/unmount/remount/archive actions.
- **4-Tier Truth Authority & Conflict-Safe Recall**:
  - Deterministic ranking across multi-source facts (`human_verified > code_observed > doc_extracted > agent_inferred`), automatic bi-temporal `supersedes` folding, and MMR protection for active `contradicts` pairs with `[CONFLICT]` cues.
- **Unified Human Review Modal (Conflicts + Machine-Env Configs + Staged Promotions)**:
  - Unresolved `contradicts` pairs surface alongside machine-bound config candidates in a single 1-by-1 decision popup with deterministic **`★ Default Pick`** recommendations, **`Prev` / `Next`** navigation, draft preservation across steps, **`Keep Both`**, and **1-click Resolve All Defaults** / **Rollbackable Approve All** (`batch_audit_log`).
  - Atomic single-transaction conflict resolution deduplicates symmetric `(A->B, B->A)` pairs, prevents mutual `supersedes` cycles, and logs clean `conflict_resolve` audit revisions.
- **Full-Auto Global Promotion, Bulk Remediation & Adaptive Injection Cutoff**:
  - Leak-guardrailed auto-promotion to `personal` (`pinned=False`) with `auto` / `confirm` modes.
  - Single-item in-place reclassify/promote and two-phase Bulk Remediation (`dry_run` -> `confirm_token` -> 1-click atomic `rollback_batch`).
  - Dual-gate adaptive relevance cutoff (`min_score` + `min_ratio_to_top`) that injects `0` items on irrelevant turns while preserving `pinned` guardrails and conflict pairs.
- **Pure-Canvas 2D / 3D Module-Aware Relation Graph (Zero CDN, Zero WebGL)**:
  - Dual-mode **2D Plane** (convex hull cluster outlines, viewport-clamped hover tooltips, anti-overlap labels) and **3D Star Map** (4 projection presets, interactive orbit/zoom).
  - Module Capsules lock focus by `Scope` / `Topic` / `Kind`; clickable Node Inspector displays relations, authority, mount state, and neighbor jumps; full Light & Dark Canvas themes.
- **Backup-First 1-Click Agent Auto-Write & Honest Connection Lifecycle**:
  - Safe two-phase **One-Click Auto-Write (`POST /v1/agents/install`)** and **Uninstall** for **Antigravity**, **Cursor**, **Claude**, **Codex**, and **DeepSeek Harness (`dsh`)**: strict per-agent directory & filename allowlists, symlink/junction fail-closed checks, strict loopback origin/token validation, `dry_run` preview, atomic writes with unique `.bak-synapsevault-<ts>-<rand>` backups, and idempotent merging without overwriting existing plugins/servers.
  - Honest 4-state Agent status (**`● Live`** verified by `last_used_at` / **`✓ Written · Restart App`** / **`⏳ Awaiting Config`** / **`Paused`** / **`Not Connected`**) plus **1-click Cancel / Disconnect & Revoke** (non-destructive: all imported memories remain safely preserved in SQLite).
- **Read-Only Session Import Tracking & Anti-Echo Filtering**:
  - `GET /v1/sessions/discover` joins `source_sessions` to show live **`✓ Imported X/N`** and per-session **`✓ Imported`** / **`🔄 +K new`** badges immediately after import, with 3-layer idempotent deduplication across disconnect/reconnect cycles.
  - Hardened `clean_user_text()` strips `<long_term_memory_context>`, `<memory_context>`, `<synapsevault_memory>`, and `[记忆 #N | Top-K]` injected recall wrappers without truncating genuine user prompts.
  - Staging Inbox intentionally buffers raw chats (so greetings like `"hello"` are distilled/filtered by the opt-in LLM Auto-Curator or Curator Agent) and holds machine-bound configs for explicit human confirmation.
- **Next-Gen Web Console UX**:
  - Complete **Light & Dark Theme** with topbar 1-click switch (`localStorage` persisted).
  - **Smooth CSS Grid Accordions** across Agent Mount drawers, Inbox pull preview, review confirm strips, and 3-Tier Settings (zero DOM wipe / zero page flash).
  - **Memories Module Filter dropdown** (chronological by default, strictly scoped to Module A when selected), streamlined **`⋯`** floating action menus with 1-click **`🔒 Make Decay-Immune` (`user_profile`)** and **`📌 Pin Guardrail`**.
  - **9-Step Interactive Spotlight Walkthrough Tour** with glowing cutout framing, automatic tab switching, and dedicated highlight on the clickable conflict/env review pill.
  - Clickable **`Active`** and **`Inbox`** topbar shortcut pills, plus descriptive tooltips on **`Rev`** and **`RAM`**.
- **Security Audits & Cross-Platform CI**:
  - Hardened through **2 rounds of independent adversarial code & security audits** (0 P0 vulnerabilities remaining; 63/63 `tests/v2` unit & architecture-guard tests passing).
  - Added native **ARM64 Linux CI** (`ubuntu-24.04-arm`) alongside x64 Linux, Windows, and macOS.

## [1.1.1] - 2026-11-28
- Bilingual Web Console polish, Beginner Quick-Start Guide, and full User Manual.

## [1.1.0] - 2026-11-28
- Guaranteed `pinned` guardrail slots, MMR diversity reranking, bi-temporal `as_of` validity, persisted `recall_traces`, 3-layer Progressive Disclosure MCP (`memory_index` -> `memory_timeline` -> `memory_get`), Markdown mirror (`export-md`), and customizable recall injection budgets.

## [1.0.0] - 2026-11-27
- Initial local-first pure-stdlib Track 1 daemon (`127.0.0.1`), SQLite WAL + FTS5 Tier 0 engine, optional Tier 1A/1B semantic fallback, 4-role RBAC tokens, DSH native bridge, and MCP stdio server.
