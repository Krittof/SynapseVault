"""Layer 2: Core domain HTTP routes (/v1/status, /v1/search, /v1/recall-packet,
/v1/memories/*, /v1/topics/*, /v1/relations/*, /v1/graph, /api/visualize/3d)."""

from __future__ import annotations

import urllib.parse
from typing import Any, TYPE_CHECKING

from .. import __version__
from ..core.governance import active_blocked_terms
from ..core.policy import assert_content_safe
from ..core.store import NotFoundError, normalize_scope

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult


def handle_core_route(ctx: RequestContext) -> RouteResult:
    s = ctx.server
    store = s.store
    relations = s.relations
    tokens = s.tokens
    retriever = s.retriever
    tok = ctx.token
    bound_machine = None if tok.role == "admin" else tok.machine
    method, path, qs = ctx.method, ctx.path, ctx.qs

    if path == "/v1/status" and method == "GET":
        tokens.authorize(tok, "status")
        from pathlib import Path
        import sys
        from ..core.reviews import count_pending_reviews
        from .daemon import rss_mb

        info = store.meta()
        info["version"] = __version__
        info["rss_mb"] = rss_mb()
        info["token_id"] = tok.token_id
        info["token_role"] = tok.role
        info["token_client"] = tok.client_name
        info["token_machine"] = tok.machine
        info["allowed_scopes"] = list(tok.allowed_scopes)
        info["embedding"] = s.public_embed_config()
        info["pending_reviews"] = count_pending_reviews(store, allowed_scopes=tok.allowed_scopes, bound_machine=bound_machine)
        if tok.role == "admin":
            info["runtime"] = {
                "python_exe": sys.executable,
                "repo_root": str(Path(__file__).resolve().parent.parent.parent),
            }
            info["update"] = s.updater.summary()
        return 200, {"ok": True, "data": info}

    if path == "/v1/search" and method == "POST":
        body = ctx.read_json()
        req_scope = body.get("scope", "personal")
        tokens.authorize(tok, "search", scope=str(req_scope) if (req_scope and req_scope != "*") else None)
        res = retriever.search(
            str(body.get("query") or ""),
            scope=req_scope,
            include_personal=bool(body.get("include_personal", True)),
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
            limit=int(body.get("limit", 5)),
            kind=body.get("kind"),
            machine=body.get("machine") if tok.role == "admin" else None,
            source_client=body.get("source_client"),
            expand_relations=bool(body.get("expand_relations", True)),
            skip_small_talk=bool(body.get("skip_small_talk", False)),
            respect_pause=bool(body.get("respect_pause", False)),
            mmr=bool(body.get("mmr", True)),
            mmr_lambda=float(body.get("mmr_lambda", 0.72)),
            as_of=float(body["as_of"]) if body.get("as_of") is not None else None,
            include_superseded=bool(body.get("include_superseded", False)),
            adaptive=bool(body.get("adaptive", False)),
            min_score=float(body.get("min_score", 0.25)),
            min_ratio_to_top=float(body.get("min_ratio_to_top", 0.45)),
            record_trace=bool(body.get("record_trace", True)),
            trace_client=tok.client_name,
            trace_machine=tok.machine,
            trace_channel=str(body.get("trace_channel") or "search"),
        )
        return 200, {"ok": True, "data": res}

    if path == "/v1/recall-packet" and method == "POST":
        body = ctx.read_json()
        req_scope = body.get("scope", "personal")
        tokens.authorize(tok, "recall_packet", scope=str(req_scope) if (req_scope and req_scope != "*") else None)
        res = retriever.build_recall_packet(
            str(body.get("query") or ""),
            scope=req_scope,
            include_personal=bool(body.get("include_personal", True)),
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
            limit=int(body["limit"]) if body.get("limit") is not None else None,
            max_chars=int(body["max_chars"]) if body.get("max_chars") is not None else None,
            include_pinned=bool(body.get("include_pinned", True)),
            max_guaranteed=int(body["max_guaranteed"]) if body.get("max_guaranteed") is not None else None,
            mmr=bool(body["mmr"]) if "mmr" in body and body["mmr"] is not None else None,
            mmr_lambda=float(body["mmr_lambda"]) if body.get("mmr_lambda") is not None else None,
            adaptive=bool(body["adaptive"]) if "adaptive" in body and body["adaptive"] is not None else None,
            min_score=float(body["min_score"]) if body.get("min_score") is not None else None,
            min_ratio_to_top=float(body["min_ratio_to_top"]) if body.get("min_ratio_to_top") is not None else None,
            as_of=float(body["as_of"]) if body.get("as_of") is not None else None,
            include_superseded=bool(body.get("include_superseded", False)),
            record_trace=bool(body.get("record_trace", True)),
            trace_client=tok.client_name,
            trace_machine=tok.machine,
            trace_channel=str(body.get("trace_channel") or "recall_packet"),
            session_id=str(body.get("session_id") or "").strip() or None,
            respect_auto_inject=str(body.get("trace_channel") or "").startswith("hook_inject"),
        )
        return 200, {"ok": True, "data": res}

    if path == "/v1/progressive/index" and method == "POST":
        body = ctx.read_json()
        req_scope = body.get("scope", "personal")
        tokens.authorize(tok, "search", scope=str(req_scope) if (req_scope and req_scope != "*") else None)
        res = s.progressive.search_index(
            str(body.get("query") or ""),
            scope=req_scope,
            include_personal=bool(body.get("include_personal", True)),
            allowed_scopes=tok.allowed_scopes,
            bound_machine=bound_machine,
            limit=int(body.get("limit", 10)),
            kind=body.get("kind"),
            mmr=bool(body.get("mmr", True)),
            mmr_lambda=float(body.get("mmr_lambda", 0.72)),
            as_of=float(body["as_of"]) if body.get("as_of") is not None else None,
            include_superseded=bool(body.get("include_superseded", False)),
            trace_client=tok.client_name,
            trace_machine=tok.machine,
        )
        return 200, {"ok": True, "data": res}

    if path.startswith("/v1/progressive/timeline/") and method == "GET":
        tokens.authorize(tok, "get")
        mid_str = path[len("/v1/progressive/timeline/") :].strip("/")
        if not mid_str.isdigit():
            raise ValueError("memory_id must be an integer")
        win = int((qs.get("window") or ["3"])[0])
        return 200, {"ok": True, "data": s.progressive.get_timeline(int(mid_str), window=win, allowed_scopes=tok.allowed_scopes, bound_machine=bound_machine)}

    if path == "/v1/progressive/details" and method == "POST":
        tokens.authorize(tok, "get")
        body = ctx.read_json()
        raw_ids = body.get("memory_ids")
        if not isinstance(raw_ids, list) or not raw_ids:
            raise ValueError("memory_ids must be a non-empty list of integers")
        return 200, {
            "ok": True,
            "data": s.progressive.get_details(
                raw_ids,
                include_revisions=bool(body.get("include_revisions", False)),
                allowed_scopes=tok.allowed_scopes,
                bound_machine=bound_machine,
            ),
        }

    if path == "/v1/traces" and method == "GET":
        req_scope = (qs.get("scope") or [None])[0]
        tokens.authorize(tok, "traces", scope=req_scope if (req_scope and req_scope != "*") else None)
        mem_id_raw = (qs.get("memory_id") or [None])[0]
        eff_allowed = None if (tok.role == "admin" and "*" in tok.allowed_scopes) else tok.allowed_scopes
        traces = s.traces.list_traces(
            limit=int((qs.get("limit") or ["50"])[0]),
            source_client=(qs.get("client") or [None])[0],
            scope=req_scope,
            allowed_scopes=eff_allowed,
            bound_machine=bound_machine,
            channel=(qs.get("channel") or [None])[0],
            memory_id=int(mem_id_raw) if (mem_id_raw and mem_id_raw.isdigit()) else None,
        )
        return 200, {"ok": True, "data": {"traces": traces, "count": len(traces), "stats": s.traces.stats(allowed_scopes=eff_allowed, bound_machine=bound_machine)}}

    if path.startswith("/v1/traces/") and method == "GET":
        tokens.authorize(tok, "traces")
        tid = path[len("/v1/traces/") :].strip("/")
        trace = s.traces.get_trace(tid)
        if trace is None:
            raise NotFoundError(f"Recall trace '{tid}' not found")
        if tok.role != "admin":
            tr_sc = str(trace.get("scope") or "")
            if not tr_sc or tr_sc == "*":
                if "*" not in tok.allowed_scopes:
                    from ..core.auth import AuthError

                    raise AuthError(403, "scope_forbidden", "Wildcard trace requires '*' scope permission")
            elif not tok.scope_allowed(tr_sc):
                tokens.authorize(tok, "traces", scope=tr_sc)
            trace = s.traces.filter_trace_items(
                trace,
                allowed_scopes=tok.allowed_scopes,
                bound_machine=bound_machine,
            )
        return 200, {"ok": True, "data": trace}

    if path == "/v1/memories" and method == "GET":
        req_scope = (qs.get("scope") or [None])[0]
        if req_scope and req_scope != "*":
            tokens.authorize(tok, "list", scope=req_scope)
            scopes_arg = [req_scope]
        else:
            tokens.authorize(tok, "list")
            scopes_arg = None if "*" in tok.allowed_scopes else list(tok.allowed_scopes)
        items = store.list_memories(
            scope=None,
            scopes=scopes_arg,
            bound_machine=bound_machine,
            include_suppressed=((qs.get("include_suppressed") or ["false"])[0].lower() == "true"),
            include_forgotten=((qs.get("include_forgotten") or ["false"])[0].lower() == "true"),
            kind=(qs.get("kind") or [None])[0],
            topic=(qs.get("topic") or [None])[0],
            machine=(qs.get("machine") or [None])[0],
            source_client=(qs.get("source_client") or [None])[0],
            source_authority=(qs.get("source_authority") or [None])[0],
            pinned_only=((qs.get("pinned") or ["false"])[0].lower() == "true"),
            limit=int((qs.get("limit") or ["200"])[0]),
            offset=int((qs.get("offset") or ["0"])[0]),
        )
        return 200, {"ok": True, "data": {"items": items, "count": len(items)}}

    if path == "/v1/memories" and method == "POST":
        body = ctx.read_json()
        target_scope = normalize_scope(body.get("scope", "personal"))
        tokens.authorize(tok, "add", scope=target_scope, machine=body.get("machine"))
        assert_content_safe(str(body.get("content") or ""), body.get("search_terms"), blocked_terms=active_blocked_terms(store))
        saved = store.add_memory(
            str(body.get("content") or ""),
            kind=body.get("kind", "episode"),
            scope=target_scope,
            search_terms=body.get("search_terms"),
            topic=body.get("topic", ""),
            source_client=body.get("source_client") or tok.client_name,
            machine=body.get("machine") or tok.machine,
            session_ref=body.get("session_ref", ""),
            valid_from=body.get("valid_from"),
            valid_until=body.get("valid_until"),
            pinned=bool(body.get("pinned", False)),
            importance=body.get("importance", 1.0),
            source_authority=body.get("source_authority"),
            event_time=body.get("event_time"),
            actor=tok.client_name,
        )
        return 201, {"ok": True, "data": saved}

    if path == "/v1/memories/batch" and method == "POST":
        tokens.authorize(tok, "batch_manage")
        body = ctx.read_json()
        res = s.batch.preview_or_execute(
            str(body.get("action") or ""),
            body.get("filter") if isinstance(body.get("filter"), dict) else {},
            body.get("params") if isinstance(body.get("params"), dict) else {},
            dry_run=bool(body.get("dry_run", True)),
            confirm_token=body.get("confirm_token"),
            force_confirm=False,
            actor=tok.client_name,
        )
        if not res.get("dry_run"):
            s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path == "/v1/batches" and method == "GET":
        tokens.authorize(tok, "batch_manage")
        lim = int((qs.get("limit") or ["30"])[0])
        return 200, {"ok": True, "data": {"batches": s.batch.list_batches(limit=lim)}}

    if path.startswith("/v1/batches/") and path.endswith("/rollback") and method == "POST":
        tokens.authorize(tok, "batch_manage")
        bid = urllib.parse.unquote(path[len("/v1/batches/") : -len("/rollback")]).strip("/")
        res = s.batch.rollback_batch(bid, actor=tok.client_name)
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path.startswith("/v1/memories/"):
        parts = path.split("/")
        if len(parts) in (4, 5) and parts[3].isdigit():
            mid = int(parts[3])
            sub = parts[4] if len(parts) == 5 else ""

            if sub == "" and method == "GET":
                mem = store.get_memory(mid)
                if mem is None:
                    raise NotFoundError(f"Memory #{mid} not found")
                tokens.authorize(tok, "get", scope=mem["scope"])
                mem["relations"] = relations.list_relations(memory_id=mid, limit=100)
                mem["vectors"] = store.get_memory_vectors_meta(mid, mem["version"])
                return 200, {"ok": True, "data": mem}

            if sub == "revisions" and method == "GET":
                mem = store.get_memory(mid)
                if mem is None:
                    raise NotFoundError(f"Memory #{mid} not found")
                tokens.authorize(tok, "revisions", scope=mem["scope"])
                return 200, {"ok": True, "data": {"items": store.list_revisions(mid, limit=int((qs.get("limit") or ["50"])[0]))}}

            if sub == "correct" and method == "POST":
                tokens.authorize(tok, "correct")
                body = ctx.read_json()
                assert_content_safe(str(body.get("content") or ""), body.get("search_terms"), blocked_terms=active_blocked_terms(store))
                updated = store.correct_memory(
                    mid, str(body.get("content") or ""), int(body.get("expected_version", 0)),
                    search_terms=body.get("search_terms"), topic=body.get("topic"),
                    source_authority=body.get("source_authority"),
                    importance=body.get("importance") if "importance" in body else None,
                    actor=tok.client_name,
                )
                s.dsh.retire_pending(memory_id=mid)
                return 200, {"ok": True, "data": updated}

            if sub in ("suppress", "restore") and method == "POST":
                tokens.authorize(tok, sub)
                updated = store.set_suppressed(mid, sub == "suppress", actor=tok.client_name)
                s.dsh.retire_pending(memory_id=mid)
                return 200, {"ok": True, "data": updated}

            if sub == "pin" and method == "POST":
                tokens.authorize(tok, "pin")
                body = ctx.read_json()
                updated = store.set_pinned(
                    mid,
                    bool(body.get("pinned", True)),
                    importance=body.get("importance") if "importance" in body else None,
                    source_authority=body.get("source_authority") if "source_authority" in body else None,
                    actor=tok.client_name,
                )
                s.dsh.retire_pending(memory_id=mid)
                return 200, {"ok": True, "data": updated}

            if sub == "reclassify" and method == "POST":
                tokens.authorize(tok, "reclassify")
                body = ctx.read_json()
                from ..core.modules import reclassify_memory

                updated = reclassify_memory(
                    store, mid,
                    scope=body.get("scope"), kind=body.get("kind"), topic=body.get("topic"),
                    source_authority=body.get("source_authority"),
                    importance=body.get("importance") if "importance" in body else None,
                    content=body.get("content"), search_terms=body.get("search_terms"),
                    expected_version=body.get("expected_version"), actor=tok.client_name,
                )
                s.dsh.retire_pending(memory_id=mid)
                return 200, {"ok": True, "data": updated}

            if sub == "promote" and method == "POST":
                tokens.authorize(tok, "promote")
                body = ctx.read_json()
                from ..core.modules import promote_memory_to_global

                promoted = promote_memory_to_global(
                    store, relations, mid,
                    content=body.get("content"),
                    kind=str(body.get("kind") or "user_profile"),
                    topic=body.get("topic"),
                    search_terms=body.get("search_terms"),
                    source_authority=str(body.get("source_authority") or "human_verified"),
                    actor=tok.client_name,
                )
                s.dsh.retire_pending()
                return 201, {"ok": True, "data": promoted}

            if sub == "forget" and method == "POST":
                tokens.authorize(tok, "forget")
                body = ctx.read_json()
                updated = store.forget_memory(mid, reason=str(body.get("reason") or ""), actor=tok.client_name)
                s.dsh.retire_pending(memory_id=mid)
                return 200, {"ok": True, "data": updated}

    if path == "/v1/topics" and method == "GET":
        req_scope = (qs.get("scope") or [None])[0]
        if req_scope and req_scope != "*":
            tokens.authorize(tok, "topics", scope=req_scope)
            scopes_arg = [req_scope]
        else:
            tokens.authorize(tok, "topics")
            scopes_arg = None if "*" in tok.allowed_scopes else list(tok.allowed_scopes)
        return 200, {"ok": True, "data": {"topics": relations.list_topics(scopes=scopes_arg, bound_machine=bound_machine)}}

    if path.startswith("/v1/topics/") and method == "GET":
        topic_name = urllib.parse.unquote(path[len("/v1/topics/") :])
        req_scope = (qs.get("scope") or [None])[0]
        if req_scope and req_scope != "*":
            tokens.authorize(tok, "topics", scope=req_scope)
            scopes_arg = [req_scope]
        else:
            tokens.authorize(tok, "topics")
            scopes_arg = None if "*" in tok.allowed_scopes else list(tok.allowed_scopes)
        return 200, {"ok": True, "data": relations.get_topic_view(topic_name, scopes=scopes_arg, bound_machine=bound_machine)}

    if path in ("/v1/graph", "/api/visualize/3d") and method in ("GET", "POST"):
        body = ctx.read_json() if method == "POST" else {}
        req_scope = body.get("scope") or (qs.get("scope") or [None])[0]
        if req_scope and req_scope != "*":
            tokens.authorize(tok, "graph", scope=str(req_scope))
            scopes_arg = [str(req_scope)]
        else:
            tokens.authorize(tok, "graph")
            scopes_arg = None if "*" in tok.allowed_scopes else list(tok.allowed_scopes)
        from ..core.graph3d import project_graph_3d

        data = project_graph_3d(
            store, relations,
            scopes=scopes_arg,
            bound_machine=bound_machine,
            query=str(body.get("query") or (qs.get("query") or [""])[0]),
            limit=int(body.get("limit") or (qs.get("limit") or ["400"])[0]),
            include_suppressed=bool(body.get("include_suppressed", ((qs.get("include_suppressed") or ["false"])[0].lower() == "true"))),
        )
        return (200, {"ok": True, "result": data}) if path == "/api/visualize/3d" else (200, {"ok": True, "data": data})

    if path == "/v1/modules" and method == "GET":
        tokens.authorize(tok, "modules")
        from ..core.modules import list_memory_modules

        return 200, {"ok": True, "data": list_memory_modules(store, allowed_scopes=tok.allowed_scopes, bound_machine=bound_machine)}

    if path == "/v1/modules/action" and method == "POST":
        tokens.authorize(tok, "module_manage")
        body = ctx.read_json()
        from ..core.modules import apply_module_action

        res = apply_module_action(
            store,
            action=str(body.get("action") or ""),
            scope=body.get("scope"),
            topic=body.get("topic"),
            display_name=body.get("display_name"),
            actor=tok.client_name,
            reason=str(body.get("reason") or ""),
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    if path == "/v1/relations" and method == "POST":
        body = ctx.read_json()
        sid, tid = int(body["source_id"]), int(body["target_id"])
        smem, tmem = store.get_memory(sid), store.get_memory(tid)
        if smem is None or tmem is None:
            raise NotFoundError("Source or target memory not found")
        tokens.authorize(tok, "relate", scope=smem["scope"])
        tokens.authorize(tok, "relate", scope=tmem["scope"])
        rel = relations.add_relation(
            sid, tid, str(body.get("relation_type") or "related"),
            weight=float(body.get("weight", 1.0)), confirmed=bool(body.get("confirmed", True)),
        )
        return 201, {"ok": True, "data": rel}

    if path.startswith("/v1/relations/") and method == "DELETE":
        rid_str = path[len("/v1/relations/") :]
        if not rid_str.isdigit():
            raise ValueError("relation id must be an integer")
        with store.db.read() as conn:
            rrow = conn.execute("SELECT source_id, target_id FROM memory_relations WHERE id=?", (int(rid_str),)).fetchone()
        if rrow is None:
            raise NotFoundError(f"Relation #{rid_str} not found")
        smem, tmem = store.get_memory(int(rrow["source_id"])), store.get_memory(int(rrow["target_id"]))
        tokens.authorize(tok, "delete_relation", scope=smem["scope"] if smem else None)
        tokens.authorize(tok, "delete_relation", scope=tmem["scope"] if tmem else None)
        return 200, {"ok": True, "data": relations.delete_relation_by_id(int(rid_str))}

    return None
