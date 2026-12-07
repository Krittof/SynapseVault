"""Layer 1: Staging Inbox (`inbox_events`) & Atomic Consolidation Pipeline.

Implements `llm_memory.contracts.CurationStrategy`.
Unifies all capture sources into one idempotent Staging Inbox (`scope, source_client, machine,
session_ref, event_key`) with lease-based `claim_token` pull and atomic commit.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import secrets
import urllib.parse
import urllib.request
from typing import Any, Iterable

from .db import sha256_text, utc_now
from .governance import active_blocked_terms, is_record_auto_consolidate, load_governance
from .policy import ContentBlockedError, assert_content_safe
from .validators import RESERVED_REVIEW_METADATA_KEYS, ScopeForbiddenError, build_scope_filter_sql, scope_matches_patterns
from .relations import RelationsService
from .store import (
    INBOX_STATUSES,
    KINDS,
    MemoryStore,
    RELATION_TYPES,
    normalize_scope,
    validate_content,
    validate_label,
)

CONSOLIDATION_PROMPT = (
    "Distill durable, self-contained atomic memories from the raw inbox events below. "
    "NEVER store secrets, tokens, passwords, or transient chitchat. "
    "Promote cross-project preferences/rules to scope='personal'; keep repo details in 'project:<slug>'. "
    "Supply concise bilingual `search_terms` aliases (Chinese + English keywords/abbreviations) "
    "so zero-model Tier 0 retrieval achieves high recall. "
    "Never delete conflicting memories; link them with 'supersedes' or 'contradicts' relations. "
    "Return JSON: {\"memories\": [{\"content\": ..., \"kind\": \"episode|user_profile|persona|transient\", "
    "\"scope\": ..., \"topic\": ..., \"search_terms\": [...]}], "
    "\"relations\": [{\"source_idx\": 0, \"target_idx\": 1, \"relation_type\": \"related|supersedes|depends_on|contradicts|elaborates\"}], "
    "\"inbox_ids\": [...], \"skip_inbox_ids\": [...]}"
)


def _is_content_blocked(text: str, blocked_terms: list[str]) -> bool:
    try:
        assert_content_safe(text, blocked_terms=blocked_terms)
        return False
    except ContentBlockedError:
        return True


class InboxService:
    """Staging Inbox persistence + CurationStrategy implementation (pull / commit)."""

    def __init__(self, store: MemoryStore, relations: RelationsService | None = None) -> None:
        self.store = store
        self.db = store.db
        self.relations = relations if relations is not None else RelationsService(store)

    def enqueue(
        self,
        content: str,
        *,
        scope: str = "personal",
        source_client: str = "manual",
        machine: str = "local",
        session_ref: str = "",
        event_key: str | None = None,
        metadata: dict[str, Any] | None = None,
        _allow_reserved_metadata: bool = False,
    ) -> dict[str, Any]:
        content = validate_content(content)
        scope = normalize_scope(scope)
        source_client = validate_label(source_client, "source_client")
        machine = validate_label(machine, "machine")
        session_ref = validate_label(session_ref, "session_ref", allow_empty=True)
        digest = sha256_text(content)
        ev_key = validate_label(event_key or digest[:24], "event_key")
        raw_meta = dict(metadata) if isinstance(metadata, dict) else {}
        if not _allow_reserved_metadata:
            for rk in RESERVED_REVIEW_METADATA_KEYS:
                raw_meta.pop(rk, None)
        meta_json = json.dumps(raw_meta, ensure_ascii=False, separators=(",", ":"))
        now = utc_now()

        with self.db.write() as conn:
            existing = conn.execute(
                "SELECT * FROM inbox_events WHERE scope=? AND source_client=? AND machine=? AND session_ref=? AND event_key=?",
                (scope, source_client, machine, session_ref, ev_key),
            ).fetchone()
            if existing is not None:
                out = dict(existing)
                out["metadata"] = json.loads(out["metadata"] or "{}")
                out["deduplicated"] = True
                return out
            cur = conn.execute(
                """
                INSERT INTO inbox_events(
                    scope, source_client, machine, session_ref, event_key, content,
                    metadata, content_sha256, status, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (scope, source_client, machine, session_ref, ev_key, content, meta_json, digest, now, now),
            )
            row = conn.execute("SELECT * FROM inbox_events WHERE id=?", (cur.lastrowid,)).fetchone()
        out = dict(row)
        out["metadata"] = json.loads(out["metadata"] or "{}")
        out["deduplicated"] = False
        return out

    def list_events(
        self,
        *,
        status: str | None = "pending",
        scope: str | None = None,
        scopes: Iterable[str] | None = None,
        bound_machine: str | None = None,
        exclude_staged_promotions: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 1000))
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            if status not in INBOX_STATUSES:
                raise ValueError(f"status must be one of {INBOX_STATUSES}")
            clauses.append("status=?")
            params.append(status)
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
        if exclude_staged_promotions:
            clauses.append("(CASE WHEN json_valid(metadata) THEN COALESCE(json_extract(metadata, '$.requires_human_confirm'), 0) ELSE 0 END) != 1")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(lim)
        with self.db.read() as conn:
            rows = conn.execute(f"SELECT * FROM inbox_events {where} ORDER BY id ASC LIMIT ?", params).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            try:
                item["metadata"] = json.loads(item["metadata"] or "{}")
            except json.JSONDecodeError:
                item["metadata"] = {}
            out.append(item)
        return out

    def claim_events(self, inbox_ids: list[int], *, claim_token: str | None = None) -> tuple[str, list[int]]:
        ids = [int(i) for i in inbox_ids if isinstance(i, int) and i > 0]
        token = claim_token or f"clm_{secrets.token_urlsafe(12)}"
        if not ids:
            return token, []
        now = utc_now()
        placeholders = ",".join("?" for _ in ids)
        with self.db.write() as conn:
            conn.execute(
                f"UPDATE inbox_events SET status='claimed', claim_token=?, updated_at=? "
                f"WHERE status='pending' AND id IN ({placeholders})",
                [token, now, *ids],
            )
            rows = conn.execute(
                f"SELECT id FROM inbox_events WHERE claim_token=? AND id IN ({placeholders}) ORDER BY id ASC",
                [token, *ids],
            ).fetchall()
            claimed = [int(r["id"]) for r in rows]
        return token, claimed

    def mark_events(
        self,
        inbox_ids: list[int],
        status: str,
        *,
        claim_token: str | None = None,
    ) -> dict[str, Any]:
        if status not in ("consolidated", "skipped", "pending"):
            raise ValueError("status must be 'consolidated', 'skipped', or 'pending'")
        ids = [int(i) for i in inbox_ids if isinstance(i, int) and i > 0]
        if not ids:
            return {"updated": 0}
        now = utc_now()
        placeholders = ",".join("?" for _ in ids)
        with self.db.write() as conn:
            if claim_token:
                if status == "skipped":
                    cur = conn.execute(
                        f"UPDATE inbox_events SET status=?, claim_token=NULL, updated_at=? "
                        f"WHERE id IN ({placeholders}) AND (claim_token=? OR (claim_token IS NULL AND status='pending'))",
                        [status, now, *ids, claim_token],
                    )
                else:
                    cur = conn.execute(
                        f"UPDATE inbox_events SET status=?, claim_token=NULL, updated_at=? "
                        f"WHERE id IN ({placeholders}) AND claim_token=?",
                        [status, now, *ids, claim_token],
                    )
            else:
                cur = conn.execute(
                    f"UPDATE inbox_events SET status=?, claim_token=NULL, updated_at=? WHERE id IN ({placeholders})",
                    [status, now, *ids],
                )
        return {"updated": int(cur.rowcount)}

    def reclaim_stale_claims(self, max_age_s: int = 600) -> int:
        """Reset abandoned `claimed` inbox rows older than `max_age_s` back to `pending`."""
        cutoff = (
            datetime.now(timezone.utc) - timedelta(seconds=max(1, int(max_age_s)))
        ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        now = utc_now()
        with self.db.write() as conn:
            cur = conn.execute(
                "UPDATE inbox_events SET status='pending', claim_token=NULL, updated_at=? "
                "WHERE status='claimed' AND updated_at < ?",
                (now, cutoff),
            )
            return int(cur.rowcount or 0)

    # --- CurationStrategy: pull & commit ---

    def pull(
        self,
        *,
        scope: str | None = "personal",
        allowed_scopes: Iterable[str] | None = None,
        bound_machine: str | None = None,
        inbox_limit: int = 30,
        claim: bool = True,
        exclude_staged_promotions: bool = True,
    ) -> dict[str, Any]:
        self.reclaim_stale_claims(max_age_s=600)
        gov = load_governance(self.store)
        blocked_terms = active_blocked_terms(self.store)

        query_scopes: list[str] | None = None
        query_scope: str | None = None
        eff_pats = [s.strip() for s in allowed_scopes if isinstance(s, str) and s.strip()] if allowed_scopes is not None else ["*"]
        if scope is not None:
            norm_sc = normalize_scope(scope)
            if (allowed_scopes is not None or bound_machine is not None) and not scope_matches_patterns(norm_sc, eff_pats, bound_machine=bound_machine):
                return {
                    "scope": norm_sc, "claim_token": None, "global_revision": self.store.global_revision(),
                    "instructions": CONSOLIDATION_PROMPT, "existing_topics": [], "inbox_events": [],
                    "blocked_inbox_ids": [], "skipped_by_governance": 0, "has_work": False,
                }
            if "*" not in eff_pats:
                query_scopes = [norm_sc]
            else:
                query_scope = norm_sc
        elif allowed_scopes is not None and "*" not in eff_pats:
            query_scopes = eff_pats

        inbox_rows = self.list_events(
            status="pending",
            scope=query_scope,
            scopes=query_scopes,
            bound_machine=bound_machine,
            exclude_staged_promotions=exclude_staged_promotions,
            limit=max(1, min(int(inbox_limit), 200)),
        )
        eligible: list[dict[str, Any]] = []
        blocked_ids: list[int] = []
        skipped_gov = 0
        for row in inbox_rows:
            if exclude_staged_promotions and isinstance(row.get("metadata"), dict) and row["metadata"].get("requires_human_confirm"):
                skipped_gov += 1
                continue
            if not is_record_auto_consolidate(
                gov, source_client=row.get("source_client"), machine=row.get("machine")
            ):
                skipped_gov += 1
                continue
            if _is_content_blocked(str(row.get("content") or ""), blocked_terms):
                blocked_ids.append(int(row["id"]))
                continue
            eligible.append(row)

        claim_token: str | None = None
        if claim and eligible:
            claim_token, claimed_ids = self.claim_events([int(r["id"]) for r in eligible])
            claimed_set = set(claimed_ids)
            eligible = [r for r in eligible if int(r["id"]) in claimed_set]

        safe_inbox = [
            {
                "id": int(r["id"]),
                "scope": r["scope"],
                "content": r["content"],
                "source_client": r["source_client"],
                "machine": r["machine"],
                "session_ref": r["session_ref"],
                "metadata": r.get("metadata") or {},
                "created_at": r["created_at"],
            }
            for r in eligible
        ]
        existing_topics = sorted({
            str(m.get("topic") or "").strip()
            for m in self.store.list_memories(scope=query_scope, scopes=query_scopes, bound_machine=bound_machine, limit=300)
            if str(m.get("topic") or "").strip()
        })[:60]

        return {
            "scope": query_scope or "all",
            "claim_token": claim_token,
            "global_revision": self.store.global_revision(),
            "instructions": CONSOLIDATION_PROMPT,
            "existing_topics": existing_topics,
            "inbox_events": safe_inbox,
            "blocked_inbox_ids": blocked_ids,
            "skipped_by_governance": skipped_gov,
            "has_work": bool(safe_inbox),
        }

    def commit(
        self,
        payload: dict[str, Any],
        *,
        default_scope: str = "personal",
        actor: str = "curator",
        allowed_scopes: Iterable[str] | None = None,
        bound_machine: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("consolidation commit payload must be a JSON object")

        memories_in = payload.get("memories") or []
        relations_in = payload.get("relations") or []
        inbox_ids = payload.get("inbox_ids") or []
        skip_inbox_ids = payload.get("skip_inbox_ids") or []
        claim_token = str(payload.get("claim_token") or "").strip() or None
        blocked_terms = active_blocked_terms(self.store)
        scope_set = set(allowed_scopes) if allowed_scopes is not None else {"*"}

        def _scope_ok(target_scope: str) -> bool:
            return scope_matches_patterns(target_scope, scope_set, bound_machine=bound_machine)

        clean_inbox_ids = [int(i) for i in inbox_ids if type(i) is int and i > 0]
        clean_skip_ids = [int(i) for i in skip_inbox_ids if type(i) is int and i > 0]

        def _validate_target_events(conn: Any, ids: list[int], *, is_skip: bool) -> list[int]:
            if not ids:
                return []
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"SELECT id, scope, machine, status, claim_token, metadata FROM inbox_events WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
            valid_ids: list[int] = []
            for row in rows:
                eid = int(row["id"])
                if not _scope_ok(str(row["scope"] or "personal")):
                    raise ScopeForbiddenError(f"Inbox event #{eid} scope '{row['scope']}' is not allowed")
                if bound_machine is not None and str(row["machine"] or "") != bound_machine:
                    raise ScopeForbiddenError(f"Inbox event #{eid} belongs to machine '{row['machine']}'")
                try:
                    meta = json.loads(row["metadata"] or "{}")
                except json.JSONDecodeError:
                    meta = {}
                if isinstance(meta, dict) and meta.get("requires_human_confirm"):
                    raise ScopeForbiddenError(f"Inbox event #{eid} requires human confirmation")
                st = str(row["status"] or "")
                ct = row["claim_token"]
                if claim_token:
                    if is_skip:
                        if not ((ct == claim_token and st == "claimed") or (ct is None and st == "pending")):
                            continue
                    else:
                        if not (ct == claim_token and st == "claimed"):
                            continue
                else:
                    if st != "pending" and not (st == "claimed" and ct is None):
                        continue
                valid_ids.append(eid)
            return valid_ids

        created_ids: list[int] = []
        deduplicated_ids: list[int] = []
        rejected: list[dict[str, Any]] = []
        idx_to_id: dict[int, int] = {}
        relations_added = 0
        marked_consolidated = 0
        marked_skipped = 0

        with self.db.write() as conn:
            allowed_consolidate_ids = _validate_target_events(conn, clean_inbox_ids, is_skip=False)
            allowed_skip_ids = _validate_target_events(conn, clean_skip_ids, is_skip=True)

            for idx, item in enumerate(memories_in):
                if not isinstance(item, dict):
                    rejected.append({"index": idx, "reason": "not_an_object"})
                    continue
                content = str(item.get("content") or "").strip()
                terms_raw = item.get("search_terms") if isinstance(item.get("search_terms"), list) else []
                terms = [str(t).strip() for t in terms_raw if str(t).strip()]
                kind = str(item.get("kind") or "episode").strip()
                if kind not in KINDS:
                    kind = "episode"
                target_scope = normalize_scope(item.get("scope") or default_scope)
                if not _scope_ok(target_scope):
                    rejected.append({"index": idx, "error": "ScopeForbidden", "message": f"Scope '{target_scope}' not allowed"})
                    continue
                topic = str(item.get("topic") or "").strip()
                source_client = str(item.get("source_client") or actor).strip() or actor
                machine = bound_machine or str(item.get("machine") or "local").strip() or "local"
                session_ref = str(item.get("session_ref") or "").strip()
                try:
                    assert_content_safe(content, terms, blocked_terms=blocked_terms)
                    saved = self.store.add_memory(
                        content,
                        kind=kind,
                        scope=target_scope,
                        search_terms=terms,
                        topic=topic,
                        source_client=source_client,
                        machine=machine,
                        session_ref=session_ref,
                        pinned=False,
                        source_authority=item.get("source_authority"),
                        actor=actor,
                    )
                    mid = int(saved["id"])
                    idx_to_id[idx] = mid
                    if saved.get("deduplicated"):
                        deduplicated_ids.append(mid)
                    else:
                        created_ids.append(mid)
                except Exception as exc:
                    rejected.append({"index": idx, "error": type(exc).__name__, "message": str(exc)})

            for rel in relations_in:
                if not isinstance(rel, dict):
                    continue
                raw_src, raw_dst = rel.get("source_id"), rel.get("target_id")
                src_id = raw_src if (type(raw_src) is int and raw_src > 0) else None
                dst_id = raw_dst if (type(raw_dst) is int and raw_dst > 0) else None
                if src_id is None and type(rel.get("source_idx")) is int:
                    src_id = idx_to_id.get(rel["source_idx"])
                if dst_id is None and type(rel.get("target_idx")) is int:
                    dst_id = idx_to_id.get(rel["target_idx"])
                rel_type = str(rel.get("relation_type") or "related").strip()
                if rel_type not in RELATION_TYPES:
                    rel_type = "related"
                if type(src_id) is int and type(dst_id) is int and src_id != dst_id:
                    src_mem = self.store.get_memory(src_id)
                    dst_mem = self.store.get_memory(dst_id)
                    if src_mem is None or dst_mem is None:
                        continue
                    if not (_scope_ok(src_mem["scope"]) and _scope_ok(dst_mem["scope"])):
                        continue
                    try:
                        self.relations.add_relation(src_id, dst_id, rel_type, weight=float(rel.get("weight", 1.0)))
                        relations_added += 1
                    except Exception:
                        pass

            now = utc_now()
            all_memories_failed = bool(memories_in) and not created_ids and not deduplicated_ids
            if allowed_consolidate_ids and not all_memories_failed:
                ph = ",".join("?" for _ in allowed_consolidate_ids)
                cur = conn.execute(
                    f"UPDATE inbox_events SET status='consolidated', claim_token=NULL, updated_at=? WHERE id IN ({ph})",
                    [now, *allowed_consolidate_ids],
                )
                marked_consolidated = int(cur.rowcount or 0)
            if allowed_skip_ids:
                ph = ",".join("?" for _ in allowed_skip_ids)
                cur = conn.execute(
                    f"UPDATE inbox_events SET status='skipped', claim_token=NULL, updated_at=? WHERE id IN ({ph})",
                    [now, *allowed_skip_ids],
                )
                marked_skipped = int(cur.rowcount or 0)
            g_rev = self.store.global_revision()

        return {
            "created_ids": created_ids,
            "deduplicated_ids": deduplicated_ids,
            "rejected": rejected,
            "relations_added": relations_added,
            "inbox_consolidated": marked_consolidated,
            "inbox_skipped": marked_skipped,
            "global_revision": g_rev,
        }


def distill_pack_with_openai(
    pack: dict[str, Any],
    *,
    base_url: str,
    model: str,
    api_key: str = "",
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Optional unattended LLM distiller via OpenAI-compatible /v1/chat/completions."""
    clean = base_url.strip().rstrip("/")
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme == "http" and parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Plain HTTP chat endpoint must be loopback; use HTTPS for remote APIs")
    if parsed.scheme not in ("http", "https"):
        raise ValueError("Chat endpoint must use http://127.0.0.1 or https://")
    if not clean.endswith("/chat/completions"):
        clean = (clean + "/chat/completions") if clean.endswith("/v1") else (clean + "/v1/chat/completions")
    user_payload = json.dumps(
        {
            "scope": pack.get("scope"),
            "existing_topics": pack.get("existing_topics", []),
            "inbox_events": pack.get("inbox_events", []),
        },
        ensure_ascii=False,
    )
    body = json.dumps(
        {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": CONSOLIDATION_PROMPT},
                {"role": "user", "content": user_payload},
            ],
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(clean, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = json.loads(resp.read().decode("utf-8"))
    distilled = json.loads(raw["choices"][0]["message"]["content"])
    if not isinstance(distilled, dict):
        raise ValueError("LLM consolidation response must be a JSON object")
    if pack.get("claim_token"):
        distilled.setdefault("claim_token", pack["claim_token"])
    if pack.get("blocked_inbox_ids"):
        distilled.setdefault("skip_inbox_ids", []).extend(pack["blocked_inbox_ids"])
    return distilled
