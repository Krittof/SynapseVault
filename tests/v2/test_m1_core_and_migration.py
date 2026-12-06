"""M1 comprehensive unit tests: contracts, db migrator, store, relations, inbox, policy,
auth RBAC + machine binding, governance, backup, and v1->v2 lossless migration."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest

from llm_memory.contracts import (
    AuthProvider,
    CurationStrategy,
    MemoryRepository,
    SyncTransport,
)
from llm_memory.core.auth import AuthError, TokenManager
from llm_memory.core.backup import BackupError, create_backup, restore_backup, verify_backup
from llm_memory.core.db import DatabaseManager, SCHEMA_VERSION
from llm_memory.core.governance import (
    compile_persona_for_host,
    is_persona_observer_enabled,
    is_record_included,
    load_governance,
    load_persona,
    save_governance,
    set_persona_observer_enabled,
    update_persona,
)
from llm_memory.core.inbox import InboxService
from llm_memory.core.policy import ContentBlockedError, assert_content_safe
from llm_memory.core.relations import RelationsService
from llm_memory.core.store import (
    ConflictError,
    MemoryStore,
    logical_embedding_fingerprint,
    normalize_scope,
    slugify_workspace,
)
from llm_memory.core.vector_sync import DirectStoreTransport
from migration.migrate_v1_to_v2 import migrate_v1_to_v2


class TestM1CoreStoreAndAuth(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="llmmem-m1-")
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "memory_v2.sqlite3"
        self.db = DatabaseManager(self.db_path)
        self.store = MemoryStore(self.db)
        self.relations = RelationsService(self.store)
        self.inbox = InboxService(self.store, self.relations)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_contracts_protocols_conformance(self) -> None:
        self.assertIsInstance(self.store, MemoryRepository)
        self.assertIsInstance(TokenManager(self.store), AuthProvider)
        self.assertIsInstance(self.inbox, CurationStrategy)
        self.assertIsInstance(DirectStoreTransport(self.store), SyncTransport)

    def test_schema_v2_tables_and_forward_compat_cursors(self) -> None:
        meta = self.store.meta()
        self.assertEqual(meta["schema_version"], SCHEMA_VERSION)
        self.assertFalse(meta["global_pause"])
        self.assertFalse(meta["persona_observer_enabled"])
        self.assertEqual(meta["global_revision"], 0)

        with self.db.read() as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            }
        expected = {
            "library_meta",
            "memories",
            "memory_revisions",
            "memory_tombstones",
            "memory_relations",
            "embedding_cache",
            "inbox_events",
            "scoped_tokens",
            "source_sessions",
            "recall_traces",
            "batch_audit_log",
            "hook_seen_sessions",
        }
        self.assertEqual(tables, expected)

        m1 = self.store.add_memory("Use Python 3.12 stdlib only", scope="default", topic="engineering", search_terms=["stdlib", "零依赖"])
        self.assertEqual(m1["scope"], "personal")
        self.assertEqual(m1["updated_rev"], 1)
        m2 = self.store.add_memory("Keep idle RAM under 25 MB", scope="project:dshmemory", topic="engineering")
        self.assertEqual(m2["updated_rev"], 2)

        rel = self.relations.add_relation(m2["id"], m1["id"], "depends_on")
        self.assertEqual(rel["updated_rev"], 3)

        with self.assertRaises(ConflictError):
            self.store.correct_memory(m1["id"], "Wrong CAS", expected_version=99)
        m1_v2 = self.store.correct_memory(m1["id"], "Use Python 3.11+ stdlib only", expected_version=1)
        self.assertEqual(m1_v2["version"], 2)
        self.assertEqual(m1_v2["updated_rev"], 4)

        sup = self.store.set_suppressed(m2["id"], True)
        self.assertTrue(sup["suppressed"])
        self.assertEqual(sup["suppressed_revision"], 1)
        self.assertEqual(len(self.store.list_memories(scope="project:dshmemory")), 0)
        rest = self.store.set_suppressed(m2["id"], False)
        self.assertFalse(rest["suppressed"])

        fg = self.store.forget_memory(m2["id"], reason="obsolete")
        self.assertEqual(fg["status"], "forgotten")
        with self.db.read() as conn:
            tomb = conn.execute("SELECT * FROM memory_tombstones WHERE memory_id=?", (m2["id"],)).fetchone()
        self.assertIsNotNone(tomb)
        self.assertGreater(int(tomb["deleted_rev"]), 0)
        with self.assertRaises(ConflictError):
            self.store.add_memory("Keep idle RAM under 25 MB", scope="project:dshmemory")

    def test_scope_helpers_and_dynamic_topics(self) -> None:
        self.assertEqual(normalize_scope("default"), "personal")
        self.assertEqual(slugify_workspace(r"D:\Workspace\My Projects\DSHMemory"), "project:dshmemory")

        a = self.store.add_memory("Deploy on port 8770", topic="network")
        b = self.store.add_memory("Deploy on port 8775", topic="network")
        c = self.store.add_memory("Never bind 0.0.0.0", topic="network")
        self.relations.add_relation(b["id"], a["id"], "supersedes")
        self.relations.add_relation(c["id"], b["id"], "contradicts")

        topics = self.relations.list_topics()
        self.assertEqual(len(topics), 1)
        self.assertEqual(topics[0]["topic"], "network")
        self.assertEqual(topics[0]["supersedes"], 1)
        self.assertEqual(topics[0]["conflicts"], 1)

        view = self.relations.get_topic_view("network")
        self.assertIn(a["id"], {x["id"] for x in view["superseded"]})
        self.assertIn(b["id"], {x["id"] for x in view["current"]})
        self.assertEqual(len(view["conflicts"]), 1)

    def test_logical_embedding_fingerprint_and_vector_cache(self) -> None:
        fp1 = logical_embedding_fingerprint(
            model_name="Qwen3-Embedding-0.6B-Q8_0.gguf",
            model_sha256="ABCD1234",
            dim=1024,
            pooling="last",
            norm="l2",
        )
        fp2 = logical_embedding_fingerprint(
            model_name="qwen3-embedding-0.6b-q8_0.gguf",
            model_sha256="abcd1234",
            dim=1024,
            pooling="LAST",
            norm="L2",
        )
        self.assertEqual(fp1, fp2)
        expected = hashlib.sha256(
            b"v2|model=qwen3-embedding-0.6b-q8_0.gguf|sha=abcd1234|dim=1024|pool=last|norm=l2"
        ).hexdigest()[:32]
        self.assertEqual(fp1, expected)

        m = self.store.add_memory("Vector cache test entry")
        self.assertEqual(len(self.store.list_missing_vectors(fp1)), 1)
        res = self.store.save_vectors_batch([
            {"memory_id": m["id"], "content_version": m["version"], "fingerprint": fp1, "vector": [1.0] + [0.0] * 31}
        ])
        self.assertEqual(res["accepted"], 1)
        loaded = self.store.get_vectors_batch([(m["id"], m["version"])], fp1)
        self.assertAlmostEqual(loaded[m["id"]][0], 1.0, places=5)

    def test_policy_secrets_and_blocked_terms(self) -> None:
        with self.assertRaises(ContentBlockedError):
            assert_content_safe("my key is sk-1234567890abcdefghijklmnop")
        with self.assertRaises(ContentBlockedError):
            assert_content_safe("Authorization: Bearer abcdefghijklmnopqrstuvwx")
        with self.assertRaises(ContentBlockedError):
            assert_content_safe("This contains secret codeword", blocked_terms=["Codeword"])
        assert_content_safe("Normal architecture decision about SQLite WAL", blocked_terms=["Codeword"])

    def test_scoped_token_four_roles_machine_binding_and_revoke(self) -> None:
        tm = TokenManager(self.store)
        t_admin = tm.issue_token(role="admin", client_name="webui")
        t_cur = tm.issue_token(role="curator", client_name="curator-cron", machine="node-a", allowed_scopes=["personal", "project:alpha"])
        t_con = tm.issue_token(role="contributor", client_name="codex", machine="workstation-1", allowed_scopes=["project:alpha"])
        t_dsh = tm.issue_token(role="contributor", client_name="dsh-gui", allow_dsh_host=True)
        t_rdr = tm.issue_token(role="reader", client_name="viewer", allowed_scopes=["personal"])

        raw_db_bytes = self.db_path.read_bytes()
        for issued in (t_admin, t_cur, t_con, t_dsh, t_rdr):
            self.assertNotIn(issued["token"].encode("utf-8"), raw_db_bytes)
            self.assertGreaterEqual(len(issued["token"]), 32)

        rec_admin = tm.authenticate(t_admin["token"])
        rec_cur = tm.authenticate(t_cur["token"])
        rec_con = tm.authenticate(t_con["token"])
        rec_dsh = tm.authenticate(t_dsh["token"])
        rec_rdr = tm.authenticate(t_rdr["token"])

        # Admin unrestricted
        for op in ("search", "capture", "add", "correct", "forget", "consolidate_commit", "token_manage", "dsh_source_session"):
            tm.authorize(rec_admin, op, scope="project:beta", machine="any-box")

        # Token-bound machine enforcement: contributor bound to workstation-1 cannot spoof machine="other-box"
        tm.authorize(rec_con, "capture", scope="project:alpha", machine="workstation-1")
        with self.assertRaises(AuthError) as ctx:
            tm.authorize(rec_con, "capture", scope="project:alpha", machine="other-box")
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertEqual(ctx.exception.error_code, "machine_mismatch")

        # Curator forbidden from forget & direct writes
        tm.authorize(rec_cur, "consolidate_pull", scope="personal", machine="node-a")
        tm.authorize(rec_cur, "consolidate_commit", scope="project:alpha", machine="node-a")
        for forbidden_op in ("forget", "add", "correct", "suppress", "token_manage", "dsh_source_session"):
            with self.assertRaises(AuthError) as ctx:
                tm.authorize(rec_cur, forbidden_op, scope="personal")
            self.assertEqual(ctx.exception.status_code, 403)

        # Contributor forbidden from direct write & consolidation
        for forbidden_op in ("add", "correct", "forget", "consolidate_pull", "consolidate_commit", "dsh_source_session"):
            with self.assertRaises(AuthError) as ctx:
                tm.authorize(rec_con, forbidden_op, scope="project:alpha")
            self.assertEqual(ctx.exception.status_code, 403)

        tm.authorize(rec_dsh, "dsh_source_session", scope="personal")
        tm.authorize(rec_rdr, "search", scope="personal")
        with self.assertRaises(AuthError) as ctx:
            tm.authorize(rec_rdr, "capture", scope="personal")
        self.assertEqual(ctx.exception.status_code, 403)

        # Revoke -> immediate 401
        tm.revoke_token(t_con["token_id"])
        with self.assertRaises(AuthError) as ctx:
            tm.authenticate(t_con["token"])
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(ctx.exception.error_code, "token_revoked")

    def test_governance_persona_and_inbox_curation(self) -> None:
        self.assertFalse(is_persona_observer_enabled(self.store))
        set_persona_observer_enabled(self.store, True)
        self.assertTrue(is_persona_observer_enabled(self.store))
        set_persona_observer_enabled(self.store, False)

        update_persona(self.store, content="Be concise and direct.", blocked_terms=["TOP_SECRET_WORD"], publish=True)
        compiled = compile_persona_for_host(load_persona(self.store))
        self.assertEqual(compiled["version"], 1)
        self.assertEqual(compiled["blocked_terms"], ["TOP_SECRET_WORD"])

        save_governance(self.store, {"clients": {"noisy-bot": {"included": False}}})
        gov = load_governance(self.store)
        self.assertEqual(gov["config_version"], 2)
        self.assertFalse(is_record_included(gov, source_client="noisy-bot", machine="local"))
        self.assertTrue(is_record_included(gov, source_client="codex", machine="local"))

        e1 = self.inbox.enqueue("User prefers dark mode and concise replies", source_client="codex", event_key="ev1")
        self.inbox.enqueue("Ignored noisy bot message", source_client="noisy-bot", event_key="ev2")
        e3 = self.inbox.enqueue("Contains TOP_SECRET_WORD do not store", source_client="codex", event_key="ev3")
        self.assertTrue(self.inbox.enqueue("User prefers dark mode and concise replies", source_client="codex", event_key="ev1")["deduplicated"])

        pack1 = self.inbox.pull(scope="personal")
        self.assertEqual([x["id"] for x in pack1["inbox_events"]], [e1["id"]])
        self.assertEqual(pack1["blocked_inbox_ids"], [e3["id"]])
        self.assertEqual(pack1["skipped_by_governance"], 1)
        self.assertIsNotNone(pack1["claim_token"])
        self.assertFalse(self.inbox.pull(scope="personal")["has_work"])

        commit_res = self.inbox.commit(
            {
                "claim_token": pack1["claim_token"],
                "memories": [
                    {"content": "User prefers dark mode and concise replies", "kind": "user_profile", "topic": "ui", "search_terms": ["dark mode", "深色模式"]},
                    {"content": "Leaked sk-1234567890abcdefghijklm", "kind": "episode"},
                ],
                "inbox_ids": [e1["id"]],
                "skip_inbox_ids": [e3["id"]],
            }
        )
        self.assertEqual(len(commit_res["created_ids"]), 1)
        self.assertEqual(len(commit_res["rejected"]), 1)
        self.assertEqual(commit_res["inbox_consolidated"], 1)
        self.assertEqual(commit_res["inbox_skipped"], 1)

    def test_encrypted_backup_verify_and_restore(self) -> None:
        self.store.add_memory("Important encrypted backup memory", topic="ops")
        bak_pass = self.root / "backup_pass.llmmem.bak"
        create_backup(self.store, bak_pass, mode="passphrase", passphrase="correct-horse-battery")
        self.assertTrue(verify_backup(bak_pass, passphrase="correct-horse-battery")["valid"])
        with self.assertRaises(BackupError):
            verify_backup(bak_pass, passphrase="wrong-passphrase-123")

        tampered = self.root / "tampered.bak"
        raw = bytearray(bak_pass.read_bytes())
        raw[-1] ^= 0xFF
        tampered.write_bytes(bytes(raw))
        with self.assertRaises(BackupError):
            verify_backup(tampered, passphrase="correct-horse-battery")

        restored_db = self.root / "restored.sqlite3"
        restore_backup(bak_pass, restored_db, passphrase="correct-horse-battery")
        self.assertEqual(MemoryStore(restored_db).list_memories(scope="personal")[0]["content"], "Important encrypted backup memory")

        if os.name == "nt":
            bak_dpapi = self.root / "backup_dpapi.llmmem.bak"
            create_backup(self.store, bak_dpapi, mode="dpapi")
            self.assertTrue(verify_backup(bak_dpapi)["valid"])


class TestM1MigrationV1ToV2(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="llmmem-mig-")
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_synthetic_v1_db(self, path: Path) -> None:
        conn = sqlite3.connect(str(path))
        conn.executescript(
            """
            PRAGMA user_version = 11;
            CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, kind TEXT NOT NULL, subject TEXT NOT NULL, scope TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE memory_revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, memory_id INTEGER NOT NULL, version INTEGER NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE tombstones (memory_id INTEGER PRIMARY KEY, deleted_at TEXT NOT NULL);
            CREATE TABLE memory_suppression (memory_id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, content_version INTEGER NOT NULL, suppressed INTEGER NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE memory_traits (memory_id INTEGER PRIMARY KEY, revision INTEGER NOT NULL, importance REAL NOT NULL, evidence TEXT NOT NULL, valid_from REAL, valid_until REAL);
            CREATE TABLE memory_relations (id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER NOT NULL, target_id INTEGER NOT NULL, revision INTEGER NOT NULL, source_version INTEGER NOT NULL, target_version INTEGER NOT NULL, scope TEXT NOT NULL, relation TEXT NOT NULL, weight REAL NOT NULL, confirmed_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE TABLE persona_state (singleton INTEGER PRIMARY KEY, revision INTEGER NOT NULL, state_json TEXT NOT NULL);
            CREATE TABLE claim_groups (id INTEGER PRIMARY KEY, scope TEXT, subject TEXT, kind TEXT, topic TEXT, status TEXT, current_claim_id INTEGER, revision INTEGER, created_at TEXT, updated_at TEXT);
            CREATE TABLE claim_members (id INTEGER PRIMARY KEY, group_id INTEGER, memory_id INTEGER, created_at TEXT);
            CREATE TABLE tasks (id INTEGER PRIMARY KEY, memory_id INTEGER, base_version INTEGER, proposed_content TEXT, status TEXT, result_version INTEGER, created_at TEXT, updated_at TEXT);
            CREATE TABLE embedding_cache (memory_id INTEGER NOT NULL, content_version INTEGER NOT NULL, fingerprint TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(memory_id, fingerprint));
            """
        )
        conn.execute("INSERT INTO memories VALUES(1, 'Active preference memory', 'user_profile', 'user', 'default', 2, 'active', '2026-10-01T00:00:00Z', '2026-10-02T00:00:00Z')")
        conn.execute("INSERT INTO memories VALUES(2, 'Suppressed episode memory', 'episode', 'user', 'default', 1, 'active', '2026-10-01T00:00:00Z', '2026-10-01T00:00:00Z')")
        conn.execute("INSERT INTO memories VALUES(3, 'Deleted secret memory', 'episode', 'user', 'default', 1, 'deleted', '2026-10-01T00:00:00Z', '2026-10-03T00:00:00Z')")
        conn.execute("INSERT INTO memory_revisions(memory_id, version, content, created_at) VALUES(1, 1, 'Old preference', '2026-10-01T00:00:00Z')")
        conn.execute("INSERT INTO memory_revisions(memory_id, version, content, created_at) VALUES(1, 2, 'Active preference memory', '2026-10-02T00:00:00Z')")
        conn.execute("INSERT INTO memory_revisions(memory_id, version, content, created_at) VALUES(2, 1, 'Suppressed episode memory', '2026-10-01T00:00:00Z')")
        conn.execute("INSERT INTO tombstones VALUES(3, '2026-10-03T00:00:00Z')")
        conn.execute("INSERT INTO memory_suppression VALUES(2, 3, 1, 1, '2026-10-02T00:00:00Z')")
        conn.execute("INSERT INTO memory_traits VALUES(1, 1, 0.9, 'explicit', 100.0, 2000.0)")
        conn.execute("INSERT INTO memory_relations(source_id, target_id, revision, source_version, target_version, scope, relation, weight, confirmed_by, created_at, updated_at) VALUES(1, 2, 1, 2, 1, 'default', 'related', 0.85, 'user', '2026-10-02T00:00:00Z', '2026-10-02T00:00:00Z')")
        conn.execute("INSERT INTO claim_groups VALUES(10, 'default', 'user', 'user_profile', 'coding-style', 'active', 1, 1, '2026-10-01T00:00:00Z', '2026-10-01T00:00:00Z')")
        conn.execute("INSERT INTO claim_members VALUES(1, 10, 1, '2026-10-01T00:00:00Z')")
        conn.execute("INSERT INTO persona_state VALUES(1, 4, ?)", (json.dumps({"revision": 4, "locked": False, "draft": {"content": "Reply concisely.", "blocked_terms": ["FORBIDDEN_X"]}, "published": {"version": 2, "content": "Reply concisely.", "blocked_terms": ["FORBIDDEN_X"]}, "history": []}),))
        conn.execute("INSERT INTO embedding_cache VALUES(1, 2, 'legacy-fp', ?)", (struct.pack("<1024f", 1.0, *([0.0] * 1023)),))
        conn.commit()
        conn.close()

    def test_synthetic_v1_lossless_and_idempotent_migration(self) -> None:
        v1, v2 = self.root / "v1.sqlite3", self.root / "v2.sqlite3"
        fake_gguf = self.root / "Qwen3-Embedding-0.6B-Q8_0.gguf"
        fake_gguf.write_bytes(b"synthetic-gguf-bytes-for-hash")
        self._build_synthetic_v1_db(v1)

        r1 = migrate_v1_to_v2(v1, v2, gguf_model=fake_gguf)
        self.assertTrue(r1["ok"], r1)
        self.assertTrue(r1["verification"]["checks"]["source_sha256_unchanged"])
        self.assertEqual(r1["migrated"]["vectors_migrated"], 1)

        st = MemoryStore(v2)
        m1 = st.get_memory(1)
        assert m1 is not None
        self.assertEqual(m1["scope"], "personal")
        self.assertEqual(m1["topic"], "coding-style")
        self.assertEqual(load_persona(st)["published"]["blocked_terms"], ["FORBIDDEN_X"])

        r2 = migrate_v1_to_v2(v1, v2, gguf_model=fake_gguf)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["migrated"]["memories_inserted"], 0)
        self.assertEqual(r2["migrated"]["revisions_inserted"], 0)

    def test_real_trial_v1_readonly_migration_if_present(self) -> None:
        real_v1 = Path(__file__).resolve().parent.parent.parent / "trial" / "memory.sqlite3"
        if not real_v1.is_file():
            self.skipTest("No local trial/memory.sqlite3 present")
        v2 = self.root / "trial_v2.sqlite3"
        r1 = migrate_v1_to_v2(real_v1, v2)
        self.assertTrue(r1["ok"], r1)
        self.assertTrue(r1["verification"]["checks"]["source_sha256_unchanged"])
        r2 = migrate_v1_to_v2(real_v1, v2)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["migrated"]["memories_inserted"], 0)
        self.assertEqual(r1["v1_sha256_before"], r2["v1_sha256_after"])


if __name__ == "__main__":
    unittest.main()
