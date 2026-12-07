"""Layer 1: Cross-Session Project Continuity & Rolling Handoff Engine (v2.3).

Houses:
- Compact batch keyword/identifier query builder for Auto-Curator Top-K recall.
- Atomic SQLite-backed Turn-1 session detection (`hook_seen_sessions`, works across
  daemon restarts and Direct-DB offline fallback; fail-closed when session_id is empty).
- 3-gate anti-poisoning Turn-1 handoff selection (project scope + 72h TTL + continuation
  intent OR >=1 lexical/identifier clue overlap).
- Rolling `record_handoff()` that auto-supersedes the prior active handoff in the same project.
"""

from __future__ import annotations

from datetime import datetime, timezone
import time
from typing import Any

from .governance import active_blocked_terms
from .lexical import _STOP_TOKENS, extract_identifiers, is_small_talk, normalize_text, tokenize
from .policy import assert_content_safe
from .store import MemoryStore, normalize_scope, utc_now

DEFAULT_HANDOFF_TTL_HOURS = 72.0
_MAX_SEEN_SESSIONS = 5000
_CONTINUATION_CUES: tuple[str, ...] = (
    "继续", "接着", "上次", "下一步", "按方案", "按刚才", "开始做", "推进", "顺延",
    "接力", "进度", "milestone", "resume", "continue", "next step", "progress", "handoff",
)


def build_batch_recall_query(events: list[dict[str, Any]], *, max_chars: int = 400) -> str:
    """Build a compact, deduplicated keyword/identifier query from an inbox batch."""
    seen: set[str] = set()
    parts: list[str] = []
    total = 0
    for ev in events:
        txt = normalize_text(str(ev.get("content") or "").strip())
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


def claim_first_turn(store: MemoryStore, session_id: str | None, scope: str) -> bool:
    """Atomically claim Turn-1 for `session_id` in SQLite. Fail-closed when empty."""
    sid = str(session_id or "").strip()[:160]
    if not sid:
        return False
    now = utc_now()
    sc = normalize_scope(scope or "personal")
    with store.db.write() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO hook_seen_sessions(session_id, scope, first_seen_at) VALUES(?, ?, ?)",
            (sid, sc, now),
        )
        claimed = int(cur.rowcount or 0) == 1
        if claimed:
            cnt = int(conn.execute("SELECT COUNT(*) FROM hook_seen_sessions").fetchone()[0])
            if cnt > _MAX_SEEN_SESSIONS:
                conn.execute(
                    "DELETE FROM hook_seen_sessions WHERE rowid NOT IN ("
                    "SELECT rowid FROM hook_seen_sessions ORDER BY first_seen_at DESC LIMIT ?)",
                    (_MAX_SEEN_SESSIONS,),
                )
    return claimed


def _iso_to_epoch(iso_str: str | None) -> float:
    if not iso_str:
        return 0.0
    try:
        return datetime.fromisoformat(str(iso_str).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def has_continuation_or_clue(query: str, handoff_row: dict[str, Any]) -> bool:
    """Return True if query is a continuation/opening cue OR shares >=1 clue token/identifier."""
    q = str(query or "").strip()
    if not q or is_small_talk(q):
        return True
    q_norm = normalize_text(q)
    if any(cue in q_norm for cue in _CONTINUATION_CUES):
        return True

    q_ids = set(extract_identifiers(q_norm))
    q_toks = {t for t in tokenize(q_norm) if len(t) >= 2 and t not in _STOP_TOKENS}
    h_text = str(handoff_row.get("content") or "")
    h_terms = " ".join(str(x) for x in (handoff_row.get("search_terms") or []))
    h_norm = normalize_text(f"{h_text} {h_terms}")
    h_ids = set(extract_identifiers(h_norm))
    if q_ids and (q_ids & h_ids):
        return True
    h_toks = {t for t in tokenize(h_norm) if len(t) >= 2 and t not in _STOP_TOKENS}
    return bool(q_toks and (q_toks & h_toks))


def _find_turn1_handoff_candidate(
    store: MemoryStore,
    eligible_rows: list[dict[str, Any]],
    *,
    project_scope: str | None,
    query: str,
    session_id: str | None,
    ttl_hours: float = DEFAULT_HANDOFF_TTL_HOURS,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Select the latest fresh, relevant project handoff WITHOUT claiming the session yet."""
    sid = str(session_id or "").strip()[:160]
    if not project_scope or not str(project_scope).startswith("project:") or not sid:
        return None
    with store.db.read() as conn:
        already_seen = conn.execute(
            "SELECT 1 FROM hook_seen_sessions WHERE session_id = ? AND scope = ?",
            (sid, normalize_scope(str(project_scope))),
        ).fetchone()
    if already_seen is not None:
        return None

    eval_now = float(now_ts) if now_ts is not None else time.time()
    max_age_s = max(1.0, float(ttl_hours)) * 3600.0
    candidates = [
        r for r in eligible_rows
        if r.get("scope") == project_scope
        and str(r.get("topic") or "").strip().lower() == "handoff"
        and not int(r.get("suppressed") or 0)
        and str(r.get("status") or "active") == "active"
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda r: (str(r.get("updated_at") or ""), int(r.get("id") or 0)), reverse=True)
    latest = candidates[0]
    updated_epoch = _iso_to_epoch(latest.get("updated_at") or latest.get("created_at"))
    if updated_epoch <= 0.0 or (eval_now - updated_epoch) > max_age_s:
        return None
    if not has_continuation_or_clue(query, latest):
        return None
    item = dict(latest)
    item["slot_type"] = "dynamic"
    item["match_channel"] = "turn1_handoff"
    item["score"] = 1.0
    return item


def select_turn1_handoff(
    store: MemoryStore,
    eligible_rows: list[dict[str, Any]],
    *,
    project_scope: str | None,
    query: str,
    session_id: str | None,
    ttl_hours: float = DEFAULT_HANDOFF_TTL_HOURS,
    now_ts: float | None = None,
) -> dict[str, Any] | None:
    """Return the latest fresh project handoff on Turn 1 if all 3 anti-poisoning gates pass."""
    item = _find_turn1_handoff_candidate(
        store, eligible_rows,
        project_scope=project_scope, query=query, session_id=session_id,
        ttl_hours=ttl_hours, now_ts=now_ts,
    )
    if item is None:
        return None
    if not claim_first_turn(store, session_id, str(project_scope)):
        return None
    return item


def preview_turn1_handoff(
    store: MemoryStore,
    eligible_by_id: dict[int, dict[str, Any]],
    dyn_results: list[dict[str, Any]],
    *,
    project_scope: str | None,
    query: str,
    session_id: str | None,
    now_ts: float,
) -> tuple[int | None, list[dict[str, Any]]]:
    """Provisionally prepend a Turn-1 handoff without burning `hook_seen_sessions` until packed."""
    if not session_id or not project_scope or not str(project_scope).startswith("project:") or not eligible_by_id:
        return None, dyn_results
    ho = _find_turn1_handoff_candidate(
        store, list(eligible_by_id.values()),
        project_scope=project_scope, query=query, session_id=session_id, now_ts=now_ts,
    )
    if ho is None:
        return None, dyn_results
    ho_id = int(ho["id"])
    return ho_id, [ho, *[r for r in dyn_results if int(r["id"]) != ho_id]]


def claim_turn1_handoff_session(store: MemoryStore, session_id: str | None, scope: str | None) -> bool:
    """Atomically claim Turn-1 session after confirming the handoff survived budget packing."""
    if not session_id or not scope:
        return False
    return claim_first_turn(store, session_id, scope)


def record_handoff(
    store: MemoryStore,
    relations: Any,
    *,
    scope: str,
    content: str,
    actor: str = "user",
    source_client: str = "cli",
    machine: str = "local",
    search_terms: list[str] | None = None,
    is_human_verified: bool | None = None,
) -> dict[str, Any]:
    """Create a rolling project handoff (`kind='transient', topic='handoff'`) and supersede prior one."""
    sc = normalize_scope(scope)
    if not sc.startswith("project:"):
        raise ValueError("handoff scope must be a project scope (project:<slug>)")
    eff_terms = search_terms or ["handoff", "进度", "下一步"]
    assert_content_safe(content, eff_terms, blocked_terms=active_blocked_terms(store))
    human_ok = (
        bool(is_human_verified)
        if is_human_verified is not None
        else actor in ("user", "admin", "cli", "local-admin")
    )
    eff_authority = "human_verified" if human_ok else "agent_inferred"
    prev = store.list_memories(scope=sc, topic="handoff", limit=20)
    created = store.add_memory(
        content,
        scope=sc,
        kind="transient",
        topic="handoff",
        search_terms=eff_terms,
        source_client=source_client,
        machine=machine,
        actor=actor,
        source_authority=eff_authority,
    )
    superseded_ids: list[int] = []
    if relations is not None and not created.get("deduplicated"):
        for old in prev[:3]:
            oid = int(old["id"])
            if oid == int(created["id"]):
                continue
            if eff_authority != "human_verified" and old.get("source_authority") == "human_verified":
                continue
            relations.add_relation(int(created["id"]), oid, "supersedes")
            superseded_ids.append(oid)
    return {"handoff": created, "superseded_ids": superseded_ids}


def prepend_turn1_handoff(
    store: MemoryStore,
    eligible_by_id: dict[int, dict[str, Any]],
    dyn_results: list[dict[str, Any]],
    *,
    project_scope: str | None,
    query: str,
    session_id: str | None,
    now_ts: float,
) -> list[dict[str, Any]]:
    """Prepend Turn-1 handoff ahead of dynamic hits when session/scope/TTL/clue gates pass."""
    if not session_id or not project_scope or not str(project_scope).startswith("project:") or not eligible_by_id:
        return dyn_results
    ho = select_turn1_handoff(
        store, list(eligible_by_id.values()),
        project_scope=project_scope, query=query, session_id=session_id, now_ts=now_ts,
    )
    if ho is None:
        return dyn_results
    return [ho, *[r for r in dyn_results if int(r["id"]) != int(ho["id"])]]


__all__ = [
    "DEFAULT_HANDOFF_TTL_HOURS",
    "build_batch_recall_query",
    "claim_first_turn",
    "claim_turn1_handoff_session",
    "has_continuation_or_clue",
    "preview_turn1_handoff",
    "select_turn1_handoff",
    "prepend_turn1_handoff",
    "record_handoff",
]
