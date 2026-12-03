"""Layer 1: Two-Phase Bulk Remediation Engine with Atomic Audit & Rollback.

Provides `BatchRemediationService` supporting filtered bulk `move_scope`, `reclassify`,
`replace` (substring/regex with strict ReDoS & safety checks), `supersede`, `suppress`,
`restore`, and `forget` with mandatory two-phase `dry_run` confirmation tokens (bound to
`(id, version)`), inside-transaction CAS re-reads, atomic `batch_audit_log`, and field-scoped
`rollback_batch`.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import threading
import time
from typing import Any

from .db import sha256_text, utc_now
from .governance import active_blocked_terms
from .modules import promote_memory_to_global, reclassify_memory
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
    validate_source_authority,
)

BATCH_ACTIONS = ("move_scope", "reclassify", "replace", "supersede", "suppress", "restore", "forget")
CONFIRM_TTL_SECONDS = 300.0
MAX_PREVIEW_ITEMS = 20
MAX_REGEX_LEN = 200
_BACKREF_RE = re.compile(r"\\[1-9]")
_ANY_QUANT_RE = re.compile(r"(?<!\\)(?:[*+?]|{\d+,?\d*})")


def _log_rev(conn: sqlite3.Connection, mid: int, ver: int, act: str, content: str, terms_json: str, actor: str, now: str) -> None:
    conn.execute(
        "INSERT INTO memory_revisions(memory_id, version, action, content, search_terms, actor, created_at) "
        "VALUES(?, ?, ?, ?, ?, ?, ?)",
        (mid, ver, act, content, terms_json, actor, now),
    )


def record_external_batch(
    store: MemoryStore, *, batch_id: str, action: str, actor: str, after_ids: list[int],
    filter_dict: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
    before_state: list[dict[str, Any]] | None = None, conn: sqlite3.Connection | None = None,
) -> None:
    """Persist a batch audit record (optionally inside an existing write transaction)."""
    sql = (
        "INSERT OR REPLACE INTO batch_audit_log("
        "batch_id, action, actor, filter_json, params_json, before_state, after_ids, created_at, rolled_back_at"
        ") VALUES(?, ?, ?, ?, ?, ?, ?, ?, NULL)"
    )
    vals = (
        batch_id, action, actor,
        json.dumps(filter_dict or {}, ensure_ascii=False, separators=(",", ":")),
        json.dumps(params or {}, ensure_ascii=False, separators=(",", ":")),
        json.dumps(before_state or [], ensure_ascii=False, separators=(",", ":")),
        json.dumps(after_ids, ensure_ascii=False, separators=(",", ":")),
        utc_now(),
    )
    if conn is not None:
        conn.execute(sql, vals)
    else:
        with store.db.write() as wconn:
            wconn.execute(sql, vals)


def _snapshot_row(r: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    raw_terms = r["search_terms"]
    if isinstance(raw_terms, str):
        try:
            terms = json.loads(raw_terms or "[]")
        except json.JSONDecodeError:
            terms = []
    else:
        terms = list(raw_terms or [])
    return {
        "id": int(r["id"]), "scope": str(r["scope"]), "kind": str(r["kind"]),
        "topic": str(r["topic"] or ""),
        "source_authority": str(r["source_authority"] or "agent_inferred"),
        "importance": float(r["importance"] if r["importance"] is not None else 1.0),
        "suppressed": bool(r["suppressed"]), "version": int(r["version"]),
        "content": str(r["content"]), "search_terms": terms,
    }


def _has_quantified_complex_group(pattern: str) -> bool:
    stack: list[bool] = []
    i, n = 0, len(pattern)
    in_class = False
    while i < n:
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[" and not in_class:
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        elif not in_class:
            if ch == "(":
                stack.append(False)
            elif ch == ")" and stack:
                inner_complex = stack.pop()
                nxt = pattern[i + 1] if i + 1 < n else ""
                if inner_complex and nxt in ("*", "+", "?", "{"):
                    return True
                if inner_complex and stack:
                    stack[-1] = True
            elif ch in ("*", "+", "?", "{", "|") and stack:
                stack[-1] = True
        i += 1
    return False


def _compile_safe_regex(pattern: str) -> re.Pattern[str]:
    if len(pattern) > MAX_REGEX_LEN:
        raise ValueError(f"Regex pattern exceeds max length ({MAX_REGEX_LEN})")
    if _BACKREF_RE.search(pattern):
        raise ValueError("Backreferences in batch regex are disallowed for safety")
    if _has_quantified_complex_group(pattern) or len(_ANY_QUANT_RE.findall(pattern)) > 4:
        raise ValueError("Complex/nested quantifiers in batch regex are disallowed for ReDoS safety")
    try:
        return re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"Invalid regex pattern: {exc}") from None


def _apply_replace(text: str, find_str: str, replace_str: str, *, regex_obj: re.Pattern[str] | None) -> str:
    if regex_obj is not None:
        try:
            return regex_obj.sub(replace_str, text)
        except re.error as exc:
            raise ValueError(f"Invalid regex replacement string: {exc}") from None
    return text.replace(find_str, replace_str)


def _sanitize_filter(raw: dict[str, Any] | None, *, action: str) -> tuple[dict[str, Any], bool]:
    """Return normalized filter dict and strict boolean `has_narrow_predicate`."""
    f = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    raw_sc = f.get("scope")
    if isinstance(raw_sc, str) and raw_sc.strip() and raw_sc.strip() != "*":
        out["scope"] = normalize_scope(raw_sc.strip())
    if isinstance(f.get("kind"), str) and f["kind"].strip():
        out["kind"] = validate_kind(f["kind"].strip())
    if isinstance(f.get("topic"), str) and f["topic"].strip():
        out["topic"] = validate_label(f["topic"].strip(), "topic")
    if isinstance(f.get("source_client"), str) and f["source_client"].strip():
        out["source_client"] = validate_label(f["source_client"].strip(), "source_client")
    if isinstance(f.get("source_authority"), str) and f["source_authority"].strip():
        out["source_authority"] = validate_source_authority(f["source_authority"].strip())
    for k in ("session_ref_prefix", "query_contains", "created_after", "created_before"):
        if isinstance(f.get(k), str) and f[k].strip():
            out[k] = f[k].strip()
    if isinstance(f.get("ids"), list):
        clean_ids = sorted({x for x in f["ids"] if type(x) is int and x > 0})
        if clean_ids:
            out["ids"] = clean_ids
    out["include_suppressed"] = True if action == "restore" else bool(f.get("include_suppressed", False))
    narrow = bool(out.get("ids") or out.get("topic") or out.get("session_ref_prefix") or out.get("query_contains"))
    return out, narrow


class BatchRemediationService:
    """Two-phase (`dry_run` -> `confirm_token`) bulk remediation & atomic rollback service."""

    def __init__(self, store: MemoryStore, relations: RelationsService | None = None) -> None:
        self.store = store
        self.relations = relations if relations is not None else RelationsService(store)
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, float]] = {}

    @staticmethod
    def _payload_sig(action: str, filt: dict[str, Any], params: dict[str, Any], pairs: list[tuple[int, int]]) -> str:
        raw = json.dumps({"a": action, "f": filt, "p": params, "iv": pairs}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def _issue_confirm_token(self, sig: str) -> str:
        tok, now = f"btk_{secrets.token_urlsafe(18)}", time.time()
        with self._lock:
            self._tokens = {k: v for k, v in self._tokens.items() if v[1] > now}
            self._tokens[tok] = (sig, now + CONFIRM_TTL_SECONDS)
        return tok

    def _consume_confirm_token(self, token: str | None, sig: str) -> None:
        if not token:
            raise ValueError("Batch execution requires `confirm_token` from a dry_run preview (or explicit CLI --yes)")
        now = time.time()
        with self._lock:
            entry = self._tokens.get(str(token))
            if entry is None or entry[1] <= now:
                self._tokens.pop(str(token), None)
                raise ValueError("confirm_token is invalid or expired; re-run dry_run preview")
            if entry[0] != sig:
                raise ValueError("confirm_token does not match current batch filter/params/versions; re-run dry_run")
            self._tokens.pop(str(token), None)

    def select_memories(self, filt: dict[str, Any] | None, *, action: str = "") -> list[dict[str, Any]]:
        f, _ = _sanitize_filter(filt, action=action)
        rows = self.store.list_memories(
            scope=f.get("scope"), include_suppressed=bool(f.get("include_suppressed", False)),
            include_forgotten=False, kind=f.get("kind"), topic=f.get("topic"),
            source_client=f.get("source_client"), source_authority=f.get("source_authority"), limit=10_000,
        )
        if f.get("ids"):
            id_set = set(f["ids"])
            rows = [r for r in rows if int(r["id"]) in id_set]
        if f.get("session_ref_prefix"):
            rows = [r for r in rows if str(r.get("session_ref") or "").startswith(f["session_ref_prefix"])]
        if f.get("query_contains"):
            needle = f["query_contains"].lower()
            rows = [r for r in rows if needle in str(r.get("content") or "").lower()]
        if f.get("created_after"):
            rows = [r for r in rows if str(r.get("created_at") or "") >= f["created_after"]]
        if f.get("created_before"):
            rows = [r for r in rows if str(r.get("created_at") or "") <= f["created_before"]]
        if action == "restore":
            rows = [r for r in rows if bool(r.get("suppressed"))]
        elif action == "suppress":
            rows = [r for r in rows if not bool(r.get("suppressed")) and r.get("kind") != "persona"]
        elif action == "forget":
            rows = [r for r in rows if r.get("kind") != "persona"]
        return rows

    def preview_or_execute(
        self, action: str, filt: dict[str, Any] | None, params: dict[str, Any] | None = None,
        *, dry_run: bool = True, confirm_token: str | None = None, force_confirm: bool = False, actor: str = "admin",
    ) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        if act not in BATCH_ACTIONS:
            raise ValueError(f"action must be one of {BATCH_ACTIONS}")
        f, narrow = _sanitize_filter(filt, action=act)
        p = dict(params or {})

        if act == "forget" and not narrow and f.get("scope") in (None, "personal"):
            raise ValueError("Batch permanent forget across `personal` core requires a valid narrow filter (`ids`, `topic`, `session_ref_prefix`, or `query_contains`).")

        regex_obj: re.Pattern[str] | None = None
        if act == "move_scope":
            p["target_scope"] = normalize_scope(p.get("target_scope"))
        elif act == "reclassify":
            if p.get("kind"):
                p["kind"] = validate_kind(p["kind"])
            if "topic" in p and p["topic"] is not None:
                p["topic"] = validate_label(p["topic"], "topic", allow_empty=True)
            if p.get("source_authority"):
                p["source_authority"] = validate_source_authority(p["source_authority"])
            if p.get("importance") is not None:
                p["importance"] = validate_importance(p["importance"])
        elif act == "replace":
            find_s = str(p.get("find") or "")
            if not find_s:
                raise ValueError("replace action requires non-empty `find` string")
            if bool(p.get("regex", False)):
                regex_obj = _compile_safe_regex(find_s)
        elif act == "supersede":
            raw_wid = p.get("winner_id")
            if isinstance(raw_wid, bool) or not isinstance(raw_wid, int) or raw_wid < 1:
                raise ValueError("supersede action requires an integer `winner_id` >= 1")
            winner = self.store.get_memory(raw_wid)
            if winner is None or winner["status"] != "active" or winner.get("suppressed"):
                raise ValueError("supersede action requires an active, unsuppressed `winner_id`")

        matched = self.select_memories(f, action=act)
        if act == "forget" and not narrow and any(r["scope"] == "personal" for r in matched):
            raise ValueError("Batch permanent forget cannot touch `personal` memories without an explicit narrow filter")

        replace_map: dict[int, str] = {}
        blocked_terms = active_blocked_terms(self.store)
        if act == "supersede":
            matched = [r for r in matched if int(r["id"]) != int(p["winner_id"])]
        elif act == "replace":
            find_s, repl_s = str(p["find"]), str(p.get("replace") or "")
            changed: list[dict[str, Any]] = []
            for r in matched:
                after_txt = _apply_replace(r["content"], find_s, repl_s, regex_obj=regex_obj)
                if after_txt != r["content"]:
                    validate_content(after_txt)
                    assert_content_safe(after_txt, r["search_terms"], blocked_terms=blocked_terms)
                    replace_map[int(r["id"])] = after_txt
                    changed.append(r)
            matched = changed
        elif act == "reclassify" and p.get("kind") == "persona" and any(r.get("suppressed") for r in matched):
            raise ConflictError("Cannot batch-reclassify suppressed memories to `persona`; restore them first")

        matched_pairs = [(int(r["id"]), int(r["version"])) for r in matched]
        sig = self._payload_sig(act, f, p, matched_pairs)
        previews = [
            {
                "id": int(r["id"]), "scope": r["scope"], "kind": r["kind"],
                "topic": r.get("topic") or "", "source_authority": r.get("source_authority") or "agent_inferred",
                "before": r["content"][:160],
                **({"after": replace_map[int(r["id"])][:160]} if act == "replace" else {}),
                **({"target_scope": p["target_scope"]} if act == "move_scope" else {}),
                **({"winner_id": int(p["winner_id"])} if act == "supersede" else {}),
            }
            for r in matched[:MAX_PREVIEW_ITEMS]
        ]
        if dry_run:
            return {
                "dry_run": True, "action": act, "matched_count": len(matched),
                "matched_ids": [mid for mid, _ in matched_pairs[:200]],
                "preview": previews, "confirm_token": self._issue_confirm_token(sig),
                "expires_in_s": int(CONFIRM_TTL_SECONDS),
            }

        if not force_confirm:
            self._consume_confirm_token(confirm_token, sig)

        batch_id, now = f"batch-{act}-{int(time.time())}-{secrets.token_hex(4)}", utc_now()
        before_snaps: list[dict[str, Any]] = []
        after_ids: list[int] = []
        evict_ids: list[int] = []
        errors: list[dict[str, Any]] = []

        with self.store.db.write() as conn:
            if act == "supersede":
                wid = int(p["winner_id"])
                wrow = conn.execute("SELECT status, suppressed FROM memories WHERE id=?", (wid,)).fetchone()
                if wrow is None or wrow["status"] != "active" or int(wrow["suppressed"]) != 0:
                    raise ConflictError(f"winner_id #{wid} is no longer active/unsuppressed")
                for r in matched:
                    oid = int(r["id"])
                    cur = conn.execute("SELECT status, version FROM memories WHERE id=?", (oid,)).fetchone()
                    if cur is None or cur["status"] != "active" or int(cur["version"]) != int(r["version"]):
                        errors.append({"id": oid, "error": "concurrent modification"})
                        continue
                    ex = conn.execute(
                        "SELECT id, confirmed FROM memory_relations WHERE source_id=? AND target_id=? AND relation_type='supersedes'",
                        (wid, oid),
                    ).fetchone()
                    rev = self.store.db.bump_revision(conn)
                    if ex is None:
                        c = conn.execute(
                            "INSERT INTO memory_relations(source_id, target_id, relation_type, weight, confirmed, updated_rev, created_at) "
                            "VALUES(?, ?, 'supersedes', 1.0, 1, ?, ?)", (wid, oid, rev, now),
                        )
                        before_snaps.append({"id": oid, "relation_id": int(c.lastrowid), "winner_id": wid, "created_new": True})
                    else:
                        conn.execute("UPDATE memory_relations SET confirmed=1, updated_rev=? WHERE id=?", (rev, int(ex["id"])))
                        before_snaps.append({"id": oid, "relation_id": int(ex["id"]), "winner_id": wid, "created_new": False, "prev_confirmed": int(ex["confirmed"])})
                    after_ids.append(oid)
            else:
                for r in matched:
                    mid = int(r["id"])
                    cur = conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
                    if cur is None or cur["status"] != "active" or int(cur["version"]) != int(r["version"]):
                        errors.append({"id": mid, "error": "concurrent modification"})
                        continue
                    if act in ("suppress", "forget") and cur["kind"] == "persona":
                        errors.append({"id": mid, "error": "persona protected"})
                        continue
                    if act == "move_scope":
                        t_sc = p["target_scope"]
                        if conn.execute("SELECT 1 FROM memory_tombstones WHERE scope=? AND content_sha256=?", (t_sc, cur["content_sha256"])).fetchone() or conn.execute("SELECT 1 FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ?", (t_sc, cur["content_sha256"], mid)).fetchone():
                            errors.append({"id": mid, "error": f"conflict in {t_sc}"})
                            continue
                        before_snaps.append(_snapshot_row(cur))
                        rev = self.store.db.bump_revision(conn)
                        conn.execute("UPDATE memories SET scope=?, updated_rev=?, updated_at=? WHERE id=?", (t_sc, rev, now, mid))
                        _log_rev(conn, mid, int(cur["version"]), f"batch_move:{batch_id}", cur["content"], cur["search_terms"], actor, now)
                        after_ids.append(mid)
                    elif act == "reclassify":
                        eff_k = p.get("kind") or cur["kind"]
                        if eff_k == "persona" and int(cur["suppressed"]) == 1:
                            errors.append({"id": mid, "error": "cannot reclassify suppressed row to persona"})
                            continue
                        eff_t = p["topic"] if ("topic" in p and p["topic"] is not None) else cur["topic"]
                        eff_a = p.get("source_authority") or cur["source_authority"]
                        eff_i = float(p["importance"]) if p.get("importance") is not None else float(cur["importance"])
                        before_snaps.append(_snapshot_row(cur))
                        rev = self.store.db.bump_revision(conn)
                        conn.execute("UPDATE memories SET kind=?, topic=?, source_authority=?, importance=?, updated_rev=?, updated_at=? WHERE id=?", (eff_k, eff_t, eff_a, eff_i, rev, now, mid))
                        _log_rev(conn, mid, int(cur["version"]), f"batch_reclassify:{batch_id}", cur["content"], cur["search_terms"], actor, now)
                        after_ids.append(mid)
                    elif act == "replace":
                        new_txt = replace_map[mid]
                        new_sha = sha256_text(new_txt)
                        if conn.execute("SELECT 1 FROM memory_tombstones WHERE scope=? AND content_sha256=?", (cur["scope"], new_sha)).fetchone() or conn.execute("SELECT 1 FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ?", (cur["scope"], new_sha, mid)).fetchone():
                            errors.append({"id": mid, "error": "replacement collides with tombstone or duplicate"})
                            continue
                        before_snaps.append(_snapshot_row(cur))
                        rev = self.store.db.bump_revision(conn)
                        new_ver = int(cur["version"]) + 1
                        conn.execute("UPDATE memories SET content=?, content_sha256=?, version=?, updated_rev=?, updated_at=? WHERE id=?", (new_txt, new_sha, new_ver, rev, now, mid))
                        conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (mid,))
                        _log_rev(conn, mid, new_ver, f"batch_replace:{batch_id}", new_txt, cur["search_terms"], actor, now)
                        after_ids.append(mid)
                        evict_ids.append(mid)
                    elif act in ("suppress", "restore"):
                        before_snaps.append(_snapshot_row(cur))
                        rev = self.store.db.bump_revision(conn)
                        conn.execute("UPDATE memories SET suppressed=?, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?", (1 if act == "suppress" else 0, rev, now, mid))
                        _log_rev(conn, mid, int(cur["version"]), f"batch_{act}:{batch_id}", cur["content"], cur["search_terms"], actor, now)
                        after_ids.append(mid)
                    elif act == "forget":
                        before_snaps.append(_snapshot_row(cur))
                        rev = self.store.db.bump_revision(conn)
                        reason = str(p.get("reason") or f"batch_forget:{batch_id}")[:240]
                        conn.execute("UPDATE memories SET status='forgotten', updated_rev=?, updated_at=? WHERE id=?", (rev, now, mid))
                        conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (mid,))
                        conn.execute("INSERT OR REPLACE INTO memory_tombstones(memory_id, scope, content_sha256, reason, deleted_rev, deleted_at) VALUES(?, ?, ?, ?, ?, ?)", (mid, cur["scope"], cur["content_sha256"], reason, rev, now))
                        _log_rev(conn, mid, int(cur["version"]), f"batch_forget:{batch_id}", cur["content"], cur["search_terms"], actor, now)
                        after_ids.append(mid)
                        evict_ids.append(mid)
            record_external_batch(
                self.store, batch_id=batch_id, action=act, actor=actor,
                after_ids=after_ids, filter_dict=f, params=p, before_state=before_snaps, conn=conn,
            )

        for mid in evict_ids:
            self.store.vectors.evict_memory(mid)
        return {
            "dry_run": False, "batch_id": batch_id, "action": act,
            "affected": len(after_ids), "affected_ids": after_ids,
            "errors": errors, "global_revision": self.store.global_revision(),
        }

    def list_batches(self, *, limit: int = 30) -> list[dict[str, Any]]:
        with self.store.db.read() as conn:
            rows = conn.execute(
                "SELECT batch_id, action, actor, after_ids, created_at, rolled_back_at "
                "FROM batch_audit_log ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [
            {
                "batch_id": r["batch_id"], "action": r["action"], "actor": r["actor"],
                "affected": len(json.loads(r["after_ids"] or "[]")),
                "after_ids": json.loads(r["after_ids"] or "[]")[:50],
                "created_at": r["created_at"], "rolled_back_at": r["rolled_back_at"],
            }
            for r in rows
        ]

    def rollback_batch(self, batch_id: str, *, actor: str = "admin") -> dict[str, Any]:
        """Atomically & field-scoped revert a recorded batch inside one BEGIN IMMEDIATE transaction."""
        bid, now, evict_ids, reverted = validate_label(batch_id, "batch_id"), utc_now(), [], 0
        with self.store.db.write() as conn:
            row = conn.execute("SELECT * FROM batch_audit_log WHERE batch_id=?", (bid,)).fetchone()
            if row is None:
                raise NotFoundError(f"Batch '{bid}' not found")
            if row["rolled_back_at"]:
                raise ConflictError(f"Batch '{bid}' was already rolled back at {row['rolled_back_at']}")
            act = str(row["action"])
            if act == "forget":
                raise ConflictError("Permanent `forget` batches cannot be rolled back (tombstones are permanent)")

            before_snaps = json.loads(row["before_state"] or "[]")
            after_ids = json.loads(row["after_ids"] or "[]")

            if act == "supersede":
                for snap in before_snaps:
                    rid = snap.get("relation_id")
                    if type(rid) is not int or rid < 1:
                        continue
                    if snap.get("created_new", True):
                        c = conn.execute("DELETE FROM memory_relations WHERE id=?", (rid,))
                    else:
                        c = conn.execute("UPDATE memory_relations SET confirmed=? WHERE id=?", (int(snap.get("prev_confirmed", 1)), rid))
                    if c.rowcount > 0:
                        self.store.db.bump_revision(conn)
                        reverted += 1
            elif act in ("auto_curate", "approve_env_reviews"):
                for mid in after_ids:
                    cur = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (int(mid),)).fetchone()
                    if cur is None or cur["kind"] == "persona":
                        continue
                    rev = self.store.db.bump_revision(conn)
                    conn.execute("UPDATE memories SET suppressed=1, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?", (rev, now, int(mid)))
                    _log_rev(conn, int(mid), int(cur["version"]), f"rollback:{bid}", cur["content"], cur["search_terms"], actor, now)
                    reverted += 1
                if act == "approve_env_reviews":
                    restored_ev = 0
                    for snap in before_snaps:
                        eid = snap.get("inbox_id")
                        if type(eid) is int and eid > 0:
                            c = conn.execute("UPDATE inbox_events SET status='pending', claim_token=NULL, updated_at=? WHERE id=? AND status='consolidated'", (now, eid))
                            restored_ev += int(c.rowcount or 0)
                    if restored_ev > 0 and reverted == 0:
                        self.store.db.bump_revision(conn)
                        reverted = restored_ev
            else:
                for snap in before_snaps:
                    mid = int(snap["id"])
                    cur = conn.execute("SELECT * FROM memories WHERE id=? AND status='active'", (mid,)).fetchone()
                    if cur is None:
                        continue
                    if act == "move_scope":
                        t_sc = snap["scope"]
                        if conn.execute("SELECT 1 FROM memory_tombstones WHERE scope=? AND content_sha256=?", (t_sc, cur["content_sha256"])).fetchone() or conn.execute("SELECT 1 FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ?", (t_sc, cur["content_sha256"], mid)).fetchone():
                            continue
                        rev = self.store.db.bump_revision(conn)
                        conn.execute("UPDATE memories SET scope=?, updated_rev=?, updated_at=? WHERE id=?", (t_sc, rev, now, mid))
                    elif act == "reclassify":
                        if snap["kind"] == "persona" and int(cur["suppressed"]) == 1:
                            continue
                        rev = self.store.db.bump_revision(conn)
                        conn.execute("UPDATE memories SET kind=?, topic=?, source_authority=?, importance=?, updated_rev=?, updated_at=? WHERE id=?", (snap["kind"], snap["topic"], snap["source_authority"], float(snap["importance"]), rev, now, mid))
                    elif act in ("suppress", "restore"):
                        want_sup = 1 if snap.get("suppressed") else 0
                        if want_sup == 1 and cur["kind"] == "persona":
                            continue
                        rev = self.store.db.bump_revision(conn)
                        conn.execute("UPDATE memories SET suppressed=?, suppressed_revision=suppressed_revision+1, updated_rev=?, updated_at=? WHERE id=?", (want_sup, rev, now, mid))
                    elif act == "replace":
                        orig_sha = sha256_text(snap["content"])
                        if conn.execute("SELECT 1 FROM memory_tombstones WHERE scope=? AND content_sha256=?", (cur["scope"], orig_sha)).fetchone() or conn.execute("SELECT 1 FROM memories WHERE scope=? AND content_sha256=? AND status='active' AND id != ?", (cur["scope"], orig_sha, mid)).fetchone():
                            continue
                        rev = self.store.db.bump_revision(conn)
                        new_ver = int(cur["version"]) + 1
                        conn.execute("UPDATE memories SET content=?, content_sha256=?, version=?, updated_rev=?, updated_at=? WHERE id=?", (snap["content"], orig_sha, new_ver, rev, now, mid))
                        conn.execute("DELETE FROM embedding_cache WHERE memory_id=?", (mid,))
                        evict_ids.append(mid)
                    else:
                        continue
                    up = conn.execute("SELECT version, content, search_terms FROM memories WHERE id=?", (mid,)).fetchone()
                    _log_rev(conn, mid, int(up["version"]), f"rollback:{bid}", up["content"], up["search_terms"], actor, now)
                    reverted += 1

            conn.execute("UPDATE batch_audit_log SET rolled_back_at=? WHERE batch_id=?", (now, bid))
        for mid in evict_ids:
            self.store.vectors.evict_memory(mid)
        return {"batch_id": bid, "action": act, "reverted": reverted, "rolled_back_at": now, "global_revision": self.store.global_revision()}


__all__ = ["BATCH_ACTIONS", "reclassify_memory", "promote_memory_to_global", "record_external_batch", "BatchRemediationService"]
