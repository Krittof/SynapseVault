"""Layer 1: Human-in-the-loop Review Queue for Machine-Env Configs & Staged Promotions.

Handles:
  - Staging machine-bound network/path/resource candidates (`env:<machine>`) and
    `confirm`-mode promotions isolated via reserved metadata (`requires_human_confirm=True`).
  - SQLite JSON1 queries & fast aggregate counts (`count_pending_reviews`) without body bloat.
  - One-by-one human decisions (`approve_env`, `keep_project`, `promote_personal`, `discard`)
    with atomic claim guards, RBAC 403 enforcement, and suppressed-row restoration on re-approve.
  - One-click Approve All (`approve_all_reviews`) bound to `expected_ids` and logged to
    `batch_audit_log` (`action="approve_env_reviews"`) for 1-click atomic rollback.
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any, Iterable

from .batch_ops import record_external_batch
from .conflict_reviews import (
    CONFLICT_DECISIONS,
    count_pending_conflicts,
    decide_conflict,
    list_pending_conflicts,
    reject_all_conflicts,
    resolve_all_conflicts_default,
)
from .governance import active_blocked_terms
from .inbox import InboxService
from .policy import assert_content_safe
from .store import (
    ConflictError,
    MemoryStore,
    NotFoundError,
    validate_content,
    validate_kind,
    validate_label,
    validate_search_terms,
    validate_source_authority,
)
from .validators import ScopeForbiddenError, build_scope_filter_sql, env_scope_for_machine, normalize_scope, scope_matches_patterns

REVIEW_DECISIONS = ("approve_env", "keep_project", "promote_personal", "discard")
REVIEW_KINDS = ("machine_env_candidate", "staged_promotion")

_JSON_CONFIRM_SQL = "(CASE WHEN json_valid(metadata) THEN COALESCE(json_extract(metadata, '$.requires_human_confirm'), 0) ELSE 0 END) = 1"


def _scope_permitted(scope: str, allowed_scopes: Iterable[str] | None, *, bound_machine: str | None = None) -> bool:
    return scope_matches_patterns(scope, allowed_scopes, bound_machine=bound_machine)


def _format_review_row(row: dict[str, Any]) -> dict[str, Any]:
    meta = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    rkind = str(meta.get("review_kind") or ("staged_promotion" if meta.get("promoted_from") else "machine_env_candidate"))
    machine = str(row.get("machine") or "local")
    raw_sugg = meta.get("suggested_scope") or row.get("scope") or env_scope_for_machine(machine)
    suggested = normalize_scope(raw_sugg)
    source_sc = normalize_scope(meta.get("source_scope") or meta.get("promoted_from") or "personal")
    signals = meta.get("detected_signals") if isinstance(meta.get("detected_signals"), list) else []
    return {
        "id": int(row["id"]),
        "review_kind": rkind,
        "status": str(row.get("status") or "pending"),
        "content": str(row.get("content") or ""),
        "scope": str(row.get("scope") or suggested),
        "suggested_scope": suggested,
        "source_scope": source_sc,
        "kind": str(meta.get("suggested_kind") or "episode"),
        "topic": str(meta.get("topic") or ""),
        "source_authority": str(meta.get("source_authority") or "code_observed"),
        "search_terms": list(meta.get("search_terms") or []),
        "detected_signals": signals,
        "source_client": str(row.get("source_client") or "llm-auto-curator"),
        "machine": machine,
        "created_at": str(row.get("created_at") or ""),
    }


def stage_review_item(
    store: MemoryStore,
    inbox: InboxService,
    *,
    content: str,
    suggested_scope: str,
    source_scope: str = "personal",
    kind: str = "episode",
    topic: str = "",
    source_authority: str = "code_observed",
    search_terms: list[str] | None = None,
    machine: str = "local",
    detected_signals: list[dict[str, str]] | None = None,
    review_kind: str = "machine_env_candidate",
    source_client: str = "llm-auto-curator",
) -> dict[str, Any]:
    """Enqueue a staged review item isolated from auto-curation via reserved metadata."""
    if review_kind not in REVIEW_KINDS:
        raise ValueError(f"review_kind must be one of {REVIEW_KINDS}")
    clean_content = validate_content(content)
    clean_terms = validate_search_terms(search_terms)
    clean_topic = validate_label(topic, "topic", allow_empty=True)[:80]
    assert_content_safe(clean_content, clean_terms, blocked_terms=active_blocked_terms(store), topic=clean_topic)
    sugg_sc = normalize_scope(suggested_scope)
    src_sc = normalize_scope(source_scope)
    clean_kind = validate_kind(kind)
    if clean_kind == "persona":
        clean_kind = "episode"
    clean_auth = validate_source_authority(source_authority)
    ev = inbox.enqueue(
        clean_content,
        scope=sugg_sc,
        source_client=source_client,
        machine=machine or "local",
        session_ref=f"review:{review_kind}:{src_sc}"[:120],
        metadata={
            "requires_human_confirm": True,
            "review_kind": review_kind,
            "suggested_scope": sugg_sc,
            "source_scope": src_sc,
            "promoted_from": src_sc,
            "suggested_kind": clean_kind,
            "topic": clean_topic,
            "source_authority": clean_auth,
            "search_terms": clean_terms,
            "detected_signals": list(detected_signals or [])[:8],
        },
        _allow_reserved_metadata=True,
    )
    return _format_review_row(ev)


def list_pending_reviews(
    store: MemoryStore,
    *,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
    review_kind: str | None = None,
    expected_ids: list[int] | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """List pending human-review items using safe SQLite JSON1 CASE guards before LIMIT."""
    lim = max(1, min(int(limit), 500))
    if review_kind is not None and review_kind not in REVIEW_KINDS:
        raise ValueError(f"review_kind must be one of {REVIEW_KINDS}")
    clauses = ["status='pending'", _JSON_CONFIRM_SQL]
    params: list[Any] = []
    rk_expr = (
        "(CASE WHEN json_valid(metadata) THEN COALESCE("
        "json_extract(metadata, '$.review_kind'), "
        "CASE WHEN json_extract(metadata, '$.promoted_from') IS NOT NULL THEN 'staged_promotion' ELSE 'machine_env_candidate' END"
        ") ELSE 'machine_env_candidate' END)"
    )
    if review_kind is not None:
        clauses.append(f"{rk_expr} = ?")
        params.append(review_kind)
    if expected_ids is not None:
        if not isinstance(expected_ids, list) or not all(type(x) is int and x > 0 for x in expected_ids):
            raise ValueError("expected_ids must be a list of positive integers")
        if not expected_ids:
            return []
        clauses.append(f"id IN ({','.join('?' for _ in expected_ids)})")
        params.extend(expected_ids)
    if allowed_scopes is not None or bound_machine is not None:
        sc_sql = build_scope_filter_sql(allowed_scopes, bound_machine=bound_machine)
        if sc_sql is not None:
            if sc_sql[0] == "1=0":
                return []
            clauses.append(sc_sql[0])
            params.extend(sc_sql[1])
    params.append(lim)
    with store.db.read() as conn:
        rows = conn.execute(
            f"SELECT * FROM inbox_events WHERE {' AND '.join(clauses)} ORDER BY id ASC LIMIT ?",
            params,
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        try:
            item["metadata"] = json.loads(item["metadata"] or "{}")
        except json.JSONDecodeError:
            item["metadata"] = {}
        formatted = _format_review_row(item)
        if not _scope_permitted(formatted["suggested_scope"], allowed_scopes, bound_machine=bound_machine):
            continue
        out.append(formatted)
    return out


def count_pending_reviews(
    store: MemoryStore, *, allowed_scopes: Iterable[str] | None = None, bound_machine: str | None = None
) -> dict[str, int]:
    """Fast SQL aggregate count of pending human reviews without loading content payloads."""
    clauses = ["status='pending'", _JSON_CONFIRM_SQL]
    params: list[Any] = []
    if allowed_scopes is not None or bound_machine is not None:
        sc_sql = build_scope_filter_sql(allowed_scopes, bound_machine=bound_machine)
        if sc_sql is not None:
            if sc_sql[0] == "1=0":
                return {"total": 0, "machine_env_candidate": 0, "staged_promotion": 0, "conflicts": 0}
            clauses.append(sc_sql[0])
            params.extend(sc_sql[1])
    with store.db.read() as conn:
        rows = conn.execute(
            f"""
            SELECT CASE WHEN json_valid(metadata) THEN COALESCE(
                json_extract(metadata, '$.review_kind'),
                CASE WHEN json_extract(metadata, '$.promoted_from') IS NOT NULL
                     THEN 'staged_promotion' ELSE 'machine_env_candidate' END
            ) ELSE 'machine_env_candidate' END AS rkind, COUNT(*) AS cnt
            FROM inbox_events
            WHERE {' AND '.join(clauses)}
            GROUP BY rkind
            """,
            params,
        ).fetchall()
    env_cnt = promo_cnt = 0
    for r in rows:
        rk, c = str(r["rkind"] or ""), int(r["cnt"] or 0)
        if rk == "staged_promotion":
            promo_cnt += c
        else:
            env_cnt += c
    conflict_cnt = count_pending_conflicts(store, allowed_scopes=allowed_scopes, bound_machine=bound_machine)
    return {
        "total": env_cnt + promo_cnt + conflict_cnt,
        "machine_env_candidate": env_cnt,
        "staged_promotion": promo_cnt,
        "conflicts": conflict_cnt,
    }


def _resolve_decision_target(item: dict[str, Any], decision: str, target_scope: str | None) -> tuple[str, str]:
    if decision == "approve_env":
        if target_scope and str(target_scope).strip():
            dest = normalize_scope(target_scope)
            if not dest.startswith("env:"):
                raise ValueError("approve_env target_scope must start with 'env:'")
        else:
            sugg = normalize_scope(item["suggested_scope"])
            dest = sugg if sugg.startswith("env:") else env_scope_for_machine(item["machine"])
        return dest, "human_verified"
    if decision == "keep_project":
        raw_dest = target_scope if (target_scope and str(target_scope).strip()) else item["source_scope"]
        dest = normalize_scope(raw_dest)
        if dest == "personal" or dest.startswith("env:"):
            raise ValueError("keep_project target_scope must be a project scope (not 'personal' or 'env:*')")
        return dest, item["source_authority"]
    if decision == "promote_personal":
        return "personal", "human_verified"
    raise ValueError(f"Unsupported commit decision: {decision}")


def decide_review(
    store: MemoryStore,
    inbox: InboxService,
    event_id: int,
    *,
    decision: str,
    actor: str = "admin",
    content: str | None = None,
    topic: str | None = None,
    kind: str | None = None,
    search_terms: Any = None,
    target_scope: str | None = None,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """Atomically resolve one pending review item (`approve_env` | `keep_project` | `promote_personal` | `discard`)."""
    if type(event_id) is not int or event_id < 1:
        raise ValueError("event_id must be a positive integer")
    dec = str(decision or "").strip().lower()
    if dec not in REVIEW_DECISIONS:
        raise ValueError(f"decision must be one of {REVIEW_DECISIONS}")

    with store.db.read() as conn:
        row = conn.execute("SELECT * FROM inbox_events WHERE id=?", (event_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Review event #{event_id} not found")
    raw = dict(row)
    try:
        raw["metadata"] = json.loads(raw["metadata"] or "{}")
    except json.JSONDecodeError:
        raw["metadata"] = {}
    if not raw["metadata"].get("requires_human_confirm"):
        raise ValueError(f"Inbox event #{event_id} is not a staged review item")
    if raw["status"] != "pending":
        raise ConflictError(f"Review event #{event_id} is already '{raw['status']}'")
    item = _format_review_row(raw)
    if not (
        _scope_permitted(item["scope"], allowed_scopes, bound_machine=bound_machine)
        and _scope_permitted(item["suggested_scope"], allowed_scopes, bound_machine=bound_machine)
    ):
        raise ScopeForbiddenError(f"Scope '{item['scope']}' is not permitted for this token")

    claim_tok, claimed = inbox.claim_events([event_id])
    if event_id not in claimed:
        raise ConflictError(f"Review event #{event_id} was already claimed or decided concurrently")

    try:
        if dec == "discard":
            inbox.mark_events([event_id], "skipped", claim_token=claim_tok)
            return {"event_id": event_id, "decision": "discard", "status": "skipped", "memory": None}

        dest_scope, dest_auth = _resolve_decision_target(item, dec, target_scope)
        if not _scope_permitted(dest_scope, allowed_scopes, bound_machine=bound_machine):
            raise ScopeForbiddenError(f"Target scope '{dest_scope}' is not permitted for this token")

        eff_content = validate_content(content if content is not None else item["content"])
        eff_kind = validate_kind(kind) if (kind is not None and str(kind).strip()) else validate_kind(item["kind"])
        if eff_kind == "persona":
            eff_kind = "episode"
        eff_topic = validate_label(topic if topic is not None else item["topic"], "topic", allow_empty=True)[:80]
        eff_terms = validate_search_terms(search_terms if search_terms is not None else item["search_terms"])
        assert_content_safe(eff_content, eff_terms, blocked_terms=active_blocked_terms(store), topic=eff_topic)

        created = store.add_memory(
            eff_content,
            kind=eff_kind,
            scope=dest_scope,
            search_terms=eff_terms,
            topic=eff_topic,
            source_client=actor,
            machine=item["machine"],
            session_ref=f"review:{dec}:#{event_id}"[:128],
            pinned=False,
            source_authority=dest_auth,
            restore_if_suppressed=True,
            actor=actor,
        )
        inbox.mark_events([event_id], "consolidated", claim_token=claim_tok)
        return {
            "event_id": event_id,
            "decision": dec,
            "target_scope": dest_scope,
            "status": "consolidated",
            "memory": created,
        }
    except Exception:
        try:
            inbox.mark_events([event_id], "pending", claim_token=claim_tok)
        except Exception:
            pass
        raise


def approve_all_reviews(
    store: MemoryStore,
    inbox: InboxService,
    *,
    expected_ids: list[int] | None = None,
    review_kind: str = "machine_env_candidate",
    target_scope: str | None = None,
    actor: str = "admin",
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """One-click approve pending reviews into each item's `env:<machine>` (or `personal`) with batch rollback."""
    if review_kind not in REVIEW_KINDS:
        raise ValueError(f"review_kind must be one of {REVIEW_KINDS}")
    pending = list_pending_reviews(
        store, allowed_scopes=allowed_scopes, bound_machine=bound_machine, review_kind=review_kind,
        expected_ids=expected_ids, limit=500,
    )

    decision = "approve_env" if review_kind == "machine_env_candidate" else "promote_personal"
    created_ids: list[int] = []
    before_snaps: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for item in pending:
        try:
            res = decide_review(
                store, inbox, item["id"],
                decision=decision, actor=actor, target_scope=target_scope,
                allowed_scopes=allowed_scopes, bound_machine=bound_machine,
            )
            mem = res.get("memory")
            if mem and mem.get("id"):
                mid = int(mem["id"])
                if not mem.get("deduplicated") or mem.get("restored_from_suppressed"):
                    created_ids.append(mid)
                before_snaps.append({"inbox_id": item["id"], "memory_id": mid, "target_scope": res["target_scope"]})
        except Exception as exc:
            errors.append({"event_id": item["id"], "error": str(exc)})

    batch_id: str | None = None
    if before_snaps:
        batch_id = f"envrev-{int(time.time())}-{secrets.token_hex(4)}"
        record_external_batch(
            store,
            batch_id=batch_id,
            action="approve_env_reviews",
            actor=actor,
            after_ids=created_ids,
            filter_dict={"review_kind": review_kind, "expected_ids": expected_ids},
            params={"decision": decision, "target_scope": target_scope},
            before_state=before_snaps,
        )
    return {
        "batch_id": batch_id,
        "review_kind": review_kind,
        "decision": decision,
        "approved": len(before_snaps),
        "created_ids": created_ids,
        "errors": errors,
        "global_revision": store.global_revision(),
    }


def stage_curated_batch_candidates(
    store: MemoryStore,
    inbox: InboxService,
    *,
    current_scope: str,
    batch_machine: str,
    staged_promotions: list[dict[str, Any]],
    machine_env_candidates: list[dict[str, Any]],
) -> tuple[int, int]:
    """Stage promoted & machine-env candidates from one curated batch; returns (staged_promos, staged_env)."""
    cnt_promo = cnt_env = 0
    for sp in staged_promotions:
        try:
            stage_review_item(
                store, inbox, content=sp["content"], suggested_scope="personal",
                source_scope=sp.get("promoted_from", current_scope), kind=sp["kind"], topic=sp["topic"],
                source_authority=sp["source_authority"], search_terms=sp.get("search_terms") or [],
                machine=batch_machine, review_kind="staged_promotion",
            )
            cnt_promo += 1
        except Exception:
            pass
    for ec in machine_env_candidates:
        try:
            stage_review_item(
                store, inbox, content=ec["content"], suggested_scope=ec["suggested_scope"],
                source_scope=ec.get("source_scope", current_scope), kind=ec["kind"], topic=ec["topic"],
                source_authority=ec["source_authority"], search_terms=ec.get("search_terms") or [],
                machine=ec.get("machine") or batch_machine, detected_signals=ec.get("detected_signals") or [],
                review_kind="machine_env_candidate",
            )
            cnt_env += 1
        except Exception:
            pass
    return cnt_promo, cnt_env


__all__ = [
    "REVIEW_DECISIONS",
    "REVIEW_KINDS",
    "CONFLICT_DECISIONS",
    "stage_review_item",
    "stage_curated_batch_candidates",
    "list_pending_reviews",
    "list_pending_conflicts",
    "count_pending_reviews",
    "decide_review",
    "decide_conflict",
    "approve_all_reviews",
    "reject_all_conflicts",
    "resolve_all_conflicts_default",
]
