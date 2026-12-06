"""Layer 1: Atomic Batch Rollback Engine (extracted from batch_ops.py).

Supports field-scoped revert for single-action batches AND composite `reflect_apply`
batches (created memories + suppressed source states + created/modified relations).
"""

from __future__ import annotations

import json
from typing import Any

from .store import ConflictError, MemoryStore, NotFoundError, sha256_text, utc_now
from .validators import validate_label


def _log_rev(conn: Any, mid: int, ver: int, action: str, content: str, terms: str, actor: str, now: str) -> None:
    conn.execute(
        "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
        "VALUES(?, ?, ?, ?, ?, ?, ?)",
        (mid, ver, action, content, terms, actor, now),
    )


def _rollback_reflect_apply(
    store: MemoryStore,
    conn: Any,
    before_snaps: Any,
    after_ids: list[Any],
    *,
    bid: str,
    actor: str,
    now: str,
    evict_ids: list[int],
) -> int:
    """Atomically undo a composite `reflect_apply` batch inside an active write transaction."""
    reverted = 0
    state = before_snaps if isinstance(before_snaps, dict) else {}
    raw_created = state.get("created_memory_ids")
    if raw_created is None:
        raw_created = after_ids or []
    created_ids = [int(x) for x in raw_created if type(x) is int and x > 0]
    suppressed_before = state.get("suppressed_before") or []
    rel_snaps = state.get("created_relations") or []

    # 1. Soft-suppress newly created (non-deduplicated) memories
    for mid in created_ids:
        cur = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (mid,)).fetchone()
        if cur is None or cur["kind"] == "persona":
            continue
        rev = store.db.bump_revision(conn)
        conn.execute(
            "UPDATE memories SET suppressed=1, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?",
            (rev, now, mid),
        )
        conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (mid,))
        _log_rev(conn, mid, int(cur["version"]), f"rollback:{bid}", cur["content"], cur["search_terms"], actor, now)
        evict_ids.append(mid)
        reverted += 1

    # 2. Restore prior suppressed state on source memories (skipping forgotten / persona)
    for snap in suppressed_before:
        if not isinstance(snap, dict) or snap.get("id") is None:
            continue
        mid = int(snap["id"])
        want_sup = 1 if snap.get("prev_suppressed") else 0
        cur = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (mid,)).fetchone()
        if cur is None or (want_sup == 1 and cur["kind"] == "persona"):
            continue
        if int(cur["suppressed"] or 0) == want_sup:
            continue
        rev = store.db.bump_revision(conn)
        conn.execute(
            "UPDATE memories SET suppressed=?, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?",
            (want_sup, rev, now, mid),
        )
        _log_rev(conn, mid, int(cur["version"]), f"rollback:{bid}", cur["content"], cur["search_terms"], actor, now)
        reverted += 1

    # 3. Revert created or updated relations without destroying pre-existing graph edges
    for rsnap in rel_snaps:
        if not isinstance(rsnap, dict):
            continue
        rid = rsnap.get("relation_id")
        if type(rid) is not int or rid < 1:
            continue
        if rsnap.get("created_new", True):
            c = conn.execute("DELETE FROM memory_relations WHERE id=?", (rid,))
            if c.rowcount > 0:
                store.db.bump_revision(conn)
                reverted += 1
        else:
            rev = store.db.bump_revision(conn)
            c = conn.execute(
                "UPDATE memory_relations SET confirmed=?, updated_rev=? WHERE id=?",
                (int(rsnap.get("prev_confirmed", 1)), rev, rid),
            )
            if c.rowcount > 0:
                reverted += 1

    return reverted


def execute_rollback_batch(store: MemoryStore, batch_id: str, *, actor: str = "admin") -> dict[str, Any]:
    """Atomically & field-scoped revert a recorded batch inside one BEGIN IMMEDIATE transaction."""
    bid, now, evict_ids, reverted = validate_label(batch_id, "batch_id"), utc_now(), [], 0
    with store.db.write() as conn:
        row = conn.execute("SELECT * FROM batch_audit_log WHERE batch_id=?", (bid,)).fetchone()
        if row is None:
            raise NotFoundError(f"Batch '{bid}' not found")
        if row["rolled_back_at"]:
            raise ConflictError(f"Batch '{bid}' was already rolled back at {row['rolled_back_at']}")
        act = str(row["action"])
        if act == "forget":
            raise ConflictError("Permanent `forget` batches cannot be rolled back (tombstones are permanent)")

        before_snaps = json.loads(row["before_state"] or "[]")
        after_ids = json.loads(row["after_ids"] or "[]")

        if act == "reflect_apply":
            reverted = _rollback_reflect_apply(
                store, conn, before_snaps, after_ids, bid=bid, actor=actor, now=now, evict_ids=evict_ids,
            )
        elif act == "supersede":
            for snap in before_snaps:
                rid = snap.get("relation_id")
                if type(rid) is not int or rid < 1:
                    continue
                if snap.get("created_new", True):
                    c = conn.execute("DELETE FROM memory_relations WHERE id=?", (rid,))
                    if c.rowcount > 0:
                        store.db.bump_revision(conn)
                        reverted += 1
                else:
                    rev = store.db.bump_revision(conn)
                    c = conn.execute(
                        "UPDATE memory_relations SET confirmed=?, updated_rev=? WHERE id=?",
                        (int(snap.get("prev_confirmed", 1)), rev, rid),
                    )
                    if c.rowcount > 0:
                        reverted += 1
        elif act in ("auto_curate", "approve_env_reviews"):
            for mid in after_ids:
                cur = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (int(mid),)).fetchone()
                if cur is None or cur["kind"] == "persona":
                    continue
                rev = store.db.bump_revision(conn)
                conn.execute(
                    "UPDATE memories SET suppressed=1, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?",
                    (rev, now, int(mid)),
                )
                _log_rev(conn, int(mid), int(cur["version"]), f"rollback:{bid}", cur["content"], cur["search_terms"], actor, now)
                reverted += 1
            if act == "approve_env_reviews":
                restored_ev = 0
                for snap in before_snaps:
                    eid = snap.get("inbox_id")
                    if type(eid) is int and eid > 0:
                        c = conn.execute(
                            "UPDATE inbox_events SET status='pending', claim_token=NULL, updated_at=? WHERE id=? AND status='consolidated'",
                            (now, eid),
                        )
                        restored_ev += int(c.rowcount or 0)
                if restored_ev > 0 and reverted == 0:
                    store.db.bump_revision(conn)
                    reverted = restored_ev
        else:
            for snap in before_snaps:
                mid = int(snap["id"])
                cur = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (mid,)).fetchone()
                if cur is None:
                    continue
                if act == "move_scope":
                    t_sc = snap["scope"]
                    if (
                        conn.execute("SELECT 1 FROM memory_tombstones WHERE scope=? AND content_sha256=?", (t_sc, cur["content_sha256"])).fetchone()
                        or conn.execute("SELECT 1 FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ?", (t_sc, cur["content_sha256"], mid)).fetchone()
                    ):
                        continue
                    rev = store.db.bump_revision(conn)
                    conn.execute("UPDATE memories SET scope=?, updated_rev=?, updated_at=? WHERE id=?", (t_sc, rev, now, mid))
                elif act == "reclassify":
                    if snap["kind"] == "persona" and int(cur["suppressed"]) == 1:
                        continue
                    rev = store.db.bump_revision(conn)
                    conn.execute(
                        "UPDATE memories SET kind=?, topic=?, source_authority=?, importance=?, updated_rev=?, updated_at=? WHERE id=?",
                        (snap["kind"], snap["topic"], snap["source_authority"], float(snap["importance"]), rev, now, mid),
                    )
                elif act in ("suppress", "restore"):
                    want_sup = 1 if snap.get("suppressed") else 0
                    if want_sup == 1 and cur["kind"] == "persona":
                        continue
                    rev = store.db.bump_revision(conn)
                    conn.execute(
                        "UPDATE memories SET suppressed=?, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?",
                        (want_sup, rev, now, mid),
                    )
                elif act == "replace":
                    orig_sha = sha256_text(snap["content"])
                    if (
                        conn.execute("SELECT 1 FROM memory_tombstones WHERE scope=? AND content_sha256=?", (cur["scope"], orig_sha)).fetchone()
                        or conn.execute("SELECT 1 FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ?", (cur["scope"], orig_sha, mid)).fetchone()
                    ):
                        continue
                    rev = store.db.bump_revision(conn)
                    new_ver = int(cur["version"]) + 1
                    conn.execute(
                        "UPDATE memories SET content=?, content_sha256=?, version=?, updated_rev=?, updated_at=? WHERE id=?",
                        (snap["content"], orig_sha, new_ver, rev, now, mid),
                    )
                    conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (mid,))
                    evict_ids.append(mid)
                else:
                    continue
                up = conn.execute("SELECT version, content, search_terms FROM memories WHERE id=?", (mid,)).fetchone()
                _log_rev(conn, mid, int(up["version"]), f"rollback:{bid}", up["content"], up["search_terms"], actor, now)
                reverted += 1

        conn.execute("UPDATE batch_audit_log SET rolled_back_at=? WHERE batch_id=?", (now, bid))
    for mid in evict_ids:
        store.vectors.evict_memory(mid)
    return {"batch_id": bid, "action": act, "reverted": reverted, "rolled_back_at": now, "global_revision": store.global_revision()}


__all__ = ["execute_rollback_batch"]
