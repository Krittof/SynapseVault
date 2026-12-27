"""Antigravity PreInvocation hook deduplication state and signature helpers.

Pure stdlib helper extracted from `clients/hook_inject.py` to keep both modules
well below the 550-line architecture modularity guard.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import time
from typing import Any

from ..core.platform_paths import resolve_data_dir

_DEDUP_MAX_ENTRIES = 64
_DEDUP_MAX_ITEMS_PER_CONV = 200
_DEDUP_MAX_SCOPES_PER_CONV = 16


def _dedup_cache_path(data_dir: str | None) -> Path:
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return Path(plugin_data).expanduser() / "synapsevault_hook_dedup.json"
    return resolve_data_dir(data_dir) / "antigravity_hook_dedup.json"


def _parse_invocation_num(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(val) if math.isfinite(val) and val.is_integer() else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            return int(s)
        except ValueError:
            return None
    return None


def _normalize_seen_items(raw_items: Any) -> dict[str, str]:
    if not isinstance(raw_items, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw_items.items():
        ks = str(k).strip()
        if ks and isinstance(v, str):
            out[ks] = v
    if len(out) > _DEDUP_MAX_ITEMS_PER_CONV:
        for old_k in list(out.keys())[:-_DEDUP_MAX_ITEMS_PER_CONV]:
            out.pop(old_k, None)
    return out


def _normalize_pinned_scopes(raw_scopes: Any) -> list[str]:
    if not isinstance(raw_scopes, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for s in raw_scopes:
        if isinstance(s, str):
            ss = s.strip()
            if ss and ss not in seen:
                seen.add(ss)
                out.append(ss)
    return out[-_DEDUP_MAX_SCOPES_PER_CONV:]


def _load_dedup_cache(cache_path: Path) -> dict[str, Any]:
    if not cache_path.is_file():
        return {}
    try:
        loaded = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(loaded, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in loaded.items():
        ks = str(k)
        if not ks:
            continue
        if isinstance(v, str):
            cleaned[ks] = v
        elif isinstance(v, dict):
            q_val = v.get("q")
            entry: dict[str, Any] = {
                "q": q_val if isinstance(q_val, str) else "",
                "m": _normalize_seen_items(v.get("m")),
            }
            steps = _parse_invocation_num(v.get("s"))
            if steps is not None and steps >= 0:
                entry["s"] = steps
            ps = _normalize_pinned_scopes(v.get("ps"))
            if ps:
                entry["ps"] = ps
            cleaned[ks] = entry
    return cleaned


def _get_conv_dedup_state(
    cache: dict[str, Any], conv_id: str,
) -> tuple[str, dict[str, str], bool, int | None, list[str]]:
    if not conv_id:
        return "", {}, False, None, []
    entry = cache.get(conv_id)
    if isinstance(entry, str):
        return entry, {}, True, None, []
    if isinstance(entry, dict):
        q_val = entry.get("q")
        steps = _parse_invocation_num(entry.get("s"))
        return (
            (q_val if isinstance(q_val, str) else ""),
            _normalize_seen_items(entry.get("m")),
            False,
            steps if (steps is not None and steps >= 0) else None,
            _normalize_pinned_scopes(entry.get("ps")),
        )
    return "", {}, False, None, []


def _memory_item_sig(item: dict[str, Any]) -> tuple[str | None, str]:
    raw_id = item.get("id")
    if raw_id is None or str(raw_id).strip() == "":
        return None, ""
    mem_id = str(raw_id).strip()
    version = str(item.get("version", 1))
    hints = item.get("contradiction_hints") or []
    try:
        hints_canon = sorted({json.dumps(h, sort_keys=True, ensure_ascii=False) for h in hints})
    except (TypeError, ValueError):
        hints_canon = [str(hints)]
    hints_sig = hashlib.sha256(",".join(hints_canon).encode("utf-8")).hexdigest()[:8] if hints_canon else ""
    txt = str(item.get("content") or "")
    try:
        full_len = int(item.get("full_len") or len(txt))
    except (TypeError, ValueError):
        full_len = len(txt)
    trunc = "1" if full_len > len(txt) else "0"
    return mem_id, f"v{version}:h{hints_sig}:t{trunc}"


def _item_needs_inject(prev_sig: str | None, cur_sig: str) -> bool:
    if prev_sig is None:
        return True
    if prev_sig == cur_sig:
        return False
    # If already injected in full for the exact same version + conflict hints,
    # do not re-inject a truncated copy later.
    if prev_sig.endswith(":t0") and cur_sig.endswith(":t1") and prev_sig[:-3] == cur_sig[:-3]:
        return False
    return True


def _filter_new_items(
    hits: list[dict[str, Any]],
    seen_items: dict[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Filter hits against seen_items; returns (new_hits, delta_items_to_persist)."""
    working = dict(seen_items)
    delta: dict[str, str] = {}
    new_hits: list[dict[str, Any]] = []
    for h in hits:
        if not isinstance(h, dict):
            continue
        mem_id, cur_sig = _memory_item_sig(h)
        if mem_id is None:
            new_hits.append(h)
            continue
        prev_sig = working.get(mem_id)
        if _item_needs_inject(prev_sig, cur_sig):
            new_hits.append(h)
            working[mem_id] = cur_sig
            delta.pop(mem_id, None)
            delta[mem_id] = cur_sig
        else:
            delta.pop(mem_id, None)
            delta[mem_id] = prev_sig  # type: ignore[assignment]
    return new_hits, delta


def _save_conv_dedup_state(
    cache_path: Path,
    conv_id: str,
    query_hash: str,
    delta_items: dict[str, str],
    *,
    initial_num_steps: int | None = None,
    pinned_scope: str | None = None,
) -> None:
    if not conv_id:
        return
    try:
        data = _load_dedup_cache(cache_path)
        _, existing_m, _, _, existing_ps = _get_conv_dedup_state(data, conv_id)
        merged_m = dict(existing_m)
        for mem_id, sig in delta_items.items():
            cur_existing = merged_m.get(mem_id)
            eff_sig = sig if _item_needs_inject(cur_existing, sig) else (cur_existing or sig)
            merged_m.pop(mem_id, None)
            merged_m[mem_id] = eff_sig
        if len(merged_m) > _DEDUP_MAX_ITEMS_PER_CONV:
            for old_k in list(merged_m.keys())[:-_DEDUP_MAX_ITEMS_PER_CONV]:
                merged_m.pop(old_k, None)
        merged_ps = list(existing_ps)
        if pinned_scope:
            ps_clean = pinned_scope.strip()
            if ps_clean:
                if ps_clean in merged_ps:
                    merged_ps.remove(ps_clean)
                merged_ps.append(ps_clean)
                merged_ps = merged_ps[-_DEDUP_MAX_SCOPES_PER_CONV:]
        entry: dict[str, Any] = {"q": query_hash, "m": merged_m}
        if initial_num_steps is not None and initial_num_steps >= 0:
            entry["s"] = initial_num_steps
        if merged_ps:
            entry["ps"] = merged_ps
        data.pop(conv_id, None)
        data[conv_id] = entry
        if len(data) > _DEDUP_MAX_ENTRIES:
            for old_k in list(data.keys())[:-_DEDUP_MAX_ENTRIES]:
                data.pop(old_k, None)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_name(f"{cache_path.name}.{os.getpid()}.{time.monotonic_ns() & 0xFFFF:x}.tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            for attempt in range(3):
                try:
                    os.replace(tmp, cache_path)
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(0.01)
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass
