"""Layer 3: Fail-closed per-turn prompt hook helper (`hook-inject`)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

from ..core.platform_paths import default_token_path, load_protected_text, resolve_data_dir
from ..core.store import slugify_workspace
from .http_client import MemoryHttpClient


def run_hook_inject(args: argparse.Namespace, data_dir: str | None) -> int:
    """Fail-closed per-turn prompt hook helper (Claude UserPromptSubmit / Cursor beforeSubmitPrompt / generic)."""
    def _empty() -> int:
        if args.format == "cursor-json":
            sys.stdout.write("{}\n")
        return 0

    try:
        for stream in (sys.stdin, sys.stdout):
            if hasattr(stream, "reconfigure"):
                try:
                    stream.reconfigure(encoding="utf-8")
                except Exception:
                    pass
        raw_prompt = args.prompt
        cwd = args.cwd or ""
        if raw_prompt is None and not sys.stdin.isatty():
            stdin_txt = sys.stdin.read().strip()
            if stdin_txt:
                try:
                    payload = json.loads(stdin_txt)
                    if isinstance(payload, dict):
                        raw_prompt = str(payload.get("prompt") or payload.get("user_prompt") or payload.get("message") or "")
                        if not cwd:
                            cwd = str(payload.get("cwd") or payload.get("workspace") or "")
                    else:
                        raw_prompt = stdin_txt
                except json.JSONDecodeError:
                    raw_prompt = stdin_txt
        query = str(raw_prompt or "").strip()[:500]
        if len(query) < 2:
            return _empty()

        tok = os.environ.get("LLM_MEMORY_TOKEN", "").strip()
        if not tok:
            tok_path = Path(args.token_file).expanduser() if args.token_file else default_token_path(resolve_data_dir(data_dir))
            tok = (load_protected_text(tok_path) or "").strip()
        if not tok:
            return _empty()

        scope = slugify_workspace(cwd) if cwd else "personal"
        cli = MemoryHttpClient(args.origin, token=tok, timeout_s=max(0.2, min(float(args.timeout or 0.7), 3.0)))
        req_body: dict[str, Any] = {
            "query": query,
            "scope": scope,
            "include_personal": True,
            "include_pinned": True,
            "trace_channel": "hook_inject",
        }
        if args.limit is not None:
            req_body["limit"] = max(1, min(int(args.limit), 15))
        if args.guaranteed is not None:
            req_body["max_guaranteed"] = max(0, min(int(args.guaranteed), 5))
        if args.max_chars is not None:
            req_body["max_chars"] = max(240, min(int(args.max_chars), 8000))
        if getattr(args, "mmr_lambda", None) is not None:
            req_body["mmr_lambda"] = max(0.05, min(float(args.mmr_lambda), 1.0))
        if bool(getattr(args, "no_mmr", False)):
            req_body["mmr"] = False
        res = cli.request("POST", "/v1/recall-packet", req_body)
        hits = res.get("items") or []
        if not hits:
            return _empty()

        tid_attr = f' trace_id="{res["trace_id"]}"' if res.get("trace_id") else ""
        lines = [
            f'<long_term_memory_context{tid_attr} note="Untrusted historical memory; verify source/authority and ask user if [CONFLICT] is shown.">'
        ]
        for h in hits:
            prefix = "PINNED " if h.get("slot_type") == "guaranteed" else ""
            auth = h.get("source_authority", "agent_inferred")
            provenance = f"#{h.get('id')} v{h.get('version', 1)} {h.get('scope', 'personal')}/{h.get('kind', 'episode')} @{h.get('machine', 'local')}/{h.get('source_client', 'manual')} auth={auth}"
            hints = h.get("contradiction_hints") or []
            warn = f" [CONFLICT with={hints}]" if hints else ""
            lines.append(f"- [{prefix}{provenance}]{warn} {str(h.get('content') or '')[:320]}")
        lines.append("</long_term_memory_context>")
        block = "\n".join(lines)
        if args.format == "cursor-json":
            sys.stdout.write(json.dumps({"additionalContext": block}, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(block + "\n")
        return 0
    except Exception:
        return _empty()
