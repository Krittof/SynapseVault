"""Layer 1: Modular Memory Packs (Core `personal` vs Project Scopes & Topic Packs).

Lets users cleanly separate evergreen core memories (`personal`) from project/client-specific
memory packs (`project:<slug>` scopes or named `topic` packs), and when a client task finishes:
  - `unmount` / `remount`: Instant, zero-loss live toggle in `governance_policy_v2` (stops/resumes
    all recall injection without deleting a single row).
  - `suppress` / `restore`: Batch soft-archive or restore all non-persona memories in the pack.
  - `forget` (Admin-only): Batch permanent forget + anti-resurrection tombstones for a finished
    project/topic pack, with a hard guardrail blocking accidental batch-forget of `scope="personal"`.
"""

from __future__ import annotations

from typing import Any, Iterable

from .governance import is_scope_included, is_topic_included, load_governance, save_governance
from .store import MemoryStore, normalize_scope, validate_label

MODULE_ACTIONS = ("unmount", "remount", "suppress", "restore", "forget")


def list_memory_modules(
    store: MemoryStore,
    *,
    allowed_scopes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """List Core (`personal`), Project Scopes (`project:*`), and Topic Packs with mount status."""
    gov = load_governance(store)
    scopes_filter = None
    if allowed_scopes is not None and "*" not in set(allowed_scopes):
        scopes_filter = [s for s in allowed_scopes if s != "*" and not s.endswith(":*")]
    rows = store.list_memories(
        scope=None,
        scopes=scopes_filter,
        include_suppressed=True,
        include_forgotten=False,
        limit=10_000,
    )

    by_scope: dict[str, list[dict[str, Any]]] = {}
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        sc = str(r.get("scope") or "personal")
        by_scope.setdefault(sc, []).append(r)
        tp = str(r.get("topic") or "").strip()
        if tp:
            by_topic.setdefault(tp, []).append(r)

    # Also include unmounted scopes/topics that exist in governance policy even if 0 rows match
    for sc_name in (gov.get("scopes") or {}).keys():
        by_scope.setdefault(sc_name, [])
    for tp_name in (gov.get("topics") or {}).keys():
        by_topic.setdefault(tp_name, [])

    def _summarize(name: str, items: list[dict[str, Any]], *, module_type: str, mounted: bool) -> dict[str, Any]:
        active = sum(1 for x in items if not x.get("suppressed"))
        suppressed = sum(1 for x in items if x.get("suppressed"))
        pinned = sum(1 for x in items if not x.get("suppressed") and x.get("pinned"))
        human = sum(1 for x in items if not x.get("suppressed") and x.get("source_authority") == "human_verified")
        latest = max((str(x.get("updated_at") or "") for x in items), default="")
        rule_bucket = "scopes" if module_type in ("core", "scope") else "topics"
        note = str(((gov.get(rule_bucket) or {}).get(name) or {}).get("note") or "")
        return {
            "name": name,
            "module_type": module_type,
            "mounted": bool(mounted),
            "total": len(items),
            "active": active,
            "suppressed": suppressed,
            "pinned": pinned,
            "human_verified": human,
            "latest_updated_at": latest,
            "note": note,
        }

    core_items = by_scope.pop("personal", [])
    core_summary = _summarize("personal", core_items, module_type="core", mounted=is_scope_included(gov, "personal"))

    scope_packs = [
        _summarize(sc, items, module_type="scope", mounted=is_scope_included(gov, sc))
        for sc, items in by_scope.items()
    ]
    scope_packs.sort(key=lambda x: (not x["mounted"], -x["active"], x["name"]))

    topic_packs = [
        _summarize(tp, items, module_type="topic", mounted=is_topic_included(gov, tp))
        for tp, items in by_topic.items()
    ]
    topic_packs.sort(key=lambda x: (not x["mounted"], -x["active"], x["name"]))

    return {
        "core": core_summary,
        "scopes": scope_packs,
        "topics": topic_packs,
        "global_revision": store.global_revision(),
    }


def apply_module_action(
    store: MemoryStore,
    *,
    action: str,
    scope: str | None = None,
    topic: str | None = None,
    actor: str = "admin",
    reason: str = "",
) -> dict[str, Any]:
    """Execute a modular pack action (`unmount`, `remount`, `suppress`, `restore`, `forget`)."""
    act = str(action or "").strip().lower()
    if act not in MODULE_ACTIONS:
        raise ValueError(f"action must be one of {MODULE_ACTIONS}")

    clean_scope = normalize_scope(scope) if (scope is not None and str(scope).strip()) else None
    clean_topic = validate_label(topic, "topic") if (topic is not None and str(topic).strip()) else None
    if not clean_scope and not clean_topic:
        raise ValueError("Provide at least one of `scope` or `topic` to target a memory module")

    # Non-destructive mount / unmount via governance_policy_v2
    if act in ("unmount", "remount"):
        included = act == "remount"
        updates: dict[str, Any] = {}
        note = str(reason or ("Unmounted finished task module" if not included else ""))[:160]
        if clean_topic:
            updates["topics"] = {clean_topic: {"included": included, "note": note}}
        elif clean_scope:
            updates["scopes"] = {clean_scope: {"included": included, "note": note}}
        gov = save_governance(store, updates)
        return {
            "action": act,
            "scope": clean_scope,
            "topic": clean_topic,
            "mounted": included,
            "affected": 0,
            "skipped_persona": 0,
            "governance": gov,
            "global_revision": store.global_revision(),
        }

    # Guardrail: never allow batch permanent forget of whole `personal` core without a topic
    if act == "forget" and clean_scope == "personal" and not clean_topic:
        raise ValueError(
            "Batch permanent forget on the entire `personal` core scope is blocked for safety; "
            "specify a `topic`, use `unmount`/`suppress`, or forget individual memories by ID."
        )

    rows = store.list_memories(
        scope=clean_scope,
        include_suppressed=(act in ("restore", "forget")),
        include_forgotten=False,
        topic=clean_topic,
        limit=10_000,
    )

    affected = 0
    skipped_persona = 0
    eff_reason = str(reason or f"module_{act}:{clean_scope or ''}/{clean_topic or ''}").strip()[:240]
    for r in rows:
        mid = int(r["id"])
        if act == "suppress":
            if r.get("kind") == "persona":
                skipped_persona += 1
                continue
            if not r.get("suppressed"):
                store.set_suppressed(mid, True, actor=actor)
                affected += 1
        elif act == "restore":
            if r.get("suppressed"):
                store.set_suppressed(mid, False, actor=actor)
                affected += 1
        elif act == "forget":
            if r.get("kind") == "persona":
                skipped_persona += 1
                continue
            store.forget_memory(mid, reason=eff_reason, actor=actor)
            affected += 1

    return {
        "action": act,
        "scope": clean_scope,
        "topic": clean_topic,
        "affected": affected,
        "skipped_persona": skipped_persona,
        "global_revision": store.global_revision(),
    }


__all__ = ["MODULE_ACTIONS", "list_memory_modules", "apply_module_action"]
