"""Layer 1: Compact float32 vector codec, v2 logical fingerprint, and bounded array('f') LRU cache."""

from __future__ import annotations

from array import array
from collections import OrderedDict
import hashlib
import json
import math
import sys
import threading
from typing import Any, Iterable

from .db import DatabaseManager, utc_now
from .validators import build_scope_filter_sql, scope_matches_patterns

MAX_VECTOR_DIM = 4096
MIN_VECTOR_DIM = 16
DEFAULT_VECTOR_CACHE_SIZE = 2048


def logical_embedding_fingerprint(
    *,
    model_name: str,
    model_sha256: str = "api",
    dim: int,
    pooling: str = "api",
    norm: str = "l2",
) -> str:
    """Frozen Track 1 + Track 2 cross-platform logical vector fingerprint."""
    m = str(model_name or "").strip().lower()
    s = str(model_sha256 or "api").strip().lower()
    d = int(dim)
    p = str(pooling or "api").strip().lower()
    n = str(norm or "l2").strip().lower()
    if not m or d < MIN_VECTOR_DIM or d > MAX_VECTOR_DIM:
        raise ValueError("Invalid model_name or dim for embedding fingerprint")
    raw = f"v2|model={m}|sha={s}|dim={d}|pool={p}|norm={n}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def encode_vector(values: Any) -> tuple[int, bytes, array]:
    """Validate, L2-normalize, and pack a float vector into compact little-endian float32."""
    if isinstance(values, (str, bytes, dict)) or not hasattr(values, "__len__"):
        raise ValueError("vector must be a numeric sequence")
    dim = len(values)
    if not (MIN_VECTOR_DIM <= dim <= MAX_VECTOR_DIM):
        raise ValueError(f"vector dim must be between {MIN_VECTOR_DIM} and {MAX_VECTOR_DIM}")
    floats: list[float] = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("vector elements must be numbers")
        fv = float(v)
        if not math.isfinite(fv):
            raise ValueError("vector elements must be finite")
        floats.append(fv)
    norm = math.hypot(*floats)
    if not math.isfinite(norm) or norm == 0.0:
        raise ValueError("vector norm must be finite and non-zero")
    arr = array("f", (fv / norm for fv in floats))
    raw = array("f", arr)
    if sys.byteorder != "little":
        raw.byteswap()
    return dim, raw.tobytes(), arr


def decode_vector(blob: bytes, dim: int) -> array | None:
    if not isinstance(blob, (bytes, bytearray, memoryview)):
        return None
    if len(blob) != dim * 4 or not (MIN_VECTOR_DIM <= dim <= MAX_VECTOR_DIM):
        return None
    arr = array("f")
    try:
        arr.frombytes(bytes(blob))
        if sys.byteorder != "little":
            arr.byteswap()
        norm = math.hypot(*arr)
    except (ValueError, OverflowError, TypeError):
        return None
    if not math.isfinite(norm) or norm == 0.0:
        return None
    if abs(norm - 1.0) > 1e-4:
        arr = array("f", (v / norm for v in arr))
    return arr


class VectorCacheStore:
    """Compact SQLite embedding_cache + bounded in-memory array('f') LRU."""

    def __init__(self, db: DatabaseManager, *, max_cached_vectors: int = DEFAULT_VECTOR_CACHE_SIZE) -> None:
        self.db = db
        self._lock = threading.Lock()
        self.limit = max(0, int(max_cached_vectors))
        self._cache: OrderedDict[tuple[int, str, int], array] = OrderedDict()

    def __len__(self) -> int:
        return len(self._cache)

    def _put(self, memory_id: int, fp: str, ver: int, blob: bytes, arr: array) -> None:
        if self.limit <= 0:
            return
        key = (memory_id, fp, ver)
        with self._lock:
            self._cache[key] = arr
            self._cache.move_to_end(key)
            while len(self._cache) > self.limit:
                self._cache.popitem(last=False)

    def evict_memory(self, memory_id: int) -> None:
        with self._lock:
            for key in [k for k in self._cache if k[0] == memory_id]:
                self._cache.pop(key, None)

    def save_batch(
        self, items: list[dict[str, Any]], validate_fp: Any,
        *, allowed_scopes: Any = None, bound_machine: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(items, list):
            raise ValueError("items must be a list")
        now = utc_now()
        accepted, skipped_stale = 0, 0
        with self.db.write() as conn:
            for item in items:
                if not isinstance(item, dict):
                    raise ValueError("each vector item must be an object")
                mid, ver = item.get("memory_id"), item.get("content_version")
                fp = validate_fp(item.get("fingerprint", ""))
                if type(mid) is not int or mid < 1 or type(ver) is not int or ver < 1:
                    raise ValueError("memory_id and content_version must be positive ints")
                dim, blob, arr = encode_vector(item.get("vector"))
                row = conn.execute("SELECT version, status, scope FROM memories WHERE id=?", (mid,)).fetchone()
                if row is None or row["status"] != "active" or int(row["version"]) != ver:
                    skipped_stale += 1
                    continue
                if (allowed_scopes is not None or bound_machine is not None) and not scope_matches_patterns(
                    str(row["scope"]), allowed_scopes, bound_machine=bound_machine
                ):
                    skipped_stale += 1
                    continue
                conn.execute(
                    """
                    INSERT INTO embedding_cache(memory_id, content_version, fingerprint, dim, vector, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?)
                    ON CONFLICT(memory_id, fingerprint) DO UPDATE SET
                        content_version=excluded.content_version, dim=excluded.dim,
                        vector=excluded.vector, updated_at=excluded.updated_at
                    """,
                    (mid, ver, fp, dim, blob, now),
                )
                self._put(mid, fp, ver, blob, arr)
                accepted += 1
        return {"accepted": accepted, "skipped_stale": skipped_stale}

    def list_missing(
        self, fp: str, *, scopes: list[str] | None = None, bound_machine: str | None = None, limit: int = 256
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 2048))
        scope_sql = ""
        params: list[Any] = [fp]
        if scopes is not None or bound_machine is not None:
            sc_sql = build_scope_filter_sql(scopes, col="m.scope", bound_machine=bound_machine)
            if sc_sql is not None:
                if sc_sql[0] == "1=0":
                    return []
                scope_sql = f"AND {sc_sql[0]}"
                params.extend(sc_sql[1])
        params.append(lim)
        with self.db.read() as conn:
            rows = conn.execute(
                f"""
                SELECT m.id, m.scope, m.kind, m.content, m.search_terms, m.topic, m.version
                FROM memories m
                LEFT JOIN embedding_cache e
                    ON e.memory_id = m.id AND e.fingerprint = ? AND e.content_version = m.version
                WHERE m.status='active' AND m.suppressed=0 AND e.memory_id IS NULL {scope_sql}
                ORDER BY m.id ASC LIMIT ?
                """,
                params,
            ).fetchall()
        return [
            {
                "memory_id": int(r["id"]), "scope": r["scope"], "kind": r["kind"],
                "content": r["content"], "search_terms": json.loads(r["search_terms"] or "[]"),
                "topic": r["topic"], "content_version": int(r["version"]),
            }
            for r in rows
        ]

    def get_batch(self, pairs: list[tuple[int, int]], fp: str) -> dict[int, array]:
        wanted = {int(mid): int(ver) for mid, ver in pairs}
        if not wanted:
            return {}
        out: dict[int, array] = {}
        missing_ids: list[int] = []
        if self.limit > 0:
            with self._lock:
                for mid, ver in wanted.items():
                    ckey = (mid, fp, ver)
                    arr = self._cache.get(ckey)
                    if arr is not None:
                        self._cache.move_to_end(ckey)
                        out[mid] = arr
                    else:
                        missing_ids.append(mid)
        else:
            missing_ids = list(wanted)
        if not missing_ids:
            return out
        with self.db.read() as conn:
            for start in range(0, len(missing_ids), 400):
                chunk = missing_ids[start : start + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT memory_id, content_version, dim, vector FROM embedding_cache "
                    f"WHERE fingerprint=? AND memory_id IN ({placeholders})",
                    [fp, *chunk],
                ).fetchall()
                for r in rows:
                    mid, ver = int(r["memory_id"]), int(r["content_version"])
                    if wanted.get(mid) != ver:
                        continue
                    blob = bytes(r["vector"])
                    arr = decode_vector(blob, int(r["dim"]))
                    if arr is None:
                        continue
                    self._put(mid, fp, ver, blob, arr)
                    out[mid] = arr
        return out

    def get_any_for_ids(self, memory_ids: list[int]) -> tuple[str | None, dict[int, array]]:
        ids = sorted({int(mid) for mid in memory_ids if isinstance(mid, int) and mid > 0})
        if not ids:
            return None, {}
        out: dict[int, array] = {}
        with self.db.read() as conn:
            top_fp = conn.execute(
                "SELECT fingerprint, COUNT(*) AS cnt FROM embedding_cache GROUP BY fingerprint ORDER BY cnt DESC LIMIT 1"
            ).fetchone()
            if top_fp is None:
                return None, {}
            fp = str(top_fp["fingerprint"])
            for i in range(0, len(ids), 400):
                chunk = ids[i : i + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT e.memory_id, e.dim, e.vector FROM embedding_cache e "
                    f"JOIN memories m ON m.id = e.memory_id AND m.version = e.content_version "
                    f"WHERE e.fingerprint=? AND e.memory_id IN ({placeholders})",
                    [fp, *chunk],
                ).fetchall()
                for r in rows:
                    arr = decode_vector(bytes(r["vector"]), int(r["dim"]))
                    if arr is not None:
                        out[int(r["memory_id"])] = arr
        return fp, out

    def meta_for_memory(self, memory_id: int, current_version: int) -> list[dict[str, Any]]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT fingerprint, dim, content_version, updated_at FROM embedding_cache WHERE memory_id=?",
                (memory_id,),
            ).fetchall()
        return [
            {
                "fingerprint": r["fingerprint"], "dim": int(r["dim"]),
                "content_version": int(r["content_version"]),
                "fresh": int(r["content_version"]) == int(current_version),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
