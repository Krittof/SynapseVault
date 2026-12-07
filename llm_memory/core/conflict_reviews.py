"""Layer 1: Unresolved Conflict Review Queue & Atomic Default Decision Resolver.

Surfaces unresolved `contradicts` relations between active, non-suppressed memories
with deterministic default recommendations (`human_verified > code_observed >
doc_extracted > agent_inferred`, then `pinned`, then newer `updated_at`).
Deduplicates symmetric `(A->B, B->A)` pairs, pushes scope/machine isolation into
SQL, resolves inside one atomic DB transaction without corrupting `pinned` audit
history, and supports 1-click default resolution.
"""

from __future__ import annotations

from typing import Any, Iterable

from .db import utc_now
from .store import ConflictError, MemoryStore, NotFoundError, validate_label
from .validators import ScopeForbiddenError, build_scope_filter_sql, scope_matches_patterns

CONFLICT_DECISIONS = ("adopt_default", "adopt_winner", "keep_both", "reject_both")
_AUTH_RANK = {"human_verified": 4, "code_observed": 3, "doc_extracted": 2, "agent_inferred": 1}


def _scope_permitted(scope: str, allowed_scopes: Iterable[str] | None, *, bound_machine: str | None = None) -> bool:
    return scope_matches_patterns(scope, allowed_scopes, bound_machine=bound_machine)


def _conflict_scope_clauses(allowed_scopes: Iterable[str] | None, bound_machine: str | None) -> tuple[list[str], list[Any], bool]:
    clauses = [
        "r.relation_type = 'contradicts'",
        "s.status = 'active'",
        "s.suppressed = 0",
        "t.status = 'active'",
        "t.suppressed = 0",
    ]
    params: list[Any] = []
    if allowed_scopes is not None or bound_machine is not None:
        for alias in ("s.scope", "t.scope"):
            sc_sql = build_scope_filter_sql(allowed_scopes, bound_machine=bound_machine, col=alias)
            if sc_sql is not None:
                if sc_sql[0] == "1=0":
                    return [], [], True
                clauses.append(sc_sql[0])
                params.extend(sc_sql[1])
    return clauses, params, False


def pick_default_conflict_winner(src: dict[str, Any], dst: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Deterministically rank two conflicting memories and return `(winner, loser, reason)`."""
    def _rank_key(m: dict[str, Any]) -> tuple[int, int, str, int]:
        return (
            _AUTH_RANK.get(str(m.get("source_authority") or "agent_inferred"), 1),
            1 if m.get("pinned") else 0,
            str(m.get("updated_at") or ""),
            int(m.get("id") or 0),
        )

    ks, kd = _rank_key(src), _rank_key(dst)
    winner, loser = (src, dst) if ks >= kd else (dst, src)
    wa = str(winner.get("source_authority") or "agent_inferred")
    la = str(loser.get("source_authority") or "agent_inferred")
    if _AUTH_RANK.get(wa, 1) > _AUTH_RANK.get(la, 1):
        reason = f"higher_authority:{wa}>{la}"
    elif winner.get("pinned") and not loser.get("pinned"):
        reason = "pinned_guardrail"
    else:
        reason = "newer_updated_at"
    return winner, loser, reason


def count_pending_conflicts(
    store: MemoryStore,
    *,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> int:
    """Fast single-query SQL count of unique unordered pending conflict pairs (zero N+1)."""
    clauses, params, empty = _conflict_scope_clauses(allowed_scopes, bound_machine)
    if empty:
        return 0
    with store.db.read() as conn:
        row = conn.execute(
            f"""
            SELECT COUNT(DISTINCT CASE
                WHEN r.source_id < r.target_id THEN r.source_id || ':' || r.target_id
                ELSE r.target_id || ':' || r.source_id
            END) AS cnt
            FROM memory_relations r
            JOIN memories s ON s.id = r.source_id
            JOIN memories t ON t.id = r.target_id
            WHERE {' AND '.join(clauses)}
            """,
            params,
        ).fetchone()
    return int(row["cnt"] or 0) if row else 0


def list_pending_conflicts(
    store: MemoryStore,
    *,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
    expected_relation_ids: list[int] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List unique unordered unresolved `contradicts` pairs with SQL scope isolation."""
    lim = max(1, min(int(limit), 500))
    clauses, params, empty = _conflict_scope_clauses(allowed_scopes, bound_machine)
    if empty:
        return []
    if expected_relation_ids is not None:
        if not isinstance(expected_relation_ids, list) or not all(type(x) is int and x > 0 for x in expected_relation_ids):
            raise ValueError("expected_relation_ids must be a list of positive integers")
        if not expected_relation_ids:
            return []
        clauses.append(f"r.id IN ({','.join('?' for _ in expected_relation_ids)})")
        params.extend(expected_relation_ids)
    params.append(lim * 2)
    with store.db.read() as conn:
        rows = conn.execute(
            f"""
            SELECT r.id AS rel_id, r.source_id, r.target_id, r.created_at AS rel_created_at
            FROM memory_relations r
            JOIN memories s ON s.id = r.source_id
            JOIN memories t ON t.id = r.target_id
            WHERE {' AND '.join(clauses)}
            ORDER BY r.id ASC LIMIT ?
            """,
            params,
        ).fetchall()
    out: list[dict[str, Any]] = []
    seen_pairs: set[tuple[int, int]] = set()
    for r in rows:
        sid, tid = int(r["source_id"]), int(r["target_id"])
        pair = (sid, tid) if sid < tid else (tid, sid)
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        src = store.get_memory(sid)
        dst = store.get_memory(tid)
        if src is None or dst is None:
            continue
        winner, loser, reason = pick_default_conflict_winner(src, dst)
        out.append({
            "relation_id": int(r["rel_id"]),
            "review_kind": "conflict",
            "source": src,
            "target": dst,
            "recommended_winner_id": int(winner["id"]),
            "recommended_loser_id": int(loser["id"]),
            "recommendation_reason": reason,
            "created_at": str(r["rel_created_at"] or ""),
        })
        if len(out) >= lim:
            break
    return out


def decide_conflict(
    store: MemoryStore,
    relations: Any,
    relation_id: int,
    *,
    decision: str,
    winner_id: int | None = None,
    actor: str = "admin",
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """Atomically resolve a `contradicts` pair (`adopt_default` | `adopt_winner` | `keep_both` | `reject_both`)."""
    del relations  # Mutations run atomically inside one SQLite write transaction below.
    if type(relation_id) is not int or relation_id < 1:
        raise ValueError("relation_id must be a positive integer")
    dec = str(decision or "").strip().lower()
    if dec not in CONFLICT_DECISIONS:
        raise ValueError(f"decision must be one of {CONFLICT_DECISIONS}")
    if winner_id is not None and (type(winner_id) is not int or winner_id < 1):
        raise ValueError("winner_id must be a positive integer")
    clean_actor = validate_label(actor, "actor")
    now = utc_now()

    with store.db.write() as conn:
        rel = conn.execute(
            "SELECT * FROM memory_relations WHERE id=? AND relation_type='contradicts'",
            (relation_id,),
        ).fetchone()
        if rel is None:
            raise NotFoundError(f"Conflict relation #{relation_id} not found")
        sid, tid = int(rel["source_id"]), int(rel["target_id"])
        srow = conn.execute("SELECT * FROM memories WHERE id=?", (sid,)).fetchone()
        trow = conn.execute("SELECT * FROM memories WHERE id=?", (tid,)).fetchone()
        if srow is None or trow is None:
            raise NotFoundError("Conflict endpoint memory not found")
        if srow["status"] != "active" or trow["status"] != "active":
            raise ConflictError("Conflict endpoints are no longer both active")
        if dec != "reject_both" and (int(srow["suppressed"] or 0) or int(trow["suppressed"] or 0)):
            raise ConflictError("Conflict endpoints are no longer both active and unsuppressed")
        if not (
            _scope_permitted(str(srow["scope"]), allowed_scopes, bound_machine=bound_machine)
            and _scope_permitted(str(trow["scope"]), allowed_scopes, bound_machine=bound_machine)
        ):
            raise ScopeForbiddenError("Conflict endpoints include a scope forbidden for this token")

        # Remove contradicts edges in BOTH directions so symmetric pairs never reappear
        conn.execute(
            "DELETE FROM memory_relations WHERE relation_type='contradicts' "
            "AND ((source_id=? AND target_id=?) OR (source_id=? AND target_id=?))",
            (sid, tid, tid, sid),
        )
        if dec == "keep_both":
            rev = store.db.bump_revision(conn)
            return {"relation_id": relation_id, "decision": "keep_both", "winner_id": None, "loser_id": None, "global_revision": rev}
        if dec == "reject_both":
            if str(srow["kind"]) == "persona" or str(trow["kind"]) == "persona":
                raise ValueError("Cannot reject_both when an endpoint is a persona memory")
            rev = store.db.bump_revision(conn)
            conn.execute(
                "UPDATE memories SET suppressed=1, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id IN (?, ?)",
                (rev, now, sid, tid),
            )
            for row in (srow, trow):
                conn.execute(
                    "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                    "VALUES(?, ?, 'conflict_reject_both', ?, ?, ?, ?)",
                    (int(row["id"]), int(row["version"]), row["content"], row["search_terms"], clean_actor, now),
                )
            reject_result = {
                "relation_id": relation_id, "decision": "reject_both",
                "winner_id": None, "loser_id": None, "suppressed_ids": [sid, tid], "global_revision": rev,
            }
            store.vectors.evict_memory(sid)
            store.vectors.evict_memory(tid)
            return reject_result

        src_d, dst_d = dict(srow), dict(trow)
        def_win, def_lose, _ = pick_default_conflict_winner(src_d, dst_d)
        if winner_id is None:
            win_id, lose_id = int(def_win["id"]), int(def_lose["id"])
        elif winner_id == sid:
            win_id, lose_id = sid, tid
        elif winner_id == tid:
            win_id, lose_id = tid, sid
        else:
            raise ValueError("winner_id must be one of the conflict's memory IDs")

        win_row = srow if win_id == sid else trow
        rev = store.db.bump_revision(conn)
        # Remove any opposite supersedes edge to prevent mutual supersedes cycles
        conn.execute(
            "DELETE FROM memory_relations WHERE relation_type='supersedes' AND source_id=? AND target_id=?",
            (lose_id, win_id),
        )
        conn.execute(
            """
            INSERT INTO memory_relations(source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at)
            VALUES(?, ?, 'supersedes', 1.0, 1, ?, ?)
            ON CONFLICT(source_id, target_id, relation_type) DO UPDATE SET
                weight=excluded.weight, confirmed=1, updated_rev=excluded.updated_rev
            """,
            (win_id, lose_id, rev, now),
        )
        # Update authority directly without touching `pinned` or logging a false "unpin" revision
        conn.execute(
            "UPDATE memories SET source_authority='human_verified', updated_rev=?, updated_at=? WHERE id=?",
            (rev, now, win_id),
        )
        conn.execute(
            "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
            "VALUES(?, ?, 'conflict_resolve', ?, ?, ?, ?)",
            (win_id, int(win_row["version"]), win_row["content"], win_row["search_terms"], clean_actor, now),
        )
    return {"relation_id": relation_id, "decision": dec, "winner_id": win_id, "loser_id": lose_id, "global_revision": rev}


def resolve_all_conflicts_default(
    store: MemoryStore,
    relations: Any,
    *,
    expected_relation_ids: list[int] | None = None,
    actor: str = "admin",
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """One-click resolve listed conflicts by adopting each pair's default recommended winner."""
    pending = list_pending_conflicts(
        store,
        allowed_scopes=allowed_scopes,
        bound_machine=bound_machine,
        expected_relation_ids=expected_relation_ids,
        limit=500,
    )
    resolved, errors = [], []
    for c in pending:
        try:
            r = decide_conflict(
                store, relations, c["relation_id"],
                decision="adopt_winner", winner_id=int(c["recommended_winner_id"]),
                actor=actor, allowed_scopes=allowed_scopes, bound_machine=bound_machine,
            )
            resolved.append(r)
        except Exception as exc:
            errors.append({"relation_id": c["relation_id"], "error": str(exc)})
    return {"resolved": len(resolved), "items": resolved, "errors": errors, "global_revision": store.global_revision()}


def reject_all_conflicts(
    store: MemoryStore,
    relations: Any,
    *,
    expected_relation_ids: list[int] | None = None,
    actor: str = "admin",
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """One-click reject listed conflicts by soft-suppressing both sides of each pair."""
    pending = list_pending_conflicts(
        store,
        allowed_scopes=allowed_scopes,
        bound_machine=bound_machine,
        expected_relation_ids=expected_relation_ids,
        limit=500,
    )
    rejected, errors, suppressed_set = [], [], set()
    for c in pending:
        try:
            r = decide_conflict(
                store, relations, c["relation_id"],
                decision="reject_both",
                actor=actor, allowed_scopes=allowed_scopes, bound_machine=bound_machine,
            )
            rejected.append(r)
            suppressed_set.update(r.get("suppressed_ids") or [])
        except Exception as exc:
            errors.append({"relation_id": c["relation_id"], "error": str(exc)})
    return {
        "rejected": len(rejected), "suppressed_count": len(suppressed_set),
        "items": rejected, "errors": errors, "global_revision": store.global_revision(),
    }


__all__ = [
    "CONFLICT_DECISIONS",
    "pick_default_conflict_winner",
    "count_pending_conflicts",
    "list_pending_conflicts",
    "decide_conflict",
    "resolve_all_conflicts_default",
    "reject_all_conflicts",
]
