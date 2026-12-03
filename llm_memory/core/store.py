"""Layer 1: Core memory repository (`memories`, `memory_revisions`, `memory_tombstones`,
`source_sessions`, `library_meta`) delegating vector cache to `core/vector_cache.py`.

Implements `llm_memory.contracts.MemoryRepository`.
"""

from __future__ import annotations

from array import array
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterable

from .db import DatabaseManager, SCHEMA_VERSION, sha256_text, utc_now
from .validators import (
    ConflictError,
    INBOX_STATUSES,
    KINDS,
    MAX_CONTENT,
    MAX_LABEL,
    MAX_SCOPE,
    MAX_SEARCH_TERMS,
    MAX_TERM_LEN,
    NotFoundError,
    RELATION_TYPES,
    SOURCE_AUTHORITIES,
    StoreError,
    TOKEN_ROLES,
    build_scope_filter_sql,
    normalize_scope,
    slugify_workspace,
    validate_content,
    validate_importance,
    validate_kind,
    validate_label,
    validate_search_terms,
    validate_source_authority,
)
from .vector_cache import (
    DEFAULT_VECTOR_CACHE_SIZE,
    MAX_VECTOR_DIM,
    MIN_VECTOR_DIM,
    VectorCacheStore,
    decode_vector,
    encode_vector,
    logical_embedding_fingerprint,
)

__all__ = [
    "KINDS", "SOURCE_AUTHORITIES", "RELATION_TYPES", "INBOX_STATUSES", "TOKEN_ROLES",
    "MAX_CONTENT", "MAX_SCOPE", "MAX_LABEL", "MAX_SEARCH_TERMS", "MAX_TERM_LEN",
    "MAX_VECTOR_DIM", "MIN_VECTOR_DIM", "DEFAULT_VECTOR_CACHE_SIZE",
    "StoreError", "ConflictError", "NotFoundError",
    "logical_embedding_fingerprint", "validate_label", "normalize_scope",
    "slugify_workspace", "validate_content", "validate_kind", "validate_importance",
    "validate_source_authority", "validate_search_terms", "encode_vector", "decode_vector", "MemoryStore",
]


class MemoryStore:
    """Thread-safe pure-stdlib SQLite WAL repository (implements MemoryRepository)."""

    def __init__(
        self,
        db_or_path: DatabaseManager | str | Path,
        *,
        max_cached_vectors: int = DEFAULT_VECTOR_CACHE_SIZE,
    ) -> None:
        self.db = db_or_path if isinstance(db_or_path, DatabaseManager) else DatabaseManager(db_or_path)
        self.db_path = self.db.db_path
        self.vectors = VectorCacheStore(self.db, max_cached_vectors=max_cached_vectors)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        try:
            terms = json.loads(row["search_terms"] or "[]")
            if not isinstance(terms, list):
                terms = []
        except json.JSONDecodeError:
            terms = []
        keys = set(row.keys())
        return {
            "id": int(row["id"]), "scope": row["scope"], "kind": row["kind"],
            "content": row["content"], "search_terms": terms, "topic": row["topic"],
            "source_client": row["source_client"], "machine": row["machine"],
            "session_ref": row["session_ref"], "content_sha256": row["content_sha256"],
            "version": int(row["version"]), "status": row["status"],
            "suppressed": bool(row["suppressed"]), "suppressed_revision": int(row["suppressed_revision"]),
            "valid_from": row["valid_from"], "valid_until": row["valid_until"],
            "pinned": bool(row["pinned"]) if "pinned" in keys else False,
            "importance": float(row["importance"]) if ("importance" in keys and row["importance"] is not None) else 1.0,
            "source_authority": str(row["source_authority"]) if ("source_authority" in keys and row["source_authority"]) else "agent_inferred",
            "hit_count": int(row["hit_count"]) if ("hit_count" in keys and row["hit_count"] is not None) else 0,
            "last_hit_at": row["last_hit_at"] if "last_hit_at" in keys else None,
            "event_time": row["event_time"] if "event_time" in keys else None,
            "updated_rev": int(row["updated_rev"]),
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    # --- Metadata & Pause ---

    def meta(self) -> dict[str, Any]:
        with self.db.read() as conn:
            data = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM library_meta").fetchall()}
            counts = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN status='active' AND suppressed=0 THEN 1 ELSE 0 END) AS active, "
                "SUM(CASE WHEN status='active' AND suppressed=1 THEN 1 ELSE 0 END) AS suppressed, "
                "SUM(CASE WHEN status='active' AND suppressed=0 AND pinned=1 THEN 1 ELSE 0 END) AS pinned, "
                "SUM(CASE WHEN status='forgotten' THEN 1 ELSE 0 END) AS forgotten FROM memories"
            ).fetchone()
            inbox_pending = conn.execute("SELECT COUNT(*) FROM inbox_events WHERE status='pending'").fetchone()[0]
            inbox_claimed = conn.execute("SELECT COUNT(*) FROM inbox_events WHERE status='claimed'").fetchone()[0]
            rel_count = conn.execute("SELECT COUNT(*) FROM memory_relations").fetchone()[0]
            tomb_count = conn.execute("SELECT COUNT(*) FROM memory_tombstones").fetchone()[0]
            tok_active = conn.execute("SELECT COUNT(*) FROM scoped_tokens WHERE revoked_at IS NULL").fetchone()[0]
            trace_count = conn.execute("SELECT COUNT(*) FROM recall_traces").fetchone()[0]
            vec_rows = conn.execute("SELECT fingerprint, dim, COUNT(*) AS cnt FROM embedding_cache GROUP BY fingerprint, dim").fetchall()
        return {
            "schema_version": int(data.get("schema_version", SCHEMA_VERSION)),
            "library_uuid": data.get("library_uuid", ""),
            "global_revision": int(data.get("global_revision", 0)),
            "global_pause": data.get("global_pause", "0") == "1",
            "persona_observer_enabled": data.get("persona_observer_enabled", "0") == "1",
            "counts": {
                "total": int(counts["total"] or 0), "active": int(counts["active"] or 0),
                "suppressed": int(counts["suppressed"] or 0), "pinned": int(counts["pinned"] or 0),
                "forgotten": int(counts["forgotten"] or 0),
                "tombstones": int(tomb_count or 0), "relations": int(rel_count or 0),
                "inbox_pending": int(inbox_pending or 0), "inbox_claimed": int(inbox_claimed or 0),
                "tokens_active": int(tok_active or 0), "recall_traces": int(trace_count or 0),
            },
            "vectors": [{"fingerprint": r["fingerprint"], "dim": int(r["dim"]), "count": int(r["cnt"])} for r in vec_rows],
            "vector_cache_entries": len(self.vectors),
            "vector_cache_limit": self.vectors.limit,
        }

    def global_revision(self) -> int:
        with self.db.read() as conn:
            row = conn.execute("SELECT value FROM library_meta WHERE key='global_revision'").fetchone()
            return int(row["value"]) if row else 0

    def is_paused(self) -> bool:
        with self.db.read() as conn:
            row = conn.execute("SELECT value FROM library_meta WHERE key='global_pause'").fetchone()
            return bool(row and row["value"] == "1")

    def set_global_pause(self, paused: bool) -> dict[str, Any]:
        if type(paused) is not bool:
            raise ValueError("paused must be a boolean")
        with self.db.write() as conn:
            conn.execute("INSERT OR REPLACE INTO library_meta(key, value) VALUES('global_pause', ?)", ("1" if paused else "0",))
            rev = self.db.bump_revision(conn)
        return {"global_pause": paused, "global_revision": rev}

    def get_meta_value(self, key: str, default: str = "") -> str:
        k = validate_label(key, "meta_key", max_len=128)
        with self.db.read() as conn:
            row = conn.execute("SELECT value FROM library_meta WHERE key=?", (k,)).fetchone()
        return str(row["value"]) if row is not None else default

    def set_meta_value(self, key: str, value: str, *, bump_revision: bool = False) -> str:
        k = validate_label(key, "meta_key", max_len=128)
        val = str(value)
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO library_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, val),
            )
            if bump_revision:
                self.db.bump_revision(conn)
        return val

    # --- Memory CRUD & Lifecycle ---

    def add_memory(
        self, content: str, *, kind: str = "episode", scope: str = "personal",
        search_terms: Any = None, topic: str = "", source_client: str = "manual",
        machine: str = "local", session_ref: str = "", valid_from: float | None = None,
        valid_until: float | None = None, pinned: bool = False, importance: float = 1.0,
        source_authority: str | None = None, event_time: float | None = None,
        actor: str = "agent", allow_resurrect: bool = False, restore_if_suppressed: bool = False,
    ) -> dict[str, Any]:
        content, kind, scope = validate_content(content), validate_kind(kind), normalize_scope(scope)
        terms = validate_search_terms(search_terms)
        topic = validate_label(topic, "topic", allow_empty=True)
        source_client = validate_label(source_client, "source_client")
        machine = validate_label(machine, "machine")
        session_ref = validate_label(session_ref, "session_ref", allow_empty=True)
        actor = validate_label(actor, "actor")
        imp = validate_importance(importance)
        auth = validate_source_authority(source_authority)
        pin_int = 1 if bool(pinned) else 0
        ev_time = float(event_time) if event_time is not None else None
        if valid_from is not None and valid_until is not None and float(valid_from) >= float(valid_until):
            raise ValueError("valid_from must be less than valid_until")
        digest, now = sha256_text(content), utc_now()

        with self.db.write() as conn:
            if not allow_resurrect:
                tomb = conn.execute(
                    "SELECT memory_id, deleted_at FROM memory_tombstones WHERE scope=? AND content_sha256=?",
                    (scope, digest),
                ).fetchone()
                if tomb is not None:
                    raise ConflictError(f"Memory matches tombstoned entry #{tomb['memory_id']} (deleted {tomb['deleted_at']})")
            dup = conn.execute(
                "SELECT * FROM memories WHERE scope=? AND content_sha256=? AND status='active' LIMIT 1",
                (scope, digest),
            ).fetchone()
            if dup is not None:
                existing_terms = json.loads(dup["search_terms"] or "[]")
                merged = validate_search_terms([*existing_terms, *terms])
                need_restore = restore_if_suppressed and int(dup["suppressed"] or 0) == 1
                if merged != existing_terms or (topic and not dup["topic"]) or need_restore:
                    new_ver = int(dup["version"]) + (1 if (merged != existing_terms or (topic and not dup["topic"])) else 0)
                    rev = self.db.bump_revision(conn)
                    sup_val = 0 if need_restore else int(dup["suppressed"] or 0)
                    sup_rev = int(dup["suppressed_revision"] or 0) + (1 if need_restore else 0)
                    conn.execute(
                        "UPDATE memories SET search_terms=?, topic=?, version=?, suppressed=?, suppressed_revision=?, source_authority=?, updated_rev=?, updated_at=? WHERE id=?",
                        (json.dumps(merged, ensure_ascii=False), topic or dup["topic"], new_ver, sup_val, sup_rev, auth if need_restore else (dup["source_authority"] or auth), rev, now, dup["id"]),
                    )
                    conn.execute(
                        "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                        "VALUES(?, ?, ?, ?, ?, ?, ?)",
                        (dup["id"], new_ver, "restore" if need_restore else "correct", dup["content"], json.dumps(merged, ensure_ascii=False), actor, now),
                    )
                    dup = conn.execute("SELECT * FROM memories WHERE id=?", (dup["id"],)).fetchone()
                return {**self._row_to_dict(dup), "deduplicated": True, "restored_from_suppressed": bool(need_restore)}

            rev = self.db.bump_revision(conn)
            cur = conn.execute(
                """
                INSERT INTO memories(
                    scope, kind, content, search_terms, topic, source_client, machine,
                    session_ref, content_sha256, version, status, suppressed, suppressed_revision,
                    valid_from, valid_until, pinned, importance, source_authority, event_time, updated_rev, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'active', 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scope, kind, content, json.dumps(terms, ensure_ascii=False), topic,
                    source_client, machine, session_ref, digest, valid_from, valid_until,
                    pin_int, imp, auth, ev_time, rev, now, now,
                ),
            )
            mem_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, 1, 'create', ?, ?, ?, ?)",
                (mem_id, content, json.dumps(terms, ensure_ascii=False), actor, now),
            )
            row = conn.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone()
        return {**self._row_to_dict(row), "deduplicated": False, "global_revision": rev}

    def get_memory(self, memory_id: int) -> dict[str, Any] | None:
        if type(memory_id) is not int or memory_id < 1:
            raise ValueError("memory_id must be a positive integer")
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list_memories(
        self, *, scope: str | None = "personal", scopes: Iterable[str] | None = None,
        include_suppressed: bool = False, include_forgotten: bool = False,
        kind: str | None = None, topic: str | None = None, machine: str | None = None,
        source_client: str | None = None, source_authority: str | None = None,
        pinned_only: bool = False, since_rev: int | None = None,
        bound_machine: str | None = None,
        limit: int = 10_000, offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scopes is not None or bound_machine is not None:
            eff_sc = list(scopes) if scopes is not None else ([normalize_scope(scope)] if scope is not None else None)
            sc_sql = build_scope_filter_sql(eff_sc, bound_machine=bound_machine)
            if sc_sql is not None:
                if sc_sql[0] == "1=0":
                    return []
                clauses.append(sc_sql[0])
                params.extend(sc_sql[1])
        elif scope is not None:
            clauses.append("scope=?")
            params.append(normalize_scope(scope))
        if not include_forgotten:
            clauses.append("status='active'")
        if not include_suppressed:
            clauses.append("suppressed=0")
        if kind is not None:
            clauses.append("kind=?")
            params.append(validate_kind(kind))
        if topic is not None:
            clauses.append("topic=?")
            params.append(validate_label(topic, "topic", allow_empty=True))
        if machine is not None:
            clauses.append("machine=?")
            params.append(validate_label(machine, "machine"))
        if source_client is not None:
            clauses.append("source_client=?")
            params.append(validate_label(source_client, "source_client"))
        if source_authority is not None:
            clauses.append("source_authority=?")
            params.append(validate_source_authority(source_authority))
        if pinned_only:
            clauses.append("pinned=1")
        if since_rev is not None:
            clauses.append("updated_rev > ?")
            params.append(int(since_rev))
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.extend([max(1, min(int(limit), 10_000)), max(0, int(offset))])
        with self.db.read() as conn:
            rows = conn.execute(f"SELECT * FROM memories {where} ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?", params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def correct_memory(
        self, memory_id: int, content: str, expected_version: int, *,
        search_terms: Any = None, topic: str | None = None,
        source_authority: str | None = None, importance: float | None = None,
        actor: str = "agent",
    ) -> dict[str, Any]:
        if type(memory_id) is not int or memory_id < 1 or type(expected_version) is not int or expected_version < 1:
            raise ValueError("memory_id and expected_version must be positive integers")
        content, actor = validate_content(content), validate_label(actor, "actor")
        new_auth = validate_source_authority(source_authority) if source_authority is not None else None
        new_imp = validate_importance(importance) if importance is not None else None
        digest, now = sha256_text(content), utc_now()
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"Memory #{memory_id} not found")
            if row["status"] != "active":
                raise ConflictError(f"Memory #{memory_id} is not active")
            if int(row["version"]) != expected_version:
                raise ConflictError(f"CAS version mismatch for memory #{memory_id}: expected {expected_version}, got {row['version']}")
            terms_json = json.dumps(validate_search_terms(search_terms), ensure_ascii=False) if search_terms is not None else row["search_terms"]
            new_topic = validate_label(topic, "topic", allow_empty=True) if topic is not None else row["topic"]
            eff_auth = new_auth if new_auth is not None else (row["source_authority"] or "agent_inferred")
            eff_imp = new_imp if new_imp is not None else float(row["importance"] or 1.0)
            new_ver = expected_version + 1
            rev = self.db.bump_revision(conn)
            conn.execute(
                "UPDATE memories SET content=?, search_terms=?, topic=?, source_authority=?, importance=?, content_sha256=?, version=?, updated_rev=?, updated_at=? WHERE id=?",
                (content, terms_json, new_topic, eff_auth, eff_imp, digest, new_ver, rev, now, memory_id),
            )
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, ?, 'correct', ?, ?, ?, ?)",
                (memory_id, new_ver, content, terms_json, actor, now),
            )
            updated = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return {**self._row_to_dict(updated), "global_revision": rev}

    def set_pinned(
        self, memory_id: int, pinned: bool, *, importance: float | None = None,
        source_authority: str | None = None, actor: str = "agent",
    ) -> dict[str, Any]:
        if type(memory_id) is not int or memory_id < 1 or type(pinned) is not bool:
            raise ValueError("Invalid memory_id or pinned flag")
        actor, now = validate_label(actor, "actor"), utc_now()
        imp = validate_importance(importance) if importance is not None else None
        auth = validate_source_authority(source_authority) if source_authority is not None else None
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"Memory #{memory_id} not found")
            if row["status"] != "active":
                raise ConflictError(f"Memory #{memory_id} is forgotten")
            eff_imp = imp if imp is not None else float(row["importance"] or 1.0)
            eff_auth = auth if auth is not None else (row["source_authority"] or "agent_inferred")
            rev = self.db.bump_revision(conn)
            conn.execute(
                "UPDATE memories SET pinned=?, importance=?, source_authority=?, updated_rev=?, updated_at=? WHERE id=?",
                (1 if pinned else 0, eff_imp, eff_auth, rev, now, memory_id),
            )
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (memory_id, int(row["version"]), "pin" if pinned else "unpin", row["content"], row["search_terms"], actor, now),
            )
            updated = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return {**self._row_to_dict(updated), "global_revision": rev}

    def set_suppressed(self, memory_id: int, suppressed: bool, *, actor: str = "agent") -> dict[str, Any]:
        if type(memory_id) is not int or memory_id < 1 or type(suppressed) is not bool:
            raise ValueError("Invalid memory_id or suppressed flag")
        actor, now = validate_label(actor, "actor"), utc_now()
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"Memory #{memory_id} not found")
            if row["status"] != "active":
                raise ConflictError(f"Memory #{memory_id} is forgotten")
            if row["kind"] == "persona" and suppressed:
                raise ConflictError("persona memories cannot be suppressed")
            rev = self.db.bump_revision(conn)
            conn.execute(
                "UPDATE memories SET suppressed=?, suppressed_revision=?, updated_rev=?, updated_at=? WHERE id=?",
                (1 if suppressed else 0, int(row["suppressed_revision"]) + 1, rev, now, memory_id),
            )
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)",
                (memory_id, int(row["version"]), "suppress" if suppressed else "restore", row["content"], row["search_terms"], actor, now),
            )
            updated = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return {**self._row_to_dict(updated), "global_revision": rev}

    def forget_memory(self, memory_id: int, *, reason: str = "", actor: str = "agent") -> dict[str, Any]:
        if type(memory_id) is not int or memory_id < 1:
            raise ValueError("memory_id must be a positive integer")
        reason, actor, now = validate_label(reason, "reason", allow_empty=True, max_len=256), validate_label(actor, "actor"), utc_now()
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
            if row is None:
                raise NotFoundError(f"Memory #{memory_id} not found")
            if row["status"] == "forgotten":
                return {**self._row_to_dict(row), "already_forgotten": True}
            rev = self.db.bump_revision(conn)
            conn.execute("UPDATE memories SET status='forgotten', updated_rev=?, updated_at=? WHERE id=?", (rev, now, memory_id))
            conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (memory_id,))
            conn.execute(
                "INSERT OR REPLACE INTO memory_tombstones(memory_id, scope, content_sha256, reason, deleted_rev, deleted_at) "
                "VALUES(?, ?, ?, ?, ?, ?)",
                (memory_id, row["scope"], row["content_sha256"], reason, rev, now),
            )
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, ?, 'forget', ?, ?, ?, ?)",
                (memory_id, int(row["version"]), row["content"], row["search_terms"], actor, now),
            )
            updated = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        self.vectors.evict_memory(memory_id)
        return {**self._row_to_dict(updated), "global_revision": rev}

    def list_revisions(self, memory_id: int, *, limit: int = 50) -> list[dict[str, Any]]:
        if type(memory_id) is not int or memory_id < 1:
            raise ValueError("memory_id must be a positive integer")
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT id, memory_id, version, action, content, search_terms, actor, created_at "
                "FROM memory_revisions WHERE memory_id=? ORDER BY id DESC LIMIT ?",
                (memory_id, max(1, min(int(limit), 200))),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["search_terms"] = json.loads(item["search_terms"] or "[]")
            except json.JSONDecodeError:
                item["search_terms"] = []
            out.append(item)
        return out

    # --- Delegated Vector Operations ---

    def save_vectors_batch(
        self, items: list[dict[str, Any]], *, allowed_scopes: Iterable[str] | None = None, bound_machine: str | None = None
    ) -> dict[str, Any]:
        return self.vectors.save_batch(
            items, lambda fp: validate_label(fp, "fingerprint", max_len=128),
            allowed_scopes=allowed_scopes, bound_machine=bound_machine,
        )

    def list_missing_vectors(
        self, fingerprint: str, *, scope: str | None = None, scopes: Iterable[str] | None = None,
        bound_machine: str | None = None, limit: int = 256,
    ) -> list[dict[str, Any]]:
        fp = validate_label(fingerprint, "fingerprint", max_len=128)
        eff_scopes = [s.strip() for s in scopes if isinstance(s, str) and s.strip()] if scopes is not None else ([normalize_scope(scope)] if scope is not None else None)
        return self.vectors.list_missing(fp, scopes=eff_scopes, bound_machine=bound_machine, limit=limit)

    def get_vectors_batch(self, pairs: list[tuple[int, int]], fingerprint: str) -> dict[int, array]:
        return self.vectors.get_batch(pairs, validate_label(fingerprint, "fingerprint", max_len=128))

    def get_any_vectors_for_ids(self, memory_ids: list[int]) -> tuple[str | None, dict[int, array]]:
        return self.vectors.get_any_for_ids(memory_ids)

    def get_memory_vectors_meta(self, memory_id: int, current_version: int) -> list[dict[str, Any]]:
        return self.vectors.meta_for_memory(memory_id, current_version)

    # --- Source Sessions & Known Sources ---

    def upsert_source_session(
        self, session_id: str, *, source_client: str, machine: str = "local", title: str = "",
        workspace: str = "", mapped_scope: str | None = None, mount_id: str = "", last_seq: int = 0,
    ) -> dict[str, Any]:
        sid = validate_label(session_id, "session_id")
        ws = validate_label(workspace, "workspace", allow_empty=True)
        scope = normalize_scope(mapped_scope) if mapped_scope else (slugify_workspace(ws) if ws else "personal")
        with self.db.write() as conn:
            conn.execute(
                """
                INSERT INTO source_sessions(session_id, source_client, machine, title, workspace, mapped_scope, mount_id, last_seq, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    source_client=excluded.source_client, machine=excluded.machine,
                    title=CASE WHEN excluded.title != '' THEN excluded.title ELSE source_sessions.title END,
                    workspace=CASE WHEN excluded.workspace != '' THEN excluded.workspace ELSE source_sessions.workspace END,
                    mapped_scope=CASE WHEN excluded.workspace != '' THEN excluded.mapped_scope ELSE source_sessions.mapped_scope END,
                    mount_id=CASE WHEN excluded.mount_id != '' THEN excluded.mount_id ELSE source_sessions.mount_id END,
                    last_seq=MAX(source_sessions.last_seq, excluded.last_seq), updated_at=excluded.updated_at
                """,
                (
                    sid, validate_label(source_client, "source_client"), validate_label(machine, "machine"),
                    validate_label(title, "title", allow_empty=True), ws, scope,
                    validate_label(mount_id, "mount_id", allow_empty=True), max(0, int(last_seq)), utc_now(),
                ),
            )
            row = conn.execute("SELECT * FROM source_sessions WHERE session_id=?", (sid,)).fetchone()
        return dict(row)

    def get_source_session(self, session_id: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM source_sessions WHERE session_id=?", (validate_label(session_id, "session_id"),)).fetchone()
        return dict(row) if row is not None else None

    def list_source_sessions(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT * FROM source_sessions ORDER BY updated_at DESC LIMIT ?", (max(1, min(int(limit), 1000)),)).fetchall()
        return [dict(r) for r in rows]

    def list_known_sources(self) -> dict[str, list[dict[str, Any]]]:
        with self.db.read() as conn:
            m_mem = conn.execute("SELECT machine, COUNT(*) AS total, SUM(CASE WHEN status='active' AND suppressed=0 THEN 1 ELSE 0 END) AS active FROM memories WHERE machine != '' GROUP BY machine").fetchall()
            m_inb = conn.execute("SELECT machine, COUNT(*) AS pending FROM inbox_events WHERE status='pending' AND machine != '' GROUP BY machine").fetchall()
            c_mem = conn.execute("SELECT source_client, COUNT(*) AS total, SUM(CASE WHEN status='active' AND suppressed=0 THEN 1 ELSE 0 END) AS active FROM memories WHERE source_client != '' GROUP BY source_client").fetchall()
            c_inb = conn.execute("SELECT source_client, COUNT(*) AS pending FROM inbox_events WHERE status='pending' AND source_client != '' GROUP BY source_client").fetchall()
        machines = {r["machine"]: {"machine": r["machine"], "memories_total": int(r["total"]), "memories_active": int(r["active"]), "inbox_pending": 0} for r in m_mem}
        for r in m_inb:
            machines.setdefault(r["machine"], {"machine": r["machine"], "memories_total": 0, "memories_active": 0, "inbox_pending": 0})["inbox_pending"] = int(r["pending"])
        clients = {r["source_client"]: {"source_client": r["source_client"], "memories_total": int(r["total"]), "memories_active": int(r["active"]), "inbox_pending": 0} for r in c_mem}
        for r in c_inb:
            clients.setdefault(r["source_client"], {"source_client": r["source_client"], "memories_total": 0, "memories_active": 0, "inbox_pending": 0})["inbox_pending"] = int(r["pending"])
        return {
            "machines": sorted(machines.values(), key=lambda x: x["machine"]),
            "clients": sorted(clients.values(), key=lambda x: x["source_client"]),
        }
