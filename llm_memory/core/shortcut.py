"""Layer 1: Cross-platform Desktop shortcut manager and app icon path helpers for SynapseVault.

- Windows: <Desktop>/SynapseVault.lnk (pythonw.exe -> app launch, custom multi-size .ico, zero console flash)
- macOS  : ~/Desktop/SynapseVault.command (shlex-quoted)
- Linux  : <XDG_DESKTOP_DIR>/SynapseVault.desktop (freedesktop-escaped, custom .png icon)
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from typing import Any

from .platform_paths import DEFAULT_HOST, DEFAULT_PORT, resolve_data_dir

_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9.:_-]+$")


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def default_icon_path() -> Path:
    return repo_root() / "ui" / "web-console" / "assets" / "synapsevault.ico"


def default_png_icon_path() -> Path:
    return repo_root() / "ui" / "web-console" / "assets" / "synapsevault.png"


def resolve_pythonw(python_exe: str | None = None) -> str:
    py = Path(python_exe or sys.executable)
    if os.name == "nt" and py.name.lower() == "python.exe":
        cand = py.with_name("pythonw.exe")
        if cand.is_file():
            return str(cand)
    return str(py)


def _assert_no_ctrl(val: str, field: str) -> str:
    if any(ord(ch) < 32 for ch in val):
        raise ValueError(f"{field} must not contain control characters")
    return val


def _validate_host_port(host: str, port: int) -> tuple[str, int]:
    h = _assert_no_ctrl(str(host).strip(), "host")
    if not h or not _SAFE_HOST_RE.match(h):
        raise ValueError(f"Invalid host: {host!r}")
    p = int(port)
    if p < 1 or p > 65535:
        raise ValueError(f"Invalid port: {port!r}")
    return h, p


def _desktop_exec_quote(arg: str) -> str:
    _assert_no_ctrl(arg, "exec argument")
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$").replace("%", "%%")
    return f'"{escaped}"'


def _linux_xdg_desktop_dir() -> Path | None:
    cfg = Path.home() / ".config" / "user-dirs.dirs"
    if not cfg.is_file():
        return None
    try:
        for line in cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if s.startswith("XDG_DESKTOP_DIR="):
                raw = s.split("=", 1)[1].strip().strip('"').strip("'")
                if raw.startswith("$HOME/"):
                    cand = Path.home() / raw[6:]
                elif raw == "$HOME":
                    cand = Path.home()
                else:
                    cand = Path(raw)
                if cand.is_dir():
                    return cand
    except Exception:
        pass
    return None


def _resolve_desktop_dir(desktop_dir: Path | None = None, platform_name: str | None = None) -> Path:
    if desktop_dir is not None:
        return Path(desktop_dir).expanduser().resolve()
    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    if plat == "windows" and os.name == "nt":
        # Win32 SHGetFolderPathW(CSIDL_DESKTOPDIRECTORY=0x0010): 0ms, zero subprocess, zero console flash
        try:
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(0, 0x0010, 0, 0, buf) == 0 and buf.value:
                p = Path(buf.value)
                if p.is_dir():
                    return p
        except Exception:
            pass
    elif plat == "linux":
        xdg = _linux_xdg_desktop_dir()
        if xdg is not None:
            return xdg
    return Path.home() / "Desktop"


def _sanitize_name(name: str) -> str:
    cleaned = "".join(c for c in str(name) if ord(c) >= 32 and c not in r'\/:*?"<>|').strip()
    return cleaned or "SynapseVault"


def _shortcut_path(
    name: str = "SynapseVault",
    *,
    desktop_dir: Path | None = None,
    platform_name: str | None = None,
) -> tuple[str, Path]:
    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    desk = _resolve_desktop_dir(desktop_dir, plat)
    safe_name = _sanitize_name(name)
    if plat == "windows":
        return "windows_lnk", desk / f"{safe_name}.lnk"
    if plat == "macos":
        return "macos_command", desk / f"{safe_name}.command"
    return "linux_desktop", desk / f"{safe_name}.desktop"


def shortcut_status(
    *,
    name: str = "SynapseVault",
    desktop_dir: Path | None = None,
    platform_name: str | None = None,
) -> dict[str, Any]:
    method, target = _shortcut_path(name, desktop_dir=desktop_dir, platform_name=platform_name)
    ico = default_icon_path()
    return {
        "installed": target.is_file(),
        "method": method,
        "path": str(target),
        "icon_path": str(ico) if ico.is_file() else "",
    }


def install_desktop_shortcut(
    data_dir: Path,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    name: str = "SynapseVault",
    python_exe: str | None = None,
    desktop_dir: Path | None = None,
    platform_name: str | None = None,
) -> dict[str, Any]:
    safe_host, safe_port = _validate_host_port(host, port)
    safe_name = _sanitize_name(name)
    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    _, target = _shortcut_path(safe_name, desktop_dir=desktop_dir, platform_name=plat)
    ddir = resolve_data_dir(data_dir)
    ddir_str = _assert_no_ctrl(str(ddir), "data_dir")
    py = _assert_no_ctrl(resolve_pythonw(python_exe) if plat == "windows" else str(python_exe or sys.executable), "python_exe")
    root_str = _assert_no_ctrl(str(repo_root()), "repo_root")
    target.parent.mkdir(parents=True, exist_ok=True)
    argv = ["-m", "llm_memory.clients.cli", "--data-dir", ddir_str, "app", "launch", "--host", safe_host, "--port", str(safe_port)]

    if plat == "windows":
        ico = default_icon_path()
        env = dict(os.environ)
        env["SV_LNK_PATH"] = str(target)
        env["SV_LNK_TARGET"] = py
        env["SV_LNK_ARGS"] = subprocess.list2cmdline(argv)
        env["SV_LNK_WORKDIR"] = root_str
        env["SV_LNK_ICON"] = f"{ico},0" if ico.is_file() else ""
        ps = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$sc = $ws.CreateShortcut($env:SV_LNK_PATH); "
            "$sc.TargetPath = $env:SV_LNK_TARGET; "
            "$sc.Arguments = $env:SV_LNK_ARGS; "
            "$sc.WorkingDirectory = $env:SV_LNK_WORKDIR; "
            "$sc.Description = 'SynapseVault - Local Multi-Agent Memory Vault'; "
            "if ($env:SV_LNK_ICON) { $sc.IconLocation = $env:SV_LNK_ICON }; "
            "$sc.Save()"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            env=env, capture_output=True, text=True, timeout=15, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        if proc.returncode != 0 or not target.is_file():
            raise RuntimeError(f"Failed to create Windows shortcut: {(proc.stderr or proc.stdout).strip()}")
    elif plat == "macos":
        cmd_str = " ".join(shlex.quote(tok) for tok in [py, *argv])
        script = f"#!/bin/sh\ncd {shlex.quote(root_str)} && exec {cmd_str}\n"
        target.write_text(script, encoding="utf-8")
        os.chmod(target, 0o755)
    else:
        png = default_png_icon_path()
        exec_str = " ".join(_desktop_exec_quote(tok) for tok in [py, *argv])
        icon_str = _assert_no_ctrl(str(png), "icon") if png.is_file() else ""
        desktop = (
            "[Desktop Entry]\nType=Application\n"
            f"Name={safe_name}\nComment=SynapseVault Local Multi-Agent Memory\n"
            f"Path={root_str}\nExec={exec_str}\n"
            f"Icon={icon_str}\nTerminal=false\n"
        )
        target.write_text(desktop, encoding="utf-8")
        try:
            os.chmod(target, 0o755)
        except OSError:
            pass

    return shortcut_status(name=safe_name, desktop_dir=desktop_dir, platform_name=plat)


def uninstall_desktop_shortcut(
    *,
    name: str = "SynapseVault",
    desktop_dir: Path | None = None,
    platform_name: str | None = None,
) -> dict[str, Any]:
    _, target = _shortcut_path(name, desktop_dir=desktop_dir, platform_name=platform_name)
    if target.is_file():
        target.unlink()
    return shortcut_status(name=name, desktop_dir=desktop_dir, platform_name=platform_name)
