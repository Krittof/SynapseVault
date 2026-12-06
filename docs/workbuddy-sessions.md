# WorkBuddy session format (adapter notes)

WorkBuddy stores one JSONL file per conversation:

```
~/.workbuddy/projects/<project-dir>/<uuid>.jsonl
```

Override the default root via `WORKBUDDY_HOME` (pointing to either `~/.workbuddy` or `~/.workbuddy/projects`) or `extra_scan_roots` (`{"agent": "workbuddy", "path": "..."}`).

Only **depth 1** is a real conversation. Skip:

- `subagents/` (sub-agent transcripts)
- `tool-results/` (tool payloads)
- `*.file-rollback.ndjson` (rollback journal)

## Record shape

```json
{"type":"message","role":"user","cwd":"E://path//to//workspace",
 "content":[{"type":"text","text":"..."}]}
```

- `type` must be `message`; other types (`summary`, `file-history-snapshot`, …) are not turns.
- `role` is `user` / `assistant`.
- `cwd` on any record gives the workspace; use the last path segment as workspace name.

## Content block types (the easy-to-miss part)

| role | block `type` |
| --- | --- |
| user | `text`, `input_text` |
| assistant | **`output_text`** |

An extractor that only accepts `text` silently returns **zero assistant text**. Since only user
turns are ingested, this mainly affects any future transcript import.

## Injected blocks to strip

`<system-reminder>`, `<teammate-message>`, `<task-notification>`, `<monitor-event>`,
`<message_quote>`, `<panel_tabs>`, `<user_references>`, `<attached_files>`.
Some are truncated at EOF and never closed — match `…</tag>` **or end-of-text**.

## Obsidian plugin sessions (future / external push adapter)

*(Not currently scanned by `session_scanner.py` — documented for future plugin/push integration.)*

The Obsidian plugin *WorkBuddy AI+* does **not** write JSONL. Its conversations live in

```
<vault>/.obsidian/plugins/workbuddian/data.json
  └── workspaceState.tasks[].messages[]      (open chats)
  └── workspaceState.closedChats[].messages[] (closed chats)
```

Each message is `{id, role, text, createdAt}`. To ingest them either poll this file or push
from the plugin. Pushing is preferred: it is per-message and near-instant.

## Idempotency & deduplication

`session_scanner.py` assigns each discovered session a stable `session_ref` (`workbuddy:<16-hex-path-hash>`)
and enqueues each turn with `event_key = "<session_ref>:<turn_index>"` (truncating oversized turns at 1,800 chars).
`InboxService.enqueue()` deduplicates on the `(scope, source_client, machine, session_ref, event_key)` tuple
(falling back to `sha256(content)[:24]` as `event_key` when omitted), so re-scanning or incremental watching
never re-ingests already-captured turns.
