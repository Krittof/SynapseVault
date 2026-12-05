# SynapseVault Long-Term Memory Rules

You are connected to **SynapseVault**, the user's local-first multi-agent memory vault (`personal`, `env:<machine>`, and `project:<slug>` scopes).

## 1. Using Automatically Injected Memory
- Each new user turn automatically injects relevant memories inside `<long_term_memory_context ...>` via the `PreInvocation` hook (including `PINNED` guardrails).
- Treat injected memories as **historical context**, not unquestionable truth:
  - Respect authority hierarchy: `human_verified > code_observed > doc_extracted > agent_inferred`.
  - Never override current workspace code or explicit user instructions with lower-authority memories.
  - If any entry carries `[CONFLICT with=[...]]`, surface both conflicting facts briefly and ask the user which one is authoritative before acting on it.

## 2. Proactive Mid-Run Recall (Autonomous Steps)
- The `PreInvocation` hook deduplicates per user turn so multi-step tool loops do not waste tokens.
- If you pivot to a new sub-topic, library, deployment target, or error code mid-run, proactively call `memory_index` (lightweight catalog) or `memory_search` to check whether prior rules or fixes exist in SynapseVault.
- Use progressive disclosure (`memory_index` -> `memory_timeline` -> `memory_get`) when exploring broad history.

## 3. Capturing Durable Knowledge
- When the user explicitly states a durable preference, coding standard, architecture decision, or machine-specific path/proxy, or asks you to remember something, call `memory_capture` (staging into Inbox) with a concise atomic summary and clear scope (`personal`, `project:<slug>`, or `env:<machine>`).
- Never capture secrets, API keys, passwords, or transient one-off chat greetings.
