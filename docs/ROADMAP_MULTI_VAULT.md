# Future Update Roadmap (Track 1): Self-Created Detached Multi-Vaults with Per-Agent Access Control

> **Status**: Deferred to future Track 1 updates (for later discussion and implementation).

## Goal

Allow users to **self-create** (and attach/manage) **physically separated memory vaults** ("Detached Vaults" / 自建分离式仓库) at any user-chosen local path or drive, where each vault is bound to an explicit allowlist of Agents (e.g., *Work Confidential Vault* -> `codex` + `cursor` only; *Personal General Vault* -> all Agents; *Sandbox / Experiment Vault* -> `dsh` only).

### User Self-Creation Requirements
- **One-click Create Vault** in WebUI / CLI: user picks a custom name, optional storage path (defaults to `<data_dir>/vaults/<slug>/memory_v2.sqlite3`, or any user-specified folder/encrypted drive), `allowed_agents` allowlist, and `allow_cloud_api` (strict offline vs cloud allowed).
- **Attach Existing Vault**: users can mount a previously created `.sqlite3` vault file from another folder or backup without merging it into the default vault.
- **Safe Detach**: removing a vault from the registry never deletes the underlying `.sqlite3` file on disk.

---

## Why Detached Vaults (Beyond Scope Filtering)

Track 1 currently isolates data logically inside one SQLite file using `scope` (`personal`, `project:<slug>`) and `allowed_scopes` per Scoped Token. Detached Vaults add **physical & operational isolation**:

1. **Hard File-Level Isolation**: Each vault lives in its own SQLite WAL file (`<data_dir>/vaults/<vault_id>/memory_v2.sqlite3`) with its own `library_uuid`, revision counter, inbox, relations, persona, and backups.
2. **Explicit Agent Allowlist (`allowed_agents`)**: A vault declares which Agent identities (e.g., `["cursor", "codex"]`, or `["*"]`) may mount or query it. Requests from unlisted Agents fail closed with `403 vault_access_denied` even if they hold a valid token for another vault.
3. **Independent Storage, Encryption & Lifecycle**:
   - Store a work vault on an encrypted drive or project repo directory while keeping a personal vault in the default local data dir.
   - Back up, export, archive, or wipe a single vault without touching any other vault.
   - Independently pause or disable auto-watching / cloud LLM curation per vault (e.g., keep *Confidential Vault* strictly Tier 0 offline with zero cloud API calls, while enabling Tier 1A / Cloud Curator on *Personal Vault*).

---

## Proposed Architecture

### 1. Vault Registry (`<data_dir>/vault_registry.json`)

```json
{
  "version": 1,
  "default_vault_id": "personal-default",
  "vaults": [
    {
      "id": "personal-default",
      "name": "Personal General",
      "db_path": "vaults/personal-default/memory_v2.sqlite3",
      "allowed_agents": ["*"],
      "allow_cloud_api": true,
      "created_at": "2026-11-28T00:00:00Z"
    },
    {
      "id": "work-confidential",
      "name": "Work Confidential",
      "db_path": "D:/Vaults/work/memory_v2.sqlite3",
      "allowed_agents": ["codex", "cursor"],
      "allow_cloud_api": false,
      "created_at": "2026-11-28T00:00:00Z"
    }
  ]
}
```

### 2. Core Layer (`llm_memory/core/vault_manager.py`, Layer 1, Pure Stdlib)

- `VaultManager` holds lazy-opened `(MemoryStore, RelationsService, InboxService, AdaptiveRetriever)` handles per `vault_id`.
- Enforces **vault-level RBAC + Agent allowlist** on every request:
  - Token binds to `vault_id` (or explicit `allowed_vaults: list[str]`, default `["personal-default"]` for backward compatibility).
  - Cross-check: `token.client_name` MUST match `vault.allowed_agents` (or `"*"`), AND `vault_id` MUST be in `token.allowed_vaults`.
- Per-vault `allow_cloud_api: false` hard-blocks outbound Tier 1A embedding and Cloud LLM curation on confidential vaults (fail-closed offline guarantee).

### 3. Server & Protocol Routing (`llm_memory/server/`)

- **Backward-compatible default**: Existing `/v1/*` and `/api/*` routes automatically target the token's primary `vault_id` (or `X-Vault-Id` header if the token is authorized for multiple vaults).
- **Admin Vault Management API**:
  - `GET /v1/vaults` — list vaults, active counts, bound agents, and offline/cloud flag.
  - `POST /v1/vaults` — create or attach an existing SQLite vault at a chosen path with `allowed_agents` and `allow_cloud_api`.
  - `PUT /v1/vaults/<id>` — update `name`, `allowed_agents`, `allow_cloud_api`, or default status.
  - `DELETE /v1/vaults/<id>` — detach from registry (never deletes the `.sqlite3` file on disk by default; safe fail-closed).
- **MCP & Hook Routing**:
  - `mcp_stdio.py --origin ... --vault <vault_id>` (or `LLM_MEMORY_VAULT=<vault_id>`) binds an Agent's MCP server directly to one vault or a prioritized multi-vault search order (e.g., `work-confidential,personal-default`).
  - `cli.py hook-inject --vault <vault_id>` injects strictly from permitted vault(s).

### 4. WebUI Experience (`ui/web-console/`)

- **Top-bar Vault Switcher**: Instant dropdown to inspect/manage any vault (shows vault badge + offline lock icon when `allow_cloud_api=false`).
- **Vault Manager Panel** (integrated into `Agent 挂载` or a dedicated `仓库管理` tab):
  - Create / attach a detached vault with custom storage path.
  - Checkbox matrix: pick exactly which Agents (`Antigravity`, `Codex`, `dsh`, `Claude`, `Cursor`, custom) can access this vault.
  - Toggle `Strictly Offline (Block Cloud APIs)` per vault.
  - One-click generate vault-bound MCP / Hook / `cordis.patch.yml` config with the vault's scoped token.

---

## Phased Implementation Plan

| Phase | Scope | Verification Criteria |
| --- | --- | --- |
| **Phase 1: Core `VaultManager` & Registry** | `vault_registry.json`, lazy multi-SQLite handle pool, `allowed_agents` + `allow_cloud_api` enforcement, seamless auto-migration of existing single DB to `default` vault | Zero breaking changes for existing 36 tests; `403 vault_access_denied` for unauthorized Agent; confidential vault blocks cloud calls |
| **Phase 2: Daemon Vault API & Token Binding** | `/v1/vaults*` CRUD, `allowed_vaults` on `scoped_tokens`, `X-Vault-Id` header routing, `--vault` flag on `mcp_stdio.py` and `cli.py hook-inject` | Multi-vault isolation E2E test proving Agent A cannot read/search/capture into Agent B's private vault |
| **Phase 3: WebUI Vault Switcher & Agent-Vault Matrix** | Top-bar vault switcher, Create/Attach Vault modal, per-vault Agent allowlist checkboxes, per-vault config generator & backup | Live browser verification across 2+ detached vaults, 0 console errors, all `.py`/`.js` <= 550 lines |
| **Phase 4: Auto-Watcher & Multi-Vault Routing Rules** | Map specific local Agent / workspace paths directly into designated vaults (e.g., `work/*` -> `work-confidential`, `personal` -> `personal-default`) | Incremental watcher routes new turns into the matching vault only, respecting per-vault `allow_cloud_api` |
