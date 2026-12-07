"""Layer 2: Reflection Hygiene & Rolling Handoff HTTP Routes (/v1/reflect/*, /v1/handoff)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.continuity import record_handoff
from ..core.reflect_apply import apply_reflection_plan
from ..core.reflect_candidates import scan_reflection_candidates

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult


def handle_reflect_route(ctx: "RequestContext") -> "RouteResult | None":
    s, store, tokens, tok = ctx.server, ctx.server.store, ctx.server.tokens, ctx.token
    path, method = ctx.path, ctx.method
    bound_machine = None if tok.role == "admin" else tok.machine
    eff_scopes = None if (tok.role == "admin" and "*" in tok.allowed_scopes) else tok.allowed_scopes

    if path == "/v1/reflect/preview" and method == "POST":
        body = ctx.read_json()
        req_scope = str(body.get("scope") or "").strip() or None
        tokens.authorize(tok, "inbox_list", scope=req_scope if (req_scope and req_scope != "*") else None)
        raw_days = body.get("stale_days", 30)
        if isinstance(raw_days, bool) or not isinstance(raw_days, int) or raw_days < 1:
            raise ValueError("stale_days must be a positive integer")
        res = scan_reflection_candidates(
            store,
            s.relations,
            scope=req_scope,
            allowed_scopes=eff_scopes,
            bound_machine=bound_machine,
            stale_days=raw_days,
        )
        return 200, {"ok": True, "data": res}

    if path == "/v1/reflect/apply" and method == "POST":
        tokens.authorize(tok, "reclassify")
        body = ctx.read_json()
        res = apply_reflection_plan(
            store,
            s.relations,
            duplicate_merges=body.get("duplicate_merges"),
            conflict_pairs=body.get("conflict_pairs"),
            stale_transient_ids=body.get("stale_transient_ids"),
            actor=tok.client_name,
            allowed_scopes=eff_scopes,
            bound_machine=bound_machine,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path == "/v1/handoff" and method == "POST":
        body = ctx.read_json()
        req_scope = str(body.get("scope") or "").strip()
        if not req_scope:
            raise ValueError("scope (project:<slug>) is required")
        tokens.authorize(tok, "capture", scope=req_scope)
        content = str(body.get("content") or "").strip()
        if not content:
            raise ValueError("content is required")
        res = record_handoff(
            store,
            s.relations,
            scope=req_scope,
            content=content,
            actor="admin" if tok.role == "admin" else tok.client_name,
            source_client=tok.client_name,
            machine=tok.machine,
            search_terms=body.get("search_terms") if isinstance(body.get("search_terms"), list) else None,
            is_human_verified=(tok.role == "admin"),
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    return None


__all__ = ["handle_reflect_route"]
