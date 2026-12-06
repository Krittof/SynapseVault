"""Layer 1: Zero-Token Deterministic Reflection Candidate Scanner (v2.3).

Detects three strictly separated hygiene categories without calling any LLM:
1. `duplicate_clusters`: High-similarity (>= 0.80) same-polarity memories within the same
   non-empty `(scope, topic)` whose `extract_identifiers()` sets match *exactly*
   (complete-linkage, max cluster size 6, hard-exempting pinned / persona / user_profile / human_verified).
2. `conflict_candidates`: High-similarity pairs with opposite polarity (>= 0.65) OR
   differing identifiers (>= 0.70, e.g. port 8765 vs 9000) — diverted to `contradicts`,
   NEVER merged.
3. `stale_transients`: `kind='transient'` rows with `hit_count == 0` older than `stale_days`
   (gated on BOTH `recall_trace_enabled != '0'` AND `COUNT(*) FROM recall_traces > 0`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from .authority import filter_superseded_rows
from .lexical import detect_contradictions, extract_identifiers, normalize_text
from .relations import RelationsService
from .rerank import MMRDiversityReranker, _jaccard
from .store import MemoryStore, normalize_scope
from .validators import ScopeForbiddenError, scope_matches_patterns

_AUTH_RANK = {"human_verified": 4, "code_observed": 3, "doc_extracted": 2, "agent_inferred": 1}
_EXEMPT_KINDS = frozenset({"persona", "user_profile"})
_MAX_CLUSTER_SIZE = 6


def _is_merge_exempt(row: dict[str, Any]) -> bool:
    return (
        bool(row.get("pinned"))
        or str(row.get("kind") or "") in _EXEMPT_KINDS
        or str(row.get("source_authority") or "") == "human_verified"
    )


def _winner_key(row: dict[str, Any]) -> tuple[int, str, int]:
    return (
        _AUTH_RANK.get(str(row.get("source_authority") or "agent_inferred"), 1),
        str(row.get("updated_at") or ""),
        int(row.get("id") or 0),
    )


def _pair_is_opposite_polarity(row_a: dict[str, Any], row_b: dict[str, Any]) -> bool:
    probe = [
        {"id": int(row_a["id"]), "content": str(row_a.get("content") or "")},
        {"id": int(row_b["id"]), "content": str(row_b.get("content") or "")},
    ]
    detect_contradictions(probe)
    return bool(probe[0].get("contradiction_hints") or probe[1].get("contradiction_hints"))


def _existing_contradicts_pairs(store: MemoryStore) -> set[tuple[int, int]]:
    with store.db.read() as conn:
        rows = conn.execute(
            "SELECT source_id, target_id FROM memory_relations WHERE relation_type='contradicts'"
        ).fetchall()
    out: set[tuple[int, int]] = set()
    for r in rows:
        a, b = int(r["source_id"]), int(r["target_id"])
        out.add((min(a, b), max(a, b)))
    return out


def _check_trace_safety_gate(store: MemoryStore) -> tuple[bool, str]:
    with store.db.read() as conn:
        meta = conn.execute("SELECT value FROM library_meta WHERE key='recall_trace_enabled'").fetchone()
        if meta is not None and str(meta["value"]).strip() == "0":
            return False, "recall_trace_disabled"
        cnt = int(conn.execute("SELECT COUNT(*) FROM recall_traces").fetchone()[0])
        if cnt <= 0:
            return False, "no_recall_traces_recorded"
    return True, "ok"


def _candidate_pairs_by_blocking(
    rows: list[dict[str, Any]],
    tok_sets: dict[int, set[str]],
) -> set[tuple[int, int]]:
    """Inverted-index blocking to avoid O(N^2) blowups within a topic."""
    inv: dict[str, list[int]] = {}
    for idx, row in enumerate(rows):
        mid = int(row["id"])
        for tok in tok_sets[mid]:
            inv.setdefault(tok, []).append(idx)
    pairs: set[tuple[int, int]] = set()
    for idxs in inv.values():
        if len(idxs) < 2 or len(idxs) > 40:
            continue
        for i in range(len(idxs)):
            for j in range(i + 1, len(idxs)):
                a, b = idxs[i], idxs[j]
                pairs.add((a, b) if a < b else (b, a))
    return pairs


def _complete_linkage_clusters(
    member_ids: list[int],
    dup_edges: set[tuple[int, int]],
    *,
    max_size: int = _MAX_CLUSTER_SIZE,
) -> list[list[int]]:
    """Greedy complete-linkage clustering: every member in a cluster is pairwise duplicate."""
    clusters: list[list[int]] = []
    assigned: set[int] = set()
    for mid in member_ids:
        if mid in assigned:
            continue
        cluster = [mid]
        for other in member_ids:
            if other == mid or other in assigned or len(cluster) >= max_size:
                continue
            if all((min(c, other), max(c, other)) in dup_edges for c in cluster):
                cluster.append(other)
        if len(cluster) >= 2:
            for c in cluster:
                assigned.add(c)
            clusters.append(cluster)
    return clusters


def scan_reflection_candidates(
    store: MemoryStore,
    relations: RelationsService | None = None,
    *,
    scope: str | None = None,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
    stale_days: int = 30,
    max_per_topic: int = 120,
) -> dict[str, Any]:
    """Run a 0-token read-only reflection scan across active unsuppressed memories."""
    norm_sc = normalize_scope(scope) if (scope and scope.strip() and scope.strip() != "*") else None
    if norm_sc is not None and allowed_scopes is not None:
        if not scope_matches_patterns(norm_sc, allowed_scopes, bound_machine=bound_machine):
            raise ScopeForbiddenError(f"Scope '{norm_sc}' is forbidden for this token")
    all_rows = store.list_memories(
        scope=norm_sc,
        scopes=[norm_sc] if norm_sc else allowed_scopes,
        bound_machine=bound_machine,
        include_suppressed=False,
        include_forgotten=False,
        limit=5000,
    )
    if relations is not None and all_rows:
        all_rows, _ = filter_superseded_rows(all_rows, relations)

    existing_conflicts = _existing_contradicts_pairs(store)
    by_bucket: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in all_rows:
        topic = str(row.get("topic") or "").strip().lower()
        if not topic or topic == "handoff":
            continue
        by_bucket.setdefault((str(row["scope"]), topic), []).append(row)

    duplicate_clusters: list[dict[str, Any]] = []
    conflict_candidates: list[dict[str, Any]] = []
    seen_conflict_pairs: set[tuple[int, int]] = set()

    for (sc, topic), group in sorted(by_bucket.items()):
        if len(group) < 2:
            continue
        sub = group[: max(2, min(int(max_per_topic), 300))]
        tok_sets = {int(r["id"]): MMRDiversityReranker._build_token_set(r) for r in sub}
        id_sets = {int(r["id"]): set(extract_identifiers(normalize_text(str(r.get("content") or "")))) for r in sub}
        by_id = {int(r["id"]): r for r in sub}

        dup_edges: set[tuple[int, int]] = set()
        dup_members: set[int] = set()

        for i, j in _candidate_pairs_by_blocking(sub, tok_sets):
            ra, rb = sub[i], sub[j]
            aid, bid = int(ra["id"]), int(rb["id"])
            sim = _jaccard(tok_sets[aid], tok_sets[bid])
            if sim < 0.65:
                continue
            pair_key = (min(aid, bid), max(aid, bid))
            opposite = _pair_is_opposite_polarity(ra, rb)
            ids_equal = id_sets[aid] == id_sets[bid]

            if opposite or (sim >= 0.70 and not ids_equal):
                if pair_key not in existing_conflicts and pair_key not in seen_conflict_pairs:
                    seen_conflict_pairs.add(pair_key)
                    conflict_candidates.append({
                        "scope": sc,
                        "topic": topic,
                        "source_id": aid,
                        "target_id": bid,
                        "similarity": round(sim, 4),
                        "reason": "opposite_polarity" if opposite else "identifier_mismatch",
                        "source_preview": str(ra.get("content") or "")[:180],
                        "target_preview": str(rb.get("content") or "")[:180],
                    })
                continue

            if sim >= 0.80 and ids_equal and not _is_merge_exempt(ra) and not _is_merge_exempt(rb):
                dup_edges.add(pair_key)
                dup_members.add(aid)
                dup_members.add(bid)

        if dup_edges:
            ordered_members = sorted(dup_members, key=lambda m: _winner_key(by_id[m]), reverse=True)
            for cluster in _complete_linkage_clusters(ordered_members, dup_edges):
                ranked = sorted(cluster, key=lambda m: _winner_key(by_id[m]), reverse=True)
                win_id, dup_ids = ranked[0], ranked[1:]
                duplicate_clusters.append({
                    "scope": sc,
                    "topic": topic,
                    "winner_id": win_id,
                    "duplicate_ids": dup_ids,
                    "winner_preview": str(by_id[win_id].get("content") or "")[:180],
                    "duplicate_previews": [
                        {"id": d, "content": str(by_id[d].get("content") or "")[:160]} for d in dup_ids
                    ],
                })

    gate_ok, gate_reason = _check_trace_safety_gate(store)
    stale_transients: list[dict[str, Any]] = []
    if gate_ok:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(7, int(stale_days)))).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        for row in all_rows:
            if (
                str(row.get("kind") or "") == "transient"
                and not bool(row.get("pinned"))
                and str(row.get("source_authority") or "") != "human_verified"
                and int(row.get("hit_count") or 0) == 0
                and str(row.get("last_hit_at") or row.get("created_at") or "") < cutoff
            ):
                stale_transients.append({
                    "id": int(row["id"]),
                    "scope": row["scope"],
                    "topic": row.get("topic") or "",
                    "created_at": row.get("created_at") or "",
                    "content": str(row.get("content") or "")[:160],
                })

    return {
        "scope": norm_sc or "*",
        "scanned_memories": len(all_rows),
        "duplicate_clusters": duplicate_clusters[:50],
        "conflict_candidates": conflict_candidates[:50],
        "stale_transients": stale_transients[:100],
        "stale_transient_gate_ok": gate_ok,
        "stale_transient_gate_reason": gate_reason,
        "counts": {
            "duplicate_clusters": len(duplicate_clusters),
            "conflict_candidates": len(conflict_candidates),
            "stale_transients": len(stale_transients),
        },
    }


__all__ = ["scan_reflection_candidates"]
