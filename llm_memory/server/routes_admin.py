"""Layer 2: Admin & Governance HTTP routes (/v1/tokens/*, /v1/governance, /v1/pause,
/v1/persona, /v1/config/embedding/*, /v1/backup/*, /v1/optional/persona-observer/*)."""

from __future__ import annotations

import time
from typing import Any, TYPE_CHECKING

from ..core.governance import (
    is_persona_observer_enabled,
    load_governance,
    load_persona,
    save_governance,
    set_persona_observer_enabled,
    update_persona,
)
from ..core.store import NotFoundError

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult


def _lazy_persona_observer(ctx: RequestContext) -> Any:
    """Lazy-load optional persona_observer ONLY when persona_observer_enabled == 1."""
    if not is_persona_observer_enabled(ctx.server.store):
        return None
    with ctx.server._observer_lock:
        plugin = ctx.server._optional_plugins.get("persona_observer")
        if plugin is None:
            from optional.registry import load_optional_plugin

            plugin = load_optional_plugin("persona_observer", ctx.server.store)
            ctx.server._optional_plugins["persona_observer"] = plugin
        return plugin


def handle_admin_route(ctx: RequestContext) -> RouteResult:
    s = ctx.server
    store = s.store
    tokens = s.tokens
    tok = ctx.token
    method, path = ctx.method, ctx.path

    # --- Scoped Tokens ---
    if path == "/v1/tokens" and method == "GET":
        tokens.authorize(tok, "token_manage")
        return 200, {"ok": True, "data": {"tokens": tokens.list_tokens()}}

    if path == "/v1/tokens" and method == "POST":
        tokens.authorize(tok, "token_manage")
        body = ctx.read_json()
        issued = tokens.issue_token(
            role=str(body.get("role") or "contributor"),
            client_name=str(body.get("client_name") or ""),
            machine=str(body.get("machine") or "local"),
            allowed_scopes=body.get("allowed_scopes"),
            allow_dsh_host=bool(body.get("allow_dsh_host", False)),
            note=str(body.get("note") or ""),
        )
        return 201, {"ok": True, "data": issued}

    if path.startswith("/v1/tokens/") and path.endswith("/revoke") and method == "POST":
        tokens.authorize(tok, "token_manage")
        tid = path[len("/v1/tokens/") : -len("/revoke")].strip("/")
        try:
            revoked = tokens.revoke_token(tid)
        except KeyError as exc:
            raise NotFoundError(str(exc)) from None
        return 200, {"ok": True, "data": revoked}

    # --- Governance & Pause ---
    if path == "/v1/governance" and method == "GET":
        tokens.authorize(tok, "governance_manage")
        sessions = store.list_source_sessions(limit=100)
        ws_map: dict[str, dict[str, Any]] = {
            "personal": {"scope": "personal", "workspace_name": "personal", "sessions": [], "memories_active": 0, "inbox_pending": 0}
        }
        with store.db.read() as conn:
            for r in conn.execute(
                "SELECT scope, SUM(CASE WHEN status='active' AND suppressed=0 THEN 1 ELSE 0 END) AS active "
                "FROM memories GROUP BY scope"
            ).fetchall():
                sc = str(r["scope"] or "personal")
                ws_map.setdefault(sc, {"scope": sc, "workspace_name": sc[8:] if sc.startswith("project:") else sc, "sessions": [], "memories_active": 0, "inbox_pending": 0})
                ws_map[sc]["memories_active"] = int(r["active"] or 0)
            for r in conn.execute(
                "SELECT scope, COUNT(*) AS pending FROM inbox_events WHERE status='pending' GROUP BY scope"
            ).fetchall():
                sc = str(r["scope"] or "personal")
                ws_map.setdefault(sc, {"scope": sc, "workspace_name": sc[8:] if sc.startswith("project:") else sc, "sessions": [], "memories_active": 0, "inbox_pending": 0})
                ws_map[sc]["inbox_pending"] = int(r["pending"] or 0)
        for sess in sessions:
            sc = str(sess.get("mapped_scope") or "personal")
            ws_raw = str(sess.get("workspace") or "").strip()
            ws_label = ws_raw.replace("\\", "/").rstrip("/").split("/")[-1] if ws_raw else (sc[8:] if sc.startswith("project:") else sc)
            entry = ws_map.setdefault(sc, {"scope": sc, "workspace_name": ws_label, "sessions": [], "memories_active": 0, "inbox_pending": 0})
            if ws_raw and sc != "personal":
                entry["workspace_name"] = ws_label
            title = str(sess.get("title") or "").strip()
            if title and title not in entry["sessions"]:
                entry["sessions"].append(title)
        workspaces = [ws_map["personal"]] + sorted((v for k, v in ws_map.items() if k != "personal"), key=lambda x: x["workspace_name"].lower())
        return 200, {
            "ok": True,
            "data": {
                "policy": load_governance(store),
                "sources": store.list_known_sources(),
                "sessions": sessions,
                "workspaces": workspaces,
            },
        }

    if path == "/v1/governance" and method in ("PUT", "POST"):
        tokens.authorize(tok, "governance_manage")
        body = ctx.read_json()
        updated = save_governance(store, body, replace=bool(body.get("replace", False)))
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": {"policy": updated, "sources": store.list_known_sources()}}

    if path == "/v1/config/recall-budget" and method == "GET":
        tokens.authorize(tok, "governance_manage")
        from ..core.budget import RECALL_BUDGET_PRESETS

        pol = load_governance(store)
        return 200, {"ok": True, "data": {"recall_budget": pol.get("recall_budget"), "presets": RECALL_BUDGET_PRESETS}}

    if path == "/v1/config/recall-budget" and method in ("PUT", "POST"):
        tokens.authorize(tok, "governance_manage")
        from ..core.budget import RECALL_BUDGET_PRESETS

        body = ctx.read_json()
        updated = save_governance(store, {"recall_budget": body}, replace=False)
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": {"recall_budget": updated.get("recall_budget"), "presets": RECALL_BUDGET_PRESETS}}

    if path == "/v1/pause" and method == "POST":
        tokens.authorize(tok, "pause_manage")
        body = ctx.read_json()
        res = store.set_global_pause(bool(body.get("paused", False)))
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": res}

    # --- Lightweight Global Persona Core ---
    if path == "/v1/persona" and method == "GET":
        tokens.authorize(tok, "persona_manage")
        return 200, {"ok": True, "data": load_persona(store)}

    if path == "/v1/persona" and method in ("PUT", "POST"):
        tokens.authorize(tok, "persona_manage")
        body = ctx.read_json()
        updated = update_persona(
            store,
            content=body.get("content") if "content" in body else None,
            blocked_terms=body.get("blocked_terms") if "blocked_terms" in body else None,
            publish=bool(body["publish"]) if "publish" in body else None,
            unpublish=bool(body.get("unpublish", False)),
            locked=bool(body["locked"]) if "locked" in body else None,
        )
        s.dsh.retire_pending()
        return 200, {"ok": True, "data": updated}

    # --- 3-Tier Embedding Config / Test / Backfill ---
    if path == "/v1/config/embedding" and method == "GET":
        tokens.authorize(tok, "embedding_config")
        return 200, {"ok": True, "data": s.public_embed_config()}

    if path == "/v1/config/embedding" and method in ("PUT", "POST"):
        tokens.authorize(tok, "embedding_config")
        from .daemon import save_embed_config

        body = ctx.read_json()
        new_cfg = dict(s.embed_config)
        mode = str(body.get("tier_mode") or new_cfg.get("tier_mode") or "tier0").strip().lower()
        if mode not in ("tier0", "tier1a", "tier1b"):
            raise ValueError("tier_mode must be 'tier0', 'tier1a', or 'tier1b'")
        new_cfg["tier_mode"] = mode
        new_cfg["enabled"] = bool(body.get("enabled", mode != "tier0"))
        for key in ("url", "model", "model_sha256", "pooling", "llama_server", "model_path"):
            if key in body and body[key] is not None:
                new_cfg[key] = str(body[key]).strip()
        if "dim" in body and body["dim"] is not None:
            new_cfg["dim"] = int(body["dim"])
        if "gpu_layers" in body and body["gpu_layers"] is not None:
            new_cfg["gpu_layers"] = int(body["gpu_layers"])
        if "resident_local" in body:
            new_cfg["resident_local"] = bool(body["resident_local"])
        if "timeout_s" in body and body["timeout_s"] is not None:
            new_cfg["timeout_s"] = max(0.1, min(float(body["timeout_s"]), 10.0))
        if body.get("clear_api_key"):
            new_cfg["api_key"] = ""
        elif "api_key" in body and body["api_key"]:
            new_cfg["api_key"] = str(body["api_key"]).strip()

        from ..core.embedder import create_embedding_provider

        new_prov = create_embedding_provider(new_cfg)
        save_embed_config(store.db_path, new_cfg)
        s.embed_config = new_cfg
        s.retriever.embedding_provider = new_prov
        return 200, {"ok": True, "data": s.public_embed_config()}

    if path == "/v1/config/embedding/test" and method == "POST":
        tokens.authorize(tok, "embedding_config")
        body = ctx.read_json()
        cur = s.embed_config
        url = str(body.get("url") or cur.get("url") or "").strip()
        if not url:
            raise ValueError("url is required to test embedding connectivity")
        from ..core.embedder import OpenAICompatibleEmbeddingProvider

        t0 = time.perf_counter()
        probe = OpenAICompatibleEmbeddingProvider(
            url,
            model=str(body.get("model") or cur.get("model") or "default").strip() or "default",
            model_sha256=str(body.get("model_sha256") or cur.get("model_sha256") or "api").strip() or "api",
            pooling=str(body.get("pooling") or cur.get("pooling") or "api").strip() or "api",
            api_key=str(body["api_key"]).strip() if body.get("api_key") else str(cur.get("api_key") or ""),
            timeout_s=min(float(body.get("timeout_s") or 10.0), 15.0),
        )
        try:
            dim = probe.probe_dimension()
        except ValueError:
            raise
        except Exception as exc:
            return 502, {"ok": False, "error": "upstream_error", "message": f"Embedding probe failed: {exc}"}
        return 200, {
            "ok": True,
            "data": {
                "reachable": True, "dim": dim, "fingerprint": probe.fingerprint,
                "model": probe.model, "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            },
        }

    if path == "/v1/config/embedding/backfill" and method == "POST":
        tokens.authorize(tok, "embedding_config")
        body = ctx.read_json()
        cur = s.embed_config
        mode = str(body.get("tier_mode") or cur.get("tier_mode") or "tier0").strip().lower()
        from ..core.embedder import OpenAICompatibleEmbeddingProvider
        from ..core.vector_sync import DirectStoreTransport, backfill_with_llama_server, sync_missing_vectors

        transport = DirectStoreTransport(store)
        if mode == "tier1b" or (body.get("llama_server") and body.get("model_path")):
            srv_bin = str(body.get("llama_server") or cur.get("llama_server") or "").strip()
            mdl_path = str(body.get("model_path") or cur.get("model_path") or "").strip()
            if not srv_bin or not mdl_path:
                raise ValueError("llama_server and model_path are required for Tier 1B backfill")
            report = backfill_with_llama_server(
                transport, llama_server=srv_bin, model_path=mdl_path,
                scope=body.get("scope") or None,
                batch_size=int(body.get("batch_size") or 32),
                max_items=int(body.get("max_items") or 512),
                gpu_layers=int(body.get("gpu_layers", cur.get("gpu_layers", 99))),
                pooling=str(body.get("pooling") or "last"),
            )
        else:
            url = str(body.get("url") or cur.get("url") or "").strip()
            if not url:
                raise ValueError("Embedding URL must be configured before backfill")
            prov = OpenAICompatibleEmbeddingProvider(
                url,
                model=str(body.get("model") or cur.get("model") or "default").strip() or "default",
                model_sha256=str(body.get("model_sha256") or cur.get("model_sha256") or "api").strip() or "api",
                pooling=str(body.get("pooling") or cur.get("pooling") or "api").strip() or "api",
                api_key=str(body["api_key"]).strip() if body.get("api_key") else str(cur.get("api_key") or ""),
                timeout_s=min(float(body.get("timeout_s") or 20.0), 30.0),
            )
            report = sync_missing_vectors(
                transport, prov, scope=body.get("scope") or None,
                batch_size=int(body.get("batch_size") or 32), max_items=int(body.get("max_items") or 512),
            )
        return 200, {"ok": True, "data": report}

    # --- Backup ---
    if path == "/v1/backup/create" and method == "POST":
        tokens.authorize(tok, "backup_manage")
        from ..core.backup import create_backup

        body = ctx.read_json()
        out_path = str(body.get("output_path") or "").strip() or str(
            store.db_path.parent / "backups" / f"backup-{int(time.time())}.llmmem.bak"
        )
        return 200, {"ok": True, "data": create_backup(store, out_path, mode=body.get("mode"), passphrase=body.get("passphrase"))}

    if path == "/v1/backup/verify" and method == "POST":
        tokens.authorize(tok, "backup_manage")
        from ..core.backup import verify_backup

        body = ctx.read_json()
        return 200, {"ok": True, "data": verify_backup(str(body.get("backup_path") or ""), passphrase=body.get("passphrase"))}

    # --- Local Agent Historical Session Discovery & Selective Import (strictly read-only) ---
    if path == "/v1/sessions/discover" and method == "GET":
        tokens.authorize(tok, "governance_manage")
        from ..core.session_scanner import discover_local_sessions

        agent_f = (ctx.qs.get("agent") or [None])[0]
        custom_d = (ctx.qs.get("custom_dir") or [None])[0]
        lim = int((ctx.qs.get("limit") or ["120"])[0])
        sessions, detected_roots, scan_hints = discover_local_sessions(
            agent_filter=agent_f,
            custom_dir=custom_d,
            extra_roots=s.automation.extra_scan_roots,
            limit=lim,
            include_roots=True,
            include_hints=True,
        )
        imported_map: dict[str, tuple[int, str]] = {}
        with store.db.read() as conn:
            for r in conn.execute("SELECT session_id, last_seq, updated_at FROM source_sessions").fetchall():
                imported_map[str(r["session_id"])] = (int(r["last_seq"] or 0), str(r["updated_at"] or ""))
        for sess in sessions:
            key = str(sess.get("key") or "")
            alt_sid = str(sess.get("source_session_id") or "")
            exact_hit = imported_map.get(key)
            alt_hit = imported_map.get(alt_sid) if (exact_hit is None and alt_sid) else None
            hit = exact_hit if exact_hit is not None else alt_hit
            if hit is not None:
                imp_seq, imp_at = hit
                sess["imported"] = True
                sess["imported_turns"] = imp_seq if exact_hit is not None else int(sess.get("user_turns") or 0)
                sess["imported_at"] = imp_at
                sess["has_new_turns"] = (exact_hit is not None) and (int(sess.get("user_turns") or 0) > imp_seq)
            else:
                sess["imported"] = False
                sess["imported_turns"] = 0
                sess["imported_at"] = ""
                sess["has_new_turns"] = False
        return 200, {
            "ok": True,
            "data": {
                "sessions": sessions,
                "detected_roots": detected_roots,
                "extra_scan_roots": s.automation.extra_scan_roots,
                "scan_hints": scan_hints,
            },
        }

    if path == "/v1/sessions/import" and method == "POST":
        tokens.authorize(tok, "governance_manage")
        from ..core.session_scanner import import_selected_sessions

        body = ctx.read_json()
        res = import_selected_sessions(
            store,
            s.inbox,
            list(body.get("keys") or []),
            mode=str(body.get("mode") or "inbox"),
            custom_dir=body.get("custom_dir") or None,
            extra_roots=s.automation.extra_scan_roots,
        )
        return 200, {"ok": True, "data": res}

    # --- Safe Opt-In Backup-First One-Click Agent Config Installer ---
    if path == "/v1/agents/install-target" and method == "GET":
        tokens.authorize(tok, "governance_manage")
        from ..core.agent_installer import SUPPORTED_AGENTS, detect_agent_config_target

        ag = (ctx.qs.get("agent") or [""])[0].strip().lower()
        if ag == "all" or not ag:
            targets_out: dict[str, Any] = {}
            for a in SUPPORTED_AGENTS:
                try:
                    targets_out[a] = detect_agent_config_target(a)
                except Exception as exc:
                    targets_out[a] = {"agent": a, "target_path": "", "exists": False, "already_configured": False, "error": str(exc)}
            return 200, {"ok": True, "data": {"targets": targets_out}}
        return 200, {"ok": True, "data": detect_agent_config_target(ag)}

    if path == "/v1/agents/install" and method == "POST":
        tokens.authorize(tok, "governance_manage")
        from ..core.agent_installer import install_agent_config

        body = ctx.read_json()
        res = install_agent_config(
            str(body.get("agent") or ""),
            origin=str(body.get("origin") or ""),
            token=str(body.get("token") or ""),
            mode=str(body.get("mode") or ""),
            target_path=body.get("target_path") or None,
            dry_run=bool(body.get("dry_run", True)),
            sync_all_targets=bool(body.get("sync_all_targets", False)),
        )
        return 200, {"ok": True, "data": res}

    if path == "/v1/agents/uninstall" and method == "POST":
        tokens.authorize(tok, "governance_manage")
        from ..core.agent_installer import uninstall_agent_config

        body = ctx.read_json()
        res = uninstall_agent_config(
            str(body.get("agent") or ""),
            target_path=body.get("target_path") or None,
            dry_run=bool(body.get("dry_run", False)),
            sync_all_targets=bool(body.get("sync_all_targets", False)),
        )
        return 200, {"ok": True, "data": res}

    # --- Automation: Incremental Auto-Watcher + Cloud/Local LLM Auto-Curator ---
    if path == "/v1/config/autostart" and method == "GET":
        tokens.authorize(tok, "governance_manage")
        from ..core.autostart import autostart_status

        return 200, {"ok": True, "data": autostart_status()}

    if path == "/v1/config/autostart" and method in ("PUT", "POST"):
        tokens.authorize(tok, "governance_manage")
        from ..core.autostart import set_autostart

        body = ctx.read_json()
        if "enabled" not in body or type(body["enabled"]) is not bool:
            raise ValueError("enabled (boolean) is required")
        host, port = s.server_address[:2]
        res = set_autostart(body["enabled"], data_dir=store.db_path.parent, host=str(host), port=int(port))
        return 200, {"ok": True, "data": res}

    if path == "/v1/config/shortcut" and method == "GET":
        tokens.authorize(tok, "governance_manage")
        from ..core.shortcut import shortcut_status

        return 200, {"ok": True, "data": shortcut_status()}

    if path == "/v1/config/shortcut" and method in ("PUT", "POST"):
        tokens.authorize(tok, "governance_manage")
        from ..core.shortcut import install_desktop_shortcut, uninstall_desktop_shortcut

        body = ctx.read_json()
        if "installed" not in body or type(body["installed"]) is not bool:
            raise ValueError("installed (boolean) is required")
        host, port = s.server_address[:2]
        if body["installed"]:
            res = install_desktop_shortcut(store.db_path.parent, host=str(host), port=int(port))
        else:
            res = uninstall_desktop_shortcut()
        return 200, {"ok": True, "data": res}

    if path == "/v1/config/automation" and method == "GET":
        tokens.authorize(tok, "embedding_config")
        return 200, {"ok": True, "data": s.automation.public_config()}

    if path == "/v1/config/automation" and method in ("PUT", "POST"):
        tokens.authorize(tok, "embedding_config")
        body = ctx.read_json()
        return 200, {"ok": True, "data": s.automation.update_config(body)}

    if path == "/v1/config/automation/test-llm" and method == "POST":
        tokens.authorize(tok, "embedding_config")
        body = ctx.read_json()
        return 200, {"ok": True, "data": s.automation.test_llm_connection(body)}

    if path == "/v1/config/automation/run-now" and method == "POST":
        tokens.authorize(tok, "embedding_config")
        body = ctx.read_json()
        action = str(body.get("action") or "both").strip().lower()
        if action not in ("watch", "curate", "both"):
            raise ValueError("action must be one of: watch, curate, both")
        out: dict[str, Any] = {"action": action}
        if action in ("watch", "both"):
            out["watch"] = s.automation.run_watch_once()
        if action in ("curate", "both"):
            raw_max = body.get("max_items")
            eff_max = max(1, min(int(raw_max), 30)) if raw_max is not None else 12
            out["curate"] = s.automation.run_curate_once(scope=body.get("scope") or None, max_items=eff_max)
        return 200, {"ok": True, "data": out}

    # --- Optional Persona Observer (Default OFF -> zero import, zero sidecar, 409) ---
    if path == "/v1/optional/persona-observer/toggle" and method == "GET":
        tokens.authorize(tok, "persona_observer_manage")
        enabled = is_persona_observer_enabled(store)
        data: dict[str, Any] = {"enabled": enabled}
        if enabled:
            obs = _lazy_persona_observer(ctx)
            if obs is not None:
                data["suggestions"] = obs.list_suggestions()
        return 200, {"ok": True, "data": data}

    if path == "/v1/optional/persona-observer/toggle" and method in ("PUT", "POST"):
        tokens.authorize(tok, "persona_observer_manage")
        body = ctx.read_json()
        if "enabled" not in body or type(body["enabled"]) is not bool:
            raise ValueError("enabled (boolean) is required")
        res = set_persona_observer_enabled(store, body["enabled"])
        if not body["enabled"]:
            with s._observer_lock:
                s._optional_plugins.pop("persona_observer", None)
        return 200, {"ok": True, "data": res}

    if path in ("/v1/optional/persona-observer/scan", "/v1/optional/persona-observer/decide") and method == "POST":
        tokens.authorize(tok, "persona_observer_manage")
        obs = _lazy_persona_observer(ctx)
        if obs is None:
            return 409, {
                "ok": False,
                "error": "feature_disabled",
                "message": "Optional persona observer is disabled (enable via /v1/optional/persona-observer/toggle first)",
            }
        body = ctx.read_json()
        if path.endswith("/scan"):
            return 200, {"ok": True, "data": obs.scan(scope=body.get("scope", "personal"))}
        return 200, {"ok": True, "data": obs.decide(int(body["suggestion_id"]), str(body.get("decision") or ""))}

    return None
