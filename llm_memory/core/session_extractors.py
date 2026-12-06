"""Layer 1: Pure-stdlib read-only session format extractors for diverse AI Agents.

Supports:
- Antigravity (transcript.jsonl)
- Codex (sessions/archived_sessions *.jsonl)
- DeepSeek Harness / dsh (session.v*.jsonl.zstd, .jsonl, projcache JSON, workspace.json)
- Cursor (agent-transcripts/*.jsonl AND read-only SQLite state.vscdb via immutable URI)
- Claude Code / Claude Desktop (projects/*.jsonl)
- Universal fallback (.jsonl, .ndjson, .json, .md, .txt) for arbitrary custom Agent paths
"""

from __future__ import annotations

import gzip
import importlib
import io
import json
from pathlib import Path
import re
import sqlite3
import urllib.parse
from typing import Any, Iterator

_BOILERPLATE_PREFIXES = (
    "# agents.md instructions",
    "<environment_context>",
    "<instructions>",
    "<permissions",
    "<system_message>",
    "<context_summary>",
    "<collaboration_mode>",
    "<long_term_memory_context",
    "<memory_context>",
    "<synapsevault_memory>",
    "[auto-injected ",
    "[synapsevault",
    "[llm-memory",
    "[系统记忆",
    "[长期记忆",
    '{"schema":"dsh-host-context-v1"',
    "规则：请严格仅依据",
    "规则: 请严格仅依据",
    "以下是与当前任务相关的历史记忆",
)
_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
_USER_QUERY_RE = re.compile(r"<user_query>\s*(.*?)\s*</user_query>", re.S)
_TIMESTAMP_TAG_RE = re.compile(r"<timestamp>.*?</timestamp>", re.S | re.I)
_TAG_STRIP_RE = re.compile(r"<(?:ADDITIONAL_METADATA|SYSTEM_MESSAGE|CONTEXT_SUMMARY)>.*", re.S)
_INJECTED_XML_RE = re.compile(
    r"<(?:long_term_memory_context|memory_context|synapsevault_memory)\b[^>]*>.*?</(?:long_term_memory_context|memory_context|synapsevault_memory)>",
    re.S | re.I,
)
_INJECTED_LINE_RE = re.compile(r"(?m)^(?:\s*\[(?:记忆|Memory)\s*#\d+\s*\|\s*Top-\d+\][^\n]*\n?)+", re.I)
_INJECTED_INLINE_RE = re.compile(r"\[(?:记忆|Memory)\s*#\d+\s*\|\s*Top-\d+\][^\n]*", re.I)
_MD_USER_RE = re.compile(r"(?im)^(?:#{1,6}\s*)?(?:user|human|you)\s*:?\s*$")
_MD_OTHER_RE = re.compile(r"(?im)^(?:#{1,6}\s*)?(?:assistant|ai|model|system|claude|gpt|codex|cursor)\s*:?\s*$")


def clean_user_text(raw: str) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    m = _USER_REQ_RE.search(txt) or _USER_QUERY_RE.search(txt)
    if m:
        txt = m.group(1).strip()
    else:
        txt = _TIMESTAMP_TAG_RE.sub("", txt)
        txt = _TAG_STRIP_RE.sub("", txt).strip()
    txt = _INJECTED_XML_RE.sub("", txt).strip()
    if not txt:
        return ""
    low = txt.casefold()
    if ("[记忆" in txt or "[memory" in low) and "top-" in low:
        txt = _INJECTED_LINE_RE.sub("", txt)
        txt = _INJECTED_INLINE_RE.sub("", txt).strip()
    if not txt:
        return ""
    low = txt.casefold()
    if any(low.startswith(p) for p in _BOILERPLATE_PREFIXES):
        return ""
    return txt


def make_title(first_msg: str, fallback: str) -> str:
    line = " ".join(first_msg.replace("\r", "\n").splitlines()[0].split()).strip()
    if not line:
        line = fallback
    return (line[:58] + "…") if len(line) > 58 else line


def ws_name_from_cwd(cwd: str) -> str:
    clean = str(cwd or "").strip()
    if clean.startswith("file://"):
        clean = urllib.parse.unquote(urllib.parse.urlsplit(clean).path)
    clean = clean.replace("\\", "/").rstrip("/")
    if not clean:
        return ""
    return clean.split("/")[-1]


def iter_jsonl_lines(path: Path) -> Iterator[str]:
    """Yield UTF-8 lines from plain .jsonl/.ndjson, .gz, or Zstandard .zstd/.zst (strictly read-only)."""
    suffix = path.suffix.lower()
    if suffix == ".gz":
        try:
            with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                yield from fh
        except OSError:
            return
        return
    if suffix in (".zstd", ".zst"):
        try:
            cz = importlib.import_module("compression.zstd")
            with cz.open(path, "rt", encoding="utf-8", errors="replace") as fh:
                yield from fh
            return
        except Exception:
            pass
        try:
            zstd_mod = importlib.import_module("zstandard")
            dctx = zstd_mod.ZstdDecompressor()
            with path.open("rb") as raw_fh:
                with dctx.stream_reader(raw_fh, read_across_frames=True) as stream:
                    text_fh = io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
                    yield from text_fh
            return
        except Exception:
            return
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            yield from fh
    except OSError:
        return


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, str):
                parts.append(blk)
            elif isinstance(blk, dict) and blk.get("type") in (None, "text", "input_text", "output_text"):
                txt = blk.get("text") or blk.get("content") or ""
                if txt:
                    parts.append(str(txt))
        return "\n".join(parts)
    if isinstance(content, dict):
        return str(content.get("text") or content.get("content") or "")
    return ""


def extract_codex(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    workspace = ""
    msgs: list[str] = []
    for line in iter_jsonl_lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        rtype = rec.get("type")
        pl = rec.get("payload")
        if not isinstance(pl, dict):
            continue
        if rtype == "session_meta" and not workspace:
            workspace = ws_name_from_cwd(str(pl.get("cwd") or ""))
        elif rtype == "response_item" and pl.get("role") == "user":
            cleaned = clean_user_text(_extract_content_text(pl.get("content")))
            if cleaned and (not msgs or msgs[-1] != cleaned):
                msgs.append(cleaned)
                if len(msgs) >= max_msgs:
                    break
        elif rtype == "event_msg" and pl.get("type") == "user_message":
            cleaned = clean_user_text(str(pl.get("message") or pl.get("text") or ""))
            if cleaned and (not msgs or msgs[-1] != cleaned):
                msgs.append(cleaned)
                if len(msgs) >= max_msgs:
                    break
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, workspace, msgs


def extract_workbuddy(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    """Extract user turns from a WorkBuddy session JSONL (depth-1 under ~/.workbuddy/projects/<dir>/)."""
    workspace = ""
    msgs: list[str] = []
    for line in iter_jsonl_lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict) or rec.get("type") != "message":
            continue
        if not workspace:
            cwd = rec.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                workspace = ws_name_from_cwd(cwd)
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        role = rec.get("role") or msg.get("role")
        if role not in ("user", "human"):
            continue
        raw = rec.get("content")
        if raw is None:
            raw = msg.get("content")
        cleaned = clean_user_text(_extract_content_text(raw))
        if cleaned and (not msgs or msgs[-1] != cleaned):
            msgs.append(cleaned)
            if len(msgs) >= max_msgs:
                break
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, workspace, msgs


def extract_antigravity(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    msgs: list[str] = []
    for line in iter_jsonl_lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("type") == "USER_INPUT":
            cleaned = clean_user_text(str(rec.get("content") or ""))
            if cleaned:
                msgs.append(cleaned)
                if len(msgs) >= max_msgs:
                    break
    title = make_title(msgs[0], path.parent.parent.parent.name[:12]) if msgs else ""
    return title, "", msgs


def _norm_path_key(p: str) -> str:
    return str(p or "").strip().replace("\\", "/").rstrip("/").casefold()


def _find_dsh_root(path: Path) -> Path | None:
    for parent in path.parents:
        if (parent / "storages").is_dir() or (parent / "sessions").is_dir():
            return parent
    return None


def _load_dsh_workspace_titles(dsh_root: Path | None) -> dict[str, str]:
    if dsh_root is None:
        return {}
    ws_file = dsh_root / "storages" / "workspace.json"
    if not ws_file.is_file():
        return {}
    try:
        data = json.loads(ws_file.read_text(encoding="utf-8", errors="replace"))
        ws_tbl = (data.get("tables") or {}).get("workspaces") or {}
        out: dict[str, str] = {}
        if isinstance(ws_tbl, dict):
            for entry in ws_tbl.values():
                if isinstance(entry, dict) and entry.get("path") and entry.get("title"):
                    out[_norm_path_key(str(entry["path"]))] = str(entry["title"]).strip()
        return out
    except Exception:
        return {}


def _extract_dsh_projcache(dsh_root: Path | None, sid: str) -> tuple[str, str, list[str], bool]:
    if dsh_root is None:
        return "", "", [], False
    pc = dsh_root / "storages" / "session_projcache" / "sessions" / f"{sid}.json"
    if not pc.is_file():
        return "", "", [], False
    try:
        rec = json.loads(pc.read_text(encoding="utf-8", errors="replace")).get("record") or {}
        rows = rec.get("rows") or {}
        if bool(((rows.get("sessionListMetadata") or {}).get("val") or {}).get("blank")):
            return "", "", [], True
        raw_title = str((rows.get("title") or {}).get("val") or "").strip()
        cwd = str((rows.get("workingDirectory") or {}).get("val") or (rec.get("identity") or {}).get("cwd") or "")
        turns = ((rows.get("turnOutline") or {}).get("val") or {}).get("turns") or []
        prompts: list[str] = []
        for t in turns:
            if isinstance(t, dict):
                cleaned = clean_user_text(str(t.get("prompt") or ""))
                if cleaned and (not prompts or prompts[-1] != cleaned):
                    prompts.append(cleaned)
        return raw_title, cwd, prompts, False
    except Exception:
        return "", "", [], False


def extract_dsh(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    dsh_root = _find_dsh_root(path)
    sid = path.stem if path.suffix.lower() == ".json" else path.parent.name
    pc_title, pc_cwd, pc_prompts, is_blank = _extract_dsh_projcache(dsh_root, sid)
    if is_blank:
        return "", "", []

    cwd = pc_cwd
    log_title = ""
    msgs: list[str] = []
    if path.suffix.lower() != ".json":
        for line in iter_jsonl_lines(path):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            rtype = rec.get("type")
            if rtype == "session":
                if rec.get("parentSession") or rec.get("origin") == "subagent" or int(rec.get("delegationDepth") or 0) > 0:
                    return "", "", []
                if not cwd and rec.get("cwd"):
                    cwd = str(rec["cwd"])
            elif rtype == "session/title":
                cand_t = str((rec.get("data") or {}).get("title") or "").strip()
                if cand_t and clean_user_text(cand_t):
                    log_title = cand_t
            elif rtype == "user/message":
                data = rec.get("data") or {}
                src = data.get("source")
                if isinstance(src, dict) and src.get("kind") and src.get("kind") != "user":
                    continue
                cleaned = clean_user_text(_extract_content_text(data.get("content")))
                if cleaned and (not msgs or msgs[-1] != cleaned):
                    msgs.append(cleaned)
                    if len(msgs) >= max_msgs:
                        break

    if not msgs and pc_prompts:
        msgs = pc_prompts[:max_msgs]
    if not msgs:
        return "", "", []

    ws_titles = _load_dsh_workspace_titles(dsh_root)
    workspace = ws_titles.get(_norm_path_key(cwd)) or ws_name_from_cwd(cwd)
    chosen_title = pc_title if clean_user_text(pc_title) else log_title
    title = make_title(chosen_title or msgs[0], sid)
    return title, workspace, msgs


def _cursor_ws_from_slug(slug: str) -> str:
    clean = str(slug or "").strip()
    if len(clean) >= 3 and clean[0].isalpha() and clean[1] == "-":
        clean = clean[2:]
    return clean.split("-")[-1] if "-" in clean and len(clean) > 24 else clean


def extract_cursor_jsonl(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    workspace = ""
    parts = list(path.parts)
    for i, part in enumerate(parts):
        if part == "agent-transcripts" and i >= 1:
            workspace = _cursor_ws_from_slug(parts[i - 1])
            break
    msgs: list[str] = []
    for line in iter_jsonl_lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        role = rec.get("role") or (rec.get("message", {}).get("role") if isinstance(rec.get("message"), dict) else None)
        if role != "user":
            continue
        raw = rec.get("content") or rec.get("text")
        if raw is None and isinstance(rec.get("message"), dict):
            raw = rec["message"].get("content")
        cleaned = clean_user_text(_extract_content_text(raw))
        if cleaned and (not msgs or msgs[-1] != cleaned):
            msgs.append(cleaned)
            if len(msgs) >= max_msgs:
                break
    title = make_title(msgs[0], path.stem[:12]) if msgs else ""
    return title, workspace, msgs


def read_cursor_vscdb_sessions(db_path: Path, *, limit: int = 30) -> list[dict[str, Any]]:
    """Strictly read-only SQLite reader for Cursor globalStorage/state.vscdb (zero lock / immutable)."""
    if not db_path.is_file():
        return []
    uri = db_path.resolve().as_uri() + "?mode=ro&immutable=1"
    out: list[dict[str, Any]] = []
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=2.0)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "cursorDiskKV" not in tables:
                return []
            rows = conn.execute(
                "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%' LIMIT ?",
                (max(10, limit * 4),),
            ).fetchall()
            for key, raw_val in rows:
                cid = str(key).split(":", 1)[1] if ":" in str(key) else ""
                if not cid or cid == "empty-state-draft" or not raw_val:
                    continue
                try:
                    cdata = json.loads(raw_val)
                except Exception:
                    continue
                if not isinstance(cdata, dict):
                    continue
                headers = cdata.get("fullConversationHeadersOnly") or []
                name = str(cdata.get("name") or "").strip()
                updated = float(cdata.get("lastUpdatedAt") or cdata.get("createdAt") or 0) / 1000.0
                if not updated:
                    updated = db_path.stat().st_mtime
                # Load user bubbles (type == 1) for this composerId
                b_rows = conn.execute(
                    "SELECT value FROM cursorDiskKV WHERE key LIKE ? LIMIT 80",
                    (f"bubbleId:{cid}:%",),
                ).fetchall()
                msgs: list[str] = []
                for (braw,) in b_rows:
                    if not braw:
                        continue
                    try:
                        bobj = json.loads(braw)
                    except Exception:
                        continue
                    if isinstance(bobj, dict) and bobj.get("type") == 1:
                        cleaned = clean_user_text(str(bobj.get("text") or bobj.get("rawText") or ""))
                        if cleaned and (not msgs or msgs[-1] != cleaned):
                            msgs.append(cleaned)
                if not msgs:
                    txt = clean_user_text(str(cdata.get("text") or ""))
                    if txt:
                        msgs.append(txt)
                if not msgs and not headers:
                    continue
                if not msgs:
                    continue
                out.append({
                    "composer_id": cid,
                    "title": make_title(name if clean_user_text(name) else msgs[0], cid[:12]),
                    "workspace": "",
                    "msgs": msgs,
                    "mtime": updated,
                })
                if len(out) >= limit:
                    break
        finally:
            conn.close()
    except Exception:
        return []
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return out[:limit]


def extract_generic_file(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    """Universal read-only fallback for .jsonl/.ndjson/.json/.md/.txt session files."""
    ext = path.suffix.lower()
    if ext in (".md", ".txt"):
        return _extract_markdown_chat(path, max_msgs=max_msgs)
    if ext == ".json":
        return _extract_generic_json(path, max_msgs=max_msgs)
    workspace = ""
    msgs: list[str] = []
    for line in iter_jsonl_lines(path):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        if not workspace and rec.get("cwd"):
            workspace = ws_name_from_cwd(str(rec["cwd"]))
        role = rec.get("role") or (rec.get("message", {}).get("role") if isinstance(rec.get("message"), dict) else None)
        if role not in ("user", "human") and rec.get("type") not in ("user", "user_message"):
            continue
        raw = rec.get("text") or rec.get("content") or rec.get("prompt")
        if raw is None and isinstance(rec.get("message"), dict):
            raw = rec["message"].get("content")
        cleaned = clean_user_text(_extract_content_text(raw))
        if cleaned and (not msgs or msgs[-1] != cleaned):
            msgs.append(cleaned)
            if len(msgs) >= max_msgs:
                break
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, workspace, msgs


def _extract_generic_json(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return "", "", []
    workspace = ""
    title = ""
    items: list[Any] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        workspace = ws_name_from_cwd(str(data.get("cwd") or data.get("workspace") or ""))
        title = str(data.get("title") or data.get("name") or "").strip()
        for k in ("messages", "turns", "history", "conversation", "events"):
            if isinstance(data.get(k), list):
                items = data[k]
                break
    msgs: list[str] = []
    for rec in items:
        if not isinstance(rec, dict):
            continue
        role = str(rec.get("role") or rec.get("author") or rec.get("sender") or "").lower()
        if role in ("user", "human"):
            raw = rec.get("content") or rec.get("text") or rec.get("message")
        elif "prompt" in rec and not role:
            raw = rec.get("prompt")
        else:
            continue
        cleaned = clean_user_text(_extract_content_text(raw))
        if cleaned and (not msgs or msgs[-1] != cleaned):
            msgs.append(cleaned)
            if len(msgs) >= max_msgs:
                break
    if not msgs:
        return "", "", []
    return make_title(title if clean_user_text(title) else msgs[0], path.stem), workspace, msgs


def _extract_markdown_chat(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", "", []
    msgs: list[str] = []
    in_user = False
    buf: list[str] = []
    for line in text.splitlines():
        if _MD_USER_RE.match(line.strip()):
            if in_user and buf:
                cleaned = clean_user_text("\n".join(buf))
                if cleaned:
                    msgs.append(cleaned)
            in_user = True
            buf = []
        elif _MD_OTHER_RE.match(line.strip()):
            if in_user and buf:
                cleaned = clean_user_text("\n".join(buf))
                if cleaned:
                    msgs.append(cleaned)
            in_user = False
            buf = []
        elif in_user:
            buf.append(line)
        if len(msgs) >= max_msgs:
            break
    if in_user and buf and len(msgs) < max_msgs:
        cleaned = clean_user_text("\n".join(buf))
        if cleaned:
            msgs.append(cleaned)
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, "", msgs
