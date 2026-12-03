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
RESERVED_REVIEW_METADATA_KEYS = frozenset({
    "requires_human_confirm", "review_kind", "suggested_scope", "source_scope",
    "promoted_from", "suggested_kind", "source_authority", "detected_signals",
})


class StoreError(RuntimeError):
    """Base store error."""


class ConflictError(StoreError):
    """Raised on CAS version conflict or tombstone resurrection block."""


class NotFoundError(StoreError):
    """Raised when a requested record does not exist."""


class ScopeForbiddenError(PermissionError):
    """Raised when an operation attempts to access a scope forbidden by RBAC."""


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
    if "*" in cleaned:
        raise ValueError("scope must be a concrete scope name without wildcard '*'")
    if cleaned.lower().startswith("env:"):
        suffix = cleaned[4:].strip()
        if not suffix:
            raise ValueError("env scope must specify a non-empty machine slug (e.g. env:local)")
        return env_scope_for_machine(suffix)
    return "personal" if cleaned == "default" else cleaned


def build_scope_filter_sql(
    scopes: Iterable[str] | None, *, col: str = "scope", bound_machine: str | None = None
) -> tuple[str, list[str]] | None:
    """Build case-sensitive SQL scope + optional machine-bound `env:*` isolation clause."""
    env_clause: str | None = None
    env_params: list[str] = []
    if bound_machine is not None and str(bound_machine).strip():
        env_clause = f"(substr({col}, 1, 4) != 'env:' OR {col} = ?)"
        env_params.append(env_scope_for_machine(bound_machine))

    if scopes is None:
        return (env_clause, env_params) if env_clause else None

    exact: set[str] = set()
    prefixes: set[str] = set()
    unrestricted = False
    for raw in scopes:
        if not isinstance(raw, str) or not raw.strip():
            continue
        s = raw.strip()
        if s == "*":
            unrestricted = True
            break
        if s.endswith(":*") and len(s) > 2:
            prefixes.add(s[:-1])
        else:
            exact.add(normalize_scope(s))

    if unrestricted:
        return (env_clause, env_params) if env_clause else None

    parts: list[str] = []
    params: list[Any] = []
    if exact:
        ordered = sorted(exact)
        parts.append(f"{col} IN ({','.join('?' for _ in ordered)})")
        params.extend(ordered)
    for pref in sorted(prefixes):
        parts.append(f"substr({col}, 1, ?) = ?")
        params.extend([len(pref), pref])
    if not parts:
        return ("1=0", [])
    clause = "(" + " OR ".join(parts) + ")"
    if env_clause:
        clause = f"({clause} AND {env_clause})"
        params.extend(env_params)
    return (clause, params)


def slugify_workspace(workspace: str | None) -> str:
    if not isinstance(workspace, str) or not workspace.strip():
        return "personal"
    leaf = workspace.strip().replace("\\", "/").rstrip("/").split("/")[-1]
    slug = _SLUG_RE.sub("-", leaf.lower()).strip("-")
    return f"project:{slug[:96]}" if slug else "personal"


def env_scope_for_machine(machine: str | None) -> str:
    """Normalize a machine identifier into canonical `env:<machine-slug>` scope."""
    raw = str(machine or "local").strip().lower()
    slug = _SLUG_RE.sub("-", raw).strip("-")
    return f"env:{(slug or 'local')[:96]}"


def classify_scope_kind(scope: str | None) -> str:
    """Return canonical module kind for a scope: core | env | project | scope."""
    norm = normalize_scope(scope)
    if norm == "personal":
        return "core"
    if norm.startswith("env:"):
        return "env"
    if norm.startswith("project:"):
        return "project"
    return "scope"


def scope_matches_patterns(
    scope: str, patterns: Iterable[str] | None, *, bound_machine: str | None = None
) -> bool:
    """Safely check concrete scope against allowed_scopes + optional machine-bound `env:*` isolation."""
    norm = normalize_scope(scope)
    if bound_machine is not None and str(bound_machine).strip():
        if norm.startswith("env:") and norm != env_scope_for_machine(bound_machine):
            return False
    if patterns is None:
        return True
    for raw in patterns:
        if not isinstance(raw, str) or not raw.strip():
            continue
        p = raw.strip()
        if p == "*":
            return True
        if p.endswith(":*") and len(p) > 2:
            if norm.startswith(p[:-1]):
                return True
        elif "*" not in p and normalize_scope(p) == norm:
            return True
    return False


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
