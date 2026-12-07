"""Layer 1: Recall-packet assembly helper extracted from `core/retrieval.py`."""

from __future__ import annotations

import time
from typing import Any, Iterable

from .authority import assemble_recall_packet_entries, filter_superseded_rows
from .budget import MAX_BUDGET_CHARS, MAX_BUDGET_LIMIT, MIN_BUDGET_CHARS, resolve_recall_budget
from .governance import (
    is_content_eligible_for_persona,
    is_record_included,
    load_governance,
    load_persona,
)
from .rerank import select_guaranteed_slots


def build_recall_packet_impl(
    retriever: Any,
    query: str,
    *,
    scope: str | None = "personal",
    include_personal: bool = True,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
    limit: int | None = None,
    max_chars: int | None = None,
    include_pinned: bool = True,
    max_guaranteed: int | None = None,
    mmr: bool | None = None,
    mmr_lambda: float | None = None,
    adaptive: bool | None = None,
    min_score: float | None = None,
    min_ratio_to_top: float | None = None,
    as_of: float | None = None,
    include_superseded: bool = False,
    record_trace: bool = False,
    trace_client: str | None = None,
    trace_machine: str | None = None,
    trace_channel: str = "recall_packet",
    session_id: str | None = None,
    respect_auto_inject: bool = False,
) -> dict[str, Any]:
    from .retrieval import MAX_ITEM_CHARS, RECALL_NOTICE, _is_time_valid, resolve_search_scopes

    t0 = time.perf_counter()
    gov = load_governance(retriever.store)
    if retriever.store.is_paused() or (respect_auto_inject and not gov.get("auto_inject", True)):
        reason = "paused" if retriever.store.is_paused() else "auto_inject_disabled"
        return {
            "paused": True,
            "reason": reason,
            "global_revision": retriever.store.global_revision(),
            "trace_id": None,
            "pinned_system": "",
            "dynamic_packet": "",
            "guaranteed_items": [],
            "items": [],
        }
    target_scopes, project_boost_scope = resolve_search_scopes(
        scope,
        include_personal=include_personal,
        allowed_scopes=allowed_scopes,
        current_machine=trace_machine or "local",
    )
    if target_scopes is not None and not target_scopes:
        return {
            "paused": False,
            "tier": "tier0_lexical_maxsim",
            "degraded": False,
            "reason": "no_allowed_scopes",
            "mmr_applied": False,
            "adaptive_dropped": 0,
            "trace_id": None,
            "global_revision": retriever.store.global_revision(),
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "pinned_system": "",
            "dynamic_packet": "",
            "guaranteed_items": [],
            "items": [],
        }

    persona_state = load_persona(retriever.store)
    budget = resolve_recall_budget(
        gov,
        source_client=trace_client,
        overrides={
            "limit": limit,
            "max_chars": max_chars,
            "max_guaranteed": max_guaranteed,
            "mmr": mmr,
            "mmr_lambda": mmr_lambda,
            "adaptive": adaptive,
            "min_score": min_score,
            "min_ratio_to_top": min_ratio_to_top,
        },
    )
    eff_limit = max(1, min(int(budget["limit"]), MAX_BUDGET_LIMIT))
    eff_chars = max(MIN_BUDGET_CHARS, min(int(budget["max_chars"]), MAX_BUDGET_CHARS))
    eff_guaranteed = int(budget["max_guaranteed"])
    eff_mmr = bool(budget["mmr"])
    eff_lambda = float(budget["mmr_lambda"])
    eff_adaptive = bool(budget["adaptive"])
    eff_min_s = float(budget["min_score"])
    eff_min_r = float(budget["min_ratio_to_top"])
    eval_epoch = float(as_of) if as_of is not None else time.time()

    # Single filtered DB scan shared between pinned/guaranteed selection and dynamic search.
    raw_rows = retriever.store.list_memories(
        scope=None,
        scopes=target_scopes,
        bound_machine=bound_machine,
        include_suppressed=False,
        include_forgotten=False,
    )
    eligible_rows = [
        r
        for r in raw_rows
        if is_record_included(
            gov,
            source_client=r.get("source_client"),
            machine=r.get("machine"),
            scope=r.get("scope"),
            topic=r.get("topic"),
        )
        and is_content_eligible_for_persona(r["content"], persona_state)
        and _is_time_valid(r, eval_epoch)
    ]
    superseded_ids: set[int] = set()
    if not include_superseded and eligible_rows:
        eligible_rows, superseded_ids = filter_superseded_rows(eligible_rows, retriever.relations)
    eligible_by_id = {int(r["id"]): r for r in eligible_rows}

    pinned_lines: list[str] = []
    guaranteed: list[dict[str, Any]] = []
    if include_pinned:
        for k in ("persona", "user_profile"):
            for row in [r for r in eligible_rows if r["kind"] == k][:10]:
                pinned_lines.append(f"[#{row['id']} v{row['version']} {row['kind']}] {row['content'][:240]}")
        guaranteed = select_guaranteed_slots(
            eligible_rows,
            project_scope=project_boost_scope,
            max_guaranteed=eff_guaranteed,
            include_persona_fallback=False,
        )

    search_res = retriever.search(
        query,
        scope=scope,
        include_personal=include_personal,
        allowed_scopes=allowed_scopes,
        bound_machine=bound_machine,
        limit=eff_limit,
        skip_small_talk=True,
        mmr=eff_mmr,
        mmr_lambda=eff_lambda,
        adaptive=eff_adaptive,
        min_score=eff_min_s,
        min_ratio_to_top=eff_min_r,
        as_of=as_of,
        include_superseded=include_superseded,
        record_trace=False,
        trace_machine=trace_machine,
        _prefetched_rows=(eligible_rows, superseded_ids),
    )

    from .continuity import claim_turn1_handoff_session, preview_turn1_handoff

    base_results = list(search_res["results"])
    handoff_id, dyn_results = preview_turn1_handoff(
        retriever.store,
        eligible_by_id,
        base_results,
        project_scope=project_boost_scope,
        query=query,
        session_id=session_id,
        now_ts=eval_epoch,
    )
    lines, kept, kept_guaranteed = assemble_recall_packet_entries(
        guaranteed,
        dyn_results,
        eligible_by_id,
        retriever.relations,
        include_pinned=include_pinned,
        eff_limit=eff_limit,
        eff_chars=eff_chars,
        max_item_chars=MAX_ITEM_CHARS,
        notice=RECALL_NOTICE,
    )
    if handoff_id is not None and any(int(it.get("id") or 0) == handoff_id for it in kept):
        if not claim_turn1_handoff_session(retriever.store, session_id, project_boost_scope):
            lines, kept, kept_guaranteed = assemble_recall_packet_entries(
                guaranteed,
                base_results,
                eligible_by_id,
                retriever.relations,
                include_pinned=include_pinned,
                eff_limit=eff_limit,
                eff_chars=eff_chars,
                max_item_chars=MAX_ITEM_CHARS,
                notice=RECALL_NOTICE,
            )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    trace_id = retriever._maybe_record_trace(
        enabled=record_trace,
        query=query,
        scope=scope,
        channel=trace_channel,
        client=trace_client,
        machine=trace_machine,
        tier=search_res["tier"],
        degraded=search_res["degraded"],
        reason=search_res["reason"],
        mmr_applied=search_res.get("mmr_applied", False),
        guaranteed_count=len(kept_guaranteed),
        items=kept,
        global_revision=search_res["global_revision"],
        elapsed_ms=elapsed_ms,
    )
    return {
        "paused": False,
        "tier": search_res["tier"],
        "degraded": search_res["degraded"],
        "reason": search_res["reason"],
        "mmr_applied": search_res.get("mmr_applied", False),
        "adaptive_dropped": int(search_res.get("adaptive_dropped", 0)),
        "trace_id": trace_id,
        "budget": budget,
        "global_revision": search_res["global_revision"],
        "elapsed_ms": elapsed_ms,
        "pinned_system": "\n".join(pinned_lines),
        "dynamic_packet": f"<memory-recall>\n{chr(10).join(lines)}\n</memory-recall>" if kept else "",
        "guaranteed_items": kept_guaranteed,
        "items": kept,
    }
