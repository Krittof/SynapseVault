"""Layer 1: Safe, Opt-In, Backup-First One-Click Agent Config Installer.

Supports two-phase (`dry_run=True` preview -> `dry_run=False` atomic write with
automatic `.bak-synapsevault-<timestamp>` backup) and idempotent uninstall for:
  - Antigravity / Cursor / Claude Code & Desktop (JSON `mcpServers.llm_memory`)
  - Codex (TOML managed block `[mcp_servers.llm_memory]`)
  - DeepSeek Harness / dsh (YAML managed block in `cordis.patch.yml`)

Zero external dependencies, zero hardcoded private paths.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Any
import urllib.parse

MARKER_START = "# >>> SynapseVault (auto-managed)"
MARKER_END = "# <<< SynapseVault (auto-managed)"
_MANAGED_BLOCK_RE = re.compile(
    rf"(?m)^[ \t]*{re.escape(MARKER_START)}\r?\n.*?^[ \t]*{re.escape(MARKER_END)}[ \t]*\r?\n?",
    re.S,
)

SUPPORTED_AGENTS = ("antigravity", "cursor", "claude", "codex", "dsh")


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _validate_loopback_origin(origin: str) -> str:
    clean = str(origin or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(clean)
    if parsed.scheme not in ("http", "https") or (parsed.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("origin must be a local loopback URL (http://127.0.0.1:<port>)")
    return clean


def _resolve_default_target(agent_id: str) -> tuple[Path, str, str]:
    home = Path.home()
    ag = agent_id.strip().lower()
    if ag == "antigravity":
        base = Path(os.environ["ANTIGRAVITY_HOME"]).expanduser() if os.environ.get("ANTIGRAVITY_HOME") else (home / ".gemini")
        return base / "config" / "mcp_config.json", "json", "重启 Antigravity 或重载 MCP 配置后立即生效。"
    if ag == "cursor":
        base = Path(os.environ["CURSOR_HOME"]).expanduser() if os.environ.get("CURSOR_HOME") else (home / ".cursor")
        return base / "mcp.json", "json", "重启 Cursor 或在 Cursor Settings -> MCP 点击刷新后生效。"
    if ag == "claude":
        if os.environ.get("CLAUDE_CONFIG_DIR"):
            return Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / "claude_desktop_config.json", "json", "重启 Claude Code / Desktop 后生效。"
        return home / ".claude.json", "json", "重启 Claude Code / Desktop 后生效。"
    if ag == "codex":
        base = Path(os.environ["CODEX_HOME"]).expanduser() if os.environ.get("CODEX_HOME") else (home / ".codex")
        return base / "config.toml", "toml", "重新开启 Codex 会话后自动加载 MCP 记忆工具。"
    if ag == "dsh":
        base = Path(os.environ["DSH_HOME"]).expanduser() if os.environ.get("DSH_HOME") else (home / ".dsh")
        web_cfg = base / "profiles" / "web" / "cordis.patch.yml"
        if web_cfg.is_file() or (base / "profiles" / "web").is_dir():
            return web_cfg, "yaml", "重启 DeepSeek Harness (dsh) 后每轮自动召回与捕获立即生效。"
        return base / "cordis.patch.yml", "yaml", "重启 DeepSeek Harness (dsh) 后每轮自动召回与捕获立即生效。"
    raise ValueError(f"Unsupported agent '{agent_id}'. Supported: {', '.join(SUPPORTED_AGENTS)}")


def _is_already_configured(path: Path, fmt: str) -> bool:
    if not path.is_file():
        return False
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if fmt == "json":
        try:
            obj = json.loads(raw or "{}")
            return isinstance(obj, dict) and isinstance(obj.get("mcpServers"), dict) and "llm_memory" in obj["mcpServers"]
        except json.JSONDecodeError:
            return False
    return (MARKER_START in raw) or ("dsh-memory-recall" in raw) or ("[mcp_servers.llm_memory]" in raw)


def detect_agent_config_target(agent_id: str) -> dict[str, Any]:
    """Detect canonical local config path & current wiring state for one supported Agent."""
    target, fmt, hint = _resolve_default_target(agent_id)
    return {
        "agent": agent_id.strip().lower(),
        "target_path": str(target),
        "format": fmt,
        "exists": target.is_file(),
        "already_configured": _is_already_configured(target, fmt),
        "restart_hint": hint,
    }


def _build_json_entry(origin: str, token: str) -> dict[str, Any]:
    return {
        "command": sys.executable,
        "args": ["-m", "llm_memory.clients.mcp_stdio"],
        "env": {
            "LLM_MEMORY_ORIGIN": origin,
            "LLM_MEMORY_TOKEN": token,
            "PYTHONPATH": str(_repo_root()),
        },
    }


def _build_toml_block(origin: str, token: str) -> str:
    py = sys.executable.replace("\\", "\\\\")
    repo = str(_repo_root()).replace("\\", "\\\\")
    return "\n".join([
        MARKER_START,
        "[mcp_servers.llm_memory]",
        f'command = "{py}"',
        'args = ["-m", "llm_memory.clients.mcp_stdio"]',
        f'env = {{ LLM_MEMORY_ORIGIN = "{origin}", LLM_MEMORY_TOKEN = "{token}", PYTHONPATH = "{repo}" }}',
        MARKER_END,
    ]) + "\n"


def _build_dsh_yaml_block(origin: str, token: str, mode: str) -> str:
    repo_posix = str(_repo_root()).replace("\\", "/").rstrip("/")
    py_posix = sys.executable.replace("\\", "/")
    lines = [MARKER_START, "- insert:"]
    if mode in ("auto", "both"):
        lines.extend([
            "    - id: dsh-memory-recall",
            f"      name: '{repo_posix}/adapter/host-recall.mjs'",
            "      config:",
            f"        origin: '{origin}'",
            f"        token: '{token}'",
            "        client: 'gui'",
            "    - id: dsh-memory-capture",
            f"      name: '{repo_posix}/adapter/index.mjs'",
            "      config:",
            f"        origin: '{origin}'",
            f"        token: '{token}'",
            "        client: 'gui'",
        ])
    if mode in ("mcp", "both"):
        lines.extend([
            "    - id: mcp-llm-memory",
            "      name: '@deepseek-ai/dsh-mcp-client'",
            "      config:",
            "        serverName: llm_memory",
            "        transport: stdio",
            f"        command: '{py_posix}'",
            "        args:",
            "          - '-m'",
            "          - 'llm_memory.clients.mcp_stdio'",
            "        env:",
            f"          LLM_MEMORY_ORIGIN: '{origin}'",
            f"          LLM_MEMORY_TOKEN: '{token}'",
            f"          PYTHONPATH: '{repo_posix}'",
        ])
    lines.append(MARKER_END)
    return "\n".join(lines) + "\n"


def _validate_target_path(raw_path: str | None, default_path: Path) -> Path:
    p = Path(raw_path).expanduser() if (raw_path and str(raw_path).strip()) else default_path
    resolved = p.resolve()
    if resolved == resolved.parent:
        raise ValueError("Refusing to write to filesystem root")
    if resolved.exists() and resolved.is_dir():
        raise ValueError(f"Target path is a directory, expected a config file: {resolved}")
    return resolved


def _atomic_write_with_backup(target: Path, content: str) -> str | None:
    target.parent.mkdir(parents=True, exist_ok=True)
    backup_path: str | None = None
    if target.is_file():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        bak = target.with_name(f"{target.name}.bak-synapsevault-{stamp}")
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


def install_agent_config(
    agent_id: str,
    *,
    origin: str,
    token: str,
    mode: str = "both",
    target_path: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Preview (`dry_run=True`) or atomically write (`dry_run=False`) SynapseVault config into an Agent."""
    ag = str(agent_id or "").strip().lower()
    default_target, fmt, hint = _resolve_default_target(ag)
    eff_origin = _validate_loopback_origin(origin)
    eff_token = str(token or "").strip()
    if not eff_token or len(eff_token) < 8:
        raise ValueError("A valid issued Bearer token is required before auto-installing config")
    eff_mode = str(mode or ("auto" if ag == "dsh" else "both")).strip().lower()
    if eff_mode not in ("auto", "mcp", "both"):
        raise ValueError("mode must be 'auto', 'mcp', or 'both'")
    target = _validate_target_path(target_path, default_target)

    existed = target.is_file()
    existing_raw = target.read_text(encoding="utf-8", errors="replace") if existed else ""

    if fmt == "json":
        obj = json.loads(existing_raw) if existing_raw.strip() else {}
        if not isinstance(obj, dict):
            raise ValueError(f"Existing JSON config is not an object: {target}")
        servers = obj.get("mcpServers")
        if servers is None:
            servers = {}
            obj["mcpServers"] = servers
        if not isinstance(servers, dict):
            raise ValueError("Existing JSON field 'mcpServers' is not an object")
        entry = _build_json_entry(eff_origin, eff_token)
        servers["llm_memory"] = entry
        merged = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        managed_block = json.dumps({"mcpServers": {"llm_memory": entry}}, ensure_ascii=False, indent=2)
    elif fmt == "toml":
        managed_block = _build_toml_block(eff_origin, eff_token)
        if _MANAGED_BLOCK_RE.search(existing_raw):
            merged = _MANAGED_BLOCK_RE.sub(lambda _: managed_block, existing_raw, count=1)
        elif "[mcp_servers.llm_memory]" in existing_raw:
            raise ValueError("Existing manual [mcp_servers.llm_memory] block found in config.toml; please edit or remove it manually first")
        else:
            sep = "" if (not existing_raw or existing_raw.endswith("\n")) else "\n"
            merged = existing_raw + (sep + "\n" if existing_raw.strip() else "") + managed_block
    else:
        managed_block = _build_dsh_yaml_block(eff_origin, eff_token, eff_mode)
        if _MANAGED_BLOCK_RE.search(existing_raw):
            merged = _MANAGED_BLOCK_RE.sub(lambda _: managed_block, existing_raw, count=1)
        elif "dsh-memory-recall" in existing_raw or "mcp-llm-memory" in existing_raw:
            raise ValueError("Existing manual SynapseVault block found in cordis.patch.yml; please remove or update it manually first")
        else:
            sep = "" if (not existing_raw or existing_raw.endswith("\n")) else "\n"
            merged = existing_raw + (sep + "\n" if existing_raw.strip() else "") + managed_block

    if dry_run:
        return {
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

    backup_path = _atomic_write_with_backup(target, merged)
    return {
        "dry_run": False,
        "installed": True,
        "agent": ag,
        "format": fmt,
        "target_path": str(target),
        "backup_path": backup_path,
        "restart_hint": hint,
    }


def uninstall_agent_config(
    agent_id: str,
    *,
    target_path: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Remove ONLY SynapseVault's managed entry from an Agent config file (with automatic backup)."""
    ag = str(agent_id or "").strip().lower()
    default_target, fmt, hint = _resolve_default_target(ag)
    target = _validate_target_path(target_path, default_target)
    if not target.is_file():
        return {"removed": False, "target_path": str(target), "reason": "file_not_found"}

    raw = target.read_text(encoding="utf-8", errors="replace")
    if fmt == "json":
        obj = json.loads(raw or "{}")
        if not isinstance(obj, dict) or not isinstance(obj.get("mcpServers"), dict) or "llm_memory" not in obj["mcpServers"]:
            return {"removed": False, "target_path": str(target), "reason": "entry_not_found"}
        del obj["mcpServers"]["llm_memory"]
        updated = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    else:
        if not _MANAGED_BLOCK_RE.search(raw):
            return {"removed": False, "target_path": str(target), "reason": "managed_block_not_found"}
        updated = _MANAGED_BLOCK_RE.sub("", raw).rstrip() + "\n"

    if dry_run:
        return {"dry_run": True, "removed": True, "target_path": str(target), "restart_hint": hint}
    backup_path = _atomic_write_with_backup(target, updated)
    return {"dry_run": False, "removed": True, "target_path": str(target), "backup_path": backup_path, "restart_hint": hint}


__all__ = [
    "SUPPORTED_AGENTS",
    "detect_agent_config_target",
    "install_agent_config",
    "uninstall_agent_config",
]
