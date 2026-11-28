"""Optional incremental .zst session log collector into Staging Inbox.

Requires optional `zstandard` package only when invoked on `.zst` files;
plain `.jsonl` files work with zero third-party packages. Core `llm_memory`
never imports this module.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from llm_memory.core.governance import active_blocked_terms
from llm_memory.core.inbox import InboxService
from llm_memory.core.policy import ContentBlockedError, assert_content_safe
from llm_memory.core.store import MemoryStore, slugify_workspace


class DshZstCollector:
    """Reads session logs incrementally and delivers user turns to Staging Inbox."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self.inbox = InboxService(store)

    def _read_lines(self, path: Path) -> list[str]:
        if path.suffix.lower() == ".zst":
            try:
                import zstandard as zstd
            except ImportError as exc:
                raise RuntimeError(
                    "Optional package 'zstandard' is required to read .zst files (pip install zstandard)"
                ) from exc
            with path.open("rb") as fh:
                raw = zstd.ZstdDecompressor().decompress(fh.read())
            return raw.decode("utf-8", errors="replace").splitlines()
        return path.read_text(encoding="utf-8", errors="replace").splitlines()

    def collect_file(
        self,
        log_path: str | Path,
        *,
        workspace: str = "",
        source_client: str = "dsh-zst-collector",
        machine: str = "local",
    ) -> dict[str, Any]:
        p = Path(log_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Log file not found: {p}")
        scope = slugify_workspace(workspace) if workspace else "personal"
        blocked = active_blocked_terms(self.store)
        enqueued, duplicates, skipped = 0, 0, 0
        session_ref = p.stem

        for idx, line in enumerate(self._read_lines(p)):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue
            if not isinstance(rec, dict) or rec.get("role") != "user":
                continue
            text = str(rec.get("text") or rec.get("content") or "").strip()
            if not text:
                continue
            try:
                assert_content_safe(text, blocked_terms=blocked)
            except ContentBlockedError:
                skipped += 1
                continue
            res = self.inbox.enqueue(
                text,
                scope=scope,
                source_client=source_client,
                machine=machine,
                session_ref=session_ref,
                event_key=f"{session_ref}:{idx}",
            )
            if res.get("deduplicated"):
                duplicates += 1
            else:
                enqueued += 1
        return {"file": str(p), "scope": scope, "enqueued": enqueued, "duplicates": duplicates, "skipped": skipped}
