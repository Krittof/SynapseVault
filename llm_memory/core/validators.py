"""Layer 1: Shared domain constants, exceptions, and input validators for SynapseVault."""

from __future__ import annotations

import re
from typing import Any, Iterable

KINDS = ("persona", "user_profile", "episode", "transient")
SOURCE_AUTHORITIES = ("human_verified", "code_observed", "doc_extracted", "agent_inferred")
RELATION_TYPES = ("related", "supersedes", "depends_on", "contradicts", "elaborates")
INBOX_STATUSES = ("pending", "claimed", "consolidated", "skipped")
TOKEN_ROLES = ("admin", "curator", "contributor", "reader")

MAX_CONTENT = 20_000
MAX_SCOPE = 128
MAX_LABEL = 128
MAX_SEARCH_TERMS = 48
MAX_TERM_LEN = 80
_SLUG_RE = re.compile(r"[^a-z0-9]+")


class StoreError(RuntimeError):
    """Base store error."""


class ConflictError(StoreError):
    """Raised on CAS version conflict or tombstone resurrection block."""


class NotFoundError(StoreError):
    """Raised when a requested record does not exist."""


def validate_label(value: Any, name: str, *, allow_empty: bool = False, max_len: int = MAX_LABEL) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise ValueError(f"{name} must not be empty")
    if "\x00" in cleaned or len(cleaned) > max_len:
        raise ValueError(f"{name} is invalid or exceeds {max_len} chars")
    return cleaned


def normalize_scope(scope: Any) -> str:
    if scope is None:
        return "personal"
    cleaned = validate_label(scope, "scope", max_len=MAX_SCOPE)
    return "personal" if cleaned == "default" else cleaned


def build_scope_filter_sql(scopes: Iterable[str]) -> tuple[str, list[str]] | None:
    """Build SQL filter clause for exact scopes and `prefix:*` wildcards (None = unrestricted, '1=0' = empty fail-closed)."""
    exact: set[str] = set()
    prefixes: set[str] = set()
    for raw in scopes:
        if not isinstance(raw, str) or not raw.strip():
            continue
        s = raw.strip()
        if s == "*":
            return None
        if s.endswith(":*") and len(s) > 2:
            prefixes.add(s[:-1])
        else:
            exact.add(normalize_scope(s))
    parts: list[str] = []
    params: list[str] = []
    if exact:
        ordered = sorted(exact)
        parts.append(f"scope IN ({','.join('?' for _ in ordered)})")
        params.extend(ordered)
    for pref in sorted(prefixes):
        esc = pref.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        parts.append("scope LIKE ? ESCAPE '\\'")
        params.append(esc)
    return ("(" + " OR ".join(parts) + ")", params) if parts else ("1=0", [])


def slugify_workspace(workspace: str | None) -> str:
    if not isinstance(workspace, str) or not workspace.strip():
        return "personal"
    leaf = workspace.strip().replace("\\", "/").rstrip("/").split("/")[-1]
    slug = _SLUG_RE.sub("-", leaf.lower()).strip("-")
    return f"project:{slug[:96]}" if slug else "personal"


def validate_content(value: Any, name: str = "content") -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError(f"{name} must be a non-empty string without NUL")
    cleaned = value.strip()
    if len(cleaned) > MAX_CONTENT:
        raise ValueError(f"{name} exceeds {MAX_CONTENT} characters")
    return cleaned


def validate_kind(value: Any) -> str:
    if not isinstance(value, str) or value not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    return value


def validate_source_authority(value: Any, *, default: str = "agent_inferred") -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if not isinstance(value, str):
        raise ValueError(f"source_authority must be one of {SOURCE_AUTHORITIES}")
    cleaned = value.strip().lower()
    if cleaned not in SOURCE_AUTHORITIES:
        raise ValueError(f"source_authority must be one of {SOURCE_AUTHORITIES}")
    return cleaned


def validate_importance(value: Any) -> float:
    if value is None:
        return 1.0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("importance must be a number between 0.1 and 5.0")
    val = float(value)
    if not (0.1 <= val <= 5.0):
        raise ValueError("importance must be between 0.1 and 5.0")
    return round(val, 4)


def validate_search_terms(terms: Any) -> list[str]:
    if terms is None:
        return []
    if isinstance(terms, str):
        terms = [part.strip() for part in terms.split(",") if part.strip()]
    if not isinstance(terms, (list, tuple)):
        raise ValueError("search_terms must be a list of strings")
    result: list[str] = []
    seen: set[str] = set()
    for raw in terms:
        if not isinstance(raw, str):
            raise ValueError("each search_term must be a string")
        cleaned = raw.strip()
        if not cleaned or "\x00" in cleaned:
            continue
        if len(cleaned) > MAX_TERM_LEN:
            cleaned = cleaned[:MAX_TERM_LEN]
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
        if len(result) >= MAX_SEARCH_TERMS:
            break
    return result
