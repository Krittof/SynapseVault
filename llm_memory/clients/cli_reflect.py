"""Layer 3: CLI subcommands for `handoff` and `reflect` (extracted to keep cli.py <= 550 lines)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from ..core.continuity import record_handoff
from ..core.reflect_apply import apply_reflection_plan
from ..core.reflect_candidates import scan_reflection_candidates
from ..core.relations import RelationsService
from ..core.store import MemoryStore, slugify_workspace


def register_reflect_cli(sub: Any) -> None:
    p_ho = sub.add_parser("handoff", help="Record a rolling project handoff card (auto-supersedes previous)")
    p_ho.add_argument("content", help="Current status and next steps for this project")
    p_ho.add_argument("--scope", default=None, help="Project scope (default: derived from --cwd or current directory)")
    p_ho.add_argument("--cwd", default=None, help="Workspace directory used to derive project:<slug>")

    p_rf = sub.add_parser("reflect", help="Run 0-token reflection hygiene scan (dedup / conflict / stale transient)")
    p_rf.add_argument("--scope", default=None, help="Optional scope filter (default: all)")
    p_rf.add_argument("--stale-days", type=int, default=30, help="Age threshold for zero-hit transient notes")
    p_rf.add_argument("--apply", action="store_true", help="Apply detected merges/conflicts/pruning as rollbackable batch")


def run_reflect_cli(args: argparse.Namespace, store: MemoryStore) -> dict[str, Any]:
    rels = RelationsService(store)
    if args.cmd == "handoff":
        if args.scope:
            scope = args.scope
        else:
            target_dir = Path(args.cwd or os.getcwd()).expanduser().resolve()
            if target_dir.parent == target_dir:
                raise ValueError("Cannot derive project scope from filesystem root; pass --scope project:<slug>")
            scope = slugify_workspace(str(target_dir))
            if not scope.startswith("project:"):
                raise ValueError("Cannot derive project scope from cwd; pass --scope project:<slug>")
        return record_handoff(store, rels, scope=scope, content=args.content, actor="cli", source_client="cli")

    preview = scan_reflection_candidates(store, rels, scope=args.scope, stale_days=args.stale_days)
    if not args.apply:
        return preview
    applied = apply_reflection_plan(
        store,
        rels,
        duplicate_merges=[
            {"winner_id": c["winner_id"], "duplicate_ids": c["duplicate_ids"]}
            for c in preview["duplicate_clusters"]
        ],
        conflict_pairs=[
            {"source_id": c["source_id"], "target_id": c["target_id"]}
            for c in preview["conflict_candidates"]
        ],
        stale_transient_ids=[t["id"] for t in preview["stale_transients"]],
        actor="cli",
    )
    return {"preview": preview["counts"], "applied": applied}


__all__ = ["register_reflect_cli", "run_reflect_cli"]
