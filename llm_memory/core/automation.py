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

from .governance import is_record_included, load_governance
from .inbox import InboxService
from .platform_paths import CONFIG_VERSION, load_protected_bytes, save_protected_bytes
from .store import KINDS, MemoryStore

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

_CURATOR_SYSTEM_PROMPT = """You are a precise long-term memory curator for an AI coding assistant.
Given raw user chat excerpts from a staging inbox, distill ONLY durable, high-value memories
(user preferences, stable personal facts, project architecture decisions, environment conventions,
or resolved debugging conclusions). Skip transient chitchat, greetings, raw stack traces, or
temporary one-off commands.

Return ONLY valid JSON with this exact schema:
{
  "memories": [
    {
      "content": "Concise, self-contained factual statement (max 400 chars)",
      "kind": "user_profile" | "episode" | "transient",
      "topic": "short-topic-slug",
      "search_terms": ["bilingual", "keywords", "中英检索词"]
    }
  ],
  "skip_inbox_ids": [123]
}
Never invent facts not present in the inbox. Never include API keys, passwords, or tokens."""


def _automation_config_path(db_path: Path) -> Path:
    suffix = ".dpapi" if os.name == "nt" else ".json"
    return db_path.parent / f"automation_config{suffix}"


def default_automation_config() -> dict[str, Any]:
    return {
        "config_version": CONFIG_VERSION,
        "auto_watch_enabled": False,
        "watch_interval_s": 60,
        "watch_agents": [],
        "extra_scan_roots": [],
        "llm_curate_enabled": False,
        "llm_url": "",
        "llm_model": "",
        "llm_api_key": "",
        "llm_timeout_s": 30.0,
        "curate_interval_s": 120,
    }


def _normalize_roots(raw_roots: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(raw_roots, list):
        return out
    for item in raw_roots:
        if not isinstance(item, dict):
            continue
        ag = str(item.get("agent") or "custom").strip().lower() or "custom"
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        key = (ag, path.casefold())
        if key not in seen:
            seen.add(key)
            out.append({"agent": ag, "path": path})
    return out[:32]


def load_automation_config(db_path: Path) -> dict[str, Any]:
    cfg = default_automation_config()
    raw = load_protected_bytes(_automation_config_path(db_path))
    if not raw:
        return cfg
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            return cfg
        for k in ("auto_watch_enabled", "llm_curate_enabled"):
            if k in parsed:
                cfg[k] = bool(parsed[k])
        for k in ("llm_url", "llm_model", "llm_api_key"):
            if k in parsed and parsed[k] is not None:
                cfg[k] = str(parsed[k]).strip()
        cfg["watch_interval_s"] = max(15, min(int(parsed.get("watch_interval_s") or 60), 3600))
        cfg["curate_interval_s"] = max(30, min(int(parsed.get("curate_interval_s") or 120), 3600))
        cfg["llm_timeout_s"] = max(5.0, min(float(parsed.get("llm_timeout_s") or 30.0), 120.0))
        if isinstance(parsed.get("watch_agents"), list):
            cfg["watch_agents"] = [str(x).strip().lower() for x in parsed["watch_agents"] if str(x).strip()][:20]
        cfg["extra_scan_roots"] = _normalize_roots(parsed.get("extra_scan_roots"))
        cfg["config_version"] = CONFIG_VERSION
        return cfg
    except Exception:
        return cfg


def save_automation_config(db_path: Path, cfg: dict[str, Any]) -> None:
    copy = dict(cfg)
    copy["config_version"] = CONFIG_VERSION
    save_protected_bytes(
        _automation_config_path(db_path),
        json.dumps(copy, ensure_ascii=False, indent=2).encode("utf-8"),
    )


def _normalize_chat_url(raw_url: str) -> str:
    url = str(raw_url or "").strip().rstrip("/")
    if not url:
        return ""
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return f"{url}/chat/completions"
    return url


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


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    txt = str(raw_text or "").strip()
    m = _JSON_FENCE_RE.search(txt)
    if m:
        txt = m.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end > start:
        txt = txt[start : end + 1]
    obj = json.loads(txt)
    if not isinstance(obj, dict):
        raise ValueError("LLM output must be a JSON object")
    return obj


def _iso_now() -> str:
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S")


class AutomationManager:
    """Coordinates optional incremental local session watching and LLM inbox curation."""

    def __init__(
        self,
        store: MemoryStore,
        inbox: InboxService,
        *,
        on_committed: Callable[[], None] | None = None,
    ) -> None:
        self.store = store
        self.inbox = inbox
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
                    new_cfg[k] = str(patch[k]).strip()
            if "watch_interval_s" in patch and patch["watch_interval_s"] is not None:
                new_cfg["watch_interval_s"] = max(15, min(int(patch["watch_interval_s"]), 3600))
            if "curate_interval_s" in patch and patch["curate_interval_s"] is not None:
                new_cfg["curate_interval_s"] = max(30, min(int(patch["curate_interval_s"]), 3600))
            if "llm_timeout_s" in patch and patch["llm_timeout_s"] is not None:
                new_cfg["llm_timeout_s"] = max(5.0, min(float(patch["llm_timeout_s"]), 120.0))
            if "watch_agents" in patch and isinstance(patch["watch_agents"], list):
                new_cfg["watch_agents"] = [str(x).strip().lower() for x in patch["watch_agents"] if str(x).strip()][:20]
            if "extra_scan_roots" in patch:
                new_cfg["extra_scan_roots"] = _normalize_roots(patch["extra_scan_roots"])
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
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, name="llm-memory-automation", daemon=True)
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

    def _loop(self) -> None:
        while not self._stop_event.wait(5.0):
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

    def run_curate_once(self, *, scope: str | None = None, max_items: int = 20) -> dict[str, Any]:
        if self.store.is_paused():
            return {"skipped": True, "reason": "paused", "created_memories": 0, "consolidated": 0}
        with self._lock:
            url = str(self._cfg.get("llm_url") or "").strip()
            model = str(self._cfg.get("llm_model") or "").strip()
            api_key = str(self._cfg.get("llm_api_key") or "")
            timeout_s = float(self._cfg.get("llm_timeout_s") or 30.0)
        if not url:
            raise ValueError("llm_url must be configured before running LLM auto-curation")

        scopes: list[str] = []
        if scope:
            scopes = [scope]
        else:
            with self.store.db.read() as conn:
                rows = conn.execute(
                    "SELECT DISTINCT scope FROM inbox_events WHERE status='pending' ORDER BY scope LIMIT 3"
                ).fetchall()
                scopes = [str(r["scope"]) for r in rows]

        total_created = 0
        total_consolidated = 0
        total_skipped = 0
        processed_scopes: list[str] = []

        for sc in scopes:
            packet = self.inbox.pull(scope=sc, inbox_limit=max(1, min(int(max_items), 30)), claim=True)
            events = packet.get("inbox_events") or []
            if not events:
                continue
            existing = self.store.list_memories(scope=sc, limit=15)
            user_prompt = json.dumps(
                {
                    "scope": sc,
                    "existing_topics": packet.get("existing_topics") or [],
                    "existing_memories": [{"id": m["id"], "content": m["content"][:220]} for m in existing[:15]],
                    "inbox_events": [{"id": e["id"], "source": e.get("source_client"), "content": e["content"][:600]} for e in events],
                },
                ensure_ascii=False,
            )
            raw_reply = _call_chat_completions(
                url=url,
                model=model,
                api_key=api_key,
                messages=[
                    {"role": "system", "content": _CURATOR_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt},
                ],
                timeout_s=timeout_s,
                max_tokens=1400,
            )
            parsed = _parse_json_object(raw_reply)
            all_ids = [int(e["id"]) for e in events]
            skip_set = {int(i) for i in (parsed.get("skip_inbox_ids") or []) if int(i) in all_ids}
            skip_set.update(int(i) for i in (packet.get("blocked_inbox_ids") or []))
            keep_ids = [i for i in all_ids if i not in skip_set]
            clean_mems: list[dict[str, Any]] = []
            for m in parsed.get("memories") or []:
                if not isinstance(m, dict):
                    continue
                content = str(m.get("content") or "").strip()
                if not content:
                    continue
                kind = str(m.get("kind") or "episode").strip()
                if kind not in KINDS:
                    kind = "episode"
                terms = m.get("search_terms") if isinstance(m.get("search_terms"), list) else []
                clean_mems.append({
                    "content": content[:1200],
                    "kind": kind,
                    "topic": str(m.get("topic") or "").strip()[:80],
                    "search_terms": [str(x).strip() for x in terms if str(x).strip()][:12],
                })
            # If LLM extracted 0 memories, mark pulled events as skipped so inbox doesn't stall
            if not clean_mems and keep_ids:
                skip_set.update(keep_ids)
                keep_ids = []

            commit_res = self.inbox.commit(
                {
                    "claim_token": packet.get("claim_token"),
                    "memories": clean_mems,
                    "inbox_ids": keep_ids,
                    "skip_inbox_ids": sorted(skip_set),
                },
                default_scope=sc,
                actor="llm-auto-curator",
            )
            total_created += len(commit_res.get("created_ids") or [])
            total_consolidated += int(commit_res.get("inbox_consolidated") or 0)
            total_skipped += int(commit_res.get("inbox_skipped") or 0)
            processed_scopes.append(sc)

        if total_created > 0 and self._on_committed is not None:
            try:
                self._on_committed()
            except Exception:
                pass

        res = {
            "scopes": processed_scopes,
            "created_memories": total_created,
            "consolidated": total_consolidated,
            "skipped": total_skipped,
        }
        with self._lock:
            self._status["last_curate_at"] = _iso_now()
            self._status["last_curate_result"] = res
            self._status["last_error"] = ""
        return res
