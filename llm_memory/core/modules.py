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

import json
from typing import Any, Iterable

from .db import sha256_text, utc_now
from .governance import active_blocked_terms, is_scope_included, is_topic_included, load_governance, save_governance
from .policy import assert_content_safe
from .relations import RelationsService
from .store import (
    ConflictError,
    MemoryStore,
    NotFoundError,
    normalize_scope,
    validate_content,
    validate_importance,
    validate_kind,
    validate_label,
    validate_search_terms,
    validate_source_authority,
)

MODULE_ACTIONS = ("unmount", "remount", "suppress", "restore", "forget", "rename")


def reclassify_memory(
    store: MemoryStore,
    memory_id: int,
    *,
    scope: str | None = None,
    kind: str | None = None,
    topic: str | None = None,
    source_authority: str | None = None,
    importance: float | None = None,
    content: str | None = None,
    search_terms: Any = None,
    expected_version: int | None = None,
    actor: str = "admin",
) -> dict[str, Any]:
    """In-place reclassify or move a memory across scopes/kinds/topics while preserving ID & history."""
    if type(memory_id) is not int or memory_id < 1:
        raise ValueError("memory_id must be a positive integer")
    actor, now = validate_label(actor, "actor"), utc_now()
    new_scope = normalize_scope(scope) if (scope is not None and str(scope).strip()) else None
    new_kind = validate_kind(kind) if (kind is not None and str(kind).strip()) else None
    new_topic = validate_label(topic, "topic", allow_empty=True) if topic is not None else None
    new_auth = validate_source_authority(source_authority) if (source_authority is not None and str(source_authority).strip()) else None
    new_imp = validate_importance(importance) if importance is not None else None
    new_content = validate_content(content) if content is not None else None
    new_terms = validate_search_terms(search_terms) if search_terms is not None else None

    if new_content is not None or new_terms is not None or new_topic is not None:
        assert_content_safe(new_content or "", new_terms, blocked_terms=active_blocked_terms(store), topic=new_topic)

    with store.db.write() as conn:
        row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        if row is None:
            raise NotFoundError(f"Memory #{memory_id} not found")
        if row["status"] != "active":
            raise ConflictError(f"Memory #{memory_id} is not active")
        if expected_version is not None and int(row["version"]) != int(expected_version):
            raise ConflictError(f"CAS version mismatch for memory #{memory_id}: expected {expected_version}, got {row['version']}")

        eff_scope = new_scope if new_scope is not None else row["scope"]
        eff_kind = new_kind if new_kind is not None else row["kind"]
        eff_topic = new_topic if new_topic is not None else row["topic"]
        eff_auth = new_auth if new_auth is not None else (row["source_authority"] or "agent_inferred")
        eff_imp = new_imp if new_imp is not None else float(row["importance"] or 1.0)
        eff_content = new_content if new_content is not None else row["content"]
        eff_terms_json = json.dumps(new_terms, ensure_ascii=False) if new_terms is not None else row["search_terms"]
        eff_digest = sha256_text(eff_content)

        if eff_kind == "persona" and int(row["suppressed"]) == 1:
            raise ConflictError("Cannot reclassify a suppressed memory to `persona`; restore it first")

        content_changed = eff_content != row["content"]
        terms_changed = eff_terms_json != row["search_terms"]
        if eff_scope != row["scope"] or eff_digest != row["content_sha256"]:
            tomb = conn.execute(
                "SELECT memory_id FROM memory_tombstones WHERE scope=? AND content_sha256=?",
                (eff_scope, eff_digest),
            ).fetchone()
            if tomb is not None:
                raise ConflictError(f"Target scope '{eff_scope}' has tombstone #{tomb['memory_id']} for this content")
            dup = conn.execute(
                "SELECT id FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ? LIMIT 1",
                (eff_scope, eff_digest, memory_id),
            ).fetchone()
            if dup is not None:
                raise ConflictError(f"Target scope '{eff_scope}' already has active memory #{dup['id']} with identical content")

        new_ver = int(row["version"]) + (1 if (content_changed or terms_changed) else 0)
        rev = store.db.bump_revision(conn)
        conn.execute(
            """
            UPDATE memories
            SET scope=?, kind=?, topic=?, source_authority=?, importance=?,
                content=?, search_terms=?, content_sha256=?, version=?, updated_rev=?, updated_at=?
            WHERE id=?
            """,
            (eff_scope, eff_kind, eff_topic, eff_auth, eff_imp, eff_content, eff_terms_json, eff_digest, new_ver, rev, now, memory_id),
        )
        if content_changed:
            conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (memory_id,))
        conn.execute(
            "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
            "VALUES(?, ?, 'reclassify', ?, ?, ?, ?)",
            (memory_id, new_ver, eff_content, eff_terms_json, actor, now),
        )
        updated = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
    if content_changed:
        store.vectors.evict_memory(memory_id)
    return {**store._row_to_dict(updated), "global_revision": rev}


def promote_memory_to_global(
    store: MemoryStore,
    relations: RelationsService,
    memory_id: int,
    *,
    content: str | None = None,
    kind: str = "user_profile",
    topic: str | None = None,
    search_terms: Any = None,
    source_authority: str = "human_verified",
    actor: str = "admin",
) -> dict[str, Any]:
    """Promote a project memory into reusable global `personal` memory (never auto-pinned) + `elaborates` edge."""
    src = store.get_memory(memory_id)
    if src is None:
        raise NotFoundError(f"Memory #{memory_id} not found")
    if src["status"] != "active":
        raise ConflictError(f"Memory #{memory_id} is forgotten")
    eff_content = validate_content(content if content is not None else src["content"])
    eff_terms = validate_search_terms(search_terms if search_terms is not None else src.get("search_terms"))
    assert_content_safe(eff_content, eff_terms, blocked_terms=active_blocked_terms(store))
    eff_topic = validate_label(topic if topic is not None else (src.get("topic") or ""), "topic", allow_empty=True)
    eff_kind = validate_kind(kind)
    eff_auth = validate_source_authority(source_authority)

    created = store.add_memory(
        eff_content,
        kind=eff_kind,
        scope="personal",
        search_terms=eff_terms,
        topic=eff_topic,
        source_client=actor,
        machine=src.get("machine") or "local",
        session_ref=f"promoted_from:{src['scope'][:96]}:#{memory_id}"[:128],
        pinned=False,
        importance=float(src.get("importance") or 1.0),
        source_authority=eff_auth,
        actor=actor,
    )
    rel = None
    if int(created["id"]) != int(memory_id):
        try:
            rel = relations.add_relation(int(created["id"]), int(memory_id), "elaborates", weight=1.0, confirmed=True)
        except Exception:
            rel = None
    return {"promoted": created, "source_memory_id": memory_id, "relation": rel}


from .validators import scope_matches_patterns as _scope_allowed


def list_memory_modules(
    store: MemoryStore,
    *,
    allowed_scopes: Iterable[str] | None = None,
    bound_machine: str | None = None,
) -> dict[str, Any]:
    """List Core (`personal`), Machine Env (`env:*`), Project Scopes (`project:*`), and Topic Packs with mount status."""
    gov = load_governance(store)
    pats = list(allowed_scopes) if allowed_scopes is not None else None
    rows = [
        r for r in store.list_memories(scope=None, bound_machine=bound_machine, include_suppressed=True, include_forgotten=False, limit=10_000)
        if _scope_allowed(str(r.get("scope") or "personal"), pats, bound_machine=bound_machine)
    ]

    by_scope: dict[str, list[dict[str, Any]]] = {}
    by_topic: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        sc = str(r.get("scope") or "personal")
        by_scope.setdefault(sc, []).append(r)
        tp = str(r.get("topic") or "").strip()
        if tp:
            by_topic.setdefault(tp, []).append(r)

    # Include unmounted scopes/topics from governance ONLY if permitted by allowed_scopes & bound_machine
    for sc_name in (gov.get("scopes") or {}).keys():
        if _scope_allowed(sc_name, pats, bound_machine=bound_machine):
            by_scope.setdefault(sc_name, [])
    if pats is None or "*" in pats:
        for tp_name in (gov.get("topics") or {}).keys():
            by_topic.setdefault(tp_name, [])

    # Map scope -> real workspace directory from source_sessions so users can tell which project each pack belongs to
    scope_workspace: dict[str, str] = {}
    for sess in store.list_source_sessions(limit=200):
        sc_m = str(sess.get("mapped_scope") or "").strip()
        ws = str(sess.get("workspace") or "").strip()
        if sc_m and ws and sc_m not in scope_workspace:
            scope_workspace[sc_m] = ws

    def _summarize(name: str, items: list[dict[str, Any]], *, module_type: str, mounted: bool) -> dict[str, Any]:
        active = sum(1 for x in items if not x.get("suppressed"))
        suppressed = sum(1 for x in items if x.get("suppressed"))
        pinned = sum(1 for x in items if not x.get("suppressed") and x.get("pinned"))
        human = sum(1 for x in items if not x.get("suppressed") and x.get("source_authority") == "human_verified")
        latest = max((str(x.get("updated_at") or "") for x in items), default="")
        rule_bucket = "scopes" if module_type in ("core", "env", "scope") else "topics"
        rule = (gov.get(rule_bucket) or {}).get(name) or {}
        note = str(rule.get("note") or "")
        display_name = str(rule.get("display_name") or "")
        first_active = next((x for x in items if not x.get("suppressed")), items[0] if items else None)
        sample_excerpt = str((first_active or {}).get("content") or "").strip()[:80]
        return {
            "name": name,
            "display_name": display_name,
            "workspace_path": scope_workspace.get(name, "") if module_type in ("core", "env", "scope") else "",
            "sample_excerpt": sample_excerpt,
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

    env_packs = [
        _summarize(sc, items, module_type="env", mounted=is_scope_included(gov, sc))
        for sc, items in by_scope.items()
        if sc.startswith("env:")
    ]
    env_packs.sort(key=lambda x: (not x["mounted"], -x["active"], x["name"]))

    scope_packs = [
        _summarize(sc, items, module_type="scope", mounted=is_scope_included(gov, sc))
        for sc, items in by_scope.items()
        if not sc.startswith("env:")
    ]
    scope_packs.sort(key=lambda x: (not x["mounted"], -x["active"], x["name"]))

    topic_packs = [
        _summarize(tp, items, module_type="topic", mounted=is_topic_included(gov, tp))
        for tp, items in by_topic.items()
    ]
    topic_packs.sort(key=lambda x: (not x["mounted"], -x["active"], x["name"]))

    return {
        "core": core_summary,
        "envs": env_packs,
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
    display_name: str | None = None,
    actor: str = "admin",
    reason: str = "",
) -> dict[str, Any]:
    """Execute a modular pack action (`unmount`, `remount`, `suppress`, `restore`, `forget`, `rename`)."""
    act = str(action or "").strip().lower()
    if act not in MODULE_ACTIONS:
        raise ValueError(f"action must be one of {MODULE_ACTIONS}")

    clean_scope = normalize_scope(scope) if (scope is not None and str(scope).strip()) else None
    clean_topic = validate_label(topic, "topic") if (topic is not None and str(topic).strip()) else None
    if not clean_scope and not clean_topic:
        raise ValueError("Provide at least one of `scope` or `topic` to target a memory module")

    if act == "rename":
        if clean_scope and clean_topic:
            raise ValueError("Specify either `scope` OR `topic` (not both) for rename")
        dname = str(display_name or "").strip()[:80]
        note = str(reason or "").strip()[:160]
        rule_patch = {"display_name": dname, "note": note}
        updates = {"topics": {clean_topic: rule_patch}} if clean_topic else {"scopes": {clean_scope: rule_patch}}
        gov = save_governance(store, updates)
        return {
            "action": "rename", "scope": clean_scope, "topic": clean_topic,
            "display_name": dname, "note": note, "affected": 0,
            "governance": gov, "global_revision": store.global_revision(),
        }

    # Non-destructive mount / unmount via governance_policy_v2
    if act in ("unmount", "remount"):
        if clean_scope and clean_topic:
            raise ValueError("Specify either `scope` OR `topic` (not both) for unmount/remount")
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


__all__ = [
    "MODULE_ACTIONS",
    "reclassify_memory",
    "promote_memory_to_global",
    "list_memory_modules",
    "apply_module_action",
]
