"""Layer 1: Source authority ranking, bi-temporal supersedes folding, and conflict-safe MMR protection.

Resolves multi-source truth conflicts (e.g. code_observed=A -> human_verified=B -> doc_extracted=C)
without silently erasing evidence:
  1. 4-tier authority ranking multiplier: human_verified > code_observed > doc_extracted > agent_inferred.
  2. Bi-temporal `supersedes` folding: if an active, time-valid memory Y supersedes X, X is folded out
     of default dynamic recall (yet remains visible via `as_of` time-travel or `include_superseded=True`).
  3. Conflict-safe MMR protection: confirmed `contradicts` pairs are shielded from MMR duplicate
     suppression whenever budget allows (`limit >= 2`), and explicitly annotated with `contradiction_hints`
     so the LLM surfaces the conflict and asks the human rather than guessing.
"""

from __future__ import annotations

from typing import Any

from .lexical import detect_contradictions
from .relations import RelationsService
from .validators import SOURCE_AUTHORITIES

AUTHORITY_RANK: dict[str, int] = {
    "human_verified": 4,
    "code_observed": 3,
    "doc_extracted": 2,
    "agent_inferred": 1,
}

# Gentle multipliers so lexical/semantic relevance dominates across unrelated topics,
# while higher-trust evidence cleanly wins among equal-relevance conflicting facts.
AUTHORITY_MULTIPLIERS: dict[str, float] = {
    "human_verified": 1.18,
    "code_observed": 1.08,
    "doc_extracted": 1.00,
    "agent_inferred": 0.94,
}


def authority_multiplier(row: dict[str, Any]) -> float:
    auth = str(row.get("source_authority") or "agent_inferred")
    return float(AUTHORITY_MULTIPLIERS.get(auth, 1.0))


def authority_rank(row: dict[str, Any]) -> int:
    auth = str(row.get("source_authority") or "agent_inferred")
    return int(AUTHORITY_RANK.get(auth, 1))


def filter_superseded_rows(
    rows: list[dict[str, Any]],
    relations: RelationsService | None,
) -> tuple[list[dict[str, Any]], set[int]]:
    """Fold out memories superseded by another active, time-valid memory in `rows`.

    Bi-temporally safe because `rows` has already been filtered to active, unsuppressed,
    time-valid memories at `eval_epoch`. Protects against mutual 2-cycles by keeping the
    higher-authority (or more recently updated) node rather than dropping both.
    """
    if not rows or relations is None:
        return rows, set()
    by_id = {int(r["id"]): r for r in rows}
    ids = list(by_id.keys())
    adj = relations.get_neighbors(ids, confirmed_only=True)

    # Collect directed confirmed `supersedes` edges within `by_id`
    sup_edges: set[tuple[int, int]] = set()
    for src_id, edges in adj.items():
        for e in edges:
            if e["relation_type"] == "supersedes" and e["direction"] == "out":
                dst_id = int(e["neighbor_id"])
                if dst_id in by_id and dst_id != src_id:
                    sup_edges.add((src_id, dst_id))

    if not sup_edges:
        return rows, set()

    superseded: set[int] = set()
    for src_id, dst_id in sup_edges:
        if (dst_id, src_id) in sup_edges:
            # Mutual cycle tie-break: higher authority, then newer updated_at, then higher id wins
            r_src, r_dst = by_id[src_id], by_id[dst_id]
            key_src = (authority_rank(r_src), str(r_src.get("updated_at") or ""), src_id)
            key_dst = (authority_rank(r_dst), str(r_dst.get("updated_at") or ""), dst_id)
            superseded.add(dst_id if key_src >= key_dst else src_id)
        else:
            superseded.add(dst_id)

    if not superseded:
        return rows, set()
    return [r for r in rows if int(r["id"]) not in superseded], superseded


def build_conflict_map(
    memory_ids: list[int],
    relations: RelationsService | None,
) -> dict[int, set[int]]:
    """Return symmetric map `memory_id -> set[conflicting_memory_id]` for confirmed `contradicts` edges."""
    if not memory_ids or relations is None:
        return {}
    adj = relations.get_neighbors(memory_ids, confirmed_only=True)
    cmap: dict[int, set[int]] = {}
    for mid, edges in adj.items():
        for e in edges:
            if e["relation_type"] == "contradicts":
                nid = int(e["neighbor_id"])
                if nid != mid:
                    cmap.setdefault(mid, set()).add(nid)
                    cmap.setdefault(nid, set()).add(mid)
    return cmap


def protect_conflict_pairs(
    selected: list[dict[str, Any]],
    candidate_pool: list[dict[str, Any]],
    active_by_id: dict[int, dict[str, Any]],
    conflict_map: dict[int, set[int]],
    limit: int,
) -> list[dict[str, Any]]:
    """Ensure confirmed `contradicts` counterparts survive MMR duplicate suppression when `limit >= 2`.

    If an item in `selected` has an active confirmed contradicting memory that was dropped by MMR
    (or lives in `active_by_id`), bring it into `selected` (appending if room, or replacing the
    lowest-priority non-guaranteed, non-conflicting tail item) so the LLM sees both sides and
    can ask the human to resolve the conflict.
    """
    if not selected or not conflict_map or limit < 2:
        return selected

    out = [dict(it) for it in selected]
    pool_by_id = {int(c["id"]): c for c in candidate_pool}
    present = {int(it["id"]) for it in out}
    protected_ids: set[int] = set()

    # Preserve order of initial selected items while checking their conflict partners
    for item in list(out):
        mid = int(item["id"])
        if mid not in present:
            continue
        partners = sorted(conflict_map.get(mid, ()))
        if not partners:
            continue
        protected_ids.add(mid)
        for pid in partners:
            if pid in present:
                protected_ids.add(pid)
                continue
            src = pool_by_id.get(pid) or active_by_id.get(pid)
            if src is None:
                continue
            cand = dict(src)
            if pid not in pool_by_id:
                cand["score"] = round(max(0.15, float(item.get("score") or 0.5) * 0.85), 4)
            cand["match_channel"] = "conflict_pair"
            cand["via_memory_id"] = mid

            if len(out) < limit:
                out.append(cand)
                present.add(pid)
                protected_ids.add(pid)
            else:
                # Find a replaceable non-guaranteed, non-protected item from the tail (never index 0)
                replace_idx = None
                for idx in range(len(out) - 1, 0, -1):
                    cand_id = int(out[idx]["id"])
                    if out[idx].get("slot_type") == "guaranteed" or cand_id in protected_ids:
                        continue
                    replace_idx = idx
                    break
                if replace_idx is not None:
                    dropped_id = int(out[replace_idx]["id"])
                    present.discard(dropped_id)
                    out[replace_idx] = cand
                    present.add(pid)
                    protected_ids.add(pid)
            # Surface at most one direct missing counterpart per seed if budget is tight
            if len(out) >= limit:
                break
    return out


def annotate_conflicts(items: list[dict[str, Any]], conflict_map: dict[int, set[int]] | None = None) -> None:
    """Merge lexical polarity contradictions with explicit graph `contradicts` edges on `items`."""
    if not items:
        return
    detect_contradictions(items)
    if not conflict_map:
        return
    present = {int(it["id"]) for it in items}
    for it in items:
        mid = int(it["id"])
        graph_hits = sorted(cid for cid in conflict_map.get(mid, ()) if cid in present and cid != mid)
        if not graph_hits:
            continue
        merged = sorted(set(int(x) for x in (it.get("contradiction_hints") or [])) | set(graph_hits))
        it["contradiction_hints"] = merged


def apply_adaptive_cutoff(
    items: list[dict[str, Any]],
    *,
    adaptive: bool = True,
    min_score: float = 0.25,
    min_ratio_to_top: float = 0.45,
    tier: str = "tier0_lexical_maxsim",
    min_cosine: float = 0.42,
) -> tuple[list[dict[str, Any]], set[int]]:
    """Dynamically prune low-relevance tail items instead of rigidly padding to `limit`.

    Dual-gate cutoff:
      1. Absolute noise floor: drops weak coincidental matches so zero-relevance queries
         inject 0 dynamic items.
      2. Relative drop-off ratio: keeps items with normalized relevance >= `min_ratio_to_top`
         (using per-channel normalized cosine/lexical scores in Tier 1 Hybrid RRF so RRF
         rank compression never distorts the cutoff).
    Guaranteed (`pinned`) slots are ALWAYS preserved; confirmed `contradicts` pairs are
    restored by `protect_conflict_pairs` right after.
    """
    if not adaptive or not items:
        return items, set()

    guaranteed = [it for it in items if it.get("slot_type") == "guaranteed"]
    dynamic = [it for it in items if it.get("slot_type") != "guaranteed"]
    if not dynamic:
        return guaranteed, set()

    is_hybrid = tier == "tier1_hybrid_rrf"
    top_score = max(float(it.get("score") or 0.0) for it in dynamic)
    if top_score <= 0.0:
        return guaranteed, {int(it["id"]) for it in dynamic}

    top_cos = max((float(it.get("cosine") or 0.0) for it in dynamic), default=0.0)
    top_lex = max((float(it.get("lexical_score") or 0.0) for it in dynamic if it.get("lexical_score") is not None), default=0.0)

    kept: list[dict[str, Any]] = list(guaranteed)
    dropped_ids: set[int] = set()

    for it in dynamic:
        sc = float(it.get("score") or 0.0)
        if is_hybrid:
            raw_cos = float(it.get("cosine") or 0.0)
            has_lex = it.get("lexical_score") is not None
            lscore = float(it.get("lexical_score") or 0.0)
            maxsim = float(it.get("clause_maxsim") or 0.0)
            lex_ok = has_lex and (lscore >= min_score if min_score > 0 else lscore > 0.0) and (maxsim >= min_score * 0.65)
            passes_abs = (raw_cos >= min_cosine) or lex_ok
            rel_cos = (raw_cos / top_cos) if top_cos > 0.0 else 0.0
            rel_lex = (lscore / top_lex) if (lex_ok and top_lex > 0.0) else 0.0
            rel_ratio = max(rel_cos, rel_lex) if (top_cos > 0.0 or top_lex > 0.0) else (sc / top_score)
            passes_rel = rel_ratio >= min_ratio_to_top
        else:
            maxsim = float(it.get("clause_maxsim") or 0.0)
            passes_abs = (sc >= min_score) and (maxsim >= min_score * 0.65)
            passes_rel = sc >= (top_score * min_ratio_to_top)

        if passes_abs and passes_rel:
            kept.append(it)
        else:
            dropped_ids.add(int(it["id"]))
    return kept, dropped_ids


def format_recall_line(
    item: dict[str, Any],
    *,
    slot_type: str = "dynamic",
    max_item_chars: int = 360,
    include_expand_hint: bool = True,
) -> str:
    """Format a single injected recall bullet with provenance, authority tier, and conflict cue."""
    mid = int(item["id"])
    prefix = "PINNED " if slot_type == "guaranteed" else ""
    auth = str(item.get("source_authority") or "agent_inferred")
    scope = str(item.get("scope") or "personal")
    kind = str(item.get("kind") or "episode")
    topic = str(item.get("topic") or "").strip()
    machine = str(item.get("machine") or "local")
    client = str(item.get("source_client") or "manual")
    topic_part = f" topic={topic}" if topic else ""
    tag = f"[{prefix}#{mid} v{item.get('version', 1)} {scope}/{kind}{topic_part} @{machine}/{client} auth={auth}]"
    hints = item.get("contradiction_hints") or []
    warn = f" [CONFLICT with={hints}]" if hints else ""
    raw_content = str(item.get("content") or "")
    item_cap = min(max_item_chars, 240) if slot_type == "guaranteed" else max_item_chars
    content = raw_content[:item_cap]
    if include_expand_hint and len(raw_content) > item_cap:
        rem = len(raw_content) - item_cap
        content = f"{content}… [+{rem} chars; call memory_get(memory_ids=[{mid}]) for full steps]"
    return f"- {tag}{warn} {content}"


def assemble_recall_packet_entries(
    guaranteed: list[dict[str, Any]],
    dynamic_results: list[dict[str, Any]],
    eligible_by_id: dict[int, dict[str, Any]],
    relations: RelationsService | None,
    *,
    include_pinned: bool,
    eff_limit: int,
    eff_chars: int,
    max_item_chars: int,
    notice: str,
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Merge guaranteed + dynamic recall items, protect conflict pairs, annotate, and budget-pack."""
    merged_raw: list[dict[str, Any]] = [
        *[{**g, "slot_type": "guaranteed"} for g in guaranteed],
        *[{**it, "slot_type": "dynamic"} for it in dynamic_results],
    ]
    dedup: list[dict[str, Any]] = []
    dedup_by_id: dict[int, dict[str, Any]] = {}
    score_keys = ("rerank_score", "cosine", "lexical_score", "raw_lexical", "clause_maxsim")
    for it in merged_raw:
        mid = int(it["id"])
        if mid in dedup_by_id:
            prev = dedup_by_id[mid]
            for sk in score_keys:
                if prev.get(sk) is None and it.get(sk) is not None:
                    prev[sk] = it[sk]
            continue
        if it["slot_type"] == "dynamic" and include_pinned and it["kind"] == "persona":
            continue
        dedup_by_id[mid] = it
        dedup.append(it)
    cmap = build_conflict_map([int(it["id"]) for it in dedup], relations)
    final_list = protect_conflict_pairs(dedup[:eff_limit], dedup, eligible_by_id, cmap, eff_limit)
    annotate_conflicts(final_list, cmap)

    lines, used_chars, kept, kept_guaranteed = [notice], len(notice), [], []
    for item in final_list[:eff_limit]:
        slot_type = str(item.get("slot_type") or "dynamic")
        raw_content = str(item.get("content") or "")
        item_cap = min(max_item_chars, 240) if slot_type == "guaranteed" else max_item_chars
        line = format_recall_line(item, slot_type=slot_type, max_item_chars=item_cap)
        if used_chars + len(line) + 1 > eff_chars:
            avail = eff_chars - used_chars - 1
            tag_overhead = len(format_recall_line(item, slot_type=slot_type, max_item_chars=0, include_expand_hint=False))
            hint_len = len(f"… [+{len(raw_content)} chars; call memory_get(memory_ids=[{int(item['id'])}]) for full steps]")
            if slot_type == "guaranteed":
                if avail - tag_overhead - hint_len >= 40:
                    item_cap = min(item_cap, avail - tag_overhead - hint_len)
                    line = format_recall_line(item, slot_type=slot_type, max_item_chars=item_cap, include_expand_hint=True)
                elif avail - tag_overhead >= 20 or not kept:
                    item_cap = min(item_cap, max(20, avail - tag_overhead))
                    line = format_recall_line(item, slot_type=slot_type, max_item_chars=item_cap, include_expand_hint=False)
                else:
                    break
            else:
                fit_cap = avail - tag_overhead - hint_len
                if fit_cap >= 60:
                    item_cap = min(item_cap, fit_cap)
                    line = format_recall_line(item, slot_type=slot_type, max_item_chars=item_cap, include_expand_hint=True)
                    if len(line) > avail:
                        continue
                else:
                    continue
        lines.append(line)
        used_chars += len(line) + 1
        entry = {
            "id": int(item["id"]), "version": item["version"], "suppressed_revision": item["suppressed_revision"],
            "scope": item["scope"], "kind": item["kind"], "topic": str(item.get("topic") or ""),
            "source_authority": item.get("source_authority", "agent_inferred"),
            "score": item.get("score"), "match_channel": item.get("match_channel"), "slot_type": slot_type,
            "rerank_score": item.get("rerank_score"),
            "cosine": item.get("cosine"),
            "lexical_score": item.get("lexical_score") if item.get("lexical_score") is not None else item.get("raw_lexical"),
            "clause_maxsim": item.get("clause_maxsim"),
            "contradiction_hints": item.get("contradiction_hints") or [],
            "content": raw_content[:item_cap],
            "full_len": len(raw_content),
            "machine": item.get("machine", "local"), "source_client": item.get("source_client", "manual"),
        }
        kept.append(entry)
        if slot_type == "guaranteed":
            kept_guaranteed.append(entry)
    return lines, kept, kept_guaranteed


__all__ = [
    "SOURCE_AUTHORITIES",
    "AUTHORITY_RANK",
    "AUTHORITY_MULTIPLIERS",
    "authority_multiplier",
    "authority_rank",
    "filter_superseded_rows",
    "build_conflict_map",
    "protect_conflict_pairs",
    "annotate_conflicts",
    "apply_adaptive_cutoff",
    "format_recall_line",
    "assemble_recall_packet_entries",
]
