"""Layer 1: Directed 1-hop memory relations & dynamic topic view aggregation.

Decoupled from `core/store.py` for high cohesion.
Replaces v1.0's heavy `claim_groups` and `topic_pages` sidecars by dynamically aggregating
`memories.topic` + `supersedes`/`contradicts` edges + `memory_revisions`.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

from .db import utc_now
from .store import MemoryStore, NotFoundError, RELATION_TYPES, normalize_scope, validate_label
from .validators import scope_matches_patterns


class RelationsService:
    """Manages 1-hop typed relations and dynamic topic views over `MemoryStore`."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self.db = store.db

    def add_relation(
        self,
        source_id: int,
        target_id: int,
        relation_type: str = "related",
        *,
        weight: float = 1.0,
        confirmed: bool = True,
    ) -> dict[str, Any]:
        if type(source_id) is not int or type(target_id) is not int or source_id < 1 or target_id < 1:
            raise ValueError("source_id and target_id must be positive integers")
        if source_id == target_id:
            raise ValueError("self-relations are not allowed")
        if relation_type not in RELATION_TYPES:
            raise ValueError(f"relation_type must be one of {RELATION_TYPES}")
        w = float(weight)
        if not math.isfinite(w) or not (0.0 < w <= 10.0):
            raise ValueError("weight must be in (0, 10]")
        now = utc_now()
        with self.db.write() as conn:
            for mid in (source_id, target_id):
                if conn.execute("SELECT 1 FROM memories WHERE id=? AND status='active'", (mid,)).fetchone() is None:
                    raise NotFoundError(f"Active memory #{mid} not found")
            rev = self.db.bump_revision(conn)
            conn.execute(
                """
                INSERT INTO memory_relations(source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at)
                VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_id, target_id, relation_type) DO UPDATE SET
                    weight=excluded.weight, confirmed=excluded.confirmed, updated_rev=excluded.updated_rev
                """,
                (source_id, target_id, relation_type, w, 1 if confirmed else 0, rev, now),
            )
            row = conn.execute(
                "SELECT * FROM memory_relations WHERE source_id=? AND target_id=? AND relation_type=?",
                (source_id, target_id, relation_type),
            ).fetchone()
        return {
            "id": int(row["id"]),
            "source_id": int(row["source_id"]),
            "target_id": int(row["target_id"]),
            "relation_type": row["relation_type"],
            "weight": float(row["weight"]),
            "confirmed": bool(row["confirmed"]),
            "updated_rev": int(row["updated_rev"]),
            "created_at": row["created_at"],
            "global_revision": rev,
        }

    def list_relations(self, *, memory_id: int | None = None, limit: int = 500) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 2000))
        with self.db.read() as conn:
            if memory_id is not None:
                rows = conn.execute(
                    "SELECT id, source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at "
                    "FROM memory_relations WHERE source_id=? OR target_id=? ORDER BY id DESC LIMIT ?",
                    (int(memory_id), int(memory_id), lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at "
                    "FROM memory_relations ORDER BY id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "source_id": int(r["source_id"]),
                "target_id": int(r["target_id"]),
                "relation_type": r["relation_type"],
                "weight": float(r["weight"]),
                "confirmed": bool(r["confirmed"]),
                "updated_rev": int(r["updated_rev"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def delete_relation_by_id(self, relation_id: int) -> dict[str, Any]:
        if type(relation_id) is not int or relation_id < 1:
            raise ValueError("relation_id must be a positive integer")
        with self.db.write() as conn:
            cur = conn.execute("DELETE FROM memory_relations WHERE id=?", (relation_id,))
            if cur.rowcount == 0:
                raise NotFoundError(f"Relation #{relation_id} not found")
            rev = self.db.bump_revision(conn)
        return {"deleted": int(cur.rowcount), "relation_id": relation_id, "global_revision": rev}

    def delete_relation(self, source_id: int, target_id: int, relation_type: str | None = None) -> dict[str, Any]:
        with self.db.write() as conn:
            if relation_type:
                cur = conn.execute(
                    "DELETE FROM memory_relations WHERE source_id=? AND target_id=? AND relation_type=?",
                    (int(source_id), int(target_id), str(relation_type)),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM memory_relations WHERE source_id=? AND target_id=?",
                    (int(source_id), int(target_id)),
                )
            rev = self.db.bump_revision(conn) if cur.rowcount > 0 else self.store.global_revision()
        return {"deleted": int(cur.rowcount), "global_revision": rev}

    def get_neighbors(self, memory_ids: list[int], *, confirmed_only: bool = False) -> dict[int, list[dict[str, Any]]]:
        ids = sorted({int(mid) for mid in memory_ids if isinstance(mid, int) and mid > 0})
        if not ids:
            return {}
        conf_sql = "AND confirmed=1" if confirmed_only else ""
        adj: dict[int, list[dict[str, Any]]] = {mid: [] for mid in ids}
        seen_edges: set[tuple[int, int, str]] = set()
        with self.db.read() as conn:
            for i in range(0, len(ids), 400):
                chunk = ids[i : i + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT * FROM memory_relations "
                    f"WHERE (source_id IN ({placeholders}) OR target_id IN ({placeholders})) {conf_sql}",
                    [*chunk, *chunk],
                ).fetchall()
                for r in rows:
                    s, t, rtype = int(r["source_id"]), int(r["target_id"]), str(r["relation_type"])
                    ekey = (s, t, rtype)
                    if ekey in seen_edges:
                        continue
                    seen_edges.add(ekey)
                    if s in adj:
                        adj[s].append(
                            {"neighbor_id": t, "relation_type": rtype, "direction": "out", "weight": float(r["weight"])}
                        )
                    if t in adj:
                        adj[t].append(
                            {"neighbor_id": s, "relation_type": rtype, "direction": "in", "weight": float(r["weight"])}
                        )
        return adj

    # --- Dynamic Topic Views ---

    def list_topics(
        self,
        *,
        scope: str | None = None,
        scopes: Iterable[str] | None = None,
        bound_machine: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.store.list_memories(
            scope=scope, scopes=scopes, bound_machine=bound_machine, include_suppressed=True, include_forgotten=False, limit=10_000
        )
        by_topic: dict[str, list[dict[str, Any]]] = {}
        id_to_topic: dict[int, str] = {}
        for r in rows:
            tp = (r.get("topic") or "").strip() or "uncategorized"
            by_topic.setdefault(tp, []).append(r)
            id_to_topic[r["id"]] = tp

        conflicts_by_topic: dict[str, int] = {}
        supersedes_by_topic: dict[str, int] = {}
        for rel in self.list_relations(limit=2000):
            t_src = id_to_topic.get(rel["source_id"])
            t_dst = id_to_topic.get(rel["target_id"])
            if not t_src and not t_dst:
                continue
            target_tp = t_src or t_dst or "uncategorized"
            if rel["relation_type"] == "contradicts":
                conflicts_by_topic[target_tp] = conflicts_by_topic.get(target_tp, 0) + 1
            elif rel["relation_type"] == "supersedes":
                supersedes_by_topic[target_tp] = supersedes_by_topic.get(target_tp, 0) + 1

        topics = []
        for tp, items in by_topic.items():
            active_cnt = sum(1 for x in items if not x["suppressed"])
            suppressed_cnt = sum(1 for x in items if x["suppressed"])
            latest = max((x["updated_at"] for x in items), default="")
            topics.append({
                "topic": tp,
                "total": len(items),
                "active": active_cnt,
                "suppressed": suppressed_cnt,
                "conflicts": conflicts_by_topic.get(tp, 0),
                "supersedes": supersedes_by_topic.get(tp, 0),
                "latest_updated_at": latest,
                "scopes": sorted({x["scope"] for x in items}),
            })
        topics.sort(key=lambda x: (-x["active"], -x["total"], x["topic"]))
        return topics

    def get_topic_view(
        self,
        topic: str,
        *,
        scope: str | None = None,
        scopes: Iterable[str] | None = None,
        bound_machine: str | None = None,
    ) -> dict[str, Any]:
        clean_topic = validate_label(topic, "topic", allow_empty=True)
        query_topic = "" if clean_topic == "uncategorized" else clean_topic
        items = self.store.list_memories(
            scope=scope, scopes=scopes, bound_machine=bound_machine, topic=query_topic, include_suppressed=True, include_forgotten=False, limit=2000
        )
        ids = {x["id"] for x in items}
        by_id = {x["id"]: x for x in items}
        rels = [e for e in self.list_relations(limit=2000) if e["source_id"] in ids or e["target_id"] in ids]
        superseded_ids: set[int] = set()
        supersedes_edges: list[dict[str, Any]] = []
        conflict_edges: list[dict[str, Any]] = []
        other_edges: list[dict[str, Any]] = []
        for e in rels:
            if e["relation_type"] == "supersedes":
                superseded_ids.add(e["target_id"])
                supersedes_edges.append(e)
            elif e["relation_type"] == "contradicts":
                conflict_edges.append(e)
            else:
                other_edges.append(e)

        current: list[dict[str, Any]] = []
        superseded_history: list[dict[str, Any]] = []
        for item in items:
            enriched = dict(item)
            enriched["revisions"] = self.store.list_revisions(item["id"], limit=10)
            if item["id"] in superseded_ids:
                superseded_history.append(enriched)
            else:
                current.append(enriched)

        allowed_pat = list(scopes) if scopes is not None else ([normalize_scope(scope)] if scope is not None else None)

        def _safe_mem(mid: int) -> dict[str, Any] | None:
            m = by_id.get(mid) or self.store.get_memory(mid)
            if m is None:
                return None
            if (allowed_pat is not None or bound_machine is not None) and not scope_matches_patterns(
                str(m.get("scope") or "personal"), allowed_pat, bound_machine=bound_machine
            ):
                return None
            return m

        conflict_pairs = []
        for e in conflict_edges:
            sm, tm = _safe_mem(e["source_id"]), _safe_mem(e["target_id"])
            if sm is not None and tm is not None:
                conflict_pairs.append({"relation": e, "source": sm, "target": tm})
        return {
            "topic": clean_topic or "uncategorized",
            "total": len(items),
            "current": current,
            "superseded": superseded_history,
            "supersedes_edges": supersedes_edges,
            "conflicts": conflict_pairs,
            "other_edges": other_edges,
            "global_revision": self.store.global_revision(),
        }
