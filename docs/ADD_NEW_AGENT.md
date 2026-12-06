# Adding a New Harness / Read-Only Session Extractor

SynapseVault already connects to **any** MCP-capable harness out of the box via **Web Console -> Agent Mount -> `+ Add Other MCP Client`** (with automatic startup handshake in `v2.3.2+` and a Cloud-Safe AI Self-Configure Prompt for Hook/Rule wiring).

If you also want native **Layer 1 read-only historical session scanning** for a new harness, follow this 4-step pattern (modeled after WorkBuddy PR #1):

## 1. Create a Dedicated Extractor Module (Do NOT Bloat `session_extractors.py`)
> **Architecture Guard**: Every `.py` and `.js` module in SynapseVault is enforced to `<= 550` lines by `tests/v2/test_architecture_guard.py`.
> Do **NOT** add new extractors directly inside `llm_memory/core/session_extractors.py`!

Create `llm_memory/core/session_extractors_<agent>.py` (see `llm_memory/core/session_extractors_workbuddy.py` as the canonical template):
- Strictly read-only, pure Python 3.11+ stdlib.
- Import shared primitives (`iter_jsonl_lines`, `clean_user_text`, `make_title`, `ws_name_from_cwd`) from `.session_extractors`.
- Strip any client-injected XML/system wrapper blocks per content block before calling `clean_user_text(...)`.
- Return `(title: str, workspace: str, msgs: list[str])` and honor `max_msgs <= 0 -> ("", "", [])`.
- Expose a lazy re-export in `session_extractors.py:__getattr__` only if needed (never create a top-level circular import!).

## 2. Register Discovery in `llm_memory/core/session_scanner.py`
1. Add default OS root(s) + optional `<AGENT>_HOME` env override in `_resolve_agent_roots()`.
2. Add a bounded discovery block in `_collect_candidates()`:
   - Check `p.is_file()` and skip noise subdirs (`subagents`, `tool-results`, etc.) case-insensitively on `p.relative_to(root).parts`.
   - Wrap `p.stat().st_mtime` in `try/except OSError: continue`.
3. Add the agent slug to `builtin` and dispatch to your extractor in `_extract_candidate()`.

## 3. Add Anonymized Fixture + Unit Tests
- Add a small **fully anonymized** fixture under `tests/v2/fixtures/<agent>_sample.jsonl` (never commit real personal paths or tokens!).
- Add `tests/v2/test_<agent>_extractor.py` verifying:
  - User-turn extraction, workspace parsing, `max_msgs` cap (`1` and `0`), and injected-tag stripping.
  - Direct import of `session_extractors_<agent>` (zero circular imports).
  - `discover_local_sessions()` + incremental `import_selected_sessions(..., incremental=True)` idempotency.

## 4. Verify Before Opening a PR
```bash
python -m unittest discover -s tests -p "test_*.py"
```
All unit tests and `test_architecture_guard.py` (`<= 550` lines/module) must pass.
