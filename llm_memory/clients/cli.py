"""Layer 3: Unified CLI entrypoint for DSHMemory v2 (llm-memory-local).

Subcommands: daemon | mcp | token | search | capture | backfill | status | backup | migrate
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from ..core.platform_paths import DEFAULT_HOST, DEFAULT_PORT, default_db_path, resolve_data_dir


def _resolve_db(args: argparse.Namespace) -> Path:
    if getattr(args, "db", None):
        return Path(args.db).expanduser().resolve()
    return default_db_path(resolve_data_dir(getattr(args, "data_dir", None)))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="llm-memory", description="DSHMemory v2 (llm-memory-local) CLI")
    parser.add_argument("--data-dir", default=None, help="Override OS default data directory")
    parser.add_argument("--db", default=None, help="Explicit SQLite v2 database path")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_d = sub.add_parser("daemon", help="Start loopback HTTP daemon")
    p_d.add_argument("--data-dir", default=None, dest="daemon_data_dir", help="Override OS default data directory")
    p_d.add_argument("--host", default=DEFAULT_HOST)
    p_d.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_d.add_argument("--token-file", default=None)

    p_m = sub.add_parser("mcp", help="Run 12-tool MCP stdio server")
    p_m.add_argument("--origin", default=None)
    p_m.add_argument("--hub", default=None)
    p_m.add_argument("--token-file", default=None)

    p_t = sub.add_parser("token", help="Manage 4-tier Scoped Tokens")
    t_sub = p_t.add_subparsers(dest="tcmd", required=True)
    p_ti = t_sub.add_parser("issue")
    p_ti.add_argument("--role", choices=["admin", "curator", "contributor", "reader"], default="contributor")
    p_ti.add_argument("--client", required=True)
    p_ti.add_argument("--machine", default="local")
    p_ti.add_argument("--scopes", default="*")
    p_ti.add_argument("--allow-dsh-host", action="store_true")
    p_ti.add_argument("--note", default="")
    t_sub.add_parser("list")
    p_tr = t_sub.add_parser("revoke")
    p_tr.add_argument("token_id")

    p_s = sub.add_parser("search", help="Run Tier 0 search")
    p_s.add_argument("query")
    p_s.add_argument("--scope", default="personal")
    p_s.add_argument("--no-personal", action="store_true")
    p_s.add_argument("--limit", type=int, default=5)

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

    args = parser.parse_args(argv)

    if args.cmd == "daemon":
        from ..server.daemon import run_daemon

        return run_daemon(
            data_dir=args.daemon_data_dir or args.data_dir,
            db_path=args.db,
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

        report = migrate_v1_to_v2(args.v1_db, args.v2_db or str(_resolve_db(args)), gguf_model=args.gguf_model)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 1

    from ..core.db import DatabaseManager
    from ..core.store import MemoryStore

    store = MemoryStore(DatabaseManager(_resolve_db(args)))
    out: Any

    if args.cmd == "status":
        out = store.meta()
    elif args.cmd == "token":
        from ..core.auth import TokenManager

        tm = TokenManager(store)
        if args.tcmd == "issue":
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
        from ..core.retrieval import AdaptiveRetriever

        ret = AdaptiveRetriever(store)
        try:
            out = ret.search(args.query, scope=args.scope, include_personal=not args.no_personal, limit=args.limit)
        finally:
            ret.close()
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
            raise SystemExit("Specify either (--llama-server and --model) or --embed-url")
    elif args.cmd == "backup":
        from ..core.backup import create_backup, restore_backup, verify_backup

        pp = os.environ.get(args.passphrase_env, "") or None
        if args.bcmd == "create":
            out = create_backup(store, args.out, mode=args.mode, passphrase=pp)
        elif args.bcmd == "verify":
            out = verify_backup(args.backup_path, passphrase=pp)
        else:
            out = restore_backup(args.backup_path, args.target, passphrase=pp, overwrite=args.overwrite)
    else:
        raise SystemExit(2)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
