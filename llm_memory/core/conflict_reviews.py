"""Layer 1: Unresolved Conflict Review Queue & Default Decision Resolver.

Surfaces unresolved `contradicts` relations between active, non-suppressed memories
with deterministic default recommendations (`human_verified > code_observed >
doc_extracted > agent_inferred`, then `pinned`, then newer `updated_at`), and lets
humans decide one-by-one or apply default recommendations in one click.
"""

from __future__ import annotations

from typing import Any, Iterable

from .store import MemoryStore, NotFoundError
from .validators import ScopeForbiddenError, scope_matches_patterns

CONFLICT_DECISIONS = ("adopt_default", "adopt_winner", "keep_both")
_AUTH_RANK = {"human_verified": 4, "code_observed": 3, "doc_extracted": 2, "agent_inferred": 1}


def _scope_permitted(scope: str, allowed_scopes: Iterable[str] | None, *, bound_machine: str | None = None) -> bool:
    return scope_matches_patterns(scope, allowed_scopes, bound_machine=bound_machine)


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


def list_pending_conflicts(
    store: MemoryStore,
    *,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List unresolved `contradicts` relations between active, non-suppressed memories with default winner."""
    lim = max(1, min(int(limit), 200))
    with store.db.read() as conn:
        rows = conn.execute(
            """
            SELECT r.id AS rel_id, r.source_id, r.target_id, r.created_at AS rel_created_at
            FROM memory_relations r
            JOIN memories s ON s.id = r.source_id
            JOIN memories t ON t.id = r.target_id
            WHERE r.relation_type = 'contradicts'
              AND s.status = 'active' AND s.suppressed = 0
              AND t.status = 'active' AND t.suppressed = 0
            ORDER BY r.id ASC LIMIT ?
            """,
            (lim * 3,),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        src = store.get_memory(int(r["source_id"]))
        dst = store.get_memory(int(r["target_id"]))
        if src is None or dst is None:
            continue
        if not (
            _scope_permitted(str(src["scope"]), allowed_scopes, bound_machine=bound_machine)
            and _scope_permitted(str(dst["scope"]), allowed_scopes, bound_machine=bound_machine)
        ):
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
    """Resolve an unresolved `contradicts` relation (`adopt_default` | `adopt_winner` | `keep_both`)."""
    if type(relation_id) is not int or relation_id < 1:
        raise ValueError("relation_id must be a positive integer")
    dec = str(decision or "").strip().lower()
    if dec not in CONFLICT_DECISIONS:
        raise ValueError(f"decision must be one of {CONFLICT_DECISIONS}")
    with store.db.read() as conn:
        rel = conn.execute(
            "SELECT * FROM memory_relations WHERE id=? AND relation_type='contradicts'",
            (relation_id,),
        ).fetchone()
    if rel is None:
        raise NotFoundError(f"Conflict relation #{relation_id} not found")
    src = store.get_memory(int(rel["source_id"]))
    dst = store.get_memory(int(rel["target_id"]))
    if src is None or dst is None:
        raise NotFoundError("Conflict endpoint memory not found")
    if not (
        _scope_permitted(str(src["scope"]), allowed_scopes, bound_machine=bound_machine)
        and _scope_permitted(str(dst["scope"]), allowed_scopes, bound_machine=bound_machine)
    ):
        raise ScopeForbiddenError("Conflict endpoints include a scope forbidden for this token")

    if dec == "keep_both":
        relations.delete_relation_by_id(relation_id)
        return {"relation_id": relation_id, "decision": "keep_both", "winner_id": None, "loser_id": None}

    def_win, def_lose, _ = pick_default_conflict_winner(src, dst)
    if dec == "adopt_default" or winner_id is None:
        win_id, lose_id = int(def_win["id"]), int(def_lose["id"])
    else:
        wid = int(winner_id)
        if wid == int(src["id"]):
            win_id, lose_id = int(src["id"]), int(dst["id"])
        elif wid == int(dst["id"]):
            win_id, lose_id = int(dst["id"]), int(src["id"])
        else:
            raise ValueError("winner_id must be one of the conflict's memory IDs")

    win_mem = src if win_id == int(src["id"]) else dst
    relations.add_relation(win_id, lose_id, "supersedes", weight=1.0, confirmed=True)
    relations.delete_relation_by_id(relation_id)
    store.set_pinned(win_id, bool(win_mem.get("pinned")), source_authority="human_verified", actor=actor)
    return {"relation_id": relation_id, "decision": dec, "winner_id": win_id, "loser_id": lose_id}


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
    pending = list_pending_conflicts(store, allowed_scopes=allowed_scopes, bound_machine=bound_machine, limit=200)
    if expected_relation_ids is not None:
        if not isinstance(expected_relation_ids, list) or not all(type(x) is int and x > 0 for x in expected_relation_ids):
            raise ValueError("expected_relation_ids must be a list of positive integers")
        want = set(expected_relation_ids)
        pending = [c for c in pending if c["relation_id"] in want]
    resolved, errors = [], []
    for c in pending:
        try:
            r = decide_conflict(
                store, relations, c["relation_id"], decision="adopt_default",
                actor=actor, allowed_scopes=allowed_scopes, bound_machine=bound_machine,
            )
            resolved.append(r)
        except Exception as exc:
            errors.append({"relation_id": c["relation_id"], "error": str(exc)})
    return {"resolved": len(resolved), "items": resolved, "errors": errors, "global_revision": store.global_revision()}


__all__ = [
    "CONFLICT_DECISIONS",
    "pick_default_conflict_winner",
    "list_pending_conflicts",
    "decide_conflict",
    "resolve_all_conflicts_default",
]
