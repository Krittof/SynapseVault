---
name: synapsevault-memory
description: Query, inspect, and curate the user's local SynapseVault long-term memory vault via MCP progressive disclosure (memory_index, memory_timeline, memory_get, memory_search, memory_capture). Use when looking up past project decisions, machine environment paths, resolving memory conflicts, or saving durable conventions.
---

# SynapseVault Memory Workflow

## Progressive Disclosure Recall (Token-Efficient)
1. **Scan catalog first**: Call `memory_index(query=..., scope=...)` to inspect compact ~15-token summaries and IDs without flooding context.
2. **Inspect neighborhood**: When an entry references related decisions or conflicts, call `memory_timeline(memory_id=...)` to view temporal revisions and typed edges (`supersedes`, `contradicts`, `depends_on`).
3. **Fetch full text**: Call `memory_get(ids=[...])` only for the specific IDs needed.

## Scope Selection
- `personal`: Cross-project evergreen user preferences and coding standards.
- `env:<machine>`: Machine-local paths, proxies, toolchains, and LAN addresses.
- `project:<slug>`: Repository- or client-specific rules, architecture, and decisions.

## Authority & Conflict Handling
- Authority rank: `human_verified > code_observed > doc_extracted > agent_inferred`.
- When `[CONFLICT]` is present, never silently guess: report the conflicting entries with their IDs and authority tiers, and ask the user to confirm.

## Safe Capture
- Use `memory_capture` to stage durable facts into the Inbox.
- Keep each entry atomic (one clear decision/rule per memory) with bilingual search keywords when helpful.
- Never store raw credentials, tokens, or injected `<long_term_memory_context>` blocks.
