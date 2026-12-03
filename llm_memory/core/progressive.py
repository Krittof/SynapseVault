"""Layer 1: 3-Layer Progressive Disclosure retrieval helpers (Index -> Timeline -> Details).

Inspired by progressive disclosure patterns for token-constrained MCP agents:
  - Layer 1 (`search_index`):   compact ~15-20 token metadata shortlist (ID, version, title, score).
  - Layer 2 (`get_timeline`):   chronological neighborhood + 1-hop typed relations around an anchor ID.
  - Layer 3 (`get_details`):    full memory payloads + optional revision history for chosen IDs only.
"""

from __future__ import annotations

from typing import Any, Iterable

from .relations import RelationsService
from .retrieval import AdaptiveRetriever
from .store import MemoryStore, NotFoundError

INDEX_TITLE_CHARS = 72


def _compact_title(content: str, max_chars: int = INDEX_TITLE_CHARS) -> str:
    flat = " ".join(str(content or "").split())
    if len(flat) <= max_chars:
        return flat
    return flat[: max_chars - 1].rstrip() + "…"


def _scope_permitted(scope: str, allowed_scopes: Iterable[str] | None) -> bool:
    if allowed_scopes is None:
        return True
    pats = list(allowed_scopes)
    if "*" in pats:
        return True
    for p in pats:
        if p == scope or (p.endswith(":*") and scope.startswith(p[:-1])):
            return True
    return False


class ProgressiveDisclosureService:
    """Stateless 3-layer progressive disclosure facade over `AdaptiveRetriever` + `MemoryStore`."""

    def __init__(
        self,
        store: MemoryStore,
        retriever: AdaptiveRetriever,
        relations: RelationsService | None = None,
    ) -> None:
        self.store = store
        self.retriever = retriever
        self.relations = relations if relations is not None else retriever.relations

    def search_index(
        self,
        query: str,
        *,
        scope: str | None = "personal",
        include_personal: bool = True,
        allowed_scopes: Iterable[str] | None = None,
        limit: int = 10,
        kind: str | None = None,
        mmr: bool = True,
        mmr_lambda: float = 0.72,
        as_of: float | None = None,
        include_superseded: bool = False,
        trace_client: str | None = None,
        trace_machine: str | None = None,
    ) -> dict[str, Any]:
        """Layer 1: Return lightweight index entries (~15-20 tokens/item) for agent triage."""
        res = self.retriever.search(
            query,
            scope=scope,
            include_personal=include_personal,
            allowed_scopes=allowed_scopes,
            limit=max(1, min(int(limit), 25)),
            kind=kind,
            mmr=mmr,
            mmr_lambda=mmr_lambda,
            as_of=as_of,
            include_superseded=include_superseded,
            record_trace=trace_client is not None,
            trace_client=trace_client,
            trace_machine=trace_machine,
            trace_channel="progressive_index",
        )
        entries = [
            {
                "id": int(r["id"]),
                "version": int(r["version"]),
                "scope": r["scope"],
                "kind": r["kind"],
                "topic": r.get("topic") or "",
                "pinned": bool(r.get("pinned", False)),
                "source_authority": r.get("source_authority", "agent_inferred"),
                "title": _compact_title(r["content"]),
                "score": r.get("score"),
                "match_channel": r.get("match_channel"),
                "conflict_with": r.get("contradiction_hints") or [],
                "updated_at": r["updated_at"],
            }
            for r in res["results"]
        ]
        return {
            "layer": "index",
            "tier": res["tier"],
            "degraded": res["degraded"],
            "reason": res["reason"],
            "mmr_applied": res.get("mmr_applied", False),
            "trace_id": res.get("trace_id"),
            "global_revision": res["global_revision"],
            "elapsed_ms": res["elapsed_ms"],
            "count": len(entries),
            "entries": entries,
            "next_step": "Call memory_timeline(memory_id) or memory_get(memory_ids=[...]) for full content.",
        }

    def get_timeline(
        self,
        memory_id: int,
        *,
        window: int = 3,
        allowed_scopes: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Layer 2: Return chronological siblings in the same scope + 1-hop typed relations."""
        anchor = self.store.get_memory(int(memory_id))
        if anchor is None or anchor["status"] != "active" or anchor["suppressed"]:
            raise NotFoundError(f"Active memory #{memory_id} not found")
        if not _scope_permitted(anchor["scope"], allowed_scopes):
            raise PermissionError(f"Scope '{anchor['scope']}' is not permitted")

        win = max(1, min(int(window), 10))
        same_scope = self.store.list_memories(scope=anchor["scope"], limit=500)
        # Sort chronologically ascending for clean before/after windowing
        same_scope.sort(key=lambda r: (str(r["created_at"]), int(r["id"])))
        idx = next((i for i, r in enumerate(same_scope) if int(r["id"]) == int(memory_id)), -1)
        if idx == -1:
            before, after = [], []
        else:
            before = same_scope[max(0, idx - win) : idx]
            after = same_scope[idx + 1 : idx + 1 + win]

        def _brief(r: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": int(r["id"]),
                "version": int(r["version"]),
                "kind": r["kind"],
                "topic": r.get("topic") or "",
                "pinned": bool(r.get("pinned", False)),
                "title": _compact_title(r["content"], max_chars=120),
                "source_client": r["source_client"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }

        rels = self.relations.list_relations(memory_id=int(memory_id), limit=30)
        revs = self.store.list_revisions(int(memory_id), limit=20)
        return {
            "layer": "timeline",
            "anchor": _brief(anchor),
            "before": [_brief(r) for r in before],
            "after": [_brief(r) for r in after],
            "relations": rels,
            "revision_count": len(revs),
        }

    def get_details(
        self,
        memory_ids: Iterable[int],
        *,
        include_revisions: bool = False,
        allowed_scopes: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Layer 3: Fetch full payloads ONLY for explicitly selected memory IDs."""
        ids: list[int] = []
        for raw in memory_ids:
            mid = int(raw)
            if mid >= 1 and mid not in ids:
                ids.append(mid)
            if len(ids) >= 20:
                break

        items: list[dict[str, Any]] = []
        missing_or_denied: list[int] = []
        for mid in ids:
            mem = self.store.get_memory(mid)
            if mem is None or mem["status"] == "forgotten" or not _scope_permitted(mem["scope"], allowed_scopes):
                missing_or_denied.append(mid)
                continue
            entry = dict(mem)
            entry["relations"] = self.relations.list_relations(memory_id=mid, limit=50)
            if include_revisions:
                entry["revisions"] = self.store.list_revisions(mid, limit=20)
            items.append(entry)

        return {
            "layer": "details",
            "count": len(items),
            "items": items,
            "missing_or_denied": missing_or_denied,
        }
