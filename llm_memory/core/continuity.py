"""Layer 1: Cross-Session Project Continuity Helpers (v2.3 M1 scaffold -> M2 handoff).

Houses session Turn-1 continuity & rolling handoff helpers outside retrieval.py
to keep retrieval.py strictly below the 550-line architecture guard ceiling.
"""

from __future__ import annotations

from typing import Any


def build_batch_recall_query(events: list[dict[str, Any]], *, max_chars: int = 400) -> str:
    """Build a compact, deduplicated keyword/identifier query from an inbox batch."""
    from .lexical import extract_identifiers, tokenize

    seen: set[str] = set()
    parts: list[str] = []
    total = 0
    for ev in events:
        txt = str(ev.get("content") or "").strip()
        if not txt:
            continue
        for tok in (*extract_identifiers(txt), *tokenize(txt)):
            if len(tok) < 2 or tok in seen:
                continue
            seen.add(tok)
            if total + len(tok) + 1 > max_chars:
                return " ".join(parts)
            parts.append(tok)
            total += len(tok) + 1
    return " ".join(parts)


__all__ = ["build_batch_recall_query"]
