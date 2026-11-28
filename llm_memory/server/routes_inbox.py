"""Layer 2: Staging Inbox, Consolidation & Vector Sync HTTP routes
(/v1/inbox/*, /v1/consolidate/*, /v1/vectors/*)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.governance import active_blocked_terms
from ..core.policy import assert_content_safe
from ..core.store import normalize_scope

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult


def handle_inbox_route(ctx: RequestContext) -> RouteResult:
    s = ctx.server
    store = s.store
    inbox = s.inbox
    tokens = s.tokens
    tok = ctx.token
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
            source_client=body.get("source_client") or tok.client_name,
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
            inbox_limit=int(body.get("inbox_limit", 30)),
            claim=bool(body.get("claim", True)),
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
            bound_machine=tok.machine if tok.role != "admin" else None,
        )
        return 200, {"ok": True, "data": res}

    if path == "/v1/vectors/missing" and method in ("GET", "POST"):
        body = ctx.read_json() if method == "POST" else {
            "fingerprint": (qs.get("fingerprint") or [""])[0],
            "scope": (qs.get("scope") or [None])[0],
            "limit": int((qs.get("limit") or ["256"])[0]),
        }
        req_scope = body.get("scope")
        tokens.authorize(tok, "vectors_missing", scope=req_scope if req_scope else None)
        items = store.list_missing_vectors(
            str(body.get("fingerprint") or ""),
            scope=req_scope,
            scopes=None if "*" in tok.allowed_scopes else tok.allowed_scopes,
            limit=int(body.get("limit", 256)),
        )
        return 200, {"ok": True, "data": {"items": items, "count": len(items)}}

    if path == "/v1/vectors/upsert" and method == "POST":
        tokens.authorize(tok, "vectors_upsert")
        body = ctx.read_json()
        return 200, {"ok": True, "data": store.save_vectors_batch(body.get("items") or [])}

    return None
