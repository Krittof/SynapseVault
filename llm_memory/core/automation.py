"""Layer 1: Background Incremental Read-Only Auto-Watcher & Cloud/Local LLM Auto-Curator.

Pure Python 3.11+ stdlib, zero third-party deps, encrypted write-only API key persistence.
- Auto-Watcher: Periodically reads ONLY newly appended turns from local Agent logs
  (respecting Agent Mount Manager & Global Pause) and enqueues them safely into Inbox.
- LLM Auto-Curator: Uses a user-configured OpenAI-compatible Chat Completions endpoint
  to distill raw Inbox drafts into concise memories, bilingual search_terms, and 1-hop relations.
- Zero idle overhead: background thread is ONLY started when at least one toggle is enabled.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable

from .automation_config import (
    _LOCAL_HOSTS,
    default_automation_config,
    load_automation_config,
    normalize_chat_url as _normalize_chat_url,
    normalize_roots as _normalize_roots,
    save_automation_config,
)
from .batch_ops import record_external_batch
from .continuity import build_batch_recall_query
from .curation_rules import (
    AUTO_PROMOTE_MODES,
    CURATOR_SYSTEM_PROMPT,
    make_curate_batch_id,
    parse_json_object as _parse_json_object,
    sanitize_curated_batch,
)
from .governance import active_blocked_terms, is_record_included, load_governance
from .inbox import InboxService
from .platform_paths import CONFIG_VERSION
from .reviews import stage_curated_batch_candidates
from .store import KINDS, MemoryStore
from .validators import env_scope_for_machine


def _call_chat_completions(
    *,
    url: str,
    model: str,
    api_key: str,
    messages: list[dict[str, str]],
    timeout_s: float = 30.0,
    max_tokens: int = 1200,
) -> str:
    endpoint = _normalize_chat_url(url)
    if not endpoint:
        raise ValueError("llm_url is required")
    payload = {
        "model": model or "default",
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": max_tokens,
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    import urllib.error
    import urllib.parse
    import urllib.request

    req = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    host = (urllib.parse.urlsplit(endpoint).hostname or "").lower()
    opener = (
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
        if host in _LOCAL_HOSTS
        else urllib.request.build_opener()
    )
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:260]
        raise RuntimeError(f"LLM API HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"LLM API unreachable: {exc.reason}") from None

    choices = body.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        raise RuntimeError("LLM API returned no choices")
    msg = choices[0].get("message") or {}
    return str(msg.get("content") or "").strip()


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


class AutomationManager:
    """Coordinates optional incremental local session watching and LLM inbox curation."""

    def __init__(
        self,
        store: MemoryStore,
        inbox: InboxService,
        *,
        retriever: Any | None = None,
        on_committed: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self.inbox = inbox
        self._retriever = retriever
        self._on_committed = on_committed
        self._lock = threading.RLock()
        self._cfg = load_automation_config(store.db_path)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_watch_ts = 0.0
        self._last_curate_ts = 0.0
        self._status: dict[str, Any] = {
            "last_watch_at": "",
            "last_watch_result": None,
            "last_curate_at": "",
            "last_curate_result": None,
            "last_error": "",
        }
        self._ensure_worker_state()

    @property
    def extra_scan_roots(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self._cfg.get("extra_scan_roots") or [])

    def public_config(self) -> dict[str, Any]:
        with self._lock:
            c = self._cfg
            return {
                "config_version": c.get("config_version", CONFIG_VERSION),
                "auto_watch_enabled": bool(c.get("auto_watch_enabled")),
                "watch_interval_s": int(c.get("watch_interval_s", 60)),
                "watch_agents": list(c.get("watch_agents") or []),
                "extra_scan_roots": list(c.get("extra_scan_roots") or []),
                "llm_curate_enabled": bool(c.get("llm_curate_enabled")),
                "llm_url": c.get("llm_url") or "",
                "llm_model": c.get("llm_model") or "",
                "llm_timeout_s": float(c.get("llm_timeout_s", 30.0)),
                "has_llm_api_key": bool(c.get("llm_api_key")),
                "curate_interval_s": int(c.get("curate_interval_s", 120)),
                "auto_promote_mode": str(c.get("auto_promote_mode") or "auto"),
                "worker_running": bool(self._thread is not None and self._thread.is_alive()),
                "status": dict(self._status),
            }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            new_cfg = dict(self._cfg)
            for k in ("auto_watch_enabled", "llm_curate_enabled"):
                if k in patch:
                    new_cfg[k] = bool(patch[k])
            for k in ("llm_url", "llm_model"):
                if k in patch and patch[k] is not None:
                    val = str(patch[k]).strip()
                    if k == "llm_url" and val:
                        _normalize_chat_url(val)
                    new_cfg[k] = val
            if "watch_interval_s" in patch and patch["watch_interval_s"] is not None:
                new_cfg["watch_interval_s"] = max(15, min(int(patch["watch_interval_s"]), 3600))
            if "curate_interval_s" in patch and patch["curate_interval_s"] is not None:
                new_cfg["curate_interval_s"] = max(30, min(int(patch["curate_interval_s"]), 3600))
            if "llm_timeout_s" in patch and patch["llm_timeout_s"] is not None:
                new_cfg["llm_timeout_s"] = max(5.0, min(float(patch["llm_timeout_s"]), 120.0))
            if "watch_agents" in patch and isinstance(patch["watch_agents"], list):
                new_cfg["watch_agents"] = [str(x).strip().lower() for x in patch["watch_agents"] if str(x).strip()][:20]
            if "extra_scan_roots" in patch:
                new_cfg["extra_scan_roots"] = _normalize_roots(patch["extra_scan_roots"], strict=True)
            if "auto_promote_mode" in patch and patch["auto_promote_mode"] is not None:
                apm = str(patch["auto_promote_mode"]).strip().lower()
                if apm not in AUTO_PROMOTE_MODES:
                    raise ValueError(f"auto_promote_mode must be one of {AUTO_PROMOTE_MODES}")
                new_cfg["auto_promote_mode"] = apm
            if patch.get("clear_llm_api_key"):
                new_cfg["llm_api_key"] = ""
            elif "llm_api_key" in patch and patch["llm_api_key"]:
                new_cfg["llm_api_key"] = str(patch["llm_api_key"]).strip()

            save_automation_config(self.store.db_path, new_cfg)
            self._cfg = new_cfg
            self._ensure_worker_state()
            return self.public_config()

    def _ensure_worker_state(self) -> None:
        want = bool(self._cfg.get("auto_watch_enabled") or self._cfg.get("llm_curate_enabled"))
        if want and (self._thread is None or not self._thread.is_alive()):
            self._stop_event = threading.Event()
            ev = self._stop_event
            self._thread = threading.Thread(target=self._loop, args=(ev,), name="llm-memory-automation", daemon=True)
            self._thread.start()
        elif not want and self._thread is not None:
            self._stop_event.set()
            self._thread = None

    def stop(self) -> None:
        self._stop_event.set()
        t = self._thread
        self._thread = None
        if t is not None and t.is_alive():
            t.join(timeout=2.0)

    def _loop(self, stop_ev: threading.Event) -> None:
        while not stop_ev.wait(5.0):
            now = time.monotonic()
            with self._lock:
                watch_on = bool(self._cfg.get("auto_watch_enabled"))
                watch_int = int(self._cfg.get("watch_interval_s", 60))
                curate_on = bool(self._cfg.get("llm_curate_enabled") and self._cfg.get("llm_url"))
                curate_int = int(self._cfg.get("curate_interval_s", 120))
            if watch_on and (now - self._last_watch_ts) >= watch_int:
                self._last_watch_ts = now
                try:
                    self.run_watch_once()
                except Exception as exc:
                    with self._lock:
                        self._status["last_error"] = f"watch: {exc}"
            if curate_on and (now - self._last_curate_ts) >= curate_int:
                self._last_curate_ts = now
                try:
                    self.run_curate_once()
                except Exception as exc:
                    with self._lock:
                        self._status["last_error"] = f"curate: {exc}"

    def test_llm_connection(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        ov = override or {}
        with self._lock:
            url = str(ov.get("llm_url") or self._cfg.get("llm_url") or "").strip()
            model = str(ov.get("llm_model") or self._cfg.get("llm_model") or "").strip()
            api_key = str(ov["llm_api_key"]).strip() if ov.get("llm_api_key") else str(self._cfg.get("llm_api_key") or "")
            timeout_s = min(float(ov.get("llm_timeout_s") or self._cfg.get("llm_timeout_s") or 20.0), 30.0)
        if not url:
            raise ValueError("llm_url is required to test LLM connectivity")
        t0 = time.perf_counter()
        reply = _call_chat_completions(
            url=url,
            model=model,
            api_key=api_key,
            messages=[{"role": "user", "content": "Reply with only OK"}],
            timeout_s=timeout_s,
            max_tokens=16,
        )
        return {
            "reachable": True,
            "model": model or "default",
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "reply_preview": reply[:60],
        }

    def run_watch_once(self) -> dict[str, Any]:
        if self.store.is_paused():
            res = {"skipped": True, "reason": "paused", "sessions_imported": 0, "enqueued": 0}
            with self._lock:
                self._status["last_watch_at"] = _iso_now()
                self._status["last_watch_result"] = res
            return res

        with self._lock:
            extra_roots = list(self._cfg.get("extra_scan_roots") or [])
            watch_agents = set(self._cfg.get("watch_agents") or [])

        from .session_scanner import discover_local_sessions, import_selected_sessions

        pol = load_governance(self.store)
        discovered = discover_local_sessions(agent_filter="all", extra_roots=extra_roots, limit=120)
        keys: list[str] = []
        for s in discovered:
            ag = str(s.get("agent") or "")
            if watch_agents and ag not in watch_agents:
                continue
            clients_to_check = ["dsh-cli", "dsh"] if ag == "dsh" else [ag]
            if not any(is_record_included(pol, source_client=c, machine="local") for c in clients_to_check):
                continue
            keys.append(str(s["key"]))

        if not keys:
            res = {"sessions_imported": 0, "enqueued": 0, "duplicates": 0, "blocked": 0}
        else:
            res = import_selected_sessions(
                self.store,
                self.inbox,
                keys,
                mode="inbox",
                extra_roots=extra_roots,
                incremental=True,
            )
        with self._lock:
            self._status["last_watch_at"] = _iso_now()
            self._status["last_watch_result"] = res
            self._status["last_error"] = ""
        return res

    def _select_curator_context(
        self, sc: str, env_sc: str, m_events: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Retrieve relevant historical memories for the current inbox batch without polluting hit_count."""
        query = build_batch_recall_query(m_events, max_chars=400)
        targets: list[tuple[str, int]] = [(sc, 15)]
        if sc != "personal":
            targets.append(("personal", 8))
        if sc != env_sc:
            targets.append((env_sc, 8))

        ephemeral = None
        ret = self._retriever
        if ret is None and query:
            from .retrieval import AdaptiveRetriever

            ephemeral = AdaptiveRetriever(self.store)
            ret = ephemeral
        out: list[dict[str, Any]] = []
        seen: set[int] = set()
        from .governance import is_content_eligible_for_persona, is_record_included, load_governance, load_persona

        gov = load_governance(self.store)
        persona_state = load_persona(self.store)
        try:
            for target_sc, lim in targets:
                if ret is not None and query:
                    res = ret.search(
                        query, scope=target_sc, include_personal=False, limit=lim,
                        skip_small_talk=False, mmr=False, adaptive=False, record_trace=False,
                    )
                    for row in res.get("results") or []:
                        mid = int(row["id"])
                        if mid not in seen:
                            seen.add(mid)
                            out.append(row)
                for row in self.store.list_memories(scope=target_sc, limit=3 if (ret and query) else lim):
                    mid = int(row["id"])
                    if mid in seen:
                        continue
                    if not is_record_included(
                        gov,
                        source_client=row.get("source_client"),
                        machine=row.get("machine"),
                        scope=row.get("scope"),
                        topic=row.get("topic"),
                    ):
                        continue
                    if not is_content_eligible_for_persona(str(row.get("content") or ""), persona_state):
                        continue
                    seen.add(mid)
                    out.append(row)
        finally:
            if ephemeral is not None:
                ephemeral.close()
        return out

    def run_curate_once(self, *, scope: str | None = None, max_items: int = 12) -> dict[str, Any]:
        if self.store.is_paused():
            return {"skipped": True, "reason": "paused", "created_memories": 0, "consolidated": 0}
        self.inbox.reclaim_stale_claims(max_age_s=600)
        from .governance import is_content_eligible_for_persona, is_topic_included, load_governance, load_persona

        gov = load_governance(self.store)
        persona_state = load_persona(self.store)
        with self._lock:
            url = str(self._cfg.get("llm_url") or "").strip()
            model = str(self._cfg.get("llm_model") or "").strip()
            api_key = str(self._cfg.get("llm_api_key") or "")
            timeout_s = float(self._cfg.get("llm_timeout_s") or 30.0)
            promote_mode = str(self._cfg.get("auto_promote_mode") or "auto")
        if not url:
            raise ValueError("llm_url must be configured before running LLM auto-curation")

        scopes: list[str] = []
        if scope:
            scopes = [scope]
        else:
            with self.store.db.read() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT scope FROM inbox_events WHERE status='pending' ORDER BY scope LIMIT 50"
                ).fetchall()
                scopes = [str(r["scope"]) for r in rows]

        total_created = total_consolidated = total_skipped = 0
        total_promoted = total_staged = total_staged_env = total_demoted = total_relations = 0
        batch_ids: list[str] = []
        processed_scopes: list[str] = []

        for sc in scopes:
            if not scope and len(processed_scopes) >= 3:
                break
            packet = self.inbox.pull(
                scope=sc, inbox_limit=max(1, min(int(max_items), 30)),
                claim=True, exclude_staged_promotions=True,
            )
            events = packet.get("inbox_events") or []
            blocked_ids = [int(i) for i in (packet.get("blocked_inbox_ids") or [])]
            if blocked_ids:
                total_skipped += self.inbox.mark_events(blocked_ids, "skipped")["updated"]
            if not events:
                continue
            claim_tok = packet.get("claim_token")
            uncommitted_ids = {int(e["id"]) for e in events}
            by_machine: dict[str, list[dict[str, Any]]] = {}
            for ev in events:
                by_machine.setdefault(str(ev.get("machine") or "local"), []).append(ev)
            try:
                safe_topics = [
                    tp for tp in (packet.get("existing_topics") or [])
                    if is_topic_included(gov, str(tp)) and is_content_eligible_for_persona(str(tp), persona_state)
                ]
                for batch_machine, m_events in by_machine.items():
                    all_ids = [int(e["id"]) for e in m_events]
                    persona_blocked_ids = [
                        int(e["id"]) for e in m_events
                        if not is_content_eligible_for_persona(str(e.get("content") or ""), persona_state)
                    ]
                    outbound_events = [
                        e for e in m_events
                        if int(e["id"]) not in set(persona_blocked_ids)
                    ]
                    if not outbound_events:
                        if persona_blocked_ids:
                            total_skipped += self.inbox.mark_events(persona_blocked_ids, "skipped", claim_token=claim_tok)["updated"]
                            uncommitted_ids.difference_update(persona_blocked_ids)
                        continue
                    env_sc = env_scope_for_machine(batch_machine)
                    context_mems = self._select_curator_context(sc, env_sc, outbound_events)
                    allowed_existing_ids = {int(m["id"]) for m in context_mems}
                    hv_ids = {int(m["id"]) for m in context_mems if m.get("source_authority") == "human_verified"}
                    ex_scopes = {int(m["id"]): str(m["scope"]) for m in context_mems}
                    user_prompt = json.dumps({
                        "scope": sc, "machine": batch_machine, "existing_topics": safe_topics,
                        "existing_memories": [{"id": m["id"], "scope": m["scope"], "authority": m.get("source_authority"), "content": m["content"][:220]} for m in context_mems],
                        "inbox_events": [{"id": e["id"], "source": e.get("source_client"), "content": e["content"][:600]} for e in outbound_events],
                    }, ensure_ascii=False)
                    raw_reply = _call_chat_completions(
                        url=url, model=model, api_key=api_key,
                        messages=[{"role": "system", "content": CURATOR_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}],
                        timeout_s=max(timeout_s, 45.0), max_tokens=4096,
                    )
                    parsed = _parse_json_object(raw_reply)
                    raw_skips = parsed.get("skip_inbox_ids") if isinstance(parsed.get("skip_inbox_ids"), list) else []
                    skip_set = {i for i in raw_skips if type(i) is int and i in all_ids} | set(persona_blocked_ids)
                    keep_ids = [i for i in all_ids if i not in skip_set]
                    batch_id = make_curate_batch_id()
                    sanitized = sanitize_curated_batch(
                        parsed, current_scope=sc, batch_id=batch_id, auto_promote_mode=promote_mode,
                        machine=batch_machine, allowed_existing_ids=allowed_existing_ids,
                        human_verified_ids=hv_ids, existing_scopes=ex_scopes,
                    )
                    clean_mems, staged_promos = sanitized["memories"], sanitized["staged_promotions"]
                    env_cands, clean_rels = sanitized.get("machine_env_candidates") or [], sanitized["relations"]
                    if not clean_mems and not staged_promos and not env_cands and keep_ids:
                        skip_set.update(keep_ids)
                        keep_ids = []
                    st_p, st_e = stage_curated_batch_candidates(
                        self.store, self.inbox, current_scope=sc, batch_machine=batch_machine,
                        staged_promotions=staged_promos, machine_env_candidates=env_cands,
                    )
                    total_staged += st_p
                    total_staged_env += st_e
                    if not clean_mems and (st_p + st_e) == 0 and (staged_promos or env_cands):
                        raise RuntimeError("All staged review items failed safety/validation checks")
                    commit_res = self.inbox.commit(
                        {"claim_token": claim_tok, "memories": clean_mems, "relations": clean_rels, "inbox_ids": keep_ids, "skip_inbox_ids": sorted(skip_set)},
                        default_scope=sc, actor="llm-auto-curator",
                    )
                    uncommitted_ids.difference_update(all_ids)
                    created_ids = [int(x) for x in (commit_res.get("created_ids") or [])]
                    if created_ids:
                        record_external_batch(
                            self.store, batch_id=batch_id, action="auto_curate", actor="llm-auto-curator",
                            after_ids=created_ids, filter_dict={"scope": sc, "machine": batch_machine},
                            params={"promote_mode": promote_mode, "promoted_auto": sanitized["promoted_auto"], "demoted_leaks": sanitized["demoted_leaks"]},
                        )
                        batch_ids.append(batch_id)
                    total_created += len(created_ids)
                    total_consolidated += int(commit_res.get("inbox_consolidated") or 0)
                    total_skipped += int(commit_res.get("inbox_skipped") or 0)
                    total_promoted += int(sanitized["promoted_auto"])
                    total_demoted += int(sanitized["demoted_leaks"])
                    total_relations += int(commit_res.get("relations_added") or 0)
            except Exception:
                if uncommitted_ids:
                    try:
                        self.inbox.mark_events(sorted(uncommitted_ids), "pending", claim_token=claim_tok)
                    except Exception:
                        pass
                raise
            processed_scopes.append(sc)

        if total_created > 0 and self._on_committed is not None:
            try:
                self._on_committed()
            except Exception:
                pass

        res = {
            "scopes": processed_scopes,
            "created_memories": total_created,
            "promoted_to_personal": total_promoted,
            "staged_promotions": total_staged,
            "staged_machine_env": total_staged_env,
            "demoted_leaks": total_demoted,
            "relations_added": total_relations,
            "batch_ids": batch_ids,
            "consolidated": total_consolidated,
            "skipped": total_skipped,
        }
        with self._lock:
            self._status["last_curate_at"] = _iso_now()
            self._status["last_curate_result"] = res
            self._status["last_error"] = ""
        return res
