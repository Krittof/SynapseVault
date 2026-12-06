# WorkBuddy session format (adapter notes)

WorkBuddy stores one JSONL file per conversation:

```
~/.workbuddy/projects/<project-dir>/<uuid>.jsonl
```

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

## Obsidian plugin sessions

The Obsidian plugin *WorkBuddy AI+* does **not** write JSONL. Its conversations live in

```
<vault>/.obsidian/plugins/workbuddian/data.json
  └── workspaceState.tasks[].messages[]      (open chats)
  └── workspaceState.closedChats[].messages[] (closed chats)
```

Each message is `{id, role, text, createdAt}`. To ingest them either poll this file or push
from the plugin. Pushing is preferred: it is per-message and near-instant.

## Idempotency key

Use `<agent>:<session_id>:<turn_index>`; when a turn is split for size, append `:p<N>`.
The capture endpoint deduplicates on the
`(content, scope, source_client, machine, session_ref)` tuple, so a stable key avoids
re-ingesting the same turn after a restart.
