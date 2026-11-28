"""Optional 5-dimension regex Persona Style Observer + Diff Review Sidecar (default OFF).

Invariant:
- Never imported and never creates `<db>.persona-suggestions.sqlite3` while
  `library_meta['persona_observer_enabled'] == '0'`.
- When enabled, observes explicit user interaction style preferences across 5 dimensions
  (`length`, `language`, `address`, `formality`, `lead_with_conclusion`), generates
  unified Diff suggestions against `persona_core_v2.draft`, enforces 30-day reject cooldown
  and permanent `dismiss_forever` tombstones, and on `accept` updates only the persona draft
  (never auto-publishes or unlocks).
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import difflib
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from llm_memory.core.governance import is_content_eligible_for_persona, load_persona, update_persona
from llm_memory.core.store import MemoryStore

STYLE_DIMENSIONS = ("length", "language", "address", "formality", "lead_with_conclusion")
FACT_KINDS = ("user_profile", "episode", "transient")
REJECT_COOLDOWN_DAYS = 30
SIDECAR_SUFFIX = ".persona-suggestions.sqlite3"
_STYLE_PREFIX = "[风格:%s] "

_SENSITIVE_MARKERS = ("可能", "也许", "或许", "大概", "估计", "似乎", "好像", "应该是", "猜测", "推断", "推测")
_ASSISTANT_MARKERS = ("作为助手", "作为ai", "作为人工智能", "作为模型", "助手认为", "系统提示", "assistant", "我是ai", "我是助手")

_STYLE_PATTERNS: tuple[tuple[str, Any, re.Pattern[str]], ...] = (
    ("length", "concise", re.compile(r"(?:回答|回复|输出|说话)[^。！？；;\n]{0,12}(?:简洁|简短|精简|精炼|别啰嗦|直奔主题)")),
    ("length", "concise", re.compile(r"\b(?:answer|reply|respond|be|keep it)\b[^.!?;\n]{0,20}\b(?:concise|concisely|briefly|short)\b", re.I)),
    ("length", "detailed", re.compile(r"(?:回答|回复|输出|解释)[^。！？；;\n]{0,12}(?:详细|具体|展开|完整|多解释)")),
    ("length", "detailed", re.compile(r"\b(?:answer|reply|respond|explain)\b[^.!?;\n]{0,20}\b(?:in detail|detailed|thoroughly)\b", re.I)),
    ("address", "informal", re.compile(r"(?:不用|不必|别用|不要)(?:敬称|尊称|先生|女士|老师|您)|称呼(?:随意|自然)")),
    ("address", "informal", re.compile(r"\b(?:no|without)\s+(?:honorifics|titles)\b|\bcall me\b[^.!?;\n]{0,15}\binformally\b", re.I)),
    ("address", "formal", re.compile(r"(?:用|使用|称呼)(?:敬称|尊称|正式称呼)|称呼(?:正式)")),
    ("address", "formal", re.compile(r"\baddress me\b[^.!?;\n]{0,15}\bformally\b", re.I)),
    ("formality", "casual", re.compile(r"语气[^。！？；;\n]{0,6}(?:轻松|随意|自然|口语)|(?:不用|别)太?正式|口语化")),
    ("formality", "casual", re.compile(r"\b(?:casual|relaxed|informal)\s+(?:tone|style)\b", re.I)),
    ("formality", "formal", re.compile(r"语气[^。！？；;\n]{0,6}(?:正式|克制|专业|书面)|书面语")),
    ("formality", "formal", re.compile(r"\b(?:formal|professional)\s+(?:tone|style)\b", re.I)),
    ("lead_with_conclusion", True, re.compile(r"(?:先|首先|直接)(?:给|说|讲)(?:我)?(?:出)?(?:结论|结果|答案)|(?:结论|答案)(?:先行|先说)")),
    ("lead_with_conclusion", True, re.compile(r"\b(?:lead|start|begin)\s+with\s+(?:the\s+)?(?:conclusion|answer)\b|\bconclusion\s+first\b", re.I)),
    ("lead_with_conclusion", False, re.compile(r"(?:先|首先)(?:说|讲|解释)(?:依据|原因|过程|细节)|(?:最后|再)(?:给|说)(?:结论|结果)")),
    ("lead_with_conclusion", False, re.compile(r"\b(?:explain|reason)\s+first\b|\bconclusion\s+last\b", re.I)),
)

_LANG_MAP = (
    ("中文", "zh"), ("汉语", "zh"), ("英文", "en"), ("英语", "en"),
    ("日文", "ja"), ("日语", "ja"), ("chinese", "zh"), ("english", "en"), ("japanese", "ja"),
)
_DIRECTIVES = {
    ("length", "concise"): "回答保持简洁，省略不必要的铺垫。",
    ("length", "detailed"): "回答可以更详细，补充必要背景。",
    ("address", "informal"): "称呼自然随意。",
    ("address", "formal"): "称呼保持正式。",
    ("formality", "casual"): "语气轻松自然。",
    ("formality", "formal"): "语气正式克制。",
    ("lead_with_conclusion", True): "先给结论，再补充依据。",
    ("lead_with_conclusion", False): "先说明依据，再给结论。",
}
_LANG_NAMES = {"zh": "中文", "en": "英文", "ja": "日文"}


def extract_style_observations(content: str) -> list[dict[str, Any]]:
    if not isinstance(content, str) or not content.strip() or "\x00" in content:
        return []
    folded = content.strip().casefold()
    if any(m in folded for m in _SENSITIVE_MARKERS) or any(m in folded for m in _ASSISTANT_MARKERS):
        return []
    found: dict[str, set[Any]] = {}
    for dim, val, pat in _STYLE_PATTERNS:
        if pat.search(content):
            found.setdefault(dim, set()).add(val)
    for token, code in _LANG_MAP:
        if re.search(rf"(?:用|使用|reply in|answer in|respond in)\s*{re.escape(token)}", content, re.I):
            found.setdefault("language", set()).add(code)

    obs: list[dict[str, Any]] = []
    for dim in STYLE_DIMENSIONS:
        vals = found.get(dim)
        if not vals or len(vals) != 1:
            continue
        obs.append({"dimension": dim, "value": next(iter(vals))})
    return obs


def _propose_content(current_draft: str, dimension: str, value: Any) -> str:
    marker = _STYLE_PREFIX % dimension
    directive = f"主要使用{_LANG_NAMES.get(value, value)}回答。" if dimension == "language" else _DIRECTIVES[(dimension, value)]
    target = marker + directive
    lines = current_draft.splitlines()
    if target in lines:
        return current_draft
    kept = [ln for ln in lines if not ln.startswith(marker)]
    body = "\n".join(kept).rstrip("\n")
    return (body + "\n" + target) if body.strip() else target


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


class PersonaObserverPlugin:
    """Lazy-initialized sidecar managing optional regex style suggestions."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self.sidecar_path = Path(str(store.db_path) + SIDECAR_SUFFIX)
        self._init_sidecar()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.sidecar_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_sidecar(self) -> None:
        self.sidecar_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS suggestions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fingerprint TEXT NOT NULL,
                    dimension TEXT NOT NULL,
                    value_json TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    base_content TEXT NOT NULL,
                    proposed_content TEXT NOT NULL,
                    diff_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'accepted', 'rejected', 'dismissed')),
                    created_at TEXT NOT NULL,
                    decided_at TEXT
                );
                CREATE TABLE IF NOT EXISTS suggestion_tombstones (
                    fingerprint TEXT PRIMARY KEY,
                    dimension TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    expires_at TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )

    def _excluded_sets(self, conn: sqlite3.Connection, now_iso: str) -> tuple[set[str], set[str]]:
        fps: set[str] = set()
        dims: set[str] = set()
        for r in conn.execute("SELECT fingerprint, dimension, expires_at FROM suggestion_tombstones").fetchall():
            exp = r["expires_at"]
            if exp is None:
                fps.add(r["fingerprint"])
                dims.add(r["dimension"])
            elif str(exp) > now_iso:
                fps.add(r["fingerprint"])
        for r in conn.execute("SELECT fingerprint FROM suggestions WHERE status='pending'").fetchall():
            fps.add(r["fingerprint"])
        return fps, dims

    def list_suggestions(self, *, status: str | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if status:
                rows = conn.execute("SELECT * FROM suggestions WHERE status=? ORDER BY id DESC LIMIT 50", (status,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM suggestions ORDER BY id DESC LIMIT 50").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["value"] = json.loads(item.pop("value_json"))
            item["evidence"] = json.loads(item.pop("evidence_json"))
            item["diff"] = json.loads(item.pop("diff_json"))
            out.append(item)
        return out

    def scan(self, *, scope: str = "personal") -> dict[str, Any]:
        persona_state = load_persona(self.store)
        if persona_state.get("locked"):
            return {"status": "skipped", "reason": "persona_locked", "created": False, "suggestion": None}

        rows = self.store.list_memories(scope=scope, include_suppressed=False, include_forgotten=False, limit=1000)
        counts: dict[tuple[str, str], int] = {}
        refs: dict[tuple[str, str], list[dict[str, int]]] = {}
        vals: dict[tuple[str, str], Any] = {}

        for row in rows:
            if row["kind"] not in FACT_KINDS:
                continue
            if not is_content_eligible_for_persona(row["content"], persona_state):
                continue
            for ob in extract_style_observations(row["content"]):
                v_json = json.dumps(ob["value"], ensure_ascii=False, sort_keys=True)
                key = (ob["dimension"], v_json)
                counts[key] = counts.get(key, 0) + 1
                refs.setdefault(key, []).append({"memory_id": row["id"], "version": row["version"]})
                vals[key] = ob["value"]

        if not counts:
            return {"status": "skipped", "reason": "no_observations", "created": False, "suggestion": None}

        now = _utc_now()
        now_iso = _iso(now)
        current_draft = str((persona_state.get("draft") or {}).get("content") or "")

        with closing(self._connect()) as conn:
            excluded_fps, excluded_dims = self._excluded_sets(conn, now_iso)
            ordered = sorted(counts, key=lambda k: (-counts[k], k[0], k[1]))
            for key in ordered:
                dim, v_json = key
                if dim in excluded_dims:
                    continue
                after = _propose_content(current_draft, dim, vals[key])
                if after == current_draft:
                    continue
                fp = hashlib.sha256(
                    json.dumps({"d": dim, "v": vals[key], "b": current_draft, "a": after}, sort_keys=True).encode("utf-8")
                ).hexdigest()
                if fp in excluded_fps:
                    continue
                diff = {
                    "before": current_draft,
                    "after": after,
                    "unified": list(difflib.unified_diff(current_draft.splitlines(), after.splitlines(), fromfile="draft", tofile="suggested", lineterm="")),
                }
                reason = f"Observed {counts[key]} explicit user style preference(s): {dim}={v_json}"
                cur = conn.execute(
                    """
                    INSERT INTO suggestions(
                        fingerprint, dimension, value_json, scope, evidence_json,
                        base_content, proposed_content, diff_json, reason, status, created_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (fp, dim, v_json, scope, json.dumps(refs[key]), current_draft, after, json.dumps(diff, ensure_ascii=False), reason, now_iso),
                )
                conn.commit()
                row_out = dict(conn.execute("SELECT * FROM suggestions WHERE id=?", (cur.lastrowid,)).fetchone())
                row_out["value"] = json.loads(row_out.pop("value_json"))
                row_out["evidence"] = json.loads(row_out.pop("evidence_json"))
                row_out["diff"] = json.loads(row_out.pop("diff_json"))
                return {"status": "generated", "created": True, "suggestion": row_out}

        return {"status": "skipped", "reason": "no_new_candidate", "created": False, "suggestion": None}

    def decide(self, suggestion_id: int, decision: str) -> dict[str, Any]:
        if decision not in ("accept", "reject", "dismiss_forever"):
            raise ValueError("decision must be 'accept', 'reject', or 'dismiss_forever'")
        now = _utc_now()
        now_iso = _iso(now)
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM suggestions WHERE id=?", (int(suggestion_id),)).fetchone()
            if row is None:
                raise KeyError(f"Suggestion #{suggestion_id} not found")
            if row["status"] != "pending":
                raise ValueError(f"Suggestion #{suggestion_id} already decided ({row['status']})")
            if decision == "accept":
                # Writes ONLY to persona_core_v2.draft (never auto-publishes or unlocks)
                update_persona(self.store, content=row["proposed_content"])
                conn.execute("UPDATE suggestions SET status='accepted', decided_at=? WHERE id=?", (now_iso, suggestion_id))
            elif decision == "reject":
                expires = _iso(now + timedelta(days=REJECT_COOLDOWN_DAYS))
                conn.execute("UPDATE suggestions SET status='rejected', decided_at=? WHERE id=?", (now_iso, suggestion_id))
                conn.execute(
                    "INSERT OR REPLACE INTO suggestion_tombstones(fingerprint, dimension, reason, expires_at, created_at) "
                    "VALUES(?, ?, 'rejected_30d', ?, ?)",
                    (row["fingerprint"], row["dimension"], expires, now_iso),
                )
            else:
                conn.execute("UPDATE suggestions SET status='dismissed', decided_at=? WHERE id=?", (now_iso, suggestion_id))
                conn.execute(
                    "INSERT OR REPLACE INTO suggestion_tombstones(fingerprint, dimension, reason, expires_at, created_at) "
                    "VALUES(?, ?, 'dismiss_forever', NULL, ?)",
                    (row["fingerprint"], row["dimension"], now_iso),
                )
            conn.commit()
        return {"suggestion_id": int(suggestion_id), "decision": decision, "decided_at": now_iso}
