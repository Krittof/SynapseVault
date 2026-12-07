"""Layer 2: Staging Inbox, Consolidation & Vector Sync HTTP routes
(/v1/inbox/*, /v1/consolidate/*, /v1/vectors/*)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.governance import active_blocked_terms
from ..core.policy import assert_content_safe
from ..core.reviews import (
    approve_all_reviews,
    decide_conflict,
    decide_review,
    list_pending_conflicts,
    list_pending_reviews,
    reject_all_conflicts,
    resolve_all_conflicts_default,
    stage_review_item,
)
from ..core.store import normalize_scope
from ..core.validators import env_scope_for_machine

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult


def handle_inbox_route(ctx: RequestContext) -> RouteResult:
    s = ctx.server
    store = s.store
    inbox = s.inbox
    tokens = s.tokens
    tok = ctx.token
    bound_machine = None if tok.role == "admin" else tok.machine
    method, path, qs = ctx.method, ctx.path, ctx.qs

    if path in ("/v1/inbox/capture", "/v1/inbox") and method == "POST":
        body = ctx.read_json()
        target_scope = normalize_scope(body.get("scope", "personal"))
        req_machine = body.get("machine")
        tokens.authorize(tok, "capture", scope=target_scope, machine=req_machine)
        assert_content_safe(str(body.get("content") or ""), blocked_terms=active_blocked_terms(store))
        saved = inbox.enqueue(
            str(body.get("content") or ""),
            scope=target_scope,
            source_client=tok.client_name if tok.role != "admin" else (body.get("source_client") or tok.client_name),
            machine=tok.machine if tok.role != "admin" else (req_machine or tok.machine),
            session_ref=str(body.get("session_ref") or ""),
            event_key=body.get("event_key"),
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
        )
        return 201, {"ok": True, "data": saved}

    if path == "/v1/inbox" and method == "GET":
        tokens.authorize(tok, "inbox_list")
        req_status = (qs.get("status") or ["pending"])[0]
        req_scope = (qs.get("scope") or [None])[0]
        if req_scope and req_scope != "*":
            tokens.authorize(tok, "inbox_list", scope=req_scope)
            scopes_arg = [req_scope]
        else:
            scopes_arg = None if "*" in tok.allowed_scopes else list(tok.allowed_scopes)
        items = inbox.list_events(
            status=None if req_status == "all" else req_status,
            scopes=scopes_arg,
            bound_machine=bound_machine,
            limit=int((qs.get("limit") or ["100"])[0]),
        )
        return 200, {"ok": True, "data": {"items": items, "count": len(items)}}

    if path == "/v1/consolidate/pull" and method == "POST":
        body = ctx.read_json()
        req_scope = body.get("scope", "personal")
        tokens.authorize(tok, "consolidate_pull", scope=str(req_scope) if (req_scope and req_scope != "*") else None)
        pack = inbox.pull(
            scope=None if req_scope == "*" else str(req_scope),
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
            inbox_limit=int(body.get("inbox_limit", 30)),
            claim=bool(body.get("claim", True)),
            exclude_staged_promotions=True,
        )
        return 200, {"ok": True, "data": pack}

    if path == "/v1/consolidate/commit" and method == "POST":
        body = ctx.read_json()
        def_scope = normalize_scope(body.get("scope", "personal"))
        tokens.authorize(tok, "consolidate_commit", scope=def_scope, machine=body.get("machine"))
        res = inbox.commit(
            body,
            default_scope=def_scope,
            actor=tok.client_name,
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
        )
        return 200, {"ok": True, "data": res}

    if path == "/v1/vectors/missing" and method in ("GET", "POST"):
        body = ctx.read_json() if method == "POST" else {
            "fingerprint": (qs.get("fingerprint") or [""])[0],
            "scope": (qs.get("scope") or [None])[0],
            "limit": int((qs.get("limit") or ["256"])[0]),
        }
        req_scope = body.get("scope")
        if req_scope and req_scope != "*":
            tokens.authorize(tok, "vectors_missing", scope=str(req_scope))
            scopes_arg = [str(req_scope)]
        else:
            tokens.authorize(tok, "vectors_missing")
            scopes_arg = None if "*" in tok.allowed_scopes else list(tok.allowed_scopes)
        items = store.list_missing_vectors(
            str(body.get("fingerprint") or ""),
            scopes=scopes_arg,
            bound_machine=bound_machine,
            limit=int(body.get("limit", 256)),
        )
        return 200, {"ok": True, "data": {"items": items, "count": len(items)}}

    if path == "/v1/vectors/upsert" and method == "POST":
        tokens.authorize(tok, "vectors_upsert")
        body = ctx.read_json()
        eff_scopes = None if (tok.role == "admin" and "*" in tok.allowed_scopes) else tok.allowed_scopes
        return 200, {"ok": True, "data": store.save_vectors_batch(body.get("items") or [], allowed_scopes=eff_scopes, bound_machine=bound_machine)}

    # --- Human Review Queue (Machine-Env Configs, Staged Promotions & Unresolved Conflicts) ---
    if path == "/v1/reviews/pending" and method == "GET":
        tokens.authorize(tok, "inbox_list")
        rkind = (qs.get("review_kind") or [None])[0]
        lim = int((qs.get("limit") or ["100"])[0])
        items = list_pending_reviews(store, allowed_scopes=tok.allowed_scopes, bound_machine=bound_machine, review_kind=rkind or None, limit=lim)
        conflicts = [] if rkind else list_pending_conflicts(store, allowed_scopes=tok.allowed_scopes, bound_machine=bound_machine, limit=lim)
        return 200, {"ok": True, "data": {"items": items, "conflicts": conflicts, "count": len(items) + len(conflicts)}}

    if path == "/v1/reviews/conflicts/resolve-defaults" and method == "POST":
        tokens.authorize(tok, "reclassify")
        body = ctx.read_json()
        res = resolve_all_conflicts_default(
            store, s.relations,
            expected_relation_ids=body.get("expected_relation_ids"),
            actor=tok.client_name,
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path == "/v1/reviews/conflicts/reject-all" and method == "POST":
        tokens.authorize(tok, "reclassify")
        body = ctx.read_json()
        res = reject_all_conflicts(
            store, s.relations,
            expected_relation_ids=body.get("expected_relation_ids"),
            actor=tok.client_name,
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path.startswith("/v1/reviews/conflicts/") and path.endswith("/decide") and method == "POST":
        tokens.authorize(tok, "reclassify")
        id_str = path[len("/v1/reviews/conflicts/") : -len("/decide")].strip("/")
        if not id_str.isdigit():
            raise ValueError("conflict relation_id must be a positive integer")
        body = ctx.read_json()
        raw_wid = body.get("winner_id")
        if raw_wid is not None and (type(raw_wid) is not int or raw_wid < 1):
            raise ValueError("winner_id must be a positive integer")
        res = decide_conflict(
            store, s.relations, int(id_str),
            decision=str(body.get("decision") or "adopt_default"),
            winner_id=raw_wid,
            actor=tok.client_name,
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path == "/v1/reviews/stage" and method == "POST":
        body = ctx.read_json()
        sugg_sc = normalize_scope(body.get("suggested_scope") or body.get("scope") or env_scope_for_machine(tok.machine))
        src_sc = normalize_scope(body.get("source_scope") or "personal")
        tokens.authorize(tok, "consolidate_commit", scope=sugg_sc, machine=body.get("machine"))
        tokens.authorize(tok, "consolidate_commit", scope=src_sc, machine=body.get("machine"))
        staged = stage_review_item(
            store, inbox,
            content=str(body.get("content") or ""),
            suggested_scope=sugg_sc,
            source_scope=src_sc,
            kind=str(body.get("kind") or "episode"),
            topic=str(body.get("topic") or ""),
            source_authority=str(body.get("source_authority") or "code_observed"),
            search_terms=body.get("search_terms") if isinstance(body.get("search_terms"), list) else [],
            machine=tok.machine if tok.role != "admin" else str(body.get("machine") or tok.machine),
            detected_signals=body.get("detected_signals") if isinstance(body.get("detected_signals"), list) else [],
            review_kind=str(body.get("review_kind") or "machine_env_candidate"),
            source_client=tok.client_name if tok.role != "admin" else str(body.get("source_client") or tok.client_name),
        )
        return 201, {"ok": True, "data": staged}

    if path == "/v1/reviews/approve-all" and method == "POST":
        tokens.authorize(tok, "reclassify")
        body = ctx.read_json()
        res = approve_all_reviews(
            store, inbox,
            expected_ids=body.get("expected_ids"),
            review_kind=str(body.get("review_kind") or "machine_env_candidate"),
            target_scope=body.get("target_scope"),
            actor=tok.client_name,
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path.startswith("/v1/reviews/") and path.endswith("/decide") and method == "POST":
        tokens.authorize(tok, "reclassify")
        id_str = path[len("/v1/reviews/") : -len("/decide")].strip("/")
        if not id_str.isdigit():
            raise ValueError("review event_id must be a positive integer")
        body = ctx.read_json()
        res = decide_review(
            store, inbox, int(id_str),
            decision=str(body.get("decision") or ""),
            actor=tok.client_name,
            content=body.get("content"),
            topic=body.get("topic"),
            kind=body.get("kind"),
            search_terms=body.get("search_terms"),
            target_scope=body.get("target_scope"),
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    return None
