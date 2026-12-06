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

MARKER_START = "# >>> SynapseVault (auto-managed)"
MARKER_END = "# <<< SynapseVault (auto-managed)"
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
    "claude": frozenset({"claude_desktop_config.json", ".claude.json", "settings.json"}),
    "codex": frozenset({"config.toml"}),
    "dsh": frozenset({"cordis.patch.yml", "cordis.patch.yaml"}),
    "workbuddy": frozenset({"mcp.json"}),
}


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _yaml_sq(val: str) -> str:
    s = str(val)
    if any(ch in s for ch in ("\r", "\n", "\x00")):
        raise ValueError("Config value must not contain newlines or NUL bytes")
    return "'" + s.replace("'", "''") + "'"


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
        cands.extend([home / ".claude.json", home / ".claude" / "settings.json"])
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
        cands = [home / ".dsh" / "profiles" / "web" / "cordis.patch.yml"]
        if os.environ.get("DSH_HOME"):
            dsh_env = Path(os.environ["DSH_HOME"]).expanduser()
            cands.extend([dsh_env / "profiles" / "web" / "cordis.patch.yml", dsh_env / "cordis.patch.yml"])
        cands.append(home / ".dsh" / "cordis.patch.yml")
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "yaml", "重启 DeepSeek Harness (dsh) 后每轮自动召回与捕获立即生效。"
    if ag == "workbuddy":
        cands = []
        if os.environ.get("WORKBUDDY_HOME"):
            cands.append(Path(os.environ["WORKBUDDY_HOME"]).expanduser() / "mcp.json")
        cands.append(home / ".workbuddy" / "mcp.json")
        pick = next((p for p in cands if _safe_is_file(p)), cands[0])
        return pick, "json", "写入后请打开 WorkBuddy -> 连接器管理 -> 找到 llm_memory 点击「信任并启用」即可生效。"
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
    if ag == "antigravity" and not configured:
        plug_mcp = Path.home() / ".gemini" / "config" / "plugins" / "synapsevault" / "mcp_config.json"
        if _is_already_configured(plug_mcp, "json"):
            target, configured = plug_mcp, True
    return {
        "agent": ag,
        "target_path": str(target),
        "format": fmt,
        "exists": _safe_is_file(target),
        "already_configured": configured,
        "restart_hint": hint,
    }


def _build_json_entry(origin: str, token: str) -> dict[str, Any]:
    return {
        "command": sys.executable,
        "args": ["-m", "llm_memory.clients.mcp_stdio"],
        "env": {"LLM_MEMORY_ORIGIN": origin, "LLM_MEMORY_TOKEN": token, "PYTHONPATH": str(_repo_root())},
    }


def _build_toml_block(origin: str, token: str) -> str:
    return "\n".join([
        MARKER_START,
        "[mcp_servers.llm_memory]",
        f"command = {json.dumps(sys.executable)}",
        'args = ["-m", "llm_memory.clients.mcp_stdio"]',
        f"env = {{ LLM_MEMORY_ORIGIN = {json.dumps(origin)}, LLM_MEMORY_TOKEN = {json.dumps(token)}, PYTHONPATH = {json.dumps(str(_repo_root()))} }}",
        MARKER_END,
    ]) + "\n"


def _build_dsh_yaml_block(origin: str, token: str, mode: str) -> str:
    repo_posix = str(_repo_root()).replace("\\", "/").rstrip("/")
    py_posix = sys.executable.replace("\\", "/")
    lines = [MARKER_START, "- insert:"]
    if mode in ("auto", "both"):
        # Note: adapter/host-recall.mjs strictly accepts ONLY {origin, token} (2 keys)!
        lines.extend([
            "    - id: dsh-memory-recall",
            f"      name: {_yaml_sq(repo_posix + '/adapter/host-recall.mjs')}",
            "      config:",
            f"        origin: {_yaml_sq(origin)}",
            f"        token: {_yaml_sq(token)}",
            "    - id: dsh-memory-capture",
            f"      name: {_yaml_sq(repo_posix + '/adapter/index.mjs')}",
            "      config:",
            f"        origin: {_yaml_sq(origin)}",
            f"        token: {_yaml_sq(token)}",
            "        client: 'gui'",
        ])
    if mode in ("mcp", "both"):
        lines.extend([
            "    - id: mcp-llm-memory",
            "      name: '@deepseek-ai/dsh-mcp-client'",
            "      config:",
            "        serverName: llm_memory",
            "        transport: stdio",
            f"        command: {_yaml_sq(py_posix)}",
            "        args:",
            "          - '-m'",
            "          - 'llm_memory.clients.mcp_stdio'",
            "        env:",
            f"          LLM_MEMORY_ORIGIN: {_yaml_sq(origin)}",
            f"          LLM_MEMORY_TOKEN: {_yaml_sq(token)}",
            f"          PYTHONPATH: {_yaml_sq(repo_posix)}",
        ])
    lines.append(MARKER_END)
    return "\n".join(lines) + "\n"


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


def _check_yaml_sequence_root(raw: str) -> str:
    non_comment: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s == "---":
            continue
        if s == "...":
            raise ValueError("Existing YAML file contains a '...' document-end marker; please merge manually")
        non_comment.append(line)
    if not non_comment:
        return raw
    if len(non_comment) == 1 and non_comment[0].strip() == "[]":
        return ""
    first = non_comment[0]
    if not (first == "-" or first.startswith("- ")):
        raise ValueError("Existing YAML file does not have a column-0 sequence root ('- ...'); please merge manually to avoid YAML syntax errors")
    return raw


def install_agent_config(
    agent_id: str,
    *,
    origin: str,
    token: str,
    mode: str = "both",
    target_path: str | None = None,
    dry_run: bool = True,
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
        entry = _build_json_entry(eff_origin, eff_token)
        servers["llm_memory"] = entry
        merged = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
        managed_block = json.dumps({"mcpServers": {"llm_memory": entry}}, ensure_ascii=False, indent=2)
    elif fmt == "toml":
        managed_block = _build_toml_block(eff_origin, eff_token)
        if _MANAGED_BLOCK_RE.search(existing_raw):
            merged = _MANAGED_BLOCK_RE.sub(lambda _: managed_block, existing_raw, count=1)
        elif _TOML_MANUAL_RE.search(existing_raw):
            raise ValueError("Existing manual [mcp_servers.llm_memory] block found in config.toml; please edit or remove it manually first")
        else:
            sep = "" if (not existing_raw or existing_raw.endswith("\n")) else "\n"
            merged = existing_raw + (sep + "\n" if existing_raw.strip() else "") + managed_block
    else:
        base_yaml = _check_yaml_sequence_root(existing_raw)
        managed_block = _build_dsh_yaml_block(eff_origin, eff_token, eff_mode)
        if _MANAGED_BLOCK_RE.search(base_yaml):
            merged = _MANAGED_BLOCK_RE.sub(lambda _: managed_block, base_yaml, count=1)
        elif any(k in base_yaml for k in ("dsh-memory-recall", "dsh-memory-capture", "mcp-llm-memory")):
            raise ValueError("Existing manual SynapseVault block found in cordis.patch.yml; please remove or update it manually first")
        else:
            sep = "" if (not base_yaml or base_yaml.endswith("\n")) else "\n"
            merged = base_yaml + (sep + "\n" if base_yaml.strip() else "") + managed_block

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
    _allow_custom_root: bool = False,
) -> dict[str, Any]:
    """Remove ONLY SynapseVault's managed entry from an Agent config file (with automatic backup)."""
    ag = str(agent_id or "").strip().lower()
    default_target, fmt, hint = _resolve_default_target(ag)
    target = _validate_target_path(ag, target_path, default_target, allow_custom_root=_allow_custom_root)
    if not _safe_is_file(target):
        return {"removed": False, "target_path": str(target), "reason": "file_not_found"}

    raw = _read_config_utf8(target)
    if fmt == "json":
        obj = json.loads(raw.strip() or "{}")
        servers = obj.get("mcpServers") if isinstance(obj, dict) else None
        if not isinstance(servers, dict) or ("llm_memory" not in servers and "llm-memory-local" not in servers):
            return {"removed": False, "target_path": str(target), "reason": "entry_not_found"}
        servers.pop("llm_memory", None)
        servers.pop("llm-memory-local", None)
        updated = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    else:
        if not _MANAGED_BLOCK_RE.search(raw):
            return {"removed": False, "target_path": str(target), "reason": "managed_block_not_found"}
        cleaned = _MANAGED_BLOCK_RE.sub("", raw).rstrip()
        updated = (cleaned + "\n") if cleaned else ("[]\n" if fmt == "yaml" else "")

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
