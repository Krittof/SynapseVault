"""Governance policy, lightweight global persona core, and optional feature toggles.

Stored compactly in `library_meta` (keys: `governance_policy_v2`, `persona_core_v2`,
`persona_observer_enabled`) with zero extra tables and zero external dependencies.
"""

from __future__ import annotations

import json
from typing import Any, Iterable

from .budget import (
    RECALL_BUDGET_PRESETS,
    default_recall_budget,
    merge_recall_budget,
    normalize_recall_budget,
    resolve_recall_budget,
)
from .db import utc_now
from .policy import check_blocked_terms, check_secret_safety
from .store import MemoryStore, validate_label

GOVERNANCE_META_KEY = "governance_policy_v2"
PERSONA_META_KEY = "persona_core_v2"
PERSONA_OBSERVER_KEY = "persona_observer_enabled"

MAX_PERSONA_CONTENT = 8000
MAX_BLOCKED_TERMS = 50
MAX_BLOCKED_TERM_LEN = 160


def default_governance_policy() -> dict[str, Any]:
    return {
        "config_version": 2,
        "auto_inject": True,
        "default_client_included": True,
        "default_machine_included": True,
        "clients": {},   # source_client -> {"included": bool, "auto_consolidate": bool, "note": str}
        "machines": {},  # machine -> {"included": bool, "auto_consolidate": bool, "note": str}
        "scopes": {},    # scope -> {"included": bool, "auto_consolidate": bool, "note": str}
        "topics": {},    # topic -> {"included": bool, "auto_consolidate": bool, "note": str}
        "recall_budget": default_recall_budget(),
    }


def _clean_source_rules(raw: Any, key_name: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not isinstance(raw, dict):
        return out
    for k, rule in raw.items():
        if not isinstance(k, str) or not k.strip() or not isinstance(rule, dict):
            continue
        try:
            clean_k = validate_label(k.strip(), key_name)
        except ValueError:
            continue
        entry: dict[str, Any] = {
            "included": bool(rule.get("included", True)),
            "auto_consolidate": bool(rule.get("auto_consolidate", True)),
            "note": str(rule.get("note") or "")[:160],
        }
        dname = str(rule.get("display_name") or "").strip()[:80]
        if dname:
            entry["display_name"] = dname
        out[clean_k] = entry
    return out


def normalize_governance_policy(raw: dict[str, Any] | None) -> dict[str, Any]:
    base = default_governance_policy()
    if not isinstance(raw, dict):
        return base
    if type(raw.get("auto_inject")) is bool:
        base["auto_inject"] = raw["auto_inject"]
    if type(raw.get("default_client_included")) is bool:
        base["default_client_included"] = raw["default_client_included"]
    if type(raw.get("default_machine_included")) is bool:
        base["default_machine_included"] = raw["default_machine_included"]
    base["clients"] = _clean_source_rules(raw.get("clients"), "source_client")
    base["machines"] = _clean_source_rules(raw.get("machines"), "machine")
    base["scopes"] = _clean_source_rules(raw.get("scopes"), "scope")
    base["topics"] = _clean_source_rules(raw.get("topics"), "topic")
    base["recall_budget"] = normalize_recall_budget(raw.get("recall_budget"))
    return base


def load_governance(store: MemoryStore) -> dict[str, Any]:
    raw = store.get_meta_value(GOVERNANCE_META_KEY, "")
    if not raw:
        return default_governance_policy()
    try:
        return normalize_governance_policy(json.loads(raw))
    except json.JSONDecodeError:
        return default_governance_policy()


def save_governance(store: MemoryStore, updates: dict[str, Any], *, replace: bool = False) -> dict[str, Any]:
    if not isinstance(updates, dict):
        raise ValueError("governance updates must be a JSON object")
    with store.db.write():
        current = default_governance_policy() if replace else load_governance(store)
        merged = dict(current)
        for k in ("auto_inject", "default_client_included", "default_machine_included"):
            if k in updates:
                merged[k] = updates[k]
        for bucket in ("clients", "machines", "scopes", "topics"):
            if bucket in updates and isinstance(updates[bucket], dict):
                if replace:
                    merged[bucket] = updates[bucket]
                else:
                    bmap = dict(current.get(bucket) or {})
                    for name, rule in updates[bucket].items():
                        if rule is None:
                            bmap.pop(name, None)
                        elif isinstance(rule, dict):
                            existing = dict(bmap.get(name) or {"included": True, "auto_consolidate": True, "note": ""})
                            existing.update(rule)
                            bmap[name] = existing
                    merged[bucket] = bmap
        if "recall_budget" in updates and isinstance(updates["recall_budget"], dict):
            if replace:
                merged["recall_budget"] = normalize_recall_budget(updates["recall_budget"])
            else:
                merged["recall_budget"] = merge_recall_budget(current.get("recall_budget") or {}, updates["recall_budget"])
        normalized = normalize_recall_budget(merged["recall_budget"])
        merged["recall_budget"] = normalized
        normalized_pol = normalize_governance_policy(merged)
        store.set_meta_value(
            GOVERNANCE_META_KEY,
            json.dumps(normalized_pol, ensure_ascii=False, separators=(",", ":")),
            bump_revision=True,
        )
        return normalized_pol


def is_machine_included(policy: dict[str, Any], machine: str | None) -> bool:
    name = (machine or "").strip()
    machines = policy.get("machines") or {}
    if name and name in machines:
        return bool(machines[name].get("included", True))
    return bool(policy.get("default_machine_included", True))


def is_client_included(policy: dict[str, Any], source_client: str | None) -> bool:
    name = (source_client or "").strip()
    clients = policy.get("clients") or {}
    if name and name in clients:
        return bool(clients[name].get("included", True))
    return bool(policy.get("default_client_included", True))


def is_scope_included(policy: dict[str, Any], scope: str | None) -> bool:
    name = (scope or "").strip()
    scopes = policy.get("scopes") or {}
    if name and name in scopes:
        return bool(scopes[name].get("included", True))
    return True


def is_topic_included(policy: dict[str, Any], topic: str | None) -> bool:
    name = (topic or "").strip()
    topics = policy.get("topics") or {}
    if name and name in topics:
        return bool(topics[name].get("included", True))
    return True


def is_record_included(
    policy: dict[str, Any],
    *,
    source_client: str | None = None,
    machine: str | None = None,
    scope: str | None = None,
    topic: str | None = None,
) -> bool:
    return (
        is_client_included(policy, source_client)
        and is_machine_included(policy, machine)
        and is_scope_included(policy, scope)
        and is_topic_included(policy, topic)
    )


def is_record_auto_consolidate(
    policy: dict[str, Any],
    *,
    source_client: str | None = None,
    machine: str | None = None,
) -> bool:
    if not is_record_included(policy, source_client=source_client, machine=machine):
        return False
    m = (machine or "").strip()
    machines = policy.get("machines") or {}
    if m and m in machines and not machines[m].get("auto_consolidate", True):
        return False
    c = (source_client or "").strip()
    clients = policy.get("clients") or {}
    if c and c in clients and not clients[c].get("auto_consolidate", True):
        return False
    return True


# --- Lightweight Global Persona Core (persona_core_v2) ---

def default_persona_state() -> dict[str, Any]:
    return {
        "revision": 0,
        "locked": False,
        "draft": {"content": "", "blocked_terms": []},
        "published": None,
    }


def validate_blocked_terms(terms: Iterable[str] | None) -> list[str]:
    if terms is None:
        return []
    if isinstance(terms, (str, bytes)) or not isinstance(terms, (list, tuple, set)):
        raise ValueError("blocked_terms must be a list of strings")
    clean: list[str] = []
    seen: set[str] = set()
    for raw in terms:
        if not isinstance(raw, str):
            raise ValueError("each blocked_term must be a string")
        val = raw.strip()
        if not val or "\x00" in val or len(val) > MAX_BLOCKED_TERM_LEN:
            raise ValueError(f"invalid blocked_term (must be 1..{MAX_BLOCKED_TERM_LEN} non-NUL chars)")
        key = val.casefold()
        if key not in seen:
            seen.add(key)
            clean.append(val)
    if len(clean) > MAX_BLOCKED_TERMS:
        raise ValueError(f"blocked_terms cannot exceed {MAX_BLOCKED_TERMS} items")
    return clean


def validate_persona_content(content: Any) -> str:
    if not isinstance(content, str) or "\x00" in content or len(content) > MAX_PERSONA_CONTENT:
        raise ValueError(f"persona content must be a string of <= {MAX_PERSONA_CONTENT} non-NUL chars")
    if check_secret_safety(content) is not None:
        raise ValueError("persona content cannot contain secrets or credentials")
    return content


def load_persona(store: MemoryStore) -> dict[str, Any]:
    raw = store.get_meta_value(PERSONA_META_KEY, "")
    if not raw:
        return default_persona_state()
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return default_persona_state()
    except json.JSONDecodeError:
        return default_persona_state()

    draft_in = parsed.get("draft") if isinstance(parsed.get("draft"), dict) else {}
    pub_in = parsed.get("published") if isinstance(parsed.get("published"), dict) else None
    state: dict[str, Any] = {
        "revision": max(0, int(parsed.get("revision") or 0)),
        "locked": bool(parsed.get("locked", False)),
        "draft": {
            "content": str(draft_in.get("content") or ""),
            "blocked_terms": [
                str(t).strip() for t in (draft_in.get("blocked_terms") or [])
                if isinstance(t, str) and t.strip()
            ][:MAX_BLOCKED_TERMS],
        },
        "published": None,
    }
    if pub_in is not None and isinstance(pub_in.get("version"), int) and pub_in["version"] >= 1:
        p_content = str(pub_in.get("content") or "")
        if p_content.strip():
            state["published"] = {
                "version": int(pub_in["version"]),
                "content": p_content,
                "blocked_terms": [
                    str(t).strip() for t in (pub_in.get("blocked_terms") or [])
                    if isinstance(t, str) and t.strip()
                ][:MAX_BLOCKED_TERMS],
                "published_at": str(pub_in.get("published_at") or ""),
            }
    return state


def _save_persona_state(store: MemoryStore, state: dict[str, Any]) -> dict[str, Any]:
    store.set_meta_value(
        PERSONA_META_KEY,
        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
        bump_revision=True,
    )
    return state


def update_persona(
    store: MemoryStore,
    *,
    content: str | None = None,
    blocked_terms: Iterable[str] | None = None,
    publish: bool | None = None,
    unpublish: bool = False,
    locked: bool | None = None,
) -> dict[str, Any]:
    """Update persona draft, blocked_terms, lock state, or publish/unpublish."""
    state = load_persona(store)
    if locked is not None:
        if type(locked) is not bool:
            raise ValueError("locked must be a boolean")
        state["locked"] = locked
        state["revision"] += 1
        if content is None and blocked_terms is None and publish is None and not unpublish:
            return _save_persona_state(store, state)

    if state["locked"] and (content is not None or blocked_terms is not None or publish or unpublish):
        raise PermissionError("persona is locked; unlock before modifying")

    changed = False
    if content is not None:
        state["draft"]["content"] = validate_persona_content(content)
        changed = True
    if blocked_terms is not None:
        state["draft"]["blocked_terms"] = validate_blocked_terms(blocked_terms)
        changed = True

    if unpublish:
        state["published"] = None
        changed = True
    elif publish:
        draft_text = state["draft"]["content"].strip()
        if not draft_text:
            raise ValueError("cannot publish empty persona draft")
        prev_ver = int(state["published"]["version"]) if state.get("published") else 0
        state["published"] = {
            "version": prev_ver + 1,
            "content": state["draft"]["content"],
            "blocked_terms": list(state["draft"]["blocked_terms"]),
            "published_at": utc_now(),
        }
        changed = True

    if changed:
        state["revision"] += 1
        return _save_persona_state(store, state)
    return state


def active_blocked_terms(store: MemoryStore) -> list[str]:
    """Union of published and draft blocked_terms for safety filtering."""
    state = load_persona(store)
    merged: list[str] = []
    seen: set[str] = set()
    sources = [state["draft"].get("blocked_terms") or []]
    if state.get("published"):
        sources.append(state["published"].get("blocked_terms") or [])
    for src in sources:
        for term in src:
            key = term.casefold()
            if key not in seen:
                seen.add(key)
                merged.append(term)
    return merged


def is_content_eligible_for_persona(content: str, persona_state: dict[str, Any]) -> bool:
    """Return False if content hits any published blocked_term."""
    pub = persona_state.get("published")
    if not isinstance(pub, dict):
        return True
    return check_blocked_terms(content, pub.get("blocked_terms") or ()) is None


def compile_persona_for_host(persona_state: dict[str, Any]) -> dict[str, Any]:
    """Compile exact 3-key persona payload expected by dsh `adapter/host-context.mjs`."""
    pub = persona_state.get("published")
    if not isinstance(pub, dict) or not isinstance(pub.get("version"), int) or pub["version"] < 1:
        return {"version": None, "content": "", "blocked_terms": []}
    content = str(pub.get("content") or "")
    if not content.strip():
        return {"version": None, "content": "", "blocked_terms": []}
    return {
        "version": int(pub["version"]),
        "content": content,
        "blocked_terms": list(pub.get("blocked_terms") or []),
    }


# --- Optional Persona Observer Feature Toggle (default OFF) ---

def is_persona_observer_enabled(store: MemoryStore) -> bool:
    return store.get_meta_value(PERSONA_OBSERVER_KEY, "0") == "1"


def set_persona_observer_enabled(store: MemoryStore, enabled: bool) -> dict[str, Any]:
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    store.set_meta_value(PERSONA_OBSERVER_KEY, "1" if enabled else "0", bump_revision=True)
    return {"enabled": enabled, "global_revision": store.global_revision()}
