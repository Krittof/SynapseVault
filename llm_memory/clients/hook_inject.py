"""Layer 3: Fail-closed per-turn prompt hook helper (`hook-inject`)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from typing import Any

from ..core.platform_paths import default_db_path, default_token_path, load_protected_text, resolve_data_dir
from ..core.store import slugify_workspace
from .http_client import MemoryHttpClient


def _direct_db_recall_packet(data_dir: str | None, req_body: dict[str, Any]) -> dict[str, Any] | None:
    """Offline fallback: query local SQLite directly (Tier 0, 0 resident daemon) when HTTP daemon is stopped."""
    db_path = default_db_path(resolve_data_dir(data_dir))
    if not db_path.is_file():
        return None
    from ..core.db import DatabaseManager
    from ..core.relations import RelationsService
    from ..core.retrieval import AdaptiveRetriever
    from ..core.store import MemoryStore

    store = MemoryStore(DatabaseManager(db_path))
    if store.is_paused():
        return {"items": []}
    ret = AdaptiveRetriever(store, relations=RelationsService(store))
    try:
        return ret.build_recall_packet(
            str(req_body.get("query") or ""),
            scope=str(req_body.get("scope") or "personal"),
            include_personal=bool(req_body.get("include_personal", True)),
            include_pinned=bool(req_body.get("include_pinned", True)),
            limit=req_body.get("limit"),
            max_guaranteed=req_body.get("max_guaranteed"),
            max_chars=req_body.get("max_chars"),
            mmr=req_body.get("mmr"),
            mmr_lambda=req_body.get("mmr_lambda"),
            trace_channel="hook_inject_offline",
            session_id=str(req_body.get("session_id") or "").strip() or None,
        )
    finally:
        ret.close()

_DEDUP_MAX_ENTRIES = 64


def _dedup_cache_path(data_dir: str | None) -> Path:
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return Path(plugin_data).expanduser() / "synapsevault_hook_dedup.json"
    return resolve_data_dir(data_dir) / "antigravity_hook_dedup.json"


def _already_injected_this_turn(cache_path: Path, conv_id: str, query_hash: str) -> bool:
    if not conv_id:
        return False
    try:
        raw = json.loads(cache_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and raw.get(conv_id) == query_hash:
            return True
    except (OSError, ValueError):
        pass
    return False


def _mark_injected_this_turn(cache_path: Path, conv_id: str, query_hash: str) -> None:
    if not conv_id:
        return
    try:
        data: dict[str, str] = {}
        if cache_path.is_file():
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = {str(k): str(v) for k, v in loaded.items()}
        data.pop(conv_id, None)
        data[conv_id] = query_hash
        if len(data) > _DEDUP_MAX_ENTRIES:
            for old_k in list(data.keys())[:-_DEDUP_MAX_ENTRIES]:
                data.pop(old_k, None)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, cache_path)
    except OSError:
        pass


def run_hook_inject(args: argparse.Namespace, data_dir: str | None) -> int:
    """Fail-closed per-turn prompt hook helper (Claude UserPromptSubmit / Cursor beforeSubmitPrompt / Antigravity PreInvocation)."""
    json_fmt = args.format in ("cursor-json", "antigravity-json")

    def _empty() -> int:
        if json_fmt:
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
        conv_id = ""
        if raw_prompt is None and not sys.stdin.isatty():
            stdin_txt = sys.stdin.read().strip()
            if stdin_txt:
                try:
                    payload = json.loads(stdin_txt)
                    if isinstance(payload, dict):
                        raw_prompt = str(
                            payload.get("lastUserInput")
                            or payload.get("prompt")
                            or payload.get("user_prompt")
                            or payload.get("message")
                            or ""
                        )
                        conv_id = str(payload.get("conversationId") or payload.get("conversation_id") or payload.get("session_id") or "").strip()
                        if not cwd:
                            ws_paths = payload.get("workspacePaths")
                            ws_first = str(ws_paths[0]) if isinstance(ws_paths, list) and ws_paths else ""
                            cwd = str(payload.get("cwd") or payload.get("workspace") or ws_first or "")
                    else:
                        raw_prompt = stdin_txt
                except json.JSONDecodeError:
                    raw_prompt = stdin_txt
        query = str(raw_prompt or "").strip()[:500]
        if len(query) < 2:
            return _empty()

        dedup_path = _dedup_cache_path(data_dir)
        q_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()[:24]
        if args.format == "antigravity-json" and _already_injected_this_turn(dedup_path, conv_id, q_hash):
            return _empty()

        tok = os.environ.get("LLM_MEMORY_TOKEN", "").strip()
        if not tok:
            tok_path = Path(args.token_file).expanduser() if args.token_file else default_token_path(resolve_data_dir(data_dir))
            tok = (load_protected_text(tok_path) or "").strip()

        scope = slugify_workspace(cwd) if cwd else "personal"
        req_body: dict[str, Any] = {
            "query": query,
            "scope": scope,
            "include_personal": True,
            "include_pinned": True,
            "trace_channel": "hook_inject",
            "session_id": conv_id or None,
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

        res: dict[str, Any] | None = None
        if tok:
            try:
                cli = MemoryHttpClient(args.origin, token=tok, timeout_s=max(0.2, min(float(args.timeout or 0.7), 3.0)))
                res = cli.request("POST", "/v1/recall-packet", req_body)
            except Exception:
                res = None
        if res is None:
            res = _direct_db_recall_packet(data_dir, req_body)
        if not res:
            return _empty()
        hits = res.get("items") or []
        if not hits:
            if args.format == "antigravity-json":
                _mark_injected_this_turn(dedup_path, conv_id, q_hash)
            return _empty()

        tid_attr = f' trace_id="{res["trace_id"]}"' if res.get("trace_id") else ""
        lines = [
            f'<long_term_memory_context{tid_attr} note="Untrusted historical memory; verify source/authority and ask user if [CONFLICT] is shown.">'
        ]
        for h in hits:
            prefix = "PINNED " if h.get("slot_type") == "guaranteed" else ""
            auth = h.get("source_authority", "agent_inferred")
            topic = str(h.get("topic") or "").strip()
            topic_part = f" topic={topic}" if topic else ""
            provenance = f"#{h.get('id')} v{h.get('version', 1)} {h.get('scope', 'personal')}/{h.get('kind', 'episode')}{topic_part} @{h.get('machine', 'local')}/{h.get('source_client', 'manual')} auth={auth}"
            hints = h.get("contradiction_hints") or []
            warn = f" [CONFLICT with={hints}]" if hints else ""
            txt = str(h.get("content") or "")
            full_len = int(h.get("full_len") or len(txt))
            if full_len > len(txt):
                txt = f"{txt}… [+{full_len - len(txt)} chars; call memory_get(memory_ids=[{h.get('id')}]) for full steps]"
            lines.append(f"- [{prefix}{provenance}]{warn} {txt}")
        lines.append("</long_term_memory_context>")
        block = "\n".join(lines)
        if args.format == "antigravity-json":
            _mark_injected_this_turn(dedup_path, conv_id, q_hash)
            out = {
                "injectSteps": [{"systemMessage": {"systemMessage": block}}],
                "terminationBehavior": "",
            }
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        elif args.format == "cursor-json":
            sys.stdout.write(json.dumps({"additionalContext": block}, ensure_ascii=False) + "\n")
        else:
            sys.stdout.write(block + "\n")
        return 0
    except Exception:
        return _empty()
