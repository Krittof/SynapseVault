"""SQLite WAL connection manager, BEGIN IMMEDIATE transactions, and ordered schema migrator.

Owns the frozen Track 1 + Track 2 forward-compatible Schema v2 DDL and supports
incremental forward migrations (`schema_version`: 2 -> 3 -> ...) without breaking older data.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import uuid
from typing import Callable

SCHEMA_VERSION = 7

_V2_DDL: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS library_meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS memories (
        id                  INTEGER PRIMARY KEY AUTOINCREMENT,
        scope               TEXT NOT NULL DEFAULT 'personal',
        kind                TEXT NOT NULL CHECK(kind IN ('persona', 'user_profile', 'episode', 'transient')),
        content             TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 20000),
        search_terms        TEXT NOT NULL DEFAULT '[]',
        topic               TEXT NOT NULL DEFAULT '',
        source_client       TEXT NOT NULL DEFAULT 'manual',
        machine             TEXT NOT NULL DEFAULT 'local',
        session_ref         TEXT NOT NULL DEFAULT '',
        content_sha256      TEXT NOT NULL,
        version             INTEGER NOT NULL DEFAULT 1,
        status              TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'forgotten')),
        suppressed          INTEGER NOT NULL DEFAULT 0 CHECK(suppressed IN (0, 1)),
        suppressed_revision INTEGER NOT NULL DEFAULT 0,
        valid_from          REAL,
        valid_until         REAL,
        updated_rev         INTEGER NOT NULL DEFAULT 0,
        created_at          TEXT NOT NULL,
        updated_at          TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_memories_scope_active ON memories(scope, status, suppressed, updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_memories_scope_sha ON memories(scope, content_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_memories_topic ON memories(scope, topic, status, suppressed)",
    "CREATE INDEX IF NOT EXISTS idx_memories_updated_rev ON memories(updated_rev)",
    """
    CREATE TABLE IF NOT EXISTS memory_revisions (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        memory_id    INTEGER NOT NULL,
        version      INTEGER NOT NULL,
        action       TEXT NOT NULL,
        content      TEXT NOT NULL,
        search_terms TEXT NOT NULL DEFAULT '[]',
        actor        TEXT NOT NULL DEFAULT 'system',
        created_at   TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_revisions_memory ON memory_revisions(memory_id, id DESC)",
    """
    CREATE TABLE IF NOT EXISTS memory_tombstones (
        memory_id      INTEGER PRIMARY KEY,
        scope          TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        reason         TEXT NOT NULL DEFAULT '',
        deleted_rev    INTEGER NOT NULL DEFAULT 0,
        deleted_at     TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tombstones_scope_sha ON memory_tombstones(scope, content_sha256)",
    "CREATE INDEX IF NOT EXISTS idx_tombstones_deleted_rev ON memory_tombstones(deleted_rev)",
    """
    CREATE TABLE IF NOT EXISTS memory_relations (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        source_id     INTEGER NOT NULL REFERENCES memories(id),
        target_id     INTEGER NOT NULL REFERENCES memories(id),
        relation_type TEXT NOT NULL CHECK(
            relation_type IN ('related', 'supersedes', 'depends_on', 'contradicts', 'elaborates')
        ),
        weight        REAL NOT NULL DEFAULT 1.0,
        confirmed     INTEGER NOT NULL DEFAULT 1 CHECK(confirmed IN (0, 1)),
        updated_rev   INTEGER NOT NULL DEFAULT 0,
        created_at    TEXT NOT NULL,
        UNIQUE(source_id, target_id, relation_type)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_relations_source ON memory_relations(source_id)",
    "CREATE INDEX IF NOT EXISTS idx_relations_target ON memory_relations(target_id)",
    "CREATE INDEX IF NOT EXISTS idx_relations_updated_rev ON memory_relations(updated_rev)",
    """
    CREATE TABLE IF NOT EXISTS embedding_cache (
        memory_id       INTEGER NOT NULL REFERENCES memories(id),
        content_version INTEGER NOT NULL,
        fingerprint     TEXT NOT NULL,
        dim             INTEGER NOT NULL CHECK(dim BETWEEN 16 AND 4096),
        vector          BLOB NOT NULL CHECK(length(vector) = dim * 4),
        updated_at      TEXT NOT NULL,
        PRIMARY KEY(memory_id, fingerprint)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_embedding_fp ON embedding_cache(fingerprint, memory_id)",
    """
    CREATE TABLE IF NOT EXISTS inbox_events (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        scope          TEXT NOT NULL DEFAULT 'personal',
        source_client  TEXT NOT NULL DEFAULT 'manual',
        machine        TEXT NOT NULL DEFAULT 'local',
        session_ref    TEXT NOT NULL DEFAULT '',
        event_key      TEXT NOT NULL,
        content        TEXT NOT NULL CHECK(length(content) BETWEEN 1 AND 20000),
        metadata       TEXT NOT NULL DEFAULT '{}',
        content_sha256 TEXT NOT NULL,
        status         TEXT NOT NULL DEFAULT 'pending' CHECK(
            status IN ('pending', 'claimed', 'consolidated', 'skipped')
        ),
        claim_token    TEXT,
        created_at     TEXT NOT NULL,
        updated_at     TEXT NOT NULL,
        UNIQUE(scope, source_client, machine, session_ref, event_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_inbox_status ON inbox_events(status, scope, id ASC)",
    """
    CREATE TABLE IF NOT EXISTS scoped_tokens (
        token_id       TEXT PRIMARY KEY,
        token_hash     TEXT NOT NULL UNIQUE,
        role           TEXT NOT NULL CHECK(role IN ('admin', 'curator', 'contributor', 'reader')),
        client_name    TEXT NOT NULL,
        machine        TEXT NOT NULL DEFAULT 'local',
        allowed_scopes TEXT NOT NULL DEFAULT '["*"]',
        allow_dsh_host INTEGER NOT NULL DEFAULT 0 CHECK(allow_dsh_host IN (0, 1)),
        note           TEXT NOT NULL DEFAULT '',
        created_at     TEXT NOT NULL,
        last_used_at   TEXT,
        revoked_at     TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS source_sessions (
        session_id    TEXT PRIMARY KEY,
        source_client TEXT NOT NULL,
        machine       TEXT NOT NULL DEFAULT 'local',
        title         TEXT NOT NULL DEFAULT '',
        workspace     TEXT NOT NULL DEFAULT '',
        mapped_scope  TEXT NOT NULL DEFAULT 'personal',
        mount_id      TEXT NOT NULL DEFAULT '',
        last_seq      INTEGER NOT NULL DEFAULT 0,
        updated_at    TEXT NOT NULL
    )
    """,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def _migrate_to_v2(conn: sqlite3.Connection) -> None:
    """Apply frozen v2 baseline DDL and seed default library_meta keys."""
    for ddl in _V2_DDL:
        conn.execute(ddl)
    default_gov = json.dumps(
        {
            "config_version": 2,
            "auto_inject": True,
            "default_client_included": True,
            "default_machine_included": True,
            "clients": {},
            "machines": {},
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    default_persona = json.dumps(
        {
            "revision": 0,
            "locked": False,
            "draft": {"content": "", "blocked_terms": []},
            "published": None,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    defaults = {
        "schema_version": str(SCHEMA_VERSION),
        "library_uuid": str(uuid.uuid4()),
        "global_revision": "0",
        "global_pause": "0",
        "governance_policy_v2": default_gov,
        "persona_core_v2": default_persona,
        "persona_observer_enabled": "0",
    }
    for k, v in defaults.items():
        conn.execute("INSERT OR IGNORE INTO library_meta(key, value) VALUES(?, ?)", (k, v))
    conn.execute("PRAGMA user_version = 2")


def _migrate_to_v3(conn: sqlite3.Connection) -> None:
    """Apply additive v3 schema upgrades: persisted recall_traces audit table + v1.1 memory columns."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS recall_traces (
            trace_id         TEXT PRIMARY KEY,
            created_at       TEXT NOT NULL,
            source_client    TEXT NOT NULL DEFAULT 'unknown',
            machine          TEXT NOT NULL DEFAULT 'local',
            channel          TEXT NOT NULL DEFAULT 'search',
            scope            TEXT NOT NULL DEFAULT 'personal',
            query_sha256     TEXT NOT NULL,
            query_preview    TEXT NOT NULL DEFAULT '',
            tier             TEXT NOT NULL DEFAULT 'tier0_lexical_maxsim',
            degraded         INTEGER NOT NULL DEFAULT 0 CHECK(degraded IN (0, 1)),
            reason           TEXT NOT NULL DEFAULT 'ok',
            mmr_applied      INTEGER NOT NULL DEFAULT 0 CHECK(mmr_applied IN (0, 1)),
            guaranteed_count INTEGER NOT NULL DEFAULT 0,
            returned_items   TEXT NOT NULL DEFAULT '[]',
            global_revision  INTEGER NOT NULL DEFAULT 0,
            elapsed_ms       REAL NOT NULL DEFAULT 0.0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recall_traces_created ON recall_traces(created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recall_traces_client ON recall_traces(source_client, created_at DESC)")

    existing_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(memories)").fetchall()}
    add_cols: tuple[tuple[str, str], ...] = (
        ("pinned", "INTEGER NOT NULL DEFAULT 0 CHECK(pinned IN (0, 1))"),
        ("importance", "REAL NOT NULL DEFAULT 1.0"),
        ("hit_count", "INTEGER NOT NULL DEFAULT 0"),
        ("last_hit_at", "TEXT"),
        ("event_time", "REAL"),
    )
    for col_name, col_ddl in add_cols:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE memories ADD COLUMN {col_name} {col_ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_pinned ON memories(scope, pinned, status, suppressed)")

    v3_defaults = {
        "recall_trace_enabled": "1",
        "recall_trace_max_rows": "5000",
    }
    for k, v in v3_defaults.items():
        conn.execute("INSERT OR IGNORE INTO library_meta(key, value) VALUES(?, ?)", (k, v))
    conn.execute("PRAGMA user_version = 3")


def _migrate_to_v4(conn: sqlite3.Connection) -> None:
    """Apply additive v4 schema upgrade: 4-tier source_authority column + index."""
    existing_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(memories)").fetchall()}
    if "source_authority" not in existing_cols:
        conn.execute(
            "ALTER TABLE memories ADD COLUMN source_authority TEXT NOT NULL DEFAULT 'agent_inferred' "
            "CHECK(source_authority IN ('human_verified', 'code_observed', 'doc_extracted', 'agent_inferred'))"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_memories_authority ON memories(scope, source_authority, status, suppressed)"
    )
    conn.execute("PRAGMA user_version = 4")


def _migrate_to_v5(conn: sqlite3.Connection) -> None:
    """Apply additive v5 schema upgrade: batch_audit_log table for bulk remediation & rollback."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS batch_audit_log (
            batch_id       TEXT PRIMARY KEY,
            action         TEXT NOT NULL,
            actor          TEXT NOT NULL DEFAULT 'admin',
            filter_json    TEXT NOT NULL DEFAULT '{}',
            params_json    TEXT NOT NULL DEFAULT '{}',
            before_state   TEXT NOT NULL DEFAULT '[]',
            after_ids      TEXT NOT NULL DEFAULT '[]',
            created_at     TEXT NOT NULL,
            rolled_back_at TEXT
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_batch_audit_created ON batch_audit_log(created_at DESC)")
    conn.execute("PRAGMA user_version = 5")


def _migrate_to_v6(conn: sqlite3.Connection) -> None:
    """Apply additive v6 schema upgrade: hook_seen_sessions table for Turn-1 continuity."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS hook_seen_sessions (
            session_id    TEXT NOT NULL,
            scope         TEXT NOT NULL DEFAULT 'personal',
            first_seen_at TEXT NOT NULL,
            PRIMARY KEY (session_id, scope)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_hook_seen_first ON hook_seen_sessions(first_seen_at DESC)")
    conn.execute("PRAGMA user_version = 6")


def _migrate_to_v7(conn: sqlite3.Connection) -> None:
    """Ensure hook_seen_sessions uses composite PRIMARY KEY (session_id, scope)."""
    cols = conn.execute("PRAGMA table_info(hook_seen_sessions)").fetchall()
    pk_cols = [str(c["name"]) for c in cols if int(c["pk"] or 0) > 0]
    if pk_cols != ["session_id", "scope"]:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS hook_seen_sessions_v7 (
                session_id    TEXT NOT NULL,
                scope         TEXT NOT NULL DEFAULT 'personal',
                first_seen_at TEXT NOT NULL,
                PRIMARY KEY (session_id, scope)
            )
            """
        )
        conn.execute(
            "INSERT OR IGNORE INTO hook_seen_sessions_v7(session_id, scope, first_seen_at) "
            "SELECT session_id, scope, first_seen_at FROM hook_seen_sessions"
        )
        conn.execute("DROP TABLE hook_seen_sessions")
        conn.execute("ALTER TABLE hook_seen_sessions_v7 RENAME TO hook_seen_sessions")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_hook_seen_first ON hook_seen_sessions(first_seen_at DESC)")
    conn.execute("PRAGMA user_version = 7")


# Ordered incremental schema migrations: (target_version, migration_fn)
MIGRATIONS: tuple[tuple[int, Callable[[sqlite3.Connection], None]], ...] = (
    (2, _migrate_to_v2),
    (3, _migrate_to_v3),
    (4, _migrate_to_v4),
    (5, _migrate_to_v5),
    (6, _migrate_to_v6),
    (7, _migrate_to_v7),
)


class DatabaseManager:
    """Thread-safe SQLite WAL manager with BEGIN IMMEDIATE locking & forward schema migrator."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tls = threading.local()
        self._init_wal()
        self._apply_migrations()

    def _init_wal(self) -> None:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        finally:
            conn.close()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def read(self):
        active = getattr(self._tls, "write_conn", None)
        if active is not None:
            yield active
            return
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write(self):
        with self._lock:
            active = getattr(self._tls, "write_conn", None)
            if active is not None:
                depth = int(getattr(self._tls, "sp_depth", 0)) + 1
                self._tls.sp_depth = depth
                sp_name = f"sv_sp_{depth}"
                active.execute(f"SAVEPOINT {sp_name}")
                try:
                    yield active
                    active.execute(f"RELEASE SAVEPOINT {sp_name}")
                except BaseException:
                    try:
                        active.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                        active.execute(f"RELEASE SAVEPOINT {sp_name}")
                    except sqlite3.Error:
                        pass
                    raise
                finally:
                    self._tls.sp_depth = depth - 1
                return
            conn = self.connect()
            self._tls.write_conn = conn
            self._tls.sp_depth = 0
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            finally:
                self._tls.write_conn = None
                self._tls.sp_depth = 0
                conn.close()

    def _apply_migrations(self) -> None:
        with self.write() as conn:
            has_meta = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='library_meta'"
            ).fetchone()
            current_ver = 0
            if has_meta is not None:
                row = conn.execute("SELECT value FROM library_meta WHERE key='schema_version'").fetchone()
                if row is not None:
                    try:
                        current_ver = int(row["value"])
                    except ValueError:
                        current_ver = 0
            for target_ver, fn in MIGRATIONS:
                if current_ver < target_ver:
                    fn(conn)
                    conn.execute(
                        "INSERT OR REPLACE INTO library_meta(key, value) VALUES('schema_version', ?)",
                        (str(target_ver),),
                    )
                    current_ver = target_ver

    @staticmethod
    def bump_revision(conn: sqlite3.Connection) -> int:
        row = conn.execute("SELECT value FROM library_meta WHERE key='global_revision'").fetchone()
        rev = int(row["value"]) + 1 if row else 1
        conn.execute(
            "INSERT OR REPLACE INTO library_meta(key, value) VALUES('global_revision', ?)",
            (str(rev),),
        )
        return rev
