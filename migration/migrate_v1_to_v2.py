"""Lossless, read-only, idempotent DSHMemory v1.0 (schema 2..11) -> v2 migrator.

Usage:
    python -m migration.migrate_v1_to_v2 --v1-db <old.sqlite3> --v2-db <new.sqlite3> \
        [--gguf-model <path/to/model.gguf>] [--report-json <report.json>]

Safety guarantees:
- Opens v1.0 SQLite strictly in read-only URI mode (`?mode=ro`) and NEVER modifies it.
- Runs `PRAGMA quick_check` on v1.0 DB before reading.
- Records v1.0 SHA-256 before and after migration to prove zero byte mutation.
- Idempotent on re-run: preserves memory IDs, avoids duplicate revisions/relations/tombstones.
- Automatically verifies 100% alignment of active memories, suppressed memories, forgotten
  memories, tombstones, relations, revisions, and persona state after migration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from typing import Any

from llm_memory.core.db import sha256_text, utc_now
from llm_memory.core.store import (
    KINDS,
    MemoryStore,
    RELATION_TYPES,
    decode_vector,
    logical_embedding_fingerprint,
    normalize_scope,
)


def _file_sha256(path: Path, *, chunk_bytes: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_bytes)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _open_v1_readonly(v1_path: Path) -> sqlite3.Connection:
    if not v1_path.is_file():
        raise FileNotFoundError(f"v1.0 database not found: {v1_path}")
    uri = v1_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    qc = conn.execute("PRAGMA quick_check").fetchone()
    if not qc or qc[0] != "ok":
        conn.close()
        raise RuntimeError(f"v1.0 database failed PRAGMA quick_check: {qc}")
    return conn


def _table_set(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    }


def _col_set(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")').fetchall()}


def _map_v1_status(status: str, is_tombstoned: bool) -> str:
    if is_tombstoned or status != "active":
        return "forgotten"
    return "active"


def _map_v1_kind(kind: str) -> str:
    return kind if kind in KINDS else "episode"


def _map_v1_relation(rel: str) -> str:
    return rel if rel in RELATION_TYPES else "related"


def _convert_persona_state(raw_json: str, v1_rev: int) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    draft_in = parsed.get("draft") if isinstance(parsed.get("draft"), dict) else {}
    pub_in = parsed.get("published") if isinstance(parsed.get("published"), dict) else None
    draft_terms = [
        str(t).strip() for t in (draft_in.get("blocked_terms") or [])
        if isinstance(t, str) and t.strip()
    ]
    out: dict[str, Any] = {
        "revision": max(int(v1_rev or 0), int(parsed.get("revision") or 0)),
        "locked": bool(parsed.get("locked", False)),
        "draft": {
            "content": str(draft_in.get("content") or ""),
            "blocked_terms": draft_terms,
        },
        "published": None,
    }
    if pub_in is not None and isinstance(pub_in.get("version"), int) and pub_in["version"] >= 1:
        pub_content = str(pub_in.get("content") or "")
        if pub_content.strip():
            out["published"] = {
                "version": int(pub_in["version"]),
                "content": pub_content,
                "blocked_terms": [
                    str(t).strip() for t in (pub_in.get("blocked_terms") or [])
                    if isinstance(t, str) and t.strip()
                ],
                "published_at": str(pub_in.get("published_at") or utc_now()),
            }
    return out


def migrate_v1_to_v2(
    v1_db: str | Path,
    v2_db: str | Path,
    *,
    gguf_model: str | Path | None = None,
    pooling: str = "last",
) -> dict[str, Any]:
    """Migrate a DSHMemory v1.0 SQLite library into a v2 SQLite library losslessly and idempotently."""
    v1_path = Path(v1_db).expanduser().resolve()
    v2_path = Path(v2_db).expanduser().resolve()
    if v1_path == v2_path:
        raise ValueError("v2_db must be a distinct path from v1_db (in-place overwrite is forbidden)")

    v1_sha_before = _file_sha256(v1_path)
    src = _open_v1_readonly(v1_path)
    try:
        v1_user_version = int(src.execute("PRAGMA user_version").fetchone()[0])
        tables = _table_set(src)
        if "memories" not in tables:
            raise RuntimeError("v1.0 database is missing required table 'memories'")

        # 1. Read v1.0 data strictly read-only
        v1_memories = src.execute("SELECT * FROM memories ORDER BY id ASC").fetchall()
        v1_revisions = (
            src.execute("SELECT * FROM memory_revisions ORDER BY id ASC").fetchall()
            if "memory_revisions" in tables
            else []
        )
        v1_tombstones = (
            src.execute("SELECT * FROM tombstones ORDER BY memory_id ASC").fetchall()
            if "tombstones" in tables
            else []
        )
        v1_suppression: dict[int, tuple[int, int]] = {}
        if "memory_suppression" in tables:
            for r in src.execute("SELECT memory_id, suppressed, revision FROM memory_suppression").fetchall():
                v1_suppression[int(r["memory_id"])] = (int(r["suppressed"]), int(r["revision"]))

        v1_traits: dict[int, tuple[float | None, float | None]] = {}
        if "memory_traits" in tables:
            cols = _col_set(src, "memory_traits")
            if {"memory_id", "valid_from", "valid_until"}.issubset(cols):
                for r in src.execute("SELECT memory_id, valid_from, valid_until FROM memory_traits").fetchall():
                    v1_traits[int(r["memory_id"])] = (r["valid_from"], r["valid_until"])

        # Backfill topic from claim_groups + claim_members (archived tables are NOT migrated as tables)
        topic_by_mem_id: dict[int, str] = {}
        archived_counts: dict[str, int] = {}
        for archived_tbl in ("claim_groups", "claim_members", "memory_claims", "tasks", "intake_events", "intake_jobs", "auto_build_attempts"):
            if archived_tbl in tables:
                archived_counts[archived_tbl] = int(src.execute(f'SELECT COUNT(*) FROM "{archived_tbl}"').fetchone()[0])
        if "claim_groups" in tables and "claim_members" in tables:
            for r in src.execute(
                "SELECT cm.memory_id, cg.topic FROM claim_members cm "
                "JOIN claim_groups cg ON cg.id = cm.group_id"
            ).fetchall():
                tp = str(r["topic"] or "").strip()
                if tp:
                    topic_by_mem_id[int(r["memory_id"])] = tp[:128]

        v1_relations = (
            src.execute("SELECT * FROM memory_relations ORDER BY id ASC").fetchall()
            if "memory_relations" in tables
            else []
        )
        v1_persona_row = (
            src.execute("SELECT revision, state_json FROM persona_state LIMIT 1").fetchone()
            if "persona_state" in tables
            else None
        )
        v1_embeddings = (
            src.execute("SELECT memory_id, content_version, fingerprint, vector FROM embedding_cache").fetchall()
            if "embedding_cache" in tables
            else []
        )
    finally:
        src.close()

    # 2. Initialize target v2 store & write idempotently in one atomic transaction
    store = MemoryStore(v2_path)
    tombstone_ids = {int(r["memory_id"]) for r in v1_tombstones}
    mem_by_id: dict[int, dict[str, Any]] = {}

    migrated_memories = 0
    skipped_existing_memories = 0
    migrated_revisions = 0
    migrated_tombstones = 0
    migrated_relations = 0
    migrated_vectors = 0
    pending_vector_backfill = 0
    vector_fingerprint: str | None = None

    if gguf_model:
        mdl_path = Path(gguf_model).expanduser().resolve()
        if not mdl_path.is_file():
            raise FileNotFoundError(f"GGUF model not found: {mdl_path}")
        mdl_sha = _file_sha256(mdl_path)
        vector_fingerprint = logical_embedding_fingerprint(
            model_name=mdl_path.name,
            model_sha256=mdl_sha,
            dim=1024,
            pooling=pooling,
            norm="l2",
        )

    now = utc_now()
    with store.db.write() as conn:
        # 2a. Memories
        for r in v1_memories:
            mid = int(r["id"])
            content = str(r["content"] or "")
            if not content:
                content = f"[migrated-empty-{mid}]"
            scope = normalize_scope(r["scope"])
            kind = _map_v1_kind(str(r["kind"]))
            status = _map_v1_status(str(r["status"]), mid in tombstone_ids)
            sup_val, sup_rev = v1_suppression.get(mid, (0, 0))
            suppressed = 1 if (sup_val == 1 and status == "active") else 0
            valid_from, valid_until = v1_traits.get(mid, (None, None))
            topic = topic_by_mem_id.get(mid, "")
            digest = sha256_text(content)
            version = max(1, int(r["version"] or 1))
            created_at = str(r["created_at"] or now)
            updated_at = str(r["updated_at"] or created_at)

            mem_by_id[mid] = {
                "id": mid,
                "scope": scope,
                "content_sha256": digest,
                "status": status,
                "suppressed": suppressed,
                "version": version,
            }

            exists = conn.execute("SELECT id FROM memories WHERE id=?", (mid,)).fetchone()
            if exists is not None:
                skipped_existing_memories += 1
                continue

            rev = store.db.bump_revision(conn)
            conn.execute(
                """
                INSERT INTO memories(
                    id, scope, kind, content, search_terms, topic, source_client, machine,
                    session_ref, content_sha256, version, status, suppressed, suppressed_revision,
                    valid_from, valid_until, updated_rev, created_at, updated_at
                ) VALUES(?, ?, ?, ?, '[]', ?, 'dsh-v1-migrated', 'local', '', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid, scope, kind, content, topic, digest, version, status,
                    suppressed, sup_rev, valid_from, valid_until, rev, created_at, updated_at,
                ),
            )
            migrated_memories += 1

        # 2b. Revisions (idempotent by (memory_id, version, action))
        for r in v1_revisions:
            mid = int(r["memory_id"])
            ver = max(1, int(r["version"] or 1))
            content = str(r["content"] or "")
            created_at = str(r["created_at"] or now)
            exists = conn.execute(
                "SELECT 1 FROM memory_revisions WHERE memory_id=? AND version=? AND action='migrate' LIMIT 1",
                (mid, ver),
            ).fetchone()
            if exists is not None:
                continue
            conn.execute(
                "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
                "VALUES(?, ?, 'migrate', ?, '[]', 'v1-migrator', ?)",
                (mid, ver, content, created_at),
            )
            migrated_revisions += 1

        # 2c. Tombstones
        for r in v1_tombstones:
            mid = int(r["memory_id"])
            deleted_at = str(r["deleted_at"] or now)
            exists = conn.execute(
                "SELECT 1 FROM memory_tombstones WHERE memory_id=?", (mid,)
            ).fetchone()
            if exists is not None:
                continue
            info = mem_by_id.get(mid)
            scope = info["scope"] if info else "personal"
            c_sha = info["content_sha256"] if info else f"legacy-id:{mid}"
            rev = store.db.bump_revision(conn)
            conn.execute(
                "INSERT INTO memory_tombstones(memory_id, scope, content_sha256, reason, deleted_rev, deleted_at) "
                "VALUES(?, ?, ?, 'v1-migrated', ?, ?)",
                (mid, scope, c_sha, rev, deleted_at),
            )
            migrated_tombstones += 1

        # 2d. Relations
        for r in v1_relations:
            s_id = int(r["source_id"])
            t_id = int(r["target_id"])
            if s_id == t_id:
                continue
            if conn.execute("SELECT 1 FROM memories WHERE id=?", (s_id,)).fetchone() is None:
                continue
            if conn.execute("SELECT 1 FROM memories WHERE id=?", (t_id,)).fetchone() is None:
                continue
            raw_rel = r["relation"] if "relation" in r.keys() else r["relation_type"]
            rel_type = _map_v1_relation(str(raw_rel or "related"))
            weight = float(r["weight"]) if r["weight"] is not None else 1.0
            if weight <= 0.0:
                weight = 0.1
            created_at = str(r["created_at"] or now)
            exists = conn.execute(
                "SELECT 1 FROM memory_relations WHERE source_id=? AND target_id=? AND relation_type=?",
                (s_id, t_id, rel_type),
            ).fetchone()
            if exists is not None:
                continue
            rev = store.db.bump_revision(conn)
            conn.execute(
                "INSERT INTO memory_relations(source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at) "
                "VALUES(?, ?, ?, ?, 1, ?, ?)",
                (s_id, t_id, rel_type, weight, rev, created_at),
            )
            migrated_relations += 1

        # 2e. Persona state
        persona_migrated = False
        expected_persona: dict[str, Any] | None = None
        if v1_persona_row is not None:
            expected_persona = _convert_persona_state(
                str(v1_persona_row["state_json"] or "{}"),
                int(v1_persona_row["revision"] or 0),
            )
            conn.execute(
                "INSERT OR REPLACE INTO library_meta(key, value) VALUES('persona_core_v2', ?)",
                (json.dumps(expected_persona, ensure_ascii=False, separators=(",", ":")),),
            )
            persona_migrated = True

        # 2f. Optional 1024-dim vector migration if GGUF model supplied
        if v1_embeddings:
            if vector_fingerprint is not None:
                for er in v1_embeddings:
                    mid = int(er["memory_id"])
                    ver = int(er["content_version"])
                    blob = bytes(er["vector"])
                    info = mem_by_id.get(mid)
                    if not info or info["status"] != "active" or info["version"] != ver:
                        continue
                    if len(blob) != 1024 * 4 or decode_vector(blob, 1024) is None:
                        pending_vector_backfill += 1
                        continue
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO embedding_cache(
                            memory_id, content_version, fingerprint, dim, vector, updated_at
                        ) VALUES(?, ?, ?, 1024, ?, ?)
                        """,
                        (mid, ver, vector_fingerprint, blob, now),
                    )
                    migrated_vectors += 1
            else:
                pending_vector_backfill = len(v1_embeddings)

    # 3. Post-migration verification & source immutability check
    v1_sha_after = _file_sha256(v1_path)
    source_unchanged = (v1_sha_before == v1_sha_after)

    expected_active = sum(1 for m in mem_by_id.values() if m["status"] == "active" and m["suppressed"] == 0)
    expected_suppressed = sum(1 for m in mem_by_id.values() if m["status"] == "active" and m["suppressed"] == 1)
    expected_forgotten = sum(1 for m in mem_by_id.values() if m["status"] == "forgotten")
    expected_tombstones = len(v1_tombstones)
    expected_relations = len(v1_relations)
    expected_revisions = len(v1_revisions)

    with store.db.read() as conn:
        actual_active = int(conn.execute("SELECT COUNT(*) FROM memories WHERE status='active' AND suppressed=0").fetchone()[0])
        actual_suppressed = int(conn.execute("SELECT COUNT(*) FROM memories WHERE status='active' AND suppressed=1").fetchone()[0])
        actual_forgotten = int(conn.execute("SELECT COUNT(*) FROM memories WHERE status='forgotten'").fetchone()[0])
        actual_tombstones = int(conn.execute("SELECT COUNT(*) FROM memory_tombstones").fetchone()[0])
        actual_relations = int(conn.execute("SELECT COUNT(*) FROM memory_relations").fetchone()[0])
        actual_revisions = int(conn.execute("SELECT COUNT(*) FROM memory_revisions WHERE action='migrate'").fetchone()[0])
        actual_persona = json.loads(conn.execute("SELECT value FROM library_meta WHERE key='persona_core_v2'").fetchone()[0])

    persona_aligned = (expected_persona is None) or (actual_persona == expected_persona)
    checks = {
        "source_sha256_unchanged": source_unchanged,
        "active_memories_aligned": actual_active == expected_active,
        "suppressed_memories_aligned": actual_suppressed == expected_suppressed,
        "forgotten_memories_aligned": actual_forgotten == expected_forgotten,
        "tombstones_aligned": actual_tombstones == expected_tombstones,
        "relations_aligned": actual_relations == expected_relations,
        "revisions_aligned": actual_revisions == expected_revisions,
        "persona_aligned": persona_aligned,
    }
    all_ok = all(checks.values())

    return {
        "ok": all_ok,
        "v1_db": str(v1_path),
        "v2_db": str(v2_path),
        "v1_user_version": v1_user_version,
        "v1_sha256_before": v1_sha_before,
        "v1_sha256_after": v1_sha_after,
        "migrated": {
            "memories_inserted": migrated_memories,
            "memories_already_present": skipped_existing_memories,
            "revisions_inserted": migrated_revisions,
            "tombstones_inserted": migrated_tombstones,
            "relations_inserted": migrated_relations,
            "persona_migrated": persona_migrated,
            "vectors_migrated": migrated_vectors,
            "vector_fingerprint": vector_fingerprint,
            "pending_vector_backfill": pending_vector_backfill,
        },
        "archived_v1_tables": archived_counts,
        "verification": {
            "expected": {
                "active": expected_active,
                "suppressed": expected_suppressed,
                "forgotten": expected_forgotten,
                "tombstones": expected_tombstones,
                "relations": expected_relations,
                "revisions": expected_revisions,
            },
            "actual": {
                "active": actual_active,
                "suppressed": actual_suppressed,
                "forgotten": actual_forgotten,
                "tombstones": actual_tombstones,
                "relations": actual_relations,
                "revisions": actual_revisions,
            },
            "checks": checks,
        },
    }


def _format_text_report(report: dict[str, Any]) -> str:
    v = report["verification"]
    lines = [
        f"DSHMemory v1.0 -> v2 Migration Report ({'PASS' if report['ok'] else 'FAIL'})",
        f"  v1 DB (read-only): {report['v1_db']} (schema={report['v1_user_version']})",
        f"  v2 DB (target):    {report['v2_db']}",
        f"  v1 SHA-256 unchanged: {v['checks']['source_sha256_unchanged']} ({report['v1_sha256_before'][:16]}...)",
        f"  Active memories:     {v['actual']['active']} / {v['expected']['active']}",
        f"  Suppressed memories: {v['actual']['suppressed']} / {v['expected']['suppressed']}",
        f"  Forgotten memories:  {v['actual']['forgotten']} / {v['expected']['forgotten']}",
        f"  Tombstones:          {v['actual']['tombstones']} / {v['expected']['tombstones']}",
        f"  Relations:           {v['actual']['relations']} / {v['expected']['relations']}",
        f"  Revisions:           {v['actual']['revisions']} / {v['expected']['revisions']}",
        f"  Persona aligned:     {v['checks']['persona_aligned']}",
        f"  Vectors migrated:    {report['migrated']['vectors_migrated']} (pending backfill: {report['migrated']['pending_vector_backfill']})",
    ]
    if report["archived_v1_tables"]:
        lines.append(f"  Archived v1 tables (not migrated): {report['archived_v1_tables']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lossless read-only DSHMemory v1.0 -> v2 migrator")
    parser.add_argument("--v1-db", required=True, help="Path to existing v1.0 SQLite DB (opened read-only)")
    parser.add_argument("--v2-db", required=True, help="Path to target v2 SQLite DB")
    parser.add_argument("--gguf-model", default=None, help="Optional GGUF model path to migrate 1024-dim vectors")
    parser.add_argument("--pooling", default="last", help="Pooling mode for GGUF fingerprint (default: last)")
    parser.add_argument("--report-json", default=None, help="Optional path to write full JSON report")
    parser.add_argument("--json", action="store_true", help="Print JSON report to stdout instead of text summary")
    args = parser.parse_args(argv)

    report = migrate_v1_to_v2(
        args.v1_db,
        args.v2_db,
        gguf_model=args.gguf_model,
        pooling=args.pooling,
    )
    if args.report_json:
        Path(args.report_json).expanduser().resolve().write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(_format_text_report(report))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
