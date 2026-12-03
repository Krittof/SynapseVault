"""Layer 2: Isolated DSHMemory v1.0 5-endpoint compatibility bridge.

Zero-modification wire compatibility with:
- adapter/index.mjs        -> POST /api/source/session, POST /api/source/event
- adapter/host-recall.mjs  -> POST /api/host-recall/query, POST /api/host-recall/validate
- src/mcp_bridge.py        -> POST /api/bridge/query
"""

from __future__ import annotations

from collections import OrderedDict
import re
import secrets
import threading
import time
from typing import Any, TYPE_CHECKING

from ..core.governance import (
    active_blocked_terms,
    compile_persona_for_host,
    is_content_eligible_for_persona,
    is_record_included,
    load_governance,
    load_persona,
)
from ..core.inbox import InboxService
from ..core.policy import ContentBlockedError, assert_content_safe
from ..core.retrieval import AdaptiveRetriever
from ..core.store import MemoryStore, slugify_workspace

if TYPE_CHECKING:
    from .daemon import RequestContext, RouteResult

MAX_SEQ = 2**53 - 1
MAX_SESSIONS = 128
MAX_PENDING_NONCES = 128
NONCE_TTL_SECONDS = 15.0
HOST_RECALL_DEADLINE_MS = 500.0  # Strict P99 <= 750ms even on loaded CI runners under fault injection
MENTION_POLICY_VERSION = "mention-policy-v1"
ALLOWED_FACT_KINDS = frozenset({"user_profile", "episode", "transient"})
_MOUNT_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def _valid_label(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _valid_seq(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_SEQ


def _empty_recall_result(*, nonce: str | None = None, reason: str | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "candidates": [],
        "persona": {"version": None, "content": "", "blocked_terms": []},
        "nonce": nonce,
        "mention_policy": {"version": MENTION_POLICY_VERSION, "proactive": False},
    }
    if reason is not None:
        res["reason"] = reason
    return res


class DshCompatBridge:
    """Thread-safe v1.0 DSH host bridge backed by v2 MemoryStore, InboxService & AdaptiveRetriever."""

    def __init__(self, store: MemoryStore, retriever: AdaptiveRetriever, inbox: InboxService) -> None:
        self.store = store
        self.retriever = retriever
        self.inbox = inbox
        self._lock = threading.RLock()
        self._grant_counter = 0
        self._sessions: dict[str, dict[str, Any]] = {}
        self._pending: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def retire_pending(self, *, session_id: str | None = None, memory_id: int | None = None) -> int:
        with self._lock:
            if session_id is None and memory_id is None:
                n = len(self._pending)
                self._pending.clear()
                return n
            removed = 0
            for nonce, entry in list(self._pending.items()):
                if session_id is not None and entry.get("session_id") != session_id:
                    continue
                if memory_id is not None and not any(c["id"] == memory_id for c in entry.get("candidates", [])):
                    continue
                self._pending.pop(nonce, None)
                removed += 1
            return removed

    def handle_source_session(self, body: dict[str, Any], *, machine: str = "local") -> dict[str, Any]:
        required = {"session_id", "client", "first_live_seq", "next_seq"}
        allowed = required | {"mount_id", "adapter_version", "title", "workspace"}
        if not isinstance(body, dict):
            raise ValueError("invalid session metadata")
        keys = set(body)
        if (
            not required <= keys <= allowed
            or ("mount_id" in keys) != ("adapter_version" in keys)
            or not _valid_label(body["session_id"])
            or body["client"] not in ("cli", "gui")
            or not _valid_seq(body["first_live_seq"])
            or not _valid_seq(body["next_seq"])
            or body["next_seq"] < body["first_live_seq"]
        ):
            raise ValueError("invalid session metadata")

        title = str(body.get("title") or "").strip() if "title" in body else ""
        workspace = str(body.get("workspace") or "").strip() if "workspace" in body else ""
        mount_id = str(body.get("mount_id") or "")
        if "mount_id" in body and not _MOUNT_ID_RE.fullmatch(mount_id):
            raise ValueError("invalid mount_id")

        sid = body["session_id"]
        client_tag = f"dsh-{body['client']}"
        sess_row = self.store.upsert_source_session(
            sid,
            source_client=client_tag,
            machine=machine,
            title=title,
            workspace=workspace,
            mapped_scope=slugify_workspace(workspace) if workspace else None,
            mount_id=mount_id,
            last_seq=body["next_seq"],
        )
        effective_scope = sess_row["mapped_scope"]
        denied = {"allowed": False, "grant_revision": 0, "min_seq": MAX_SEQ}
        gov = load_governance(self.store)
        if self.store.is_paused() or not is_record_included(gov, source_client=client_tag, machine=machine):
            return denied

        with self._lock:
            state = self._sessions.get(sid)
            if state is None:
                if len(self._sessions) >= MAX_SESSIONS:
                    oldest = min(self._sessions.items(), key=lambda kv: kv[1]["last_seen"])[0]
                    self._sessions.pop(oldest, None)
                self._grant_counter += 1
                state = {
                    "grant_revision": self._grant_counter,
                    "min_seq": body["first_live_seq"],
                    "mapped_scope": effective_scope,
                    "client": client_tag,
                    "last_seen": time.monotonic(),
                }
                self._sessions[sid] = state
            else:
                state["mapped_scope"] = effective_scope
                state["client"] = client_tag
                state["last_seen"] = time.monotonic()
            return {"allowed": True, "grant_revision": state["grant_revision"], "min_seq": state["min_seq"]}

    def handle_source_event(self, body: dict[str, Any], *, machine: str = "local") -> dict[str, Any]:
        expected_keys = {"session_id", "event_id", "seq", "first_live_seq", "text", "grant_revision", "client"}
        if (
            not isinstance(body, dict)
            or set(body) != expected_keys
            or not _valid_label(body["session_id"])
            or body["client"] not in ("cli", "gui")
            or not _valid_seq(body["seq"])
            or not _valid_seq(body["first_live_seq"])
            or not _valid_seq(body["grant_revision"])
            or body["event_id"] != f"dsh:{body['seq']}"
            or not isinstance(body["text"], str)
            or not body["text"].strip()
            or len(body["text"]) > 20_000
            or "\x00" in body["text"]
        ):
            raise ValueError("invalid source event")
        try:
            body["text"].encode("utf-8")
        except UnicodeError:
            raise ValueError("invalid source event") from None

        if self.store.is_paused():
            return {"accepted": False, "reason": "paused"}
        sid = body["session_id"]
        client_tag = f"dsh-{body['client']}"
        gov = load_governance(self.store)
        if not is_record_included(gov, source_client=client_tag, machine=machine):
            return {"accepted": False, "reason": "client_excluded"}

        with self._lock:
            state = self._sessions.get(sid)
            if (
                state is None
                or state["grant_revision"] != body["grant_revision"]
                or body["seq"] < max(state["min_seq"], body["first_live_seq"])
            ):
                return {"accepted": False, "reason": "not_authorized"}
            mapped_scope = state["mapped_scope"]

        try:
            assert_content_safe(body["text"], blocked_terms=active_blocked_terms(self.store))
        except ContentBlockedError:
            return {"accepted": False, "reason": "blocked"}

        enq = self.inbox.enqueue(
            body["text"],
            scope=mapped_scope,
            source_client=client_tag,
            machine=machine,
            session_ref=sid,
            event_key=f"{sid}:{body['seq']}",
            metadata={"dsh_event_id": body["event_id"], "seq": body["seq"], "client": body["client"]},
        )
        return {"accepted": True, "reason": "duplicate" if enq.get("deduplicated") else "accepted"}

    def handle_host_recall_query(
        self, body: dict[str, Any], *, allowed_scopes: tuple[str, ...] = ("*",), bound_machine: str | None = None
    ) -> dict[str, Any]:
        req_fields = {"session_id", "message_id", "query"}
        if (
            not isinstance(body, dict)
            or set(body) not in (req_fields, req_fields | {"persona_only"})
            or not _valid_label(body["session_id"])
            or not _valid_label(body["message_id"])
            or not isinstance(body["query"], str)
        ):
            raise ValueError("invalid recall query")
        persona_only = body.get("persona_only", False)
        if type(persona_only) is not bool:
            raise ValueError("invalid recall query")
        text = body["query"]
        if persona_only:
            if text != "":
                raise ValueError("invalid recall query")
        else:
            if not text.strip() or len(text) > 500 or "\x00" in text:
                raise ValueError("invalid recall query")
            try:
                text.encode("utf-8")
            except UnicodeError:
                raise ValueError("invalid recall query") from None

        gov = load_governance(self.store)
        if self.store.is_paused() or not gov.get("auto_inject", True):
            return _empty_recall_result(reason="paused")

        sid = body["session_id"]
        sess = self.store.get_source_session(sid)
        query_scope = sess["mapped_scope"] if sess and sess.get("mapped_scope") else "personal"
        persona_state = load_persona(self.store)
        persona_payload = compile_persona_for_host(persona_state)

        candidates: list[dict[str, Any]] = []
        sup_revs: dict[tuple[int, int], int] = {}
        search_reason: str | None = None

        if not persona_only:
            try:
                from ..core.budget import resolve_recall_budget

                sess_client = str(sess.get("source_client") or "dsh") if sess else "dsh"
                eff_budget = resolve_recall_budget(gov, source_client=sess_client)
                # Respect frozen dsh Node adapter HARD_MAX_ITEMS = 5 while allowing user to tune 1..5 + MMR
                dsh_limit = max(1, min(int(eff_budget["limit"]), 5))
                search_res = self.retriever.search(
                    text,
                    scope=query_scope,
                    include_personal=True,
                    allowed_scopes=allowed_scopes,
                    limit=dsh_limit,
                    mmr=bool(eff_budget["mmr"]),
                    mmr_lambda=float(eff_budget["mmr_lambda"]),
                    skip_small_talk=True,
                    respect_pause=True,
                    deadline_ms=min(self.retriever.deadline_ms, HOST_RECALL_DEADLINE_MS),
                    bound_machine=bound_machine,
                    trace_machine=bound_machine or (str(sess.get("machine") or "local") if sess else "local"),
                )
                if search_res.get("degraded"):
                    search_reason = str(search_res.get("reason") or "degraded")
                for item in search_res.get("results", []):
                    if len(candidates) >= dsh_limit:
                        break
                    if item.get("status") != "active" or item.get("suppressed"):
                        continue
                    if item.get("kind") not in ALLOWED_FACT_KINDS:
                        continue
                    if not is_content_eligible_for_persona(item["content"], persona_state):
                        continue
                    candidates.append({
                        "id": int(item["id"]),
                        "version": int(item["version"]),
                        "content": item["content"],
                        "scope": "default",
                        "subject": "user",
                        "kind": item["kind"],
                        "mention": "on_topic",
                    })
                    sup_revs[(int(item["id"]), int(item["version"]))] = int(item.get("suppressed_revision", 0))
            except Exception:
                search_reason = "search_unavailable"

        if not candidates and persona_payload["version"] is None:
            return _empty_recall_result(reason=search_reason)

        nonce = secrets.token_urlsafe(32)
        now_m = time.monotonic()
        with self._lock:
            self._pending = OrderedDict((k, v) for k, v in self._pending.items() if v["until"] >= now_m)
            while len(self._pending) >= MAX_PENDING_NONCES:
                self._pending.popitem(last=False)
            self._pending[nonce] = {
                "session_id": sid,
                "candidates": candidates,
                "sup_revs": sup_revs,
                "persona_revision": int(persona_state["revision"]),
                "persona_version": persona_payload["version"],
                "until": now_m + NONCE_TTL_SECONDS,
            }

        packet: dict[str, Any] = {
            "candidates": candidates,
            "persona": persona_payload,
            "nonce": nonce,
            "mention_policy": {"version": MENTION_POLICY_VERSION, "proactive": False},
        }
        if search_reason:
            packet["reason"] = search_reason
        return packet

    def handle_host_recall_validate(self, body: dict[str, Any]) -> dict[str, Any]:
        legacy = {"session_id", "nonce", "ids"}
        extended = legacy | {"persona_version"}
        if (
            not isinstance(body, dict)
            or set(body) not in (legacy, extended)
            or not _valid_label(body["session_id"])
            or not isinstance(body["nonce"], str)
            or not (32 <= len(body["nonce"]) <= 128)
            or not isinstance(body["ids"], list)
        ):
            raise ValueError("invalid recall validation")
        has_persona = "persona_version" in body
        persona_version = body.get("persona_version") if has_persona else None
        if has_persona and persona_version is not None and (type(persona_version) is not int or persona_version < 1):
            raise ValueError("invalid recall validation")

        ids_in = body["ids"]
        if len(ids_in) > 5 or ((not has_persona or persona_version is None) and len(ids_in) < 1):
            raise ValueError("invalid recall validation")

        new_shape: bool | None = None
        seen_pairs: set[tuple[int, int]] = set()
        for item in ids_in:
            if not isinstance(item, dict):
                raise ValueError("invalid recall validation")
            keys = set(item)
            if keys == {"id", "version"}:
                item_shape = False
            elif keys == {"id", "version", "mention"}:
                item_shape = True
            else:
                raise ValueError("invalid recall validation")
            if new_shape is None:
                new_shape = item_shape
            elif new_shape != item_shape:
                raise ValueError("invalid recall validation")
            if any(type(item[k]) is not int or item[k] < 1 for k in ("id", "version")):
                raise ValueError("invalid recall validation")
            if item_shape and item["mention"] not in ("on_topic", "may_volunteer"):
                raise ValueError("invalid recall validation")
            pair = (item["id"], item["version"])
            if pair in seen_pairs:
                raise ValueError("invalid recall validation")
            seen_pairs.add(pair)

        denied = {"allowed": False}
        with self._lock:
            entry = self._pending.pop(body["nonce"], None)
        if entry is None:
            return denied
        try:
            if entry["session_id"] != body["session_id"] or entry["until"] < time.monotonic():
                return denied
            gov = load_governance(self.store)
            if self.store.is_paused() or not gov.get("auto_inject", True):
                return denied
            persona_state = load_persona(self.store)
            if int(persona_state["revision"]) != int(entry["persona_revision"]):
                return denied
            compiled = compile_persona_for_host(persona_state)
            if has_persona and persona_version is not None:
                if persona_version != entry["persona_version"] or persona_version != compiled["version"]:
                    return denied

            available = {(c["id"], c["version"]): c for c in entry["candidates"]}
            sup_revs = entry.get("sup_revs") or {}
            for ident in ids_in:
                expected = available.get((ident["id"], ident["version"]))
                if expected is None or (new_shape and ident["mention"] != expected["mention"]):
                    return denied
            for (mid, ver), expected in available.items():
                row = self.store.get_memory(mid)
                if (
                    row is None
                    or row["status"] != "active"
                    or row["suppressed"]
                    or int(row["version"]) != ver
                    or row["content"] != expected["content"]
                    or row["kind"] != expected["kind"]
                    or int(row["suppressed_revision"]) != int(sup_revs.get((mid, ver), -1))
                    or not is_content_eligible_for_persona(row["content"], persona_state)
                    or not is_record_included(gov, source_client=row.get("source_client"), machine=row.get("machine"))
                ):
                    return denied
            return {"allowed": True}
        except Exception:
            return denied

    def handle_bridge_query(
        self, body: dict[str, Any], *, allowed_scopes: tuple[str, ...] = ("*",), machine: str = "local"
    ) -> dict[str, Any]:
        if not isinstance(body, dict) or set(body) != {"query"}:
            raise ValueError("invalid bridge query")
        query = body["query"]
        if not isinstance(query, str) or not query.strip() or "\x00" in query or len(query) > 500:
            raise ValueError("invalid bridge query")
        pkt = self.retriever.build_recall_packet(
            query, scope="personal", allowed_scopes=allowed_scopes, limit=5, trace_machine=machine,
        )
        return {
            "preview_only": True,
            "injection_allowed": False,
            "invocation": "manual",
            "reason": "paused" if pkt.get("paused") else pkt.get("reason", "ok"),
            "policy_revision": int(pkt.get("global_revision", 0)),
            "packet": pkt.get("dynamic_packet", ""),
        }


def handle_dsh_compat_route(ctx: RequestContext) -> RouteResult:
    if ctx.method != "POST" or not ctx.path.startswith("/api/"):
        return None
    s, tok = ctx.server, ctx.token
    if ctx.path == "/api/source/session":
        s.tokens.authorize(tok, "dsh_source_session")
        return 200, {"ok": True, "result": s.dsh.handle_source_session(ctx.read_json(), machine=tok.machine)}
    if ctx.path == "/api/source/event":
        s.tokens.authorize(tok, "dsh_source_event")
        return 200, {"ok": True, "result": s.dsh.handle_source_event(ctx.read_json(), machine=tok.machine)}
    if ctx.path == "/api/host-recall/query":
        s.tokens.authorize(tok, "dsh_host_recall_query")
        bm = None if tok.role == "admin" else tok.machine
        return 200, {"ok": True, "result": s.dsh.handle_host_recall_query(ctx.read_json(), allowed_scopes=tok.allowed_scopes, bound_machine=bm)}
    if ctx.path == "/api/host-recall/validate":
        s.tokens.authorize(tok, "dsh_host_recall_validate")
        return 200, {"ok": True, "result": s.dsh.handle_host_recall_validate(ctx.read_json())}
    if ctx.path == "/api/bridge/query":
        s.tokens.authorize(tok, "dsh_bridge_query")
        bm = None if tok.role == "admin" else tok.machine
        return 200, {"ok": True, "result": s.dsh.handle_bridge_query(ctx.read_json(), allowed_scopes=tok.allowed_scopes, machine=bm or tok.machine)}
    return None
