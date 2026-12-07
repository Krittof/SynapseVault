"""Layer 1: Atomic Reflection Plan Executor (v2.3).

Applies user-approved reflection actions (0-token deterministic duplicate merges,
conflict edge creation, and stale `transient` soft-suppression) inside a single
rollbackable `reflect_apply` batch audited in `batch_audit_log`.
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any, Iterable

from .batch_ops import record_external_batch
from .relations import RelationsService
from .store import MemoryStore, utc_now
from .validators import scope_matches_patterns, validate_label

_EXEMPT_KINDS = frozenset({"persona", "user_profile"})


def _make_reflect_batch_id() -> str:
    return f"reflect-{int(time.time())}-{secrets.token_hex(4)}"


def _scope_allowed(scope: str, allowed_scopes: Iterable[str] | None, *, bound_machine: str | None = None) -> bool:
    pats = ["*"] if allowed_scopes is None else list(allowed_scopes)
    return scope_matches_patterns(scope, pats, bound_machine=bound_machine)


def apply_reflection_plan(
    store: MemoryStore,
    relations: RelationsService | None = None,
    *,
    duplicate_merges: list[dict[str, Any]] | None = None,
    conflict_pairs: list[dict[str, Any]] | None = None,
    stale_transient_ids: list[int] | None = None,
    actor: str = "admin",
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """Execute selected reflection hygiene actions and record a rollbackable `reflect_apply` batch."""
    del relations
    clean_actor = validate_label(actor, "actor")
    bid = _make_reflect_batch_id()
    now = utc_now()

    merges = duplicate_merges if isinstance(duplicate_merges, list) else []
    conflicts = conflict_pairs if isinstance(conflict_pairs, list) else []
    stale_ids = [x for x in (stale_transient_ids or []) if type(x) is int and x > 0]

    suppressed_before: list[dict[str, Any]] = []
    created_relations: list[dict[str, Any]] = []
    affected_ids: list[int] = []
    seen_sup: set[int] = set()
    winner_ids: set[int] = set()
    merged_count = 0
    conflicts_linked = 0
    stale_suppressed = 0
    skipped: list[dict[str, Any]] = []

    with store.db.write() as conn:
        # 1. Deterministic 0-token duplicate merges (winner supersedes + soft-suppresses duplicates)
        for m in merges[:50]:
            if not isinstance(m, dict):
                continue
            wid = m.get("winner_id")
            dids = [x for x in (m.get("duplicate_ids") or []) if type(x) is int and x > 0 and x != wid]
            if type(wid) is not int or wid < 1 or not dids:
                continue
            wrow = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (wid,)).fetchone()
            if wrow is None or int(wrow["suppressed"] or 0):
                skipped.append({"winner_id": wid, "reason": "winner_inactive"})
                continue
            if not _scope_allowed(str(wrow["scope"]), allowed_scopes, bound_machine=bound_machine):
                skipped.append({"winner_id": wid, "reason": "scope_forbidden"})
                continue
            for did in dids:
                if did in winner_ids:
                    skipped.append({"id": did, "reason": "is_merge_winner"})
                    continue
                drow = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (did,)).fetchone()
                if drow is None or int(drow["suppressed"] or 0):
                    continue
                if str(drow["scope"]) != str(wrow["scope"]):
                    skipped.append({"id": did, "reason": "cross_scope_merge_blocked"})
                    continue
                if (
                    bool(drow["pinned"])
                    or str(drow["kind"]) in _EXEMPT_KINDS
                    or str(drow["source_authority"]) == "human_verified"
                ):
                    skipped.append({"id": did, "reason": "exempt_from_auto_merge"})
                    continue
                rev = store.db.bump_revision(conn)
                ex_rel = conn.execute(
                    "SELECT id, confirmed FROM memory_relations WHERE source_id=? AND target_id=? AND relation_type='supersedes'",
                    (wid, did),
                ).fetchone()
                if ex_rel is None:
                    cur = conn.execute(
                        "INSERT INTO memory_relations(source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at) "
                        "VALUES(?, ?, 'supersedes', 1.0, 1, ?, ?)",
                        (wid, did, rev, now),
                    )
                    created_relations.append({"relation_id": int(cur.lastrowid), "created_new": True, "prev_confirmed": 1})
                else:
                    conn.execute(
                        "UPDATE memory_relations SET confirmed=1, updated_rev=? WHERE id=?",
                        (rev, int(ex_rel["id"])),
                    )
                    created_relations.append({
                        "relation_id": int(ex_rel["id"]), "created_new": False,
                        "prev_confirmed": int(ex_rel["confirmed"] or 0),
                    })
                if did not in seen_sup:
                    seen_sup.add(did)
                    suppressed_before.append({"id": did, "prev_suppressed": int(drow["suppressed"] or 0)})
                    conn.execute(
                        "UPDATE memories SET suppressed=1, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?",
                        (rev, now, did),
                    )
                    conn.execute(
                        "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)",
                        (did, int(drow["version"]), f"reflect_merge:{bid}", drow["content"], drow["search_terms"], clean_actor, now),
                    )
                    affected_ids.append(did)
                    winner_ids.add(wid)
                    merged_count += 1

        # 2. Link polarity / identifier conflict pairs as explicit `contradicts` edges
        for cp in conflicts[:50]:
            if not isinstance(cp, dict):
                continue
            sid, tid = cp.get("source_id"), cp.get("target_id")
            if type(sid) is not int or type(tid) is not int or sid < 1 or tid < 1 or sid == tid:
                continue
            srow = conn.execute("SELECT id, scope, status, suppressed FROM memories WHERE id=?", (sid,)).fetchone()
            trow = conn.execute("SELECT id, scope, status, suppressed FROM memories WHERE id=?", (tid,)).fetchone()
            if srow is None or trow is None or srow["status"] != "active" or trow["status"] != "active":
                continue
            if int(srow["suppressed"] or 0) or int(trow["suppressed"] or 0):
                continue
            if str(srow["scope"]) != str(trow["scope"]):
                skipped.append({"source_id": sid, "target_id": tid, "reason": "cross_scope_conflict_blocked"})
                continue
            if not _scope_allowed(str(srow["scope"]), allowed_scopes, bound_machine=bound_machine):
                skipped.append({"source_id": sid, "target_id": tid, "reason": "scope_forbidden"})
                continue
            already_sup = conn.execute(
                "SELECT 1 FROM memory_relations WHERE relation_type='supersedes' AND confirmed=1 AND (target_id=? OR target_id=?)",
                (sid, tid),
            ).fetchone()
            if already_sup is not None:
                continue
            ex = conn.execute(
                "SELECT id FROM memory_relations WHERE relation_type='contradicts' "
                "AND ((source_id=? AND target_id=?) OR (source_id=? AND target_id=?))",
                (sid, tid, tid, sid),
            ).fetchone()
            if ex is not None:
                continue
            rev = store.db.bump_revision(conn)
            cur = conn.execute(
                "INSERT INTO memory_relations(source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at) "
                "VALUES(?, ?, 'contradicts', 1.0, 1, ?, ?)",
                (sid, tid, rev, now),
            )
            created_relations.append({"relation_id": int(cur.lastrowid), "created_new": True, "prev_confirmed": 1})
            conflicts_linked += 1

        # 3. Soft-suppress selected stale transient memories (strict safety checks)
        for tid in stale_ids[:100]:
            if tid in seen_sup:
                continue
            if tid in winner_ids:
                skipped.append({"id": tid, "reason": "is_merge_winner"})
                continue
            trow = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (tid,)).fetchone()
            if trow is None or int(trow["suppressed"] or 0):
                continue
            if not _scope_allowed(str(trow["scope"]), allowed_scopes, bound_machine=bound_machine):
                skipped.append({"id": tid, "reason": "scope_forbidden"})
                continue
            if (
                str(trow["kind"]) != "transient"
                or bool(trow["pinned"])
                or str(trow["source_authority"]) == "human_verified"
                or int(trow["hit_count"] or 0) > 0
            ):
                skipped.append({"id": tid, "reason": "not_eligible_stale_transient"})
                continue
            rev = store.db.bump_revision(conn)
            seen_sup.add(tid)
            suppressed_before.append({"id": tid, "prev_suppressed": 0})
            conn.execute(
                "UPDATE memories SET suppressed=1, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?",
                (rev, now, tid),
            )
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (tid, int(trow["version"]), f"reflect_prune:{bid}", trow["content"], trow["search_terms"], clean_actor, now),
            )
            affected_ids.append(tid)
            stale_suppressed += 1

        batch_recorded = False
        if suppressed_before or created_relations:
            record_external_batch(
                store,
                batch_id=bid,
                action="reflect_apply",
                actor=clean_actor,
                after_ids=affected_ids,
                before_state={
                    "created_memory_ids": [],
                    "suppressed_before": suppressed_before,
                    "created_relations": created_relations,
                },
                params={
                    "merged_count": merged_count,
                    "conflicts_linked": conflicts_linked,
                    "stale_suppressed": stale_suppressed,
                },
                conn=conn,
            )
            batch_recorded = True

    for mid in affected_ids:
        store.vectors.evict_memory(mid)

    return {
        "batch_id": bid if batch_recorded else None,
        "merged_count": merged_count,
        "conflicts_linked": conflicts_linked,
        "stale_suppressed": stale_suppressed,
        "skipped": skipped,
        "global_revision": store.global_revision(),
    }


__all__ = ["apply_reflection_plan"]
