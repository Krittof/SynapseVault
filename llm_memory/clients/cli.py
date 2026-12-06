"""Layer 3: Unified CLI entrypoint for DSHMemory v2 (llm-memory-local).

Subcommands: daemon | mcp | token | search | capture | backfill | status | backup | migrate
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

from ..core.platform_paths import DEFAULT_HOST, DEFAULT_PORT, default_db_path, default_token_path, resolve_data_dir


def _extract_global_opts(raw_argv: list[str]) -> tuple[list[str], str | None, str | None]:
    """Allow --data-dir and --db to appear either before OR after subcommands."""
    cleaned: list[str] = []
    data_dir: str | None = None
    db_path: str | None = None
    i = 0
    while i < len(raw_argv):
        arg = raw_argv[i]
        if arg == "--data-dir" and i + 1 < len(raw_argv):
            data_dir = raw_argv[i + 1]
            i += 2
            continue
        if arg.startswith("--data-dir="):
            data_dir = arg.split("=", 1)[1]
            i += 1
            continue
        if arg == "--db" and i + 1 < len(raw_argv):
            db_path = raw_argv[i + 1]
            i += 2
            continue
        if arg.startswith("--db="):
            db_path = arg.split("=", 1)[1]
            i += 1
            continue
        cleaned.append(arg)
        i += 1
    return cleaned, data_dir, db_path


def _resolve_db(data_dir: str | None, db_opt: str | None) -> Path:
    if db_opt:
        return Path(db_opt).expanduser().resolve()
    return default_db_path(resolve_data_dir(data_dir))


def _run_cli(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    cleaned_argv, g_data_dir, g_db = _extract_global_opts(raw_argv)

    parser = argparse.ArgumentParser(
        prog="llm-memory",
        description="DSHMemory v2 (llm-memory-local) CLI — pass --data-dir / --db anywhere on the command line",
    )
    parser.add_argument("--data-dir", default=None, help="Override OS default data directory")
    parser.add_argument("--db", default=None, help="Explicit SQLite v2 database path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_d = sub.add_parser("daemon", help="Start loopback HTTP daemon")
    p_d.add_argument("--host", default=DEFAULT_HOST)
    p_d.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_d.add_argument("--token-file", default=None)

    p_m = sub.add_parser("mcp", help="Run 21-tool MCP stdio server")
    p_m.add_argument("--origin", default=None)
    p_m.add_argument("--hub", default=None)
    p_m.add_argument("--token-file", default=None)

    p_t = sub.add_parser("token", help="Manage 4-tier Scoped Tokens (issue | list | revoke | bootstrap)")
    t_sub = p_t.add_subparsers(dest="tcmd", required=True)
    p_tb = t_sub.add_parser("bootstrap", help="Show or create the local WebUI Admin bootstrap token")
    p_tb.add_argument("--token-file", default=None)
    p_ti = t_sub.add_parser("issue", help="Issue a new Scoped Token")
    p_ti.add_argument("--role", choices=["admin", "curator", "contributor", "reader"], default="contributor")
    p_ti.add_argument("--client", required=True)
    p_ti.add_argument("--machine", default="local")
    p_ti.add_argument("--scopes", default="*")
    p_ti.add_argument("--allow-dsh-host", action="store_true")
    p_ti.add_argument("--note", default="")
    t_sub.add_parser("list", help="List issued tokens (hashes only)")
    p_tr = t_sub.add_parser("revoke", help="Revoke a token immediately")
    p_tr.add_argument("token_id")

    p_s = sub.add_parser("search", help="Run Tier 0 search (with MMR diversity reranking)")
    p_s.add_argument("query")
    p_s.add_argument("--scope", default="personal")
    p_s.add_argument("--machine", default="local")
    p_s.add_argument("--no-personal", action="store_true")
    p_s.add_argument("--limit", type=int, default=5)
    p_s.add_argument("--no-mmr", action="store_true", help="Disable MMR diversity reranking")
    p_s.add_argument("--mmr-lambda", type=float, default=0.72)
    p_s.add_argument("--as-of", type=float, default=None, help="Bi-temporal point-in-time epoch timestamp")
    p_s.add_argument("--include-superseded", action="store_true", help="Include superseded memories in results")

    p_trc = sub.add_parser("traces", help="Inspect persisted recall audit traces")
    p_trc.add_argument("--limit", type=int, default=20)
    p_trc.add_argument("--client", default=None)
    p_trc.add_argument("--scope", default=None)
    p_trc.add_argument("--channel", default=None)
    p_trc.add_argument("--memory-id", type=int, default=None)

    p_pin = sub.add_parser("pin", help="Pin/unpin a memory guardrail or update its importance/source_authority")
    p_pin.add_argument("memory_id", type=int)
    p_pin.add_argument("--unpin", action="store_true")
    p_pin.add_argument("--importance", type=float, default=None)
    p_pin.add_argument("--authority", choices=["human_verified", "code_observed", "doc_extracted", "agent_inferred"], default=None)

    p_mod = sub.add_parser("module", help="Manage modular memory packs (list | unmount | remount | suppress | restore | forget)")
    p_mod.add_argument("mcmd", choices=["list", "unmount", "remount", "suppress", "restore", "forget"])
    p_mod.add_argument("--scope", default=None)
    p_mod.add_argument("--topic", default=None)
    p_mod.add_argument("--reason", default="")

    p_exp = sub.add_parser("export-md", help="Export a deterministic read-only Markdown mirror (Git-diff friendly)")
    p_exp.add_argument("--out", required=True)
    p_exp.add_argument("--scope", default=None)
    p_exp.add_argument("--include-suppressed", action="store_true")

    p_bgt = sub.add_parser("budget", help="Show or customize global/per-client recall injection budget")
    bgt_sub = p_bgt.add_subparsers(dest="bgt_cmd", required=True)
    bgt_sub.add_parser("show", help="Show current recall injection budget and presets")
    p_bgts = bgt_sub.add_parser("set", help="Update global or per-client recall injection budget")
    p_bgts.add_argument("--preset", choices=["lean", "balanced", "deep", "custom"], default=None)
    p_bgts.add_argument("--limit", type=int, default=None, help="Total injected memories per turn (1..15)")
    p_bgts.add_argument("--guaranteed", type=int, default=None, help="Pinned guardrail slots (0..5)")
    p_bgts.add_argument("--max-chars", type=int, default=None, help="Hard character budget (240..8000)")
    p_bgts.add_argument("--mmr-lambda", type=float, default=None, help="MMR trade-off (0.05..1.0)")
    p_bgts.add_argument("--no-mmr", action="store_true", help="Disable MMR diversity reranking")
    p_bgts.add_argument("--enable-mmr", action="store_true", help="Re-enable MMR diversity reranking")
    p_bgts.add_argument("--no-adaptive", action="store_true", help="Disable adaptive relevance cutoff")
    p_bgts.add_argument("--enable-adaptive", action="store_true", help="Enable adaptive relevance cutoff")
    p_bgts.add_argument("--min-score", type=float, default=None, help="Adaptive absolute score floor (0.0..1.0)")
    p_bgts.add_argument("--min-ratio", type=float, default=None, help="Adaptive drop-off ratio vs top hit (0.0..1.0)")
    p_bgts.add_argument("--client", default=None, help="Apply as a per-client override (e.g. cursor, claude-code)")
    p_bgts.add_argument("--clear-client", action="store_true", help="Remove the override for --client")

    p_rec = sub.add_parser("reclassify", help="In-place move/reclassify a memory or promote it to global personal")
    p_rec.add_argument("memory_id", type=int)
    p_rec.add_argument("--promote", action="store_true", help="Create scrubbed global `personal` copy with elaborates link")
    p_rec.add_argument("--scope", default=None)
    p_rec.add_argument("--kind", default=None)
    p_rec.add_argument("--topic", default=None)
    p_rec.add_argument("--authority", default=None)
    p_rec.add_argument("--content", default=None)

    p_bat = sub.add_parser("batch", help="Bulk remediation (dry_run preview by default; pass --yes to apply) or rollback")
    p_bat.add_argument("action", choices=["list", "rollback", "move_scope", "reclassify", "replace", "supersede", "suppress", "restore", "forget"])
    p_bat.add_argument("--scope", default=None)
    p_bat.add_argument("--topic", default=None)
    p_bat.add_argument("--kind", default=None)
    p_bat.add_argument("--authority", default=None)
    p_bat.add_argument("--contains", default=None)
    p_bat.add_argument("--session-prefix", default=None)
    p_bat.add_argument("--include-suppressed", action="store_true")
    p_bat.add_argument("--target-scope", default=None)
    p_bat.add_argument("--new-kind", default=None)
    p_bat.add_argument("--new-topic", default=None)
    p_bat.add_argument("--new-authority", default=None)
    p_bat.add_argument("--new-importance", type=float, default=None)
    p_bat.add_argument("--find", default=None)
    p_bat.add_argument("--replace", default=None)
    p_bat.add_argument("--regex", action="store_true")
    p_bat.add_argument("--winner-id", type=int, default=None)
    p_bat.add_argument("--batch-id", default=None)
    p_bat.add_argument("--yes", action="store_true", help="Execute after preview (otherwise dry_run only)")

    p_cap = sub.add_parser("capture", help="Capture a raw note into Staging Inbox")
    p_cap.add_argument("content")
    p_cap.add_argument("--scope", default="personal")
    p_cap.add_argument("--client", default="cli")
    p_cap.add_argument("--machine", default="local")

    sub.add_parser("status", help="Show vault statistics")

    p_b = sub.add_parser("backfill", help="Backfill missing vectors (Tier 1A API or Tier 1B on-demand llama-server)")
    p_b.add_argument("--embed-url", default=None)
    p_b.add_argument("--embed-model", default="default")
    p_b.add_argument("--api-key-env", default="OPENAI_API_KEY")
    p_b.add_argument("--llama-server", default=None)
    p_b.add_argument("--model", default=None)
    p_b.add_argument("--gpu-layers", type=int, default=99)
    p_b.add_argument("--pooling", default="last")
    p_b.add_argument("--scope", default=None)
    p_b.add_argument("--batch-size", type=int, default=32)
    p_b.add_argument("--max-items", type=int, default=512)

    p_bk = sub.add_parser("backup", help="Create, verify, or restore encrypted backup")
    bk_sub = p_bk.add_subparsers(dest="bcmd", required=True)
    p_bkc = bk_sub.add_parser("create")
    p_bkc.add_argument("--out", required=True)
    p_bkc.add_argument("--mode", choices=["dpapi", "passphrase"], default=None)
    p_bkc.add_argument("--passphrase-env", default="LLM_MEMORY_BACKUP_PASSPHRASE")
    p_bkv = bk_sub.add_parser("verify")
    p_bkv.add_argument("backup_path")
    p_bkv.add_argument("--passphrase-env", default="LLM_MEMORY_BACKUP_PASSPHRASE")
    p_bkr = bk_sub.add_parser("restore")
    p_bkr.add_argument("backup_path")
    p_bkr.add_argument("--target", required=True)
    p_bkr.add_argument("--overwrite", action="store_true")
    p_bkr.add_argument("--passphrase-env", default="LLM_MEMORY_BACKUP_PASSPHRASE")

    p_mig = sub.add_parser("migrate", help="Lossless read-only v1.0 -> v2 migration")
    p_mig.add_argument("--v1-db", required=True)
    p_mig.add_argument("--v2-db", default=None)
    p_mig.add_argument("--gguf-model", default=None)

    p_rv = sub.add_parser("reviews", help="Inspect or resolve pending machine-env (`env:<machine>`) review items")
    rv_sub = p_rv.add_subparsers(dest="rcmd", required=True)
    p_rvl = rv_sub.add_parser("list")
    p_rvl.add_argument("--kind", dest="review_kind", choices=["machine_env_candidate", "staged_promotion"], default=None)
    p_rvl.add_argument("--limit", type=int, default=50)
    p_rvd = rv_sub.add_parser("decide")
    p_rvd.add_argument("event_id", type=int)
    p_rvd.add_argument("--decision", required=True, choices=["approve_env", "keep_project", "promote_personal", "discard"])
    p_rvd.add_argument("--target-scope", default=None)
    p_rvd.add_argument("--content", default=None)
    p_rvd.add_argument("--topic", default=None)
    p_rva = rv_sub.add_parser("approve-all")
    p_rva.add_argument("--kind", dest="review_kind", choices=["machine_env_candidate", "staged_promotion"], default="machine_env_candidate")
    p_rva.add_argument("--target-scope", default=None)
    p_rva.add_argument("--expected-ids", default=None, help="Comma-separated pending event IDs to approve")
    p_rva.add_argument("--yes", action="store_true", help="Confirm batch approval")

    p_hk = sub.add_parser("hook-inject", help="Fail-closed per-turn memory recall helper for Agent prompt hooks")
    from .cli_reflect import register_reflect_cli

    register_reflect_cli(sub)
    p_hk.add_argument("--origin", default=os.environ.get("LLM_MEMORY_ORIGIN") or f"http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    p_hk.add_argument("--token-file", default=None)
    p_hk.add_argument("--format", choices=["text", "cursor-json", "antigravity-json"], default="text")
    p_hk.add_argument("--prompt", default=None)
    p_hk.add_argument("--cwd", default=None)
    p_hk.add_argument("--limit", type=int, default=None, help="Override injected items (1..15; default uses server recall_budget)")
    p_hk.add_argument("--guaranteed", type=int, default=None, help="Override pinned guardrail slots (0..5)")
    p_hk.add_argument("--max-chars", type=int, default=None, help="Override character budget (240..8000)")
    p_hk.add_argument("--mmr-lambda", type=float, default=None, help="Override MMR lambda (0.05..1.0)")
    p_hk.add_argument("--no-mmr", action="store_true")
    p_hk.add_argument("--timeout", type=float, default=0.7)

    args = parser.parse_args(cleaned_argv)
    eff_data_dir = g_data_dir or args.data_dir
    eff_db = g_db or args.db

    if args.cmd == "hook-inject":
        return _run_hook_inject(args, eff_data_dir)

    if args.cmd == "daemon":
        from ..server.daemon import run_daemon

        return run_daemon(
            data_dir=eff_data_dir,
            db_path=eff_db,
            host=args.host,
            port=args.port,
            token_path=args.token_file,
        )
    if args.cmd == "mcp":
        from .mcp_stdio import main as mcp_main

        m_argv: list[str] = []
        if args.origin:
            m_argv += ["--origin", args.origin]
        if args.hub:
            m_argv += ["--hub", args.hub]
        if args.token_file:
            m_argv += ["--token-file", args.token_file]
        return mcp_main(m_argv)
    if args.cmd == "migrate":
        from migration.migrate_v1_to_v2 import migrate_v1_to_v2

        report = migrate_v1_to_v2(args.v1_db, args.v2_db or str(_resolve_db(eff_data_dir, eff_db)), gguf_model=args.gguf_model)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    from ..core.db import DatabaseManager
    from ..core.store import MemoryStore

    db_file = _resolve_db(eff_data_dir, eff_db)
    store = MemoryStore(DatabaseManager(db_file))
    out: Any

    if args.cmd == "status":
        out = store.meta()
    elif args.cmd == "token":
        from ..core.auth import TokenManager

        tm = TokenManager(store)
        if args.tcmd == "bootstrap":
            ddir = resolve_data_dir(eff_data_dir)
            tok_path = Path(args.token_file).expanduser().resolve() if args.token_file else default_token_path(ddir)
            raw_tok, created = tm.ensure_bootstrap_admin_token(tok_path)
            out = {
                "role": "admin",
                "token": raw_tok,
                "created": created,
                "token_file": str(tok_path),
                "hint": "Paste this token into http://127.0.0.1:8775/ to sign in as Admin.",
            }
        elif args.tcmd == "issue":
            out = tm.issue_token(
                role=args.role, client_name=args.client, machine=args.machine,
                allowed_scopes=[s.strip() for s in args.scopes.split(",") if s.strip()],
                allow_dsh_host=args.allow_dsh_host, note=args.note,
            )
        elif args.tcmd == "list":
            out = {"tokens": tm.list_tokens()}
        else:
            out = tm.revoke_token(args.token_id)
    elif args.cmd == "search":
        from ..core.recall_trace import RecallTraceService
        from ..core.retrieval import AdaptiveRetriever

        ret = AdaptiveRetriever(store, trace_store=RecallTraceService(store.db))
        try:
            out = ret.search(
                args.query,
                scope=args.scope,
                include_personal=not args.no_personal,
                limit=args.limit,
                mmr=not args.no_mmr,
                mmr_lambda=args.mmr_lambda,
                as_of=args.as_of,
                include_superseded=bool(args.include_superseded),
                record_trace=True,
                trace_client="cli",
                trace_machine=args.machine,
                trace_channel="cli_search",
            )
        finally:
            ret.close()
    elif args.cmd == "traces":
        from ..core.recall_trace import RecallTraceService

        tsvc = RecallTraceService(store.db)
        items = tsvc.list_traces(
            limit=args.limit,
            source_client=args.client,
            scope=args.scope,
            channel=args.channel,
            memory_id=args.memory_id,
        )
        out = {"traces": items, "count": len(items), "stats": tsvc.stats()}
    elif args.cmd == "pin":
        out = store.set_pinned(
            args.memory_id, not args.unpin, importance=args.importance,
            source_authority=args.authority, actor="cli",
        )
    elif args.cmd == "module":
        from ..core.modules import apply_module_action, list_memory_modules

        if args.mcmd == "list":
            out = list_memory_modules(store)
        else:
            out = apply_module_action(store, action=args.mcmd, scope=args.scope, topic=args.topic, actor="cli", reason=args.reason)
    elif args.cmd == "export-md":
        from ..core.export_md import MarkdownMirrorExporter

        scopes_arg = [args.scope] if args.scope else None
        out = MarkdownMirrorExporter().export(
            store, args.out, scopes=scopes_arg, include_suppressed=bool(args.include_suppressed)
        )
    elif args.cmd == "budget":
        from ..core.budget import RECALL_BUDGET_PRESETS
        from ..core.governance import load_governance, save_governance

        if args.bgt_cmd == "show":
            out = {"recall_budget": load_governance(store).get("recall_budget"), "presets": RECALL_BUDGET_PRESETS}
        else:
            patch: dict[str, Any] = {}
            if args.preset:
                patch["preset"] = args.preset
            if args.limit is not None:
                patch["limit"] = args.limit
            if args.guaranteed is not None:
                patch["max_guaranteed"] = args.guaranteed
            if args.max_chars is not None:
                patch["max_chars"] = args.max_chars
            if args.mmr_lambda is not None:
                patch["mmr_lambda"] = args.mmr_lambda
            if args.no_mmr:
                patch["mmr"] = False
            elif args.enable_mmr:
                patch["mmr"] = True
            if args.no_adaptive:
                patch["adaptive"] = False
            elif args.enable_adaptive:
                patch["adaptive"] = True
            if args.min_score is not None:
                patch["min_score"] = args.min_score
            if args.min_ratio is not None:
                patch["min_ratio_to_top"] = args.min_ratio
            if args.client:
                payload = {"recall_budget": {"client_overrides": {args.client: None if args.clear_client else patch}}}
            else:
                payload = {"recall_budget": patch}
            updated = save_governance(store, payload, replace=False)
            out = {"recall_budget": updated.get("recall_budget")}
    elif args.cmd == "reclassify":
        from ..core.modules import promote_memory_to_global, reclassify_memory
        from ..core.relations import RelationsService

        if args.promote:
            out = promote_memory_to_global(
                store, RelationsService(store), args.memory_id, content=args.content,
                kind=args.kind or "user_profile", topic=args.topic,
                source_authority=args.authority or "human_verified", actor="cli",
            )
        else:
            out = reclassify_memory(
                store, args.memory_id, scope=args.scope, kind=args.kind, topic=args.topic,
                source_authority=args.authority, content=args.content, actor="cli",
            )
    elif args.cmd == "batch":
        from ..core.batch_ops import BatchRemediationService

        bsvc = BatchRemediationService(store)
        if args.action == "list":
            out = {"batches": bsvc.list_batches()}
        elif args.action == "rollback":
            out = bsvc.rollback_batch(str(args.batch_id or ""), actor="cli")
        else:
            filt = {k: v for k, v in {
                "scope": args.scope, "topic": args.topic, "kind": args.kind,
                "source_authority": args.authority, "query_contains": args.contains,
                "session_ref_prefix": args.session_prefix,
                "include_suppressed": True if (args.include_suppressed or args.action == "restore") else None,
            }.items() if v is not None}
            params = {k: v for k, v in {
                "target_scope": args.target_scope, "find": args.find, "replace": args.replace,
                "regex": True if args.regex else None, "winner_id": args.winner_id,
                "kind": args.new_kind, "topic": args.new_topic,
                "source_authority": args.new_authority, "importance": args.new_importance,
            }.items() if v is not None}
            out = bsvc.preview_or_execute(
                args.action, filt, params, dry_run=not args.yes, force_confirm=bool(args.yes), actor="cli",
            )
    elif args.cmd == "capture":
        from ..core.governance import active_blocked_terms
        from ..core.inbox import InboxService
        from ..core.policy import assert_content_safe

        assert_content_safe(args.content, blocked_terms=active_blocked_terms(store))
        out = InboxService(store).enqueue(args.content, scope=args.scope, source_client=args.client, machine=args.machine)
    elif args.cmd == "backfill":
        from ..core.embedder import OpenAICompatibleEmbeddingProvider
        from ..core.vector_sync import DirectStoreTransport, backfill_with_llama_server, sync_missing_vectors

        transport = DirectStoreTransport(store)
        if args.llama_server and args.model:
            out = backfill_with_llama_server(
                transport, llama_server=args.llama_server, model_path=args.model,
                scope=args.scope, batch_size=args.batch_size, max_items=args.max_items,
                gpu_layers=args.gpu_layers, pooling=args.pooling,
            )
        elif args.embed_url:
            prov = OpenAICompatibleEmbeddingProvider(
                args.embed_url, model=args.embed_model, api_key=os.environ.get(args.api_key_env, "")
            )
            out = sync_missing_vectors(transport, prov, scope=args.scope, batch_size=args.batch_size, max_items=args.max_items)
        else:
            raise ValueError("Specify either (--llama-server and --model) or --embed-url")
    elif args.cmd == "backup":
        from ..core.backup import create_backup, restore_backup, verify_backup

        pp = os.environ.get(args.passphrase_env, "") or None
        if args.bcmd == "create":
            out = create_backup(store, args.out, mode=args.mode, passphrase=pp)
        elif args.bcmd == "verify":
            out = verify_backup(args.backup_path, passphrase=pp)
        else:
            out = restore_backup(args.backup_path, args.target, passphrase=pp, overwrite=args.overwrite)
    elif args.cmd == "reviews":
        from ..core.inbox import InboxService
        from ..core.reviews import approve_all_reviews, decide_review, list_pending_reviews

        ib = InboxService(store)
        if args.rcmd == "list":
            items = list_pending_reviews(store, review_kind=args.review_kind, limit=args.limit)
            out = {"items": items, "count": len(items)}
        elif args.rcmd == "decide":
            out = decide_review(
                store, ib, args.event_id, decision=args.decision,
                target_scope=args.target_scope, content=args.content, topic=args.topic, actor="cli",
            )
        else:
            if not args.yes:
                raise ValueError("Pass --yes to confirm batch approve-all")
            exp_ids = [int(x.strip()) for x in args.expected_ids.split(",") if x.strip()] if args.expected_ids else None
            out = approve_all_reviews(store, ib, expected_ids=exp_ids, review_kind=args.review_kind, target_scope=args.target_scope, actor="cli")
    elif args.cmd in ("handoff", "reflect"):
        from .cli_reflect import run_reflect_cli

        out = run_reflect_cli(args, store)
    else:
        raise SystemExit(2)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _run_hook_inject(args: argparse.Namespace, data_dir: str | None) -> int:
    from .hook_inject import run_hook_inject

    return run_hook_inject(args, data_dir)


def main(argv: list[str] | None = None) -> int:
    try:
        return _run_cli(argv)
    except FileNotFoundError as exc:
        sys.stderr.write(f"[ERROR] File not found: {exc.filename or exc}\n")
        return 1
    except (ValueError, RuntimeError, PermissionError, KeyError) as exc:
        sys.stderr.write(f"[ERROR] {exc}\n")
        return 1
    except Exception as exc:
        if type(exc).__name__ in ("ContentBlockedError", "BackupError", "AuthError"):
            sys.stderr.write(f"[BLOCKED] {exc}\n")
            return 1
        raise


if __name__ == "__main__":
    raise SystemExit(main())
