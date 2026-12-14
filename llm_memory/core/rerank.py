"""Layer 1: Modular MMR diversity reranking, gentle temporal decay, and guaranteed guardrail slots.

Implements `llm_memory.contracts.DiversityReranker` using pure Python 3.11+ stdlib so
tight Top-K budgets (e.g. top-3 hook injections) preserve parallel independent facts
and pinned guardrail rules without requiring external reranker models.
"""

from __future__ import annotations

from array import array
from datetime import datetime, timezone
import math
from operator import mul
from typing import Any

from .lexical import normalize_text, tokenize

DEFAULT_MMR_LAMBDA = 0.72
TOPIC_OVERLAP_PENALTY = 0.15
TRANSIENT_HALF_LIFE_DAYS = 14.0
EPISODE_HALF_LIFE_DAYS = 180.0
EPISODE_DECAY_FLOOR = 0.72
TRANSIENT_DECAY_FLOOR = 0.45
MAX_ACCESS_BOOST = 1.20


def _cosine(a: array, b: array) -> float:
    if len(a) != len(b) or len(a) == 0:
        return 0.0
    val = float(sum(map(mul, a, b)))
    return max(0.0, min(1.0, val))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return inter / float(len(a | b))


def _parse_iso_epoch(ts: str | None) -> float | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        cleaned = ts.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        return datetime.fromisoformat(cleaned).astimezone(timezone.utc).timestamp()
    except ValueError:
        return None


def compute_temporal_multiplier(
    row: dict[str, Any],
    now_epoch: float,
    *,
    disable_decay: bool = False,
) -> float:
    """Compute a gentle importance x recency-decay x access-reinforcement multiplier.

    Invariants:
    - `pinned`, `persona`, and `user_profile` memories NEVER decay below 1.0.
    - Historical/temporal queries (`disable_decay=True`) bypass recency decay.
    - `episode` memories decay slowly (180-day half-life, floor 0.72) so enduring facts stay retrievable.
    - `transient` memories decay faster (14-day half-life, floor 0.45) to reduce stale chatter.
    - Frequently recalled items gain a bounded logarithmic access boost (<= 1.20x).
    """
    importance = float(row.get("importance") if row.get("importance") is not None else 1.0)
    importance = max(0.5, min(importance, 2.0))
    # Map importance gently around 1.0 so lexical/semantic relevance always dominates
    imp_factor = 1.0 + 0.12 * (importance - 1.0)

    hit_count = max(0, int(row.get("hit_count") or 0))
    access_boost = min(MAX_ACCESS_BOOST, 1.0 + 0.04 * math.log1p(hit_count))

    kind = str(row.get("kind") or "episode")
    is_pinned = bool(row.get("pinned", False))
    if is_pinned or kind in ("persona", "user_profile"):
        return round(max(1.0, imp_factor * access_boost), 4)
    if disable_decay:
        return round(imp_factor * access_boost, 4)

    ref_epoch = row.get("event_time")
    if ref_epoch is None:
        ref_epoch = _parse_iso_epoch(row.get("last_hit_at")) or _parse_iso_epoch(row.get("updated_at"))
    if ref_epoch is None:
        return round(imp_factor * access_boost, 4)

    age_days = max(0.0, (float(now_epoch) - float(ref_epoch)) / 86400.0)
    if kind == "transient":
        half_life, floor = TRANSIENT_HALF_LIFE_DAYS, TRANSIENT_DECAY_FLOOR
    else:
        half_life, floor = EPISODE_HALF_LIFE_DAYS, EPISODE_DECAY_FLOOR
    decay = floor + (1.0 - floor) * math.exp(-math.log(2.0) * age_days / half_life)
    return round(decay * imp_factor * access_boost, 4)


def select_guaranteed_slots(
    rows: list[dict[str, Any]],
    *,
    project_scope: str | None = None,
    max_guaranteed: int = 1,
    include_persona_fallback: bool = True,
) -> list[dict[str, Any]]:
    """Select up to `max_guaranteed` critical guardrail memories that must never be crowded out.

    Priority order:
      1. Explicitly `pinned=True` memories in the active `project:<slug>` scope.
      2. Explicitly `pinned=True` memories in `personal` (or other allowed) scopes.
      3. Optional `persona` fallback if `include_persona_fallback` is True and slots remain.
    """
    cap = max(0, min(int(max_guaranteed), 5))
    if cap == 0 or not rows:
        return []

    def _priority(row: dict[str, Any]) -> tuple[int, float, str, int]:
        is_pinned = bool(row.get("pinned", False))
        is_proj = bool(project_scope and row.get("scope") == project_scope)
        kind = str(row.get("kind") or "")
        if is_pinned and is_proj:
            bucket = 3
        elif is_pinned:
            bucket = 2
        elif include_persona_fallback and kind == "persona":
            bucket = 1
        else:
            bucket = 0
        imp = float(row.get("importance") if row.get("importance") is not None else 1.0)
        return (bucket, imp, str(row.get("updated_at") or ""), int(row.get("id") or 0))

    eligible = [r for r in rows if _priority(r)[0] > 0]
    eligible.sort(key=_priority, reverse=True)

    # Fair bucket allocation with slot borrowing: when inside an active project and cap >= 2,
    # reserve 1 slot for top project-pinned (bucket 3) and 1 slot for top global-pinned (bucket 2),
    # then fill remaining slots by priority (unused side's slot is automatically borrowed).
    chosen: list[dict[str, Any]] = []
    chosen_ids: set[int] = set()
    if project_scope and cap >= 2:
        top_proj = next((r for r in eligible if _priority(r)[0] == 3), None)
        top_glob = next((r for r in eligible if _priority(r)[0] == 2), None)
        for pick in (top_proj, top_glob):
            if pick is not None and int(pick["id"]) not in chosen_ids and len(chosen) < cap:
                chosen.append(pick)
                chosen_ids.add(int(pick["id"]))
    for row in eligible:
        if len(chosen) >= cap:
            break
        if int(row["id"]) not in chosen_ids:
            chosen.append(row)
            chosen_ids.add(int(row["id"]))

    selected: list[dict[str, Any]] = []
    for row in chosen[:cap]:
        item = dict(row)
        item["slot_type"] = "guaranteed"
        item.setdefault("match_channel", "guaranteed_pinned" if row.get("pinned") else "guaranteed_persona")
        item.setdefault("score", round(float(row.get("importance") or 1.0), 4))
        selected.append(item)
    return selected


class MMRDiversityReranker:
    """Pure-stdlib Maximal Marginal Relevance (MMR) reranker implementing `DiversityReranker`.

    Balances relevance against redundancy with already-selected candidates:
        MMR(d) = lambda * norm_rel(d) - (1 - lambda) * max_{s in Selected} sim(d, s)
    """

    def __init__(self, *, default_lambda: float = DEFAULT_MMR_LAMBDA) -> None:
        self.default_lambda = max(0.05, min(float(default_lambda), 1.0))

    @staticmethod
    def _build_token_set(item: dict[str, Any]) -> set[str]:
        parts = [str(item.get("content") or "")]
        terms = item.get("search_terms") or []
        if terms:
            parts.append(" ".join(str(t) for t in terms))
        return set(tokenize(normalize_text(" ".join(parts))))

    @classmethod
    def _pair_similarity(
        cls,
        a: dict[str, Any],
        b: dict[str, Any],
        tok_map: dict[int, set[str]],
        vectors: dict[int, array] | None,
    ) -> float:
        aid, bid = int(a["id"]), int(b["id"])
        if vectors is not None and aid in vectors and bid in vectors:
            sim = _cosine(vectors[aid], vectors[bid])
        else:
            sim = _jaccard(tok_map[aid], tok_map[bid])
        ta, tb = str(a.get("topic") or "").strip().lower(), str(b.get("topic") or "").strip().lower()
        if ta and ta == tb and sim > 0.05:
            sim = min(1.0, sim + TOPIC_OVERLAP_PENALTY)
        return sim

    def rerank(
        self,
        candidates: list[dict[str, Any]],
        limit: int,
        *,
        lambda_mult: float | None = None,
        token_sets: dict[int, set[str]] | None = None,
        vectors: dict[int, array] | None = None,
    ) -> list[dict[str, Any]]:
        lim = max(1, int(limit))
        if len(candidates) <= 1 or lim <= 1:
            return [dict(c) for c in candidates[:lim]]

        lam = max(0.05, min(float(lambda_mult if lambda_mult is not None else self.default_lambda), 1.0))
        if lam >= 0.999:
            return [dict(c) for c in candidates[:lim]]

        tok_map: dict[int, set[str]] = {}
        for c in candidates:
            cid = int(c["id"])
            if token_sets is not None and cid in token_sets:
                tok_map[cid] = token_sets[cid]
            else:
                tok_map[cid] = self._build_token_set(c)

        scores = [max(0.0, float(c.get("score") or 0.0)) for c in candidates]
        max_s = max(scores) if scores else 1.0
        if max_s <= 0.0:
            max_s = 1.0

        def _norm_rel(idx: int) -> float:
            # Ratio-to-max normalization is invariant to candidate pool size (4 items vs 10,000 items)
            return scores[idx] / max_s

        remaining = list(range(len(candidates)))
        # Always preserve the #1 highest-scoring hit as the anchor
        chosen_indices = [remaining.pop(0)]

        while remaining and len(chosen_indices) < lim:
            best_idx: int | None = None
            best_mmr = -1e9
            for idx in remaining:
                cand = candidates[idx]
                max_sim = max(
                    self._pair_similarity(cand, candidates[sel_idx], tok_map, vectors)
                    for sel_idx in chosen_indices
                )
                mmr_val = lam * _norm_rel(idx) - (1.0 - lam) * max_sim
                if mmr_val > best_mmr:
                    best_mmr = mmr_val
                    best_idx = idx
            if best_idx is None:
                break
            remaining.remove(best_idx)
            chosen_indices.append(best_idx)

        out: list[dict[str, Any]] = []
        for rank, idx in enumerate(chosen_indices):
            item = dict(candidates[idx])
            item["mmr_rank"] = rank + 1
            out.append(item)
        return out


def _session_bucket(item: dict[str, Any]) -> str:
    topic = str(item.get("topic") or "").strip()
    if ":" in topic:
        prefix = topic.split(":", 1)[0].strip()
        if prefix:
            return prefix.lower()
    sref = str(item.get("session_ref") or "").strip()
    return sref.lower() if sref else ""


def apply_session_diversity(
    items: list[dict[str, Any]],
    limit: int,
    *,
    max_per_session: int = 2,
) -> list[dict[str, Any]]:
    """Cap same-session turns in Top-K so cross-session multi-hop evidence can surface."""
    lim = max(1, int(limit))
    cap = max(1, int(max_per_session))
    if len(items) <= lim:
        return items[:lim]
    selected: list[dict[str, Any]] = []
    deferred: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for it in items:
        bucket = _session_bucket(it)
        if not bucket or counts.get(bucket, 0) < cap:
            selected.append(it)
            if bucket:
                counts[bucket] = counts.get(bucket, 0) + 1
            if len(selected) >= lim:
                return selected
        else:
            deferred.append(it)
    for it in deferred:
        if len(selected) >= lim:
            break
        selected.append(it)
    return selected
