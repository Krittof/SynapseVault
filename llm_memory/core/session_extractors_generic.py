"""Generic read-only session extractor & bounded custom-root walker for arbitrary AI harnesses.

Kept separate from ``session_extractors.py`` to stay well below the 550-line
architecture guard while hardening custom ``extra_scan_roots`` against DoS,
oversized files, noise-directory traversal, and JSON config starvation.
"""

from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import re
from typing import Any

from .session_extractors import (
    _extract_content_text,
    clean_user_text,
    iter_jsonl_lines,
    make_title,
    ws_name_from_cwd,
)

MAX_GENERIC_FILE_BYTES = 20 * 1024 * 1024  # 20 MiB cap for whole-file JSON/MD reads
SUPPORTED_CUSTOM_EXTS = frozenset({".jsonl", ".ndjson", ".json", ".md", ".txt", ".zstd", ".zst", ".gz"})
_NOISE_DIRS = frozenset({
    ".git",
    "node_modules",
    "cache",
    "cacheddata",
    "code cache",
    "gpucache",
    "extensions",
    "venv",
    ".venv",
    "__pycache__",
    "logs",
    "subagents",
    "tool-results",
})
_NOISE_JSON_NAMES = frozenset({
    "package.json",
    "package-lock.json",
    "tsconfig.json",
    "jsconfig.json",
    "settings.json",
    "mcp.json",
    "hooks.json",
    "manifest.json",
    "extensions.json",
    "storage.json",
    "preferences.json",
    "argv.json",
    "cli-config.json",
})
_MD_USER_RE = re.compile(r"(?im)^(?:#{1,6}\s*)?(?:user|human|you|用户)\s*[:：]?\s*$")
_MD_USER_INLINE_RE = re.compile(r"(?im)^(?:#{1,6}\s*)?(?:user|human|you|用户)\s*[:：]\s*(.+)$")
_MD_OTHER_RE = re.compile(r"(?im)^(?:#{1,6}\s*)?(?:assistant|ai|model|system|claude|gpt|codex|cursor|助手)\s*[:：]?\s*$")
_MD_OTHER_INLINE_RE = re.compile(r"(?im)^(?:#{1,6}\s*)?(?:assistant|ai|model|system|claude|gpt|codex|cursor|助手)\s*[:：]\s*(.+)$")


def _is_link_or_junction(p: Path) -> bool:
    try:
        if p.is_symlink():
            return True
        is_junc = getattr(p, "is_junction", None)
        if callable(is_junc) and is_junc():
            return True
    except OSError:
        return True
    return False


def _file_within_size_cap(path: Path, max_bytes: int = MAX_GENERIC_FILE_BYTES) -> bool:
    try:
        return path.stat().st_size <= max_bytes
    except OSError:
        return False


def collect_custom_agent_files(
    roots: list[Path],
    *,
    limit: int = 25,
    max_depth: int = 4,
    max_entries: int = 4000,
) -> tuple[list[tuple[float, Path]], list[dict[str, str]]]:
    """Bounded, noise-filtered discovery of candidate session files for custom harnesses.

    Prioritizes ``.jsonl``/``.ndjson`` over generic ``.json``/``.md``/``.txt`` before
    slicing ``limit`` so config JSON files never starve actual chat transcripts.
    Also records lightweight hints (e.g. ``vscdb_detected``) without extra disk walks.
    """
    primary_logs: list[tuple[float, Path]] = []
    secondary_files: list[tuple[float, Path]] = []
    hints: list[dict[str, str]] = []
    vscdb_noted = False
    seen: set[str] = set()
    visited = 0

    def _add_file(p: Path) -> None:
        nonlocal vscdb_noted
        if _is_link_or_junction(p):
            return
        ext = p.suffix.lower()
        if ext == ".vscdb":
            if not vscdb_noted:
                vscdb_noted = True
                hints.append({"code": "vscdb_detected", "path": str(p)})
            return
        if ext not in SUPPORTED_CUSTOM_EXTS:
            return
        if ext == ".json" and p.name.casefold() in _NOISE_JSON_NAMES:
            return
        try:
            key = str(p.resolve()).casefold() if os.name == "nt" else str(p.resolve())
            st = p.stat()
        except OSError:
            return
        if key in seen:
            return
        seen.add(key)
        if ext in (".jsonl", ".ndjson"):
            primary_logs.append((st.st_mtime, p))
        else:
            secondary_files.append((st.st_mtime, p))

    for root in roots:
        if _is_link_or_junction(root):
            continue
        try:
            if root.is_file():
                _add_file(root)
                continue
            if not root.is_dir():
                continue
        except OSError:
            continue
        queue: deque[tuple[Path, int]] = deque([(root, 0)])
        while queue and visited < max_entries:
            cur, depth = queue.popleft()
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        visited += 1
                        if visited > max_entries:
                            break
                        p = Path(entry.path)
                        if _is_link_or_junction(p):
                            continue
                        try:
                            if entry.is_dir(follow_symlinks=False):
                                if depth < max_depth and entry.name.casefold() not in _NOISE_DIRS:
                                    queue.append((p, depth + 1))
                            elif entry.is_file(follow_symlinks=False):
                                _add_file(p)
                        except OSError:
                            continue
            except OSError:
                continue

    primary_logs.sort(key=lambda item: item[0], reverse=True)
    secondary_files.sort(key=lambda item: item[0], reverse=True)
    picked = primary_logs[:limit]
    if len(picked) < limit:
        picked.extend(secondary_files[: limit - len(picked)])
    picked.sort(key=lambda item: item[0], reverse=True)
    return picked, hints


def extract_generic_file(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    """Universal read-only fallback for .jsonl/.ndjson/.json/.md/.txt session files."""
    if max_msgs <= 0:
        return "", "", []
    ext = path.suffix.lower()
    if ext in (".md", ".txt"):
        return _extract_markdown_chat(path, max_msgs=max_msgs)
    if ext == ".json":
        return _extract_generic_json(path, max_msgs=max_msgs)
    if ext not in (".gz", ".zst", ".zstd") and not _file_within_size_cap(path):
        return "", "", []
    workspace = ""
    msgs: list[str] = []
    bytes_read = 0
    lines_read = 0
    for line in iter_jsonl_lines(path):
        lines_read += 1
        bytes_read += len(line.encode("utf-8", errors="ignore"))
        if lines_read > 50_000 or bytes_read > MAX_GENERIC_FILE_BYTES:
            break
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
        msg_obj = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        role = str(rec.get("role") or rec.get("author") or rec.get("sender") or msg_obj.get("role") or "").lower()
        rtype = str(rec.get("type") or "").lower()
        if role not in ("user", "human") and rtype not in ("user", "user_message", "user_input"):
            continue
        raw = rec.get("text") or rec.get("content") or rec.get("prompt")
        if not raw:
            raw = msg_obj.get("content") or msg_obj.get("text")
        cleaned = clean_user_text(_extract_content_text(raw))
        if cleaned and (not msgs or msgs[-1] != cleaned):
            msgs.append(cleaned)
            if len(msgs) >= max_msgs:
                break
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, workspace, msgs


def _extract_generic_json(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    if not _file_within_size_cap(path):
        return "", "", []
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
    if not _file_within_size_cap(path):
        return "", "", []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", "", []
    msgs: list[str] = []
    in_user = False
    buf: list[str] = []

    def _flush() -> None:
        nonlocal buf
        if in_user and buf and len(msgs) < max_msgs:
            cleaned = clean_user_text("\n".join(buf))
            if cleaned:
                msgs.append(cleaned)
        buf = []

    for line in text.splitlines():
        stripped = line.strip()
        m_u_inline = _MD_USER_INLINE_RE.match(stripped)
        if _MD_USER_RE.match(stripped):
            _flush()
            in_user = True
        elif m_u_inline:
            _flush()
            in_user = True
            buf.append(m_u_inline.group(1))
        elif _MD_OTHER_RE.match(stripped) or _MD_OTHER_INLINE_RE.match(stripped):
            _flush()
            in_user = False
        elif in_user:
            buf.append(line)
        if len(msgs) >= max_msgs:
            break
    _flush()
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, "", msgs
