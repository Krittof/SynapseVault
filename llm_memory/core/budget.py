"""Layer 1: User-customizable Recall Injection Budget presets and per-client overrides.

Allows users to tune the trade-off between token savings and deep context coverage
dynamically (globally or per Agent client) without editing hook commands or restarting
the daemon. Stored compactly inside `governance_policy_v2`.
"""

from __future__ import annotations

from typing import Any

from .validators import validate_label

MIN_BUDGET_LIMIT = 1
MAX_BUDGET_LIMIT = 15
MIN_BUDGET_GUARANTEED = 0
MAX_BUDGET_GUARANTEED = 5
MIN_BUDGET_CHARS = 240
MAX_BUDGET_CHARS = 8000
MIN_MMR_LAMBDA = 0.05
MAX_MMR_LAMBDA = 1.0
MIN_CUTOFF_SCORE = 0.0
MAX_CUTOFF_SCORE = 1.0
MIN_CUTOFF_RATIO = 0.0
MAX_CUTOFF_RATIO = 1.0

RECALL_BUDGET_PRESETS: dict[str, dict[str, Any]] = {
    "lean": {
        "limit": 3,
        "max_guaranteed": 1,
        "max_chars": 900,
        "mmr": True,
        "mmr_lambda": 0.65,
        "adaptive": True,
        "min_score": 0.30,
        "min_ratio_to_top": 0.50,
    },
    "balanced": {
        "limit": 4,
        "max_guaranteed": 1,
        "max_chars": 1400,
        "mmr": True,
        "mmr_lambda": 0.72,
        "adaptive": True,
        "min_score": 0.25,
        "min_ratio_to_top": 0.45,
    },
    "deep": {
        "limit": 8,
        "max_guaranteed": 2,
        "max_chars": 3200,
        "mmr": True,
        "mmr_lambda": 0.78,
        "adaptive": True,
        "min_score": 0.20,
        "min_ratio_to_top": 0.35,
    },
}


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        return max(lo, min(int(val), hi))
    except (TypeError, ValueError):
        return default


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        return round(max(lo, min(float(val), hi)), 4)
    except (TypeError, ValueError):
        return default


def _normalize_single_budget(raw: dict[str, Any] | None, *, fallback: dict[str, Any]) -> dict[str, Any]:
    out = dict(fallback)
    if not isinstance(raw, dict):
        return out
    preset = str(raw.get("preset") or "").strip().lower()
    if preset in RECALL_BUDGET_PRESETS:
        out.update(RECALL_BUDGET_PRESETS[preset])
        out["preset"] = preset
    elif preset == "custom":
        out["preset"] = "custom"

    if "limit" in raw and raw["limit"] is not None:
        out["limit"] = _clamp_int(raw["limit"], MIN_BUDGET_LIMIT, MAX_BUDGET_LIMIT, int(out["limit"]))
    if "max_guaranteed" in raw and raw["max_guaranteed"] is not None:
        out["max_guaranteed"] = _clamp_int(
            raw["max_guaranteed"], MIN_BUDGET_GUARANTEED, MAX_BUDGET_GUARANTEED, int(out["max_guaranteed"])
        )
    if "max_chars" in raw and raw["max_chars"] is not None:
        out["max_chars"] = _clamp_int(raw["max_chars"], MIN_BUDGET_CHARS, MAX_BUDGET_CHARS, int(out["max_chars"]))
    if "mmr" in raw and type(raw["mmr"]) is bool:
        out["mmr"] = raw["mmr"]
    if "mmr_lambda" in raw and raw["mmr_lambda"] is not None:
        out["mmr_lambda"] = _clamp_float(raw["mmr_lambda"], MIN_MMR_LAMBDA, MAX_MMR_LAMBDA, float(out["mmr_lambda"]))
    if "adaptive" in raw and type(raw["adaptive"]) is bool:
        out["adaptive"] = raw["adaptive"]
    if "min_score" in raw and raw["min_score"] is not None:
        out["min_score"] = _clamp_float(raw["min_score"], MIN_CUTOFF_SCORE, MAX_CUTOFF_SCORE, float(out["min_score"]))
    if "min_ratio_to_top" in raw and raw["min_ratio_to_top"] is not None:
        out["min_ratio_to_top"] = _clamp_float(
            raw["min_ratio_to_top"], MIN_CUTOFF_RATIO, MAX_CUTOFF_RATIO, float(out["min_ratio_to_top"])
        )

    # Keep guaranteed slots <= total limit
    if out["max_guaranteed"] > out["limit"]:
        out["max_guaranteed"] = out["limit"]

    # Detect whether values still match a named preset
    matched = "custom"
    for pname, pvals in RECALL_BUDGET_PRESETS.items():
        if all(out.get(k) == v for k, v in pvals.items()):
            matched = pname
            break
    out["preset"] = matched
    return out


def default_recall_budget() -> dict[str, Any]:
    return {
        "preset": "balanced",
        **RECALL_BUDGET_PRESETS["balanced"],
        "client_overrides": {},
    }


def normalize_recall_budget(raw: dict[str, Any] | None) -> dict[str, Any]:
    base = default_recall_budget()
    if not isinstance(raw, dict):
        return base
    merged = _normalize_single_budget(raw, fallback={k: v for k, v in base.items() if k != "client_overrides"})
    overrides: dict[str, dict[str, Any]] = {}
    raw_ov = raw.get("client_overrides")
    if isinstance(raw_ov, dict):
        for cname, cvals in raw_ov.items():
            if not isinstance(cname, str) or not cname.strip() or not isinstance(cvals, dict):
                continue
            try:
                clean_c = validate_label(cname.strip(), "client_name")
            except ValueError:
                continue
            overrides[clean_c] = _normalize_single_budget(cvals, fallback=merged)
    merged["client_overrides"] = overrides
    return merged


def merge_recall_budget(current: dict[str, Any], updates: dict[str, Any]) -> dict[str, Any]:
    """Merge partial updates (preset, global fields, or client_overrides with None to delete)."""
    cur = normalize_recall_budget(current)
    merged = dict(cur)
    if not isinstance(updates, dict):
        return cur
    preset = str(updates.get("preset") or "").strip().lower()
    if preset in RECALL_BUDGET_PRESETS:
        merged.update(RECALL_BUDGET_PRESETS[preset])
        merged["preset"] = preset
    for k in ("limit", "max_guaranteed", "max_chars", "mmr", "mmr_lambda", "adaptive", "min_score", "min_ratio_to_top"):
        if k in updates and updates[k] is not None:
            merged[k] = updates[k]
    if isinstance(updates.get("client_overrides"), dict):
        ov_map = dict(cur.get("client_overrides") or {})
        for cname, cvals in updates["client_overrides"].items():
            if not isinstance(cname, str) or not cname.strip():
                continue
            clean_c = validate_label(cname.strip(), "client_name")
            if cvals is None:
                ov_map.pop(clean_c, None)
            elif isinstance(cvals, dict):
                base_c = dict(ov_map.get(clean_c) or {k: v for k, v in merged.items() if k != "client_overrides"})
                c_preset = str(cvals.get("preset") or "").strip().lower()
                if c_preset in RECALL_BUDGET_PRESETS:
                    base_c.update(RECALL_BUDGET_PRESETS[c_preset])
                    base_c["preset"] = c_preset
                for k in ("limit", "max_guaranteed", "max_chars", "mmr", "mmr_lambda", "adaptive", "min_score", "min_ratio_to_top"):
                    if k in cvals and cvals[k] is not None:
                        base_c[k] = cvals[k]
                ov_map[clean_c] = base_c
        merged["client_overrides"] = ov_map
    return normalize_recall_budget(merged)


def resolve_recall_budget(
    policy: dict[str, Any] | None,
    *,
    source_client: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve effective injection budget: explicit request > client override > global policy."""
    budget = normalize_recall_budget((policy or {}).get("recall_budget"))
    eff = {k: v for k, v in budget.items() if k != "client_overrides"}
    cname = (source_client or "").strip()
    if cname and cname in budget["client_overrides"]:
        eff = dict(budget["client_overrides"][cname])
    if overrides:
        clean_ov = {k: v for k, v in overrides.items() if v is not None}
        if clean_ov:
            eff = _normalize_single_budget(clean_ov, fallback=eff)
    return eff
