"""Layer 1: Full-auto curation prompt, deterministic scope-leak guardrails & promotion routing.

Ensures LLM Auto-Curator cleanly separates:
  - Evergreen cross-project / daily-chat global memories -> scope='personal' (NEVER auto-pinned!)
  - Repo/client-bound memories -> scope='project:<slug>' (detachable via modular pack unmount)
with deterministic code-level leak checks across content, topic, and search_terms, plus
relation endpoint whitelisting that prevents cross-scope relation injection or silent
superseding of `human_verified` memories.
"""

from __future__ import annotations

import json
import re
import secrets
import time
from typing import Any

from .validators import KINDS, RELATION_TYPES, SOURCE_AUTHORITIES, normalize_scope

AUTO_PROMOTE_MODES = ("auto", "confirm")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


def parse_json_object(raw_text: str) -> dict[str, Any]:
    txt = str(raw_text or "").strip()
    start, end = txt.find("{"), txt.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(txt[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    m = _JSON_FENCE_RE.search(txt)
    if m:
        txt = m.group(1).strip()
    obj = json.loads(txt)
    if not isinstance(obj, dict):
        raise ValueError("LLM output must be a JSON object")
    return obj

CURATOR_SYSTEM_PROMPT = """You are a precise long-term memory curator for an AI coding assistant.
Given raw chat excerpts from a staging inbox plus summaries of existing project & personal memories,
distill ONLY durable, high-value atomic memories. Skip transient chitchat, greetings, raw stack traces,
or one-off commands.

Scope routing rules (CRITICAL):
- Set "scope": "personal" ONLY if the fact remains useful in a brand-new unrelated project or daily chat
  (user communication preferences, personal workflow habits, or generic language/framework/tool lessons
  with ALL client/repo names, local paths, and internal hostnames stripped out).
- Otherwise keep "scope" equal to the input batch's project scope ("project:<slug>") for any client
  business logic, repo-specific paths/tables/ports/services, or project-only schedules.

Source authority rules:
- "human_verified": explicitly stated or corrected by the user in chat
- "code_observed": directly verified from source code / runtime output
- "doc_extracted": read from a specification or document
- "agent_inferred": inferred summary or tentative note

Conflict & evolution rules:
- Never instruct deletion of conflicting existing memories.
- If a new memory updates/replaces an existing memory ID from `existing_memories`, emit a `supersedes` relation.
- If a new memory contradicts an existing memory ID from a different source (e.g., doc vs user), emit a `contradicts` relation.

Return ONLY valid JSON with this exact schema:
{
  "memories": [
    {
      "content": "Concise, self-contained factual statement (max 400 chars)",
      "scope": "personal" | "<current_project_scope>",
      "kind": "user_profile" | "episode" | "transient",
      "topic": "short-topic-slug",
      "source_authority": "human_verified" | "code_observed" | "doc_extracted" | "agent_inferred",
      "search_terms": ["bilingual", "keywords", "中英检索词"]
    }
  ],
  "relations": [
    {
      "source_idx": 0,
      "target_id": 12,
      "relation_type": "supersedes" | "contradicts" | "related" | "depends_on" | "elaborates"
    }
  ],
  "skip_inbox_ids": [123]
}
Never invent facts not present in the inbox. Never include API keys, passwords, or tokens."""

# Deterministic leak detectors (handles both `\` and `/`, plus CJK-adjacent paths)
_WIN_ABS_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\][^\s`'\"<>|]{2,}")
_POSIX_HOME_PATH_RE = re.compile(r"(?<![A-Za-z0-9_])/(?:Users|home|mnt|srv|opt|var/www)/[^\s`'\"]{2,}")
_PRIVATE_IP_RE = re.compile(
    r"(?<![A-Za-z0-9.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(?![A-Za-z0-9.])"
)
_INTERNAL_HOST_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.(?:internal|local|corp|lan|intranet)(?![A-Za-z0-9_-])",
    re.I,
)


def make_curate_batch_id() -> str:
    return f"curate-{int(time.time())}-{secrets.token_hex(4)}"


def has_project_leak(content: str, project_scope: str, *, topic: str = "", search_terms: list[str] | None = None) -> str | None:
    """Return a leak reason if content/topic/search_terms retain project-bound identifiers, else None."""
    combined = " ".join([str(content or ""), str(topic or ""), " ".join(str(t) for t in (search_terms or []))])
    if _WIN_ABS_PATH_RE.search(combined) or _POSIX_HOME_PATH_RE.search(combined):
        return "local_abs_path"
    if _PRIVATE_IP_RE.search(combined):
        return "private_ip"
    if _INTERNAL_HOST_RE.search(combined):
        return "internal_host"
    sc = str(project_scope or "").strip().lower()
    if sc.startswith("project:"):
        slug = sc[len("project:") :].strip()
        if len(slug) >= 3:
            low = combined.lower()
            variants = {slug}
            if "-" in slug:
                variants.add(slug.replace("-", "_"))
                variants.add(slug.replace("-", " "))
                collapsed = slug.replace("-", "")
                if len(collapsed) >= 4:
                    variants.add(collapsed)
            for v in variants:
                if len(v) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(v)}(?![a-z0-9])", low):
                    return f"project_slug:{v}"
    return None


def sanitize_curated_batch(
    parsed: dict[str, Any],
    *,
    current_scope: str,
    batch_id: str,
    auto_promote_mode: str = "auto",
    allowed_existing_ids: set[int] | None = None,
    human_verified_ids: set[int] | None = None,
    existing_scopes: dict[int, str] | None = None,
) -> dict[str, Any]:
    """Apply deterministic guardrails to LLM curator output before atomic commit."""
    cur_sc = normalize_scope(current_scope)
    mode = auto_promote_mode if auto_promote_mode in AUTO_PROMOTE_MODES else "auto"
    raw_mems = parsed.get("memories") if isinstance(parsed.get("memories"), list) else []
    raw_rels = parsed.get("relations") if isinstance(parsed.get("relations"), list) else []
    hv_ids = human_verified_ids or set()
    ex_scopes = existing_scopes or {}

    commit_memories: list[dict[str, Any]] = []
    staged_promotions: list[dict[str, Any]] = []
    old_to_new_idx: dict[int, int] = {}
    demoted_leaks = 0
    promoted_auto = 0

    for orig_idx, m in enumerate(raw_mems):
        if not isinstance(m, dict):
            continue
        content = str(m.get("content") or "").strip()
        if not content:
            continue
        kind = str(m.get("kind") or "episode").strip()
        if kind not in KINDS or kind == "persona":
            kind = "episode"
        auth = str(m.get("source_authority") or "agent_inferred").strip().lower()
        if auth not in SOURCE_AUTHORITIES:
            auth = "agent_inferred"
        raw_sc = str(m.get("scope") or cur_sc).strip()
        norm_sc = normalize_scope(raw_sc) if raw_sc else cur_sc
        if norm_sc not in ("personal", cur_sc):
            norm_sc = cur_sc

        topic_clean = str(m.get("topic") or "").strip()[:80]
        terms = [str(x).strip() for x in (m.get("search_terms") if isinstance(m.get("search_terms"), list) else []) if str(x).strip()][:12]

        if cur_sc.startswith("project:") and norm_sc == "personal":
            if has_project_leak(content, cur_sc, topic=topic_clean, search_terms=terms) is not None:
                norm_sc = cur_sc
                demoted_leaks += 1

        clean_item = {
            "content": content[:1200],
            "scope": norm_sc,
            "kind": kind,
            "topic": topic_clean,
            "source_authority": auth,
            "pinned": False,
            "session_ref": f"batch:{batch_id}",
            "search_terms": terms,
        }

        if cur_sc.startswith("project:") and norm_sc == "personal":
            if mode == "confirm":
                staged_promotions.append({**clean_item, "promoted_from": cur_sc})
                continue
            promoted_auto += 1

        old_to_new_idx[orig_idx] = len(commit_memories)
        commit_memories.append(clean_item)

    clean_relations: list[dict[str, Any]] = []
    for rel in raw_rels:
        if not isinstance(rel, dict):
            continue
        rtype = str(rel.get("relation_type") or "related").strip()
        if rtype not in RELATION_TYPES:
            continue
        entry: dict[str, Any] = {"relation_type": rtype, "weight": 1.0}
        src_scope: str | None = None
        if type(rel.get("source_id")) is int and rel["source_id"] > 0:
            if allowed_existing_ids is not None and rel["source_id"] not in allowed_existing_ids:
                continue
            entry["source_id"] = rel["source_id"]
            src_scope = ex_scopes.get(rel["source_id"])
        elif type(rel.get("source_idx")) is int and rel["source_idx"] in old_to_new_idx:
            new_sidx = old_to_new_idx[rel["source_idx"]]
            entry["source_idx"] = new_sidx
            src_scope = commit_memories[new_sidx]["scope"]
        else:
            continue

        target_existing_id: int | None = None
        dst_scope: str | None = None
        if type(rel.get("target_id")) is int and rel["target_id"] > 0:
            if allowed_existing_ids is not None and rel["target_id"] not in allowed_existing_ids:
                continue
            entry["target_id"] = rel["target_id"]
            target_existing_id = rel["target_id"]
            dst_scope = ex_scopes.get(rel["target_id"])
        elif type(rel.get("target_idx")) is int and rel["target_idx"] in old_to_new_idx:
            new_tidx = old_to_new_idx[rel["target_idx"]]
            entry["target_idx"] = new_tidx
            dst_scope = commit_memories[new_tidx]["scope"]
        else:
            continue

        # Never let LLM auto-curator silently supersede an existing `human_verified` truth
        # OR supersede a `personal` core memory from a `project:*` memory; downgrade to `contradicts`.
        cross_project_to_core = bool(src_scope and src_scope.startswith("project:") and dst_scope == "personal")
        if rtype == "supersedes" and (target_existing_id in hv_ids or cross_project_to_core):
            entry["relation_type"] = "contradicts"
        clean_relations.append(entry)

    return {
        "memories": commit_memories,
        "staged_promotions": staged_promotions,
        "relations": clean_relations,
        "demoted_leaks": demoted_leaks,
        "promoted_auto": promoted_auto,
        "batch_id": batch_id,
    }


__all__ = [
    "AUTO_PROMOTE_MODES",
    "CURATOR_SYSTEM_PROMPT",
    "make_curate_batch_id",
    "parse_json_object",
    "has_project_leak",
    "sanitize_curated_batch",
]
