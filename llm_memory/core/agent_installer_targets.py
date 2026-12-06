"""Multi-target (GUI + CLI + multi-profile) config discovery, block builders, and Cursor companion hooks helper.

Kept separate from ``agent_installer.py`` so every core module stays well below
the 550-line modularity guard.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Any, Callable

MARKER_START = "# >>> SynapseVault (auto-managed)"
MARKER_END = "# <<< SynapseVault (auto-managed)"
_HOOK_MARKER = "llm_memory.clients.hook_inject"


def yaml_sq(val: str) -> str:
    s = str(val)
    if any(ch in s for ch in ("\r", "\n", "\x00")):
        raise ValueError("Config value must not contain newlines or NUL bytes")
    return "'" + s.replace("'", "''") + "'"


def build_json_entry(origin: str, token: str, repo_root: Path) -> dict[str, Any]:
    return {
        "command": sys.executable,
        "args": ["-m", "llm_memory.clients.mcp_stdio"],
        "env": {"LLM_MEMORY_ORIGIN": origin, "LLM_MEMORY_TOKEN": token, "PYTHONPATH": str(repo_root)},
    }


def build_toml_block(origin: str, token: str, repo_root: Path) -> str:
    return "\n".join([
        MARKER_START,
        "[mcp_servers.llm_memory]",
        f"command = {json.dumps(sys.executable)}",
        'args = ["-m", "llm_memory.clients.mcp_stdio"]',
        f"env = {{ LLM_MEMORY_ORIGIN = {json.dumps(origin)}, LLM_MEMORY_TOKEN = {json.dumps(token)}, PYTHONPATH = {json.dumps(str(repo_root))} }}",
        MARKER_END,
    ]) + "\n"


def build_dsh_yaml_block(origin: str, token: str, mode: str, repo_root: Path) -> str:
    repo_posix = str(repo_root).replace("\\", "/").rstrip("/")
    py_posix = sys.executable.replace("\\", "/")
    lines = [MARKER_START, "- insert:"]
    if mode in ("auto", "both"):
        # Note: adapter/host-recall.mjs strictly accepts ONLY {origin, token} (2 keys)!
        lines.extend([
            "    - id: dsh-memory-recall",
            f"      name: {yaml_sq(repo_posix + '/adapter/host-recall.mjs')}",
            "      config:",
            f"        origin: {yaml_sq(origin)}",
            f"        token: {yaml_sq(token)}",
            "    - id: dsh-memory-capture",
            f"      name: {yaml_sq(repo_posix + '/adapter/index.mjs')}",
            "      config:",
            f"        origin: {yaml_sq(origin)}",
            f"        token: {yaml_sq(token)}",
            "        client: 'gui'",
        ])
    if mode in ("mcp", "both"):
        lines.extend([
            "    - id: mcp-llm-memory",
            "      name: '@deepseek-ai/dsh-mcp-client'",
            "      config:",
            "        serverName: llm_memory",
            "        transport: stdio",
            f"        command: {yaml_sq(py_posix)}",
            "        args:",
            "          - '-m'",
            "          - 'llm_memory.clients.mcp_stdio'",
            "        env:",
            f"          LLM_MEMORY_ORIGIN: {yaml_sq(origin)}",
            f"          LLM_MEMORY_TOKEN: {yaml_sq(token)}",
            f"          PYTHONPATH: {yaml_sq(repo_posix)}",
        ])
    lines.append(MARKER_END)
    return "\n".join(lines) + "\n"


def _dedup_paths(paths: list[tuple[Path, str]]) -> list[tuple[Path, str]]:
    out: list[tuple[Path, str]] = []
    seen: set[str] = set()
    for p, label in paths:
        try:
            key = str(p.resolve()).casefold() if os.name == "nt" else str(p.resolve())
        except OSError:
            key = str(p).casefold() if os.name == "nt" else str(p)
        if key not in seen:
            seen.add(key)
            out.append((p, label))
    return out


def list_agent_targets(
    agent_id: str,
    default_target: Path,
    fmt: str,
    *,
    safe_is_file: Callable[[Path], bool],
    is_already_configured: Callable[[Path, str], bool],
    is_link_or_junction: Callable[[Path], bool] | None = None,
) -> list[dict[str, Any]]:
    """Return all detected MCP/bridge config targets (GUI + CLI + multi-profile) for an agent."""
    ag = agent_id.strip().lower()
    home = Path.home()
    candidates: list[tuple[Path, str]] = []

    def _is_link(p: Path) -> bool:
        return bool(is_link_or_junction and is_link_or_junction(p))

    if ag == "dsh":
        dsh_roots = [home / ".dsh"]
        if os.environ.get("DSH_HOME", "").strip():
            dsh_roots.insert(0, Path(os.environ["DSH_HOME"].strip()).expanduser())
        for root in dsh_roots:
            prof_dir = root / "profiles"
            if prof_dir.is_dir() and not _is_link(prof_dir):
                try:
                    subdirs = sorted(
                        (d for d in prof_dir.iterdir() if d.is_dir() and not _is_link(d)),
                        key=lambda d: d.name.casefold(),
                    )
                except OSError:
                    subdirs = []
                for sd in subdirs:
                    for fname in ("cordis.patch.yml", "cordis.patch.yaml"):
                        p = sd / fname
                        if safe_is_file(p) and not _is_link(p):
                            candidates.append((p, f"DSH profile:{sd.name}"))
                            break
            for fname in ("cordis.patch.yml", "cordis.patch.yaml"):
                p = root / fname
                if safe_is_file(p) and not _is_link(p):
                    candidates.append((p, "DSH root"))
                    break
        if not candidates:
            candidates.append((default_target, "DSH profile:web"))
    elif ag == "claude":
        # Strictly MCP config files only: ~/.claude.json (Claude Code CLI) and claude_desktop_config.json (Desktop).
        raw_cands: list[tuple[Path, str]] = []
        if os.environ.get("CLAUDE_CONFIG_DIR", "").strip():
            raw_cands.append((Path(os.environ["CLAUDE_CONFIG_DIR"].strip()).expanduser() / "claude_desktop_config.json", "Claude (CLAUDE_CONFIG_DIR)"))
        raw_cands.append((home / ".claude.json", "Claude Code CLI"))
        if os.environ.get("APPDATA"):
            raw_cands.append((Path(os.environ["APPDATA"]) / "Claude" / "claude_desktop_config.json", "Claude Desktop"))
        mac_p = home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        if sys.platform == "darwin" or safe_is_file(mac_p):
            raw_cands.append((mac_p, "Claude Desktop"))
        for p, label in raw_cands:
            if safe_is_file(p) and not _is_link(p):
                candidates.append((p, label))
        if not candidates:
            candidates.append((default_target, "Claude"))
    elif ag == "cursor":
        candidates.append((default_target, "Cursor IDE & CLI (mcp.json)"))
    elif ag == "antigravity":
        candidates.append((default_target, "Antigravity GUI & CLI"))
    elif ag == "codex":
        candidates.append((default_target, "Codex CLI"))
    elif ag == "workbuddy":
        candidates.append((default_target, "WorkBuddy Desktop"))
    else:
        candidates.append((default_target, ag))

    out: list[dict[str, Any]] = []
    for p, label in _dedup_paths(candidates):
        existed = safe_is_file(p)
        out.append({
            "target_path": str(p),
            "label": label,
            "exists": existed,
            "already_configured": is_already_configured(p, fmt) if existed else False,
        })
    return out


def cursor_companion_hooks_path(mcp_target: Path) -> Path:
    """Return the sibling ``hooks.json`` path next to Cursor's ``mcp.json``."""
    return mcp_target.parent / "hooks.json"


def _quote_cmd(argv: list[str]) -> str:
    for arg in argv:
        if any(ch in arg for ch in ("\r", "\n", "\x00")):
            raise ValueError("Command argument must not contain newlines or NUL bytes")
    if os.name == "nt":
        return subprocess.list2cmdline(argv)
    return " ".join(shlex.quote(a) for a in argv)


def build_cursor_hook_entry(origin: str, token: str, repo_root: Path) -> dict[str, Any]:
    """Build a Cursor ``beforeSubmitPrompt`` hook entry with OS-safe shell quoting."""
    clean_origin = str(origin or "").strip()
    if not clean_origin or any(ch.isspace() or ord(ch) < 32 or ch in ";|&`$()" for ch in clean_origin):
        raise ValueError("Invalid origin for Cursor hook command")
    py = sys.executable or "python"
    repo_str = str(repo_root)
    if any(ch in repo_str for ch in ("\r", "\n", "\x00")):
        raise ValueError("Invalid repository path for Cursor hook")
    cmd = _quote_cmd([py, "-m", _HOOK_MARKER, "--origin", clean_origin, "--format", "cursor-json"])
    return {
        "command": cmd,
        "env": {
            "PYTHONPATH": repo_str,
            "LLM_MEMORY_TOKEN": token,
        },
    }


def _is_synapsevault_hook(entry: Any) -> bool:
    return isinstance(entry, dict) and _HOOK_MARKER in str(entry.get("command") or "")


def is_cursor_hooks_configured(
    hooks_path: Path,
    *,
    is_link_or_junction: Callable[[Path], bool] | None = None,
) -> bool:
    try:
        if (is_link_or_junction and is_link_or_junction(hooks_path)) or not hooks_path.is_file():
            return False
        obj = json.loads(hooks_path.read_text(encoding="utf-8-sig") or "{}")
    except Exception:
        return False
    if not isinstance(obj, dict):
        return False
    hooks = obj.get("hooks")
    if not isinstance(hooks, dict):
        return False
    arr = hooks.get("beforeSubmitPrompt")
    return isinstance(arr, list) and any(_is_synapsevault_hook(it) for it in arr)


def merge_cursor_hooks_json(existing_raw: str, origin: str, token: str, repo_root: Path) -> tuple[str, str]:
    """Safely merge SynapseVault's ``beforeSubmitPrompt`` hook into Cursor ``hooks.json``."""
    try:
        obj = json.loads(existing_raw) if existing_raw.strip() else {}
    except json.JSONDecodeError as exc:
        raise ValueError(f"Existing Cursor hooks.json is not valid JSON: {exc.msg}") from exc
    if not isinstance(obj, dict):
        raise ValueError("Existing Cursor hooks.json is not a JSON object")
    obj.setdefault("version", 1)
    hooks = obj.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("Existing Cursor hooks.json field 'hooks' is not an object")
    arr = hooks.get("beforeSubmitPrompt")
    if arr is None:
        arr = []
    elif not isinstance(arr, list):
        raise ValueError("Existing Cursor hooks.json field 'hooks.beforeSubmitPrompt' is not a list")
    kept = [it for it in arr if not _is_synapsevault_hook(it)]
    entry = build_cursor_hook_entry(origin, token, repo_root)
    kept.append(entry)
    hooks["beforeSubmitPrompt"] = kept
    merged = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    preview = json.dumps({"version": obj["version"], "hooks": {"beforeSubmitPrompt": [entry]}}, ensure_ascii=False, indent=2)
    return merged, preview


def remove_cursor_hooks_json(existing_raw: str) -> tuple[str, bool]:
    """Remove ONLY SynapseVault's ``beforeSubmitPrompt`` entry from Cursor ``hooks.json``."""
    obj = json.loads(existing_raw.strip() or "{}")
    if not isinstance(obj, dict):
        return existing_raw, False
    hooks = obj.get("hooks")
    if not isinstance(hooks, dict):
        return existing_raw, False
    arr = hooks.get("beforeSubmitPrompt")
    if not isinstance(arr, list):
        return existing_raw, False
    kept = [it for it in arr if not _is_synapsevault_hook(it)]
    if len(kept) == len(arr):
        return existing_raw, False
    hooks["beforeSubmitPrompt"] = kept
    return json.dumps(obj, ensure_ascii=False, indent=2) + "\n", True


def prepare_cursor_companion_hooks(
    mcp_target: Path,
    *,
    origin: str,
    token: str,
    repo_root: Path,
    is_link_or_junction: Callable[[Path], bool],
    safe_is_file: Callable[[Path], bool],
    read_utf8: Callable[[Path], str],
) -> tuple[Path, str, str]:
    """Validate and prepare Cursor ``hooks.json`` content purely in memory (zero disk writes)."""
    hooks_path = cursor_companion_hooks_path(mcp_target)
    if is_link_or_junction(hooks_path):
        raise ValueError(f"Refusing to write Cursor hooks through symlink/junction: {hooks_path}")
    if hooks_path.exists() and hooks_path.is_dir():
        raise ValueError(f"Cursor hooks path is a directory, expected a file: {hooks_path}")
    existed = safe_is_file(hooks_path)
    raw = read_utf8(hooks_path) if existed else ""
    merged, preview = merge_cursor_hooks_json(raw, origin, token, repo_root)
    return hooks_path, merged, preview


def remove_cursor_companion_hooks(
    mcp_target: Path,
    *,
    dry_run: bool,
    is_link_or_junction: Callable[[Path], bool],
    safe_is_file: Callable[[Path], bool],
    read_utf8: Callable[[Path], str],
    atomic_write: Callable[[Path, str], str | None],
) -> dict[str, Any]:
    """Remove SynapseVault's hook entry from Cursor's companion ``hooks.json`` (non-fatal on corrupt JSONC)."""
    hooks_path = cursor_companion_hooks_path(mcp_target)
    if is_link_or_junction(hooks_path) or not safe_is_file(hooks_path):
        return {}
    try:
        raw = read_utf8(hooks_path)
        updated, changed = remove_cursor_hooks_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        return {"companion_hooks_path": str(hooks_path), "companion_hooks_warning": f"Skipped hooks.json cleanup: {exc}"}
    if not changed:
        return {}
    if dry_run:
        return {"companion_hooks_path": str(hooks_path), "companion_hooks_removed": True}
    bak = atomic_write(hooks_path, updated)
    return {"companion_hooks_path": str(hooks_path), "companion_hooks_removed": True, "companion_hooks_backup_path": bak}


def check_yaml_sequence_root(raw: str) -> str:
    """Validate that an existing YAML file has a column-0 sequence root before appending a managed block."""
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


def _run_additional_targets(
    agent_id: str,
    primary_target: Path,
    default_target: Path,
    fmt: str,
    *,
    safe_is_file: Callable[[Path], bool],
    is_already_configured: Callable[[Path, str], bool],
    is_link_or_junction: Callable[[Path], bool],
    op_single: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    extra_ok: list[dict[str, Any]] = []
    extra_skip: list[dict[str, Any]] = []
    primary_key = str(primary_target).casefold() if os.name == "nt" else str(primary_target)
    for item in list_agent_targets(
        agent_id, default_target, fmt,
        safe_is_file=safe_is_file,
        is_already_configured=is_already_configured,
        is_link_or_junction=is_link_or_junction,
    ):
        if not item.get("exists"):
            continue
        try:
            cand_p = str(Path(item["target_path"]).resolve())
        except OSError as exc:
            extra_skip.append({"target_path": item["target_path"], "label": item["label"], "error": str(exc)})
            continue
        if (cand_p.casefold() if os.name == "nt" else cand_p) == primary_key:
            continue
        try:
            sub = op_single(item["target_path"])
            extra_ok.append({
                "target_path": sub.get("target_path", item["target_path"]),
                "label": item["label"],
                "removed": sub.get("removed"),
                "backup_path": sub.get("backup_path") or sub.get("backup_path_preview"),
            })
        except (ValueError, OSError) as exc:
            extra_skip.append({"target_path": item["target_path"], "label": item["label"], "error": str(exc)})
    out: dict[str, Any] = {}
    if extra_ok:
        out["additional_targets"] = extra_ok
    if extra_skip:
        out["skipped_targets"] = extra_skip
    return out


def sync_additional_targets(
    agent_id: str,
    primary_target: Path,
    default_target: Path,
    fmt: str,
    *,
    safe_is_file: Callable[[Path], bool],
    is_already_configured: Callable[[Path, str], bool],
    is_link_or_junction: Callable[[Path], bool],
    install_single: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    return _run_additional_targets(
        agent_id, primary_target, default_target, fmt,
        safe_is_file=safe_is_file, is_already_configured=is_already_configured,
        is_link_or_junction=is_link_or_junction, op_single=install_single,
    )


def uninstall_additional_targets(
    agent_id: str,
    primary_target: Path,
    default_target: Path,
    fmt: str,
    *,
    safe_is_file: Callable[[Path], bool],
    is_already_configured: Callable[[Path, str], bool],
    is_link_or_junction: Callable[[Path], bool],
    uninstall_single: Callable[[str], dict[str, Any]],
) -> dict[str, Any]:
    return _run_additional_targets(
        agent_id, primary_target, default_target, fmt,
        safe_is_file=safe_is_file, is_already_configured=is_already_configured,
        is_link_or_junction=is_link_or_junction, op_single=uninstall_single,
    )
