"""Layer 1: Encrypted Automation Configuration Persistence (extracted from automation.py)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .curation_rules import AUTO_PROMOTE_MODES
from .platform_paths import CONFIG_VERSION, load_protected_bytes, save_protected_bytes

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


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
        "auto_promote_mode": "auto",
    }


def _is_unsafe_scan_root(raw_path: str) -> str | None:
    try:
        expanded = Path(raw_path).expanduser()
        if expanded.is_symlink():
            return "symlink scan roots are not allowed"
        is_junc = getattr(expanded, "is_junction", None)
        if callable(is_junc) and is_junc():
            return "junction scan roots are not allowed"
        p = expanded.resolve(strict=False)
    except (OSError, ValueError) as exc:
        return f"invalid path: {exc}"
    if p.parent == p:
        return "drive or filesystem root is not allowed as a scan root"
    try:
        home = Path.home().resolve(strict=False)
        p_cmp = str(p).casefold() if os.name == "nt" else str(p)
        h_cmp = str(home).casefold() if os.name == "nt" else str(home)
        if p_cmp == h_cmp:
            return "user home directory is too broad for a custom scan root; pick a specific subfolder"
    except (OSError, ValueError):
        pass
    return None


def normalize_roots(raw_roots: Any, *, strict: bool = False) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    if not isinstance(raw_roots, list):
        if strict and raw_roots is not None:
            raise ValueError("extra_scan_roots must be a list of {agent, path} objects")
        return out
    for item in raw_roots:
        if not isinstance(item, dict):
            if strict:
                raise ValueError("each extra_scan_roots entry must be an object with 'agent' and 'path'")
            continue
        ag = str(item.get("agent") or "custom").strip().lower() or "custom"
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        unsafe_reason = _is_unsafe_scan_root(path)
        if unsafe_reason:
            if strict:
                raise ValueError(f"Unsafe scan root '{path}': {unsafe_reason}")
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
        cfg["extra_scan_roots"] = normalize_roots(parsed.get("extra_scan_roots"))
        apm = str(parsed.get("auto_promote_mode") or "auto").strip().lower()
        cfg["auto_promote_mode"] = apm if apm in AUTO_PROMOTE_MODES else "auto"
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


def normalize_chat_url(raw_url: str) -> str:
    url = str(raw_url or "").strip().rstrip("/")
    if not url:
        return ""
    import urllib.parse

    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("llm_url must use http:// (loopback only) or https://")
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and host not in _LOCAL_HOSTS:
        raise ValueError("Plain http:// llm_url is restricted to loopback hosts; use https:// for remote APIs")
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/v1"):
        return f"{url}/chat/completions"
    return url


__all__ = [
    "_LOCAL_HOSTS",
    "default_automation_config",
    "normalize_roots",
    "load_automation_config",
    "save_automation_config",
    "normalize_chat_url",
]
