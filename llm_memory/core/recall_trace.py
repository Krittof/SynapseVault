"""Layer 1: Persisted Recall Trace Audit Store (`recall_traces` SQLite table).

Implements `llm_memory.contracts.RecallTraceStore`.
Every recall decision (search, recall_packet, hook_inject, progressive index, dsh_host)
can be audited post-mortem: exact `trace_id`, returned `#id vN`, per-channel scores,
MMR/guaranteed slot flags, degradation reason, and reverse lookup by `memory_id`.
"""

from __future__ import annotations

import json
import secrets
import threading
from typing import Any

from .db import DatabaseManager, sha256_text, utc_now
from .validators import build_scope_filter_sql, scope_matches_patterns

DEFAULT_MAX_TRACE_ROWS = 5000
MAX_QUERY_PREVIEW_CHARS = 160


class RecallTraceService:
    """Thread-safe local SQLite audit trail for recall decisions and hit reinforcement."""

    def __init__(self, db: DatabaseManager, *, max_rows: int = DEFAULT_MAX_TRACE_ROWS) -> None:
        self.db = db
        self.max_rows = max(100, int(max_rows))
        self._writes_since_prune = 0
        self._prune_lock = threading.Lock()

    def is_enabled(self) -> bool:
        try:
            with self.db.read() as conn:
                row = conn.execute("SELECT value FROM library_meta WHERE key='recall_trace_enabled'").fetchone()
            return row is None or str(row["value"]) != "0"
        except Exception:
            return True

    def record(
        self,
        *,
        query: str,
        scope: str,
        channel: str,
        source_client: str,
        machine: str,
        tier: str,
        degraded: bool,
        reason: str,
        mmr_applied: bool,
        guaranteed_count: int,
        returned_items: list[dict[str, Any]],
        global_revision: int,
        elapsed_ms: float,
    ) -> str:
        trace_id = f"trc_{secrets.token_hex(8)}"
        now = utc_now()
        preview = " ".join(str(query or "").split())[:MAX_QUERY_PREVIEW_CHARS]
        q_sha = sha256_text(query or "")
        compact_items = [
            {
                "id": int(it["id"]),
                "version": int(it.get("version") or 1),
                "scope": str(it.get("scope") or "personal"),
                "kind": str(it.get("kind") or "episode"),
                "score": it.get("score"),
                "match_channel": str(it.get("match_channel") or ""),
                "slot_type": str(it.get("slot_type") or "dynamic"),
            }
            for it in returned_items
            if "id" in it
        ]
        hit_ids = sorted({item["id"] for item in compact_items})

        with self.db.write() as conn:
            conn.execute(
                """
                INSERT INTO recall_traces(
                    trace_id, created_at, source_client, machine, channel, scope,
                    query_sha256, query_preview, tier, degraded, reason,
                    mmr_applied, guaranteed_count, returned_items,
                    global_revision, elapsed_ms
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trace_id,
                    now,
                    str(source_client or "unknown")[:128],
                    str(machine or "local")[:128],
                    str(channel or "search")[:64],
                    str(scope or "personal")[:128],
                    q_sha,
                    preview,
                    str(tier or "tier0_lexical_maxsim")[:64],
                    1 if degraded else 0,
                    str(reason or "ok")[:128],
                    1 if mmr_applied else 0,
                    max(0, int(guaranteed_count)),
                    json.dumps(compact_items, ensure_ascii=False, separators=(",", ":")),
                    int(global_revision),
                    round(float(elapsed_ms), 2),
                ),
            )
            if hit_ids:
                placeholders = ",".join("?" for _ in hit_ids)
                conn.execute(
                    f"UPDATE memories SET hit_count = hit_count + 1, last_hit_at = ? WHERE id IN ({placeholders})",
                    [now, *hit_ids],
                )
        should_prune = False
        with self._prune_lock:
            self._writes_since_prune += 1
            if self._writes_since_prune >= 100:
                self._writes_since_prune = 0
                should_prune = True
        if should_prune:
            try:
                self.prune(keep_last=self.max_rows)
            except Exception:
                pass
        return trace_id

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        try:
            items = json.loads(row["returned_items"] or "[]")
            if not isinstance(items, list):
                items = []
        except json.JSONDecodeError:
            items = []
        return {
            "trace_id": str(row["trace_id"]),
            "created_at": str(row["created_at"]),
            "source_client": str(row["source_client"]),
            "machine": str(row["machine"]),
            "channel": str(row["channel"]),
            "scope": str(row["scope"]),
            "query_sha256": str(row["query_sha256"]),
            "query_preview": str(row["query_preview"]),
            "tier": str(row["tier"]),
            "degraded": bool(row["degraded"]),
            "reason": str(row["reason"]),
            "mmr_applied": bool(row["mmr_applied"]),
            "guaranteed_count": int(row["guaranteed_count"]),
            "returned_items": items,
            "result_count": len(items),
            "global_revision": int(row["global_revision"]),
            "elapsed_ms": float(row["elapsed_ms"]),
        }

    @staticmethod
    def filter_trace_items(
        trace: dict[str, Any],
        *,
        allowed_scopes: Any = None,
        bound_machine: str | None = None,
    ) -> dict[str, Any]:
        """Filter `returned_items` to only those permitted by caller `allowed_scopes` & `bound_machine`."""
        if allowed_scopes is None and bound_machine is None:
            return trace
        pats = list(allowed_scopes) if allowed_scopes is not None else ["*"]
        if "*" in pats and bound_machine is None:
            return trace
        filtered = [
            it for it in (trace.get("returned_items") or [])
            if scope_matches_patterns(str(it.get("scope") or "personal"), pats, bound_machine=bound_machine)
        ]
        out = dict(trace)
        out["returned_items"] = filtered
        out["result_count"] = len(filtered)
        return out

    def get_trace(self, trace_id: str) -> dict[str, Any] | None:
        if not isinstance(trace_id, str) or not trace_id.strip():
            return None
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM recall_traces WHERE trace_id=?", (trace_id.strip(),)).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def list_traces(
        self,
        *,
        limit: int = 50,
        source_client: str | None = None,
        scope: str | None = None,
        allowed_scopes: Any = None,
        bound_machine: str | None = None,
        channel: str | None = None,
        memory_id: int | None = None,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        clauses: list[str] = []
        params: list[Any] = []
        if source_client:
            clauses.append("source_client=?")
            params.append(source_client.strip())
        if scope:
            clauses.append("scope=?")
            params.append(scope.strip())
        if allowed_scopes is not None or bound_machine is not None:
            sc_sql = build_scope_filter_sql(allowed_scopes, bound_machine=bound_machine)
            if sc_sql is not None:
                if sc_sql[0] == "1=0":
                    return []
                clauses.append(sc_sql[0])
                params.extend(sc_sql[1])
            if allowed_scopes is not None and "*" not in set(allowed_scopes):
                clauses.append("scope != '*'")
        if channel:
            clauses.append("channel=?")
            params.append(channel.strip())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        fetch_lim = min(lim * 6, 1000) if memory_id is not None else lim
        params.append(fetch_lim)
        with self.db.read() as conn:
            rows = conn.execute(
                f"SELECT * FROM recall_traces {where} ORDER BY created_at DESC, rowid DESC LIMIT ?",
                params,
            ).fetchall()
        out = [
            self.filter_trace_items(self._row_to_dict(r), allowed_scopes=allowed_scopes, bound_machine=bound_machine)
            for r in rows
        ]
        if memory_id is not None:
            mid = int(memory_id)
            out = [t for t in out if any(int(it.get("id", -1)) == mid for it in t["returned_items"])][:lim]
        return out

    def prune(self, *, keep_last: int = DEFAULT_MAX_TRACE_ROWS) -> int:
        keep = max(0, int(keep_last))
        with self.db.write() as conn:
            cur = conn.execute(
                """
                DELETE FROM recall_traces
                WHERE rowid NOT IN (
                    SELECT rowid FROM recall_traces ORDER BY created_at DESC, rowid DESC LIMIT ?
                )
                """,
                (keep,),
            )
            return int(cur.rowcount or 0)

    def stats(self, *, allowed_scopes: Any = None, bound_machine: str | None = None) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if allowed_scopes is not None or bound_machine is not None:
            sc_sql = build_scope_filter_sql(allowed_scopes, bound_machine=bound_machine)
            if sc_sql is not None:
                if sc_sql[0] == "1=0":
                    return {"total": 0, "degraded_count": 0, "mmr_count": 0, "avg_elapsed_ms": 0.0}
                clauses.append(sc_sql[0])
                params.extend(sc_sql[1])
            if allowed_scopes is not None and "*" not in set(allowed_scopes):
                clauses.append("scope != '*'")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with self.db.read() as conn:
            row = conn.execute(
                f"""
                SELECT COUNT(*) AS total,
                       SUM(degraded) AS degraded_count,
                       SUM(mmr_applied) AS mmr_count,
                       AVG(elapsed_ms) AS avg_elapsed_ms
                FROM recall_traces {where}
                """,
                params,
            ).fetchone()
        return {
            "total": int(row["total"] or 0),
            "degraded_count": int(row["degraded_count"] or 0),
            "mmr_count": int(row["mmr_count"] or 0),
            "avg_elapsed_ms": round(float(row["avg_elapsed_ms"] or 0.0), 2),
        }
