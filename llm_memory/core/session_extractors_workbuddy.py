"""WorkBuddy session JSONL extractor (read-only, pure stdlib).

Reads depth-1 conversations under ``~/.workbuddy/projects/<project-dir>/<uuid>.jsonl``
and strips WorkBuddy-injected XML context blocks before normalizing user turns.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any

from .session_extractors import (
    clean_user_text,
    iter_jsonl_lines,
    make_title,
    ws_name_from_cwd,
)

_WORKBUDDY_INJECTED_TAGS = (
    "system-reminder",
    "teammate-message",
    "task-notification",
    "monitor-event",
    "message_quote",
    "panel_tabs",
    "user_references",
    "attached_files",
)
# Match self-closing, closed (with optional whitespace before '>'), or EOF-truncated blocks.
# Uses explicit tag-name boundary (?=\s|/?>) and [^<>]* to prevent ReDoS and hyphenated prefix matches.
_WORKBUDDY_INJECTED_RE = re.compile(
    r"<(" + "|".join(_WORKBUDDY_INJECTED_TAGS) + r")(?=\s|/?>)(?:[^<>]*/\s*>|[^<>]*>(?:.*?</\1\s*>|.*$))",
    re.S | re.I,
)


def strip_workbuddy_injected(text: str) -> str:
    """Remove WorkBuddy-injected XML wrapper blocks (self-closing, closed, or EOF-truncated)."""
    if not text:
        return ""
    return _WORKBUDDY_INJECTED_RE.sub("", text).strip()


def _extract_workbuddy_content(content: Any) -> str:
    """Extract text from WorkBuddy content blocks, stripping injected XML per block."""
    if isinstance(content, str):
        return strip_workbuddy_injected(content)
    if isinstance(content, list):
        parts: list[str] = []
        for blk in content:
            if isinstance(blk, str):
                cleaned = strip_workbuddy_injected(blk)
                if cleaned:
                    parts.append(cleaned)
            elif isinstance(blk, dict) and blk.get("type") in (None, "text", "input_text", "output_text"):
                txt = blk.get("text") or blk.get("content") or ""
                if txt:
                    cleaned = strip_workbuddy_injected(str(txt))
                    if cleaned:
                        parts.append(cleaned)
        return "\n".join(parts)
    if isinstance(content, dict):
        return strip_workbuddy_injected(str(content.get("text") or content.get("content") or ""))
    return ""


def extract_workbuddy(path: Path, *, max_msgs: int = 200) -> tuple[str, str, list[str]]:
    """Extract user turns from a WorkBuddy session JSONL (depth-1 under ~/.workbuddy/projects/<dir>/)."""
    if max_msgs <= 0:
        return "", "", []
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
        if not workspace:
            cwd = rec.get("cwd")
            if isinstance(cwd, str) and cwd.strip():
                workspace = ws_name_from_cwd(cwd)
        if rec.get("type") != "message":
            continue
        msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        role = rec.get("role") or msg.get("role")
        if role not in ("user", "human"):
            continue
        raw = rec.get("content")
        if raw is None:
            raw = msg.get("content")
        cleaned = clean_user_text(_extract_workbuddy_content(raw))
        if cleaned and (not msgs or msgs[-1] != cleaned):
            msgs.append(cleaned)
            if len(msgs) >= max_msgs:
                break
    title = make_title(msgs[0], path.stem) if msgs else ""
    return title, workspace, msgs
