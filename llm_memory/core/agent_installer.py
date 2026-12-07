"""Layer 1: Safe, Opt-In, Backup-First One-Click Agent Config Installer.

Supports two-phase (`dry_run=True` preview -> `dry_run=False` atomic write with
unique `.bak-synapsevault-<timestamp>-<rand>` backup) and idempotent uninstall for:
  - Antigravity / Cursor / Claude Code & Desktop (JSON `mcpServers.llm_memory`)
  - Codex (TOML managed block `[mcp_servers.llm_memory]`)
  - DeepSeek Harness / dsh (YAML managed block in `cordis.patch.yml`)

Hardened against arbitrary-path write, symlink/junction redirection, TOML/YAML
injection, backup filename collision, and DSH adapter schema mismatch.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
from typing import Any
import urllib.parse

from .agent_installer_targets import (
    MARKER_END,
    MARKER_START,
    build_dsh_yaml_block,
    build_json_entry,
    build_toml_block,
    check_yaml_sequence_root,
    cursor_companion_hooks_path,
    is_cursor_hooks_configured,
    list_agent_targets,
    prepare_cursor_companion_hooks,
    remove_cursor_companion_hooks,
    sync_additional_targets,
    uninstall_additional_targets,
)

_MANAGED_BLOCK_RE = re.compile(
    rf"(?m)^[ \t]*{re.escape(MARKER_START)}\r?\n.*?^[ \t]*{re.escape(MARKER_END)}[ \t]*\r?\n?",
    re.S,
)
_TOKEN_RE = re.compile(r"^[A-Za-z0-9._-]{16,256}$")
_DSH_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_TOML_MANUAL_RE = re.compile(r'(?m)^\s*(?:\[mcp_servers\.(?:"llm_memory"|llm_memory|llm_memory_local)\]|mcp_servers\.(?:"llm_memory"|llm_memory)\b)')

SUPPORTED_AGENTS = ("antigravity", "cursor", "claude", "codex", "dsh", "workbuddy")
_ALLOWED_BASENAMES: dict[str, frozenset[str]] = {
    "antigravity": frozenset({"mcp_config.json"}),
    "cursor": frozenset({"mcp.json"}),
    "claude": frozenset({"claude_desktop_config.json", ".claude.json"}),
    "codex": frozenset({"config.toml"}),
    "dsh": frozenset({"cordis.patch.yml", "cordis.patch.yaml"}),
    "workbuddy": frozenset({"mcp.json"}),
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _validate_loopback_origin(origin: str, *, dsh_strict: bool = False) -> str:
    raw = str(origin or "").strip()
    if not raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise ValueError("origin must not contain whitespace or control characters")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.username or parsed.password or (parsed.path not in ("", "/")) or parsed.query or parsed.fragment:
        raise ValueError("origin must be a bare loopback origin without path, query, fragment, or credentials")
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("origin must be a local loopback URL (http://127.0.0.1:<port>)")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("origin contains an invalid port") from exc
    if port is None or not (1 <= port <= 65535):
        raise ValueError("origin must include an explicit valid port (1-65535)")
    scheme = parsed.scheme.lower()
    if dsh_strict:
        if scheme != "http" or host == "::1":
            raise ValueError("DSH adapters require http://127.0.0.1:<port> origin")
        return f"http://127.0.0.1:{port}"
    if scheme not in ("http", "https"):
        raise ValueError("origin scheme must be http or https")
    host_fmt = "[::1]" if host == "::1" else host
    return f"{scheme}://{host_fmt}:{port}"


def _safe_is_file(p: Path) -> bool:
    try:
        return p.is_file()
    except OSError:
        return False


def _allowed_roots_for_agent(agent_id: str) -> tuple[list[Path], set[Path]]:
    """Return `(allowed_dir_roots, allowed_exact_files)` tightly scoped to one agent's config locations."""
    home = Path.home()
    claude_dirs = [home / ".claude", home / "Library" / "Application Support" / "Claude"]
    if os.environ.get("APPDATA"):
        claude_dirs.append(Path(os.environ["APPDATA"]) / "Claude")
    dir_map = {
        "antigravity": [home / ".gemini"],
        "cursor": [home / ".cursor"],
        "claude": claude_dirs,
        "codex": [home / ".codex"],
        "dsh": [home / ".dsh"],
        "workbuddy": [home / ".workbuddy"],
    }
    exact_files: set[Path] = {home / ".claude.json"} if agent_id == "claude" else set()
    roots: list[Path] = list(dir_map.get(agent_id, []))
    env_map = {
        "antigravity": ("ANTIGRAVITY_HOME", "GEMINI_HOME"),
        "cursor": ("CURSOR_HOME", "CURSOR_DATA_DIR"),
        "claude": ("CLAUDE_CONFIG_DIR",),
        "codex": ("CODEX_HOME",),
        "dsh": ("DSH_HOME",),
        "workbuddy": ("WORKBUDDY_HOME",),
    }
    for env_key in env_map.get(agent_id, ()):
        v = os.environ.get(env_key)
        if v and v.strip():
            roots.append(Path(v.strip()).expanduser())
    return roots, exact_files


def _resolve_default_target(agent_id: str) -> tuple[Path, str, str]:
    home = Path.home()
    ag = agent_id.strip().lower()
    if ag == "antigravity":
        cands = []
        if os.environ.get("ANTIGRAVITY_HOME"):
            cands.append(Path(os.environ["ANTIGRAVITY_HOME"]).expanduser() / "config" / "mcp_config.json")
        cands.append(home / ".gemini" / "config" / "mcp_config.json")
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "json", "重启 Antigravity 或重载 MCP 配置后立即生效。"
    if ag == "cursor":
        cands = []
        if os.environ.get("CURSOR_HOME"):
            cands.append(Path(os.environ["CURSOR_HOME"]).expanduser() / "mcp.json")
        cands.append(home / ".cursor" / "mcp.json")
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "json", "重启 Cursor 或在 Cursor Settings -> MCP 点击刷新后生效。"
    if ag == "claude":
        cands = []
        if os.environ.get("CLAUDE_CONFIG_DIR"):
            cands.append(Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / "claude_desktop_config.json")
        cands.append(home / ".claude.json")
        if os.environ.get("APPDATA"):
            cands.append(Path(os.environ["APPDATA"]) / "Claude" / "claude_desktop_config.json")
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "json", "重启 Claude Code / Desktop 后生效。"
    if ag == "codex":
        cands = []
        if os.environ.get("CODEX_HOME"):
            cands.append(Path(os.environ["CODEX_HOME"]).expanduser() / "config.toml")
        cands.append(home / ".codex" / "config.toml")
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "toml", "重新开启 Codex 会话后自动加载 MCP 记忆工具。"
    if ag == "dsh":
        cands = []
        if os.environ.get("DSH_HOME"):
            dsh_env = Path(os.environ["DSH_HOME"]).expanduser()
            cands.extend([dsh_env / "profiles" / "web" / "cordis.patch.yml", dsh_env / "cordis.patch.yml"])
        cands.extend([home / ".dsh" / "profiles" / "web" / "cordis.patch.yml", home / ".dsh" / "cordis.patch.yml"])
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "yaml", "重启 DeepSeek Harness (dsh) 后每轮自动召回与捕获立即生效。"
    if ag == "workbuddy":
        if os.environ.get("WORKBUDDY_HOME"):
            pick = Path(os.environ["WORKBUDDY_HOME"]).expanduser() / "mcp.json"
        else:
            pick = home / ".workbuddy" / "mcp.json"
        return pick, "json", "写入后请打开 WorkBuddy -> 专家·技能·连接器 -> 连接器 -> 自定义连接器 -> 对 llm_memory 点击「信任」即可生效。"
    raise ValueError(f"Unsupported agent '{agent_id}'. Supported: {', '.join(SUPPORTED_AGENTS)}")


def _is_link_or_junction(p: Path) -> bool:
    if os.path.islink(p):
        return True
    is_junc = getattr(p, "is_junction", None)
    if callable(is_junc):
        try:
            if is_junc():
                return True
        except OSError:
            return True
    return False


def _is_already_configured(path: Path, fmt: str) -> bool:
    if not _safe_is_file(path):
        return False
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    if fmt == "json":
        try:
            obj = json.loads(raw.strip() or "{}")
            servers = obj.get("mcpServers") if isinstance(obj, dict) else None
            return isinstance(servers, dict) and ("llm_memory" in servers or "llm-memory-local" in servers or "synapsevault" in servers)
        except json.JSONDecodeError:
            return False
    return (
        (MARKER_START in raw)
        or any(k in raw for k in ("dsh-memory-recall", "dsh-memory-capture", "mcp-llm-memory"))
        or bool(_TOML_MANUAL_RE.search(raw))
    )


def detect_agent_config_target(agent_id: str) -> dict[str, Any]:
    """Detect canonical local config path & current wiring state for one supported Agent."""
    ag = agent_id.strip().lower()
    target, fmt, hint = _resolve_default_target(ag)
    configured = _is_already_configured(target, fmt)
    plugin_managed = False
    if ag == "antigravity" and not configured:
        plug_mcp = Path.home() / ".gemini" / "config" / "plugins" / "synapsevault" / "mcp_config.json"
        if _is_already_configured(plug_mcp, "json"):
            configured, plugin_managed = True, True
    all_targets = list_agent_targets(
        ag, target, fmt,
        safe_is_file=_safe_is_file,
        is_already_configured=_is_already_configured,
        is_link_or_junction=_is_link_or_junction,
    )
    hooks_configured = False
    out: dict[str, Any] = {
        "agent": ag,
        "target_path": str(target),
        "format": fmt,
        "exists": _safe_is_file(target),
        "all_targets": all_targets,
        "restart_hint": hint,
    }
    if plugin_managed:
        out["plugin_managed"] = True
    if ag == "cursor":
        hooks_p = cursor_companion_hooks_path(target)
        hooks_configured = is_cursor_hooks_configured(hooks_p, is_link_or_junction=_is_link_or_junction)
        out["companion_hooks_path"] = str(hooks_p)
        out["companion_hooks_configured"] = hooks_configured
    out["already_configured"] = configured or any(t["already_configured"] for t in all_targets) or hooks_configured
    return out


def _validate_target_path(agent_id: str, raw_path: str | None, default_path: Path, *, allow_custom_root: bool) -> Path:
    raw = Path(raw_path).expanduser() if (raw_path and str(raw_path).strip()) else default_path
    if not raw.is_absolute():
        raise ValueError("target_path must be an absolute file path")
    allowed_names = _ALLOWED_BASENAMES[agent_id]
    if raw.name.lower() not in {n.lower() for n in allowed_names}:
        raise ValueError(f"Refusing unexpected filename '{raw.name}' for {agent_id}; expected one of {sorted(allowed_names)}")
    if _is_link_or_junction(raw):
        raise ValueError(f"Refusing to write through symlink/junction: {raw}")
    if raw.exists() and raw.is_dir():
        raise ValueError(f"Target path is a directory, expected a config file: {raw}")
    if not allow_custom_root:
        resolved = raw.resolve()
        dir_roots, exact_files = _allowed_roots_for_agent(agent_id)
        allowed_dirs = [r.resolve() for r in dir_roots]
        allowed_exact = {f.resolve() for f in exact_files}
        in_dir = any(resolved == rt or rt in resolved.parents for rt in allowed_dirs)
        if not in_dir and resolved not in allowed_exact:
            raise ValueError(f"target_path '{raw}' is outside permitted config directories for '{agent_id}'")
        # Refuse symlink/junction components INSIDE the allowed config dir
        if in_dir:
            for parent in raw.parents:
                if any(parent.resolve() == rt for rt in allowed_dirs):
                    break
                if _is_link_or_junction(parent):
                    raise ValueError(f"Refusing symlink/junction ancestor in path: {parent}")
        return resolved
    return raw.resolve()


def _atomic_write_with_backup(target: Path, content: str) -> str | None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        backup_path: str | None = None
        if target.is_file():
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
            bak = target.with_name(f"{target.name}.bak-synapsevault-{stamp}-{secrets.token_hex(3)}")
            shutil.copy2(target, bak)
            backup_path = str(bak)
        fd, tmp_name = tempfile.mkstemp(prefix=".sv_cfg_", dir=str(target.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return backup_path
    except OSError as exc:
        raise ValueError(f"Failed to write config file '{target}': {exc.strerror or exc}") from exc


def _read_config_utf8(target: Path) -> str:
    try:
        return target.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Config file '{target}' is not valid UTF-8; please convert or merge manually") from exc
    except OSError as exc:
        raise ValueError(f"Failed to read config file '{target}': {exc.strerror or exc}") from exc


def install_agent_config(
    agent_id: str,
    *,
    origin: str,
    token: str,
    mode: str = "both",
    target_path: str | None = None,
    dry_run: bool = True,
    sync_all_targets: bool = False,
    _allow_custom_root: bool = False,
) -> dict[str, Any]:
    """Preview (`dry_run=True`) or atomically write (`dry_run=False`) SynapseVault config into an Agent."""
    ag = str(agent_id or "").strip().lower()
    default_target, fmt, hint = _resolve_default_target(ag)
    eff_origin = _validate_loopback_origin(origin, dsh_strict=(ag == "dsh"))
    eff_token = str(token or "").strip()
    tok_pat = _DSH_TOKEN_RE if ag == "dsh" else _TOKEN_RE
    if not tok_pat.fullmatch(eff_token):
        raise ValueError(
            "DSH adapter token must be 32–128 characters ([A-Za-z0-9_-])"
            if ag == "dsh"
            else "Token must be 16–256 URL-safe characters ([A-Za-z0-9._-])"
        )
    eff_mode = str(mode or ("auto" if ag == "dsh" else "both")).strip().lower()
    if eff_mode not in ("auto", "mcp", "both"):
        raise ValueError("mode must be 'auto', 'mcp', or 'both'")
    if ag != "dsh" and eff_mode == "auto":
        raise ValueError(f"Auto-write for '{ag}' installs MCP config; please switch mode to 'mcp' or 'both' (or copy the Hook rule snippet manually)")
    target = _validate_target_path(ag, target_path, default_target, allow_custom_root=_allow_custom_root)

    existed = _safe_is_file(target)
    existing_raw = _read_config_utf8(target) if existed else ""

    if fmt == "json":
        obj = json.loads(existing_raw) if existing_raw.strip() else {}
        if not isinstance(obj, dict):
            raise ValueError(f"Existing JSON config is not an object: {target}")
        servers = obj.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError("Existing JSON field 'mcpServers' is not an object")
        servers.pop("llm-memory-local", None)
        entry = build_json_entry(eff_origin, eff_token, _repo_root())
        servers["llm_memory"] = entry
        merged = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        managed_block = json.dumps({"mcpServers": {"llm_memory": entry}}, ensure_ascii=False, indent=2)
    elif fmt == "toml":
        managed_block = build_toml_block(eff_origin, eff_token, _repo_root())
        if _MANAGED_BLOCK_RE.search(existing_raw):
            merged = _MANAGED_BLOCK_RE.sub(lambda _: managed_block, existing_raw, count=1)
        elif _TOML_MANUAL_RE.search(existing_raw):
            raise ValueError("Existing manual [mcp_servers.llm_memory] block found in config.toml; please edit or remove it manually first")
        else:
            sep = "" if (not existing_raw or existing_raw.endswith("\n")) else "\n"
            merged = existing_raw + (sep + "\n" if existing_raw.strip() else "") + managed_block
    else:
        base_yaml = check_yaml_sequence_root(existing_raw)
        managed_block = build_dsh_yaml_block(eff_origin, eff_token, eff_mode, _repo_root())
        if _MANAGED_BLOCK_RE.search(base_yaml):
            merged = _MANAGED_BLOCK_RE.sub(lambda _: managed_block, base_yaml, count=1)
        elif any(k in base_yaml for k in ("dsh-memory-recall", "dsh-memory-capture", "mcp-llm-memory")):
            raise ValueError("Existing manual SynapseVault block found in cordis.patch.yml; please remove or update it manually first")
        else:
            sep = "" if (not base_yaml or base_yaml.endswith("\n")) else "\n"
            merged = base_yaml + (sep + "\n" if base_yaml.strip() else "") + managed_block

    # Prepare & validate Cursor companion hooks.json purely in memory BEFORE writing mcp.json
    prepared_hooks: tuple[Path, str, str] | None = None
    if ag == "cursor" and eff_mode == "both":
        prepared_hooks = prepare_cursor_companion_hooks(
            target,
            origin=eff_origin,
            token=eff_token,
            repo_root=_repo_root(),
            is_link_or_junction=_is_link_or_junction,
            safe_is_file=_safe_is_file,
            read_utf8=_read_config_utf8,
        )

    if dry_run:
        res: dict[str, Any] = {
            "dry_run": True,
            "agent": ag,
            "format": fmt,
            "target_path": str(target),
            "exists": existed,
            "will_create": not existed,
            "already_configured": _is_already_configured(target, fmt),
            "backup_path_preview": f"{target}.bak-synapsevault-<timestamp>" if existed else None,
            "managed_block": managed_block,
            "restart_hint": hint,
        }
        if prepared_hooks is not None:
            res["companion_hooks_path"] = str(prepared_hooks[0])
            res["companion_hooks_block"] = prepared_hooks[2]
    else:
        backup_path = _atomic_write_with_backup(target, merged)
        companion_out: dict[str, Any] = {}
        if prepared_hooks is not None:
            hooks_path, hooks_merged, _ = prepared_hooks
            try:
                hooks_bak = _atomic_write_with_backup(hooks_path, hooks_merged)
                companion_out = {"companion_hooks_path": str(hooks_path), "companion_hooks_backup_path": hooks_bak}
            except Exception:
                # Roll back primary mcp.json write if companion hooks.json write fails
                try:
                    if backup_path and Path(backup_path).is_file():
                        shutil.copy2(backup_path, target)
                    elif not existed and target.is_file():
                        target.unlink()
                except OSError:
                    pass
                raise
        elif ag == "cursor" and eff_mode == "mcp":
            companion_out = _remove_cursor_hooks(target, dry_run=False)
        res = {
            "dry_run": False,
            "installed": True,
            "agent": ag,
            "format": fmt,
            "target_path": str(target),
            "backup_path": backup_path,
            "restart_hint": hint,
            **companion_out,
        }

    if sync_all_targets and not target_path:
        res.update(
            sync_additional_targets(
                ag, target, default_target, fmt,
                safe_is_file=_safe_is_file,
                is_already_configured=_is_already_configured,
                is_link_or_junction=_is_link_or_junction,
                install_single=lambda tp: install_agent_config(
                    ag, origin=origin, token=token, mode=mode,
                    target_path=tp, dry_run=dry_run, sync_all_targets=False,
                    _allow_custom_root=_allow_custom_root,
                ),
            )
        )
    return res


def _remove_cursor_hooks(target: Path, *, dry_run: bool) -> dict[str, Any]:
    return remove_cursor_companion_hooks(
        target, dry_run=dry_run, is_link_or_junction=_is_link_or_junction,
        safe_is_file=_safe_is_file, read_utf8=_read_config_utf8, atomic_write=_atomic_write_with_backup,
    )


def uninstall_agent_config(
    agent_id: str,
    *,
    target_path: str | None = None,
    dry_run: bool = False,
    sync_all_targets: bool = False,
    _allow_custom_root: bool = False,
) -> dict[str, Any]:
    """Remove ONLY SynapseVault's managed entry from an Agent config file (with automatic backup)."""
    ag = str(agent_id or "").strip().lower()
    default_target, fmt, hint = _resolve_default_target(ag)
    target = _validate_target_path(ag, target_path, default_target, allow_custom_root=_allow_custom_root)

    primary_removed = False
    primary_reason = ""
    backup_path: str | None = None
    if not _safe_is_file(target):
        primary_reason = "file_not_found"
    else:
        raw = _read_config_utf8(target)
        if fmt == "json":
            obj = json.loads(raw.strip() or "{}")
            servers = obj.get("mcpServers") if isinstance(obj, dict) else None
            if not isinstance(servers, dict) or ("llm_memory" not in servers and "llm-memory-local" not in servers):
                primary_reason = "entry_not_found"
            else:
                servers.pop("llm_memory", None)
                servers.pop("llm-memory-local", None)
                updated = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
                primary_removed = True
        else:
            if not _MANAGED_BLOCK_RE.search(raw):
                primary_reason = "managed_block_not_found"
            else:
                cleaned = _MANAGED_BLOCK_RE.sub("", raw).rstrip()
                updated = (cleaned + "\n") if cleaned else ("[]\n" if fmt == "yaml" else "")
                primary_removed = True
        if primary_removed and not dry_run:
            backup_path = _atomic_write_with_backup(target, updated)

    hook_un = _remove_cursor_hooks(target, dry_run=dry_run) if ag == "cursor" else {}
    removed_any = primary_removed or bool(hook_un.get("companion_hooks_removed"))
    res: dict[str, Any] = {
        "dry_run": dry_run,
        "removed": removed_any,
        "target_path": str(target),
        "restart_hint": hint,
        **hook_un,
    }
    if backup_path:
        res["backup_path"] = backup_path
    if not removed_any and primary_reason:
        res["reason"] = primary_reason

    if sync_all_targets and not target_path:
        extra = uninstall_additional_targets(
            ag, target, default_target, fmt,
            safe_is_file=_safe_is_file,
            is_already_configured=_is_already_configured,
            is_link_or_junction=_is_link_or_junction,
            uninstall_single=lambda tp: uninstall_agent_config(
                ag, target_path=tp, dry_run=dry_run, sync_all_targets=False,
                _allow_custom_root=_allow_custom_root,
            ),
        )
        res.update(extra)
        if any(it.get("removed") for it in extra.get("additional_targets") or []):
            res["removed"] = True
            res.pop("reason", None)
    return res


__all__ = [
    "SUPPORTED_AGENTS",
    "detect_agent_config_target",
    "install_agent_config",
    "uninstall_agent_config",
]
