"""Layer 1: Strictly read-only built-in Qoder / QoderCN JSONL transcript collector & extractor.

Pure Python 3.11+ stdlib, zero private hardcoded paths.
- Never decrypts encrypted Qoder IDE logs (`%APPDATA%/Qoder/logs/.../encrypted/*.log`).
- Never treats `~/qoderwork/awareness/main` markdown state as chat transcripts.
- Uses UUID / byte-offset + prefix-hash cursors so >10,000-turn sessions never stall or duplicate.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

from .validators import MAX_LABEL

QODER_ALIASES = frozenset({"qoder", "qoder-cn", "qoder-cli", "qodercn"})
_EXCLUDED_REL_PARTS = frozenset({"subagents", "tool-results", "compression-v2"})
_MACHINE_ORIGIN_KINDS = frozenset({"system", "tool", "notification", "subagent", "task", "hook"})
_XML_NOISE_RE = re.compile(
    r"<(?:local-command-[a-z0-9_-]*|command-[a-z0-9_-]*|system-reminder)[^>]*>.*?"
    r"</(?:local-command-[a-z0-9_-]*|command-[a-z0-9_-]*|system-reminder)>",
    re.I | re.S,
)
_XML_TAG_ONLY_RE = re.compile(r"</?(?:local-command-[a-z0-9_-]*|command-[a-z0-9_-]*|system-reminder)[^>]*>", re.I)
_TAIL_READ_BYTES = 131_072
_PREFIX_HASH_BYTES = 512


def canonicalize_qoder_client(agent: str) -> str:
    low = str(agent or "").strip().lower()
    return "qoder" if low in QODER_ALIASES else low


def is_link_or_junction(path: Path) -> bool:
    """Python 3.11-safe symlink/junction check (handles missing Path.is_junction on 3.11)."""
    try:
        if path.is_symlink():
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        st = os.lstat(path)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs and (attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
            return True
    except OSError:
        return True
    return False


def _file_prefix_hash(path: Path, length: int = _PREFIX_HASH_BYTES) -> tuple[str, int]:
    try:
        n = max(1, min(int(length), _PREFIX_HASH_BYTES))
        with path.open("rb") as fh:
            data = fh.read(n)
        return hashlib.sha256(data).hexdigest()[:24], len(data)
    except OSError:
        return "", 0


def _ws_name_from_cwd(cwd: str) -> str:
    raw = str(cwd or "").strip().rstrip("/\\")
    if not raw:
        return ""
    name = raw.replace("\\", "/").rsplit("/", 1)[-1].strip()
    return name[:MAX_LABEL]


def _clean_user_text(raw: str) -> str:
    txt = _XML_NOISE_RE.sub("", str(raw or ""))
    txt = _XML_TAG_ONLY_RE.sub("", txt).strip()
    return txt


def _extract_msg_text(obj: dict[str, Any]) -> str:
    msg = obj.get("message")
    content = msg.get("content") if isinstance(msg, dict) else obj.get("content")
    parts: list[str] = []
    if isinstance(content, str):
        parts.append(content)
    elif isinstance(content, list):
        for blk in content:
            if isinstance(blk, str):
                parts.append(blk)
            elif isinstance(blk, dict):
                btype = str(blk.get("type") or "").strip().lower()
                if btype == "tool_result":
                    continue
                if btype in ("text", "input_text", "") and isinstance(blk.get("text"), str):
                    parts.append(blk["text"])
    if not parts:
        hi = obj.get("humanInput")
        if isinstance(hi, dict) and isinstance(hi.get("text"), str):
            parts.append(hi["text"])
    return _clean_user_text("\n".join(p.strip() for p in parts if p and p.strip()))


def _is_human_user_record(obj: dict[str, Any]) -> bool:
    if obj.get("isMeta") or obj.get("isSidechain") or obj.get("toolUseResult"):
        return False
    origin = obj.get("origin")
    if isinstance(origin, dict):
        okind = str(origin.get("kind") or "").strip().lower()
        if okind in _MACHINE_ORIGIN_KINDS:
            return False
    rtype = str(obj.get("type") or "").strip().lower()
    msg = obj.get("message")
    role = str((msg.get("role") if isinstance(msg, dict) else obj.get("role")) or "").strip().lower()
    if rtype == "user" or role == "user":
        return True
    if isinstance(obj.get("humanInput"), dict) and isinstance(obj["humanInput"].get("text"), str):
        return True
    return False


def _read_tail_ai_title(path: Path) -> str:
    try:
        sz = path.stat().st_size
        with path.open("rb") as fh:
            if sz > _TAIL_READ_BYTES:
                fh.seek(sz - _TAIL_READ_BYTES)
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    title = ""
    for line in chunk.splitlines():
        if "ai-title" not in line and "aiTitle" not in line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(obj, dict) and str(obj.get("type") or "") == "ai-title":
            t = str(obj.get("aiTitle") or obj.get("title") or "").strip()
            if t:
                title = t[:160]
    return title


def collect_qoder_files(roots: list[Path], *, limit: int = 40) -> list[Path]:
    """Collect Qoder / QoderCN JSONL transcript files while excluding subagents/tool-results/compression-v2."""
    found: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root or is_link_or_junction(root) or not root.is_dir():
            continue
        proj_dir = root / "projects"
        patterns = [proj_dir.glob("*/*.jsonl")] if (proj_dir.is_dir() and not is_link_or_junction(proj_dir)) else [root.glob("*.jsonl"), root.glob("*/*.jsonl")]
        for it in patterns:
            for p in it:
                if is_link_or_junction(p) or not p.is_file():
                    continue
                try:
                    rel_parts = {part.casefold() for part in p.relative_to(root).parts[:-1]}
                except ValueError:
                    continue
                if rel_parts & _EXCLUDED_REL_PARTS:
                    continue
                key = str(p).casefold()
                if key not in seen:
                    seen.add(key)
                    found.append(p)
    found.sort(key=lambda x: x.stat().st_mtime, reverse=True)
    return found[: max(1, int(limit))]


def extract_qoder_turns(
    path: Path,
    *,
    max_msgs: int = 10_000,
    start_offset: int = 0,
    expected_prefix_hash: str = "",
    expected_hash_len: int = 0,
) -> tuple[str, str, list[tuple[str, str]], int, str, str]:
    """Stream human user turns from a Qoder JSONL file using byte offset + prefix-hash cursor.

    Returns `(title, workspace, [(msg_uuid, text), ...], next_offset, prefix_hash, session_id)`.
    """
    if is_link_or_junction(path) or not path.is_file():
        return "", "", [], 0, "", ""
    try:
        file_size = path.stat().st_size
    except OSError:
        return "", "", [], 0, "", ""
    check_len = expected_hash_len if expected_hash_len > 0 else _PREFIX_HASH_BYTES
    cur_check_hash, _ = _file_prefix_hash(path, check_len)
    prefix_hash, _ = _file_prefix_hash(path, _PREFIX_HASH_BYTES)
    eff_offset = max(0, int(start_offset))
    if eff_offset > file_size or (expected_prefix_hash and cur_check_hash and expected_prefix_hash != cur_check_hash):
        eff_offset = 0

    title = ""
    workspace = ""
    session_id = ""
    turns: list[tuple[str, str]] = []
    seen_uuids: set[str] = set()
    next_offset = eff_offset

    try:
        with path.open("rb") as fh:
            if eff_offset > 0:
                fh.seek(eff_offset)
            while len(turns) < max(1, int(max_msgs)):
                line_start = fh.tell()
                raw_line = fh.readline()
                if not raw_line:
                    break
                # Stop before partial trailing JSONL line without newline so it is retried next poll.
                if not raw_line.endswith(b"\n"):
                    next_offset = line_start
                    break
                next_offset = fh.tell()
                try:
                    obj = json.loads(raw_line.decode("utf-8", errors="replace"))
                except (ValueError, TypeError):
                    continue
                if not isinstance(obj, dict):
                    continue
                if not session_id and isinstance(obj.get("sessionId"), str) and obj["sessionId"].strip():
                    session_id = obj["sessionId"].strip()[:120]
                if not workspace and isinstance(obj.get("cwd"), str) and obj["cwd"].strip():
                    workspace = _ws_name_from_cwd(obj["cwd"])
                if str(obj.get("type") or "") == "ai-title":
                    t = str(obj.get("aiTitle") or obj.get("title") or "").strip()
                    if t:
                        title = t[:160]
                    continue
                if not _is_human_user_record(obj):
                    continue
                txt = _extract_msg_text(obj)
                if not txt:
                    continue
                raw_uuid = str(obj.get("uuid") or "").strip()
                msg_uuid = raw_uuid[:96] if raw_uuid else hashlib.sha256(f"{line_start}:{txt}".encode("utf-8")).hexdigest()[:16]
                if msg_uuid in seen_uuids:
                    continue
                seen_uuids.add(msg_uuid)
                turns.append((msg_uuid, txt))
    except OSError:
        return title, workspace, turns, eff_offset, prefix_hash, session_id

    if not title:
        title = _read_tail_ai_title(path)
    if not title and turns:
        title = turns[0][1][:80]
    if next_offset > 0:
        prefix_hash, _ = _file_prefix_hash(path, min(next_offset, _PREFIX_HASH_BYTES))
    return title, workspace, turns, next_offset, prefix_hash, session_id


def extract_qoder(path: Path, *, max_msgs: int = 60) -> tuple[str, str, list[str]]:
    title, workspace, turns, _off, _ph, _sid = extract_qoder_turns(path, max_msgs=max_msgs)
    return title, workspace, [txt for _uid, txt in turns]
