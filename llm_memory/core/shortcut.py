"""Layer 1: Cross-platform Desktop shortcut manager and app icon path helpers for SynapseVault.

- Windows: <Desktop>/SynapseVault.lnk (pythonw.exe -> app launch, custom multi-size .ico, zero console flash)
- macOS  : ~/Desktop/SynapseVault.command
- Linux  : ~/Desktop/SynapseVault.desktop (with custom .png icon)
"""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from .platform_paths import DEFAULT_HOST, DEFAULT_PORT, resolve_data_dir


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
    return Path.home() / "Desktop"


def _shortcut_path(
    name: str = "SynapseVault",
    *,
    desktop_dir: Path | None = None,
    platform_name: str | None = None,
) -> tuple[str, Path]:
    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    desk = _resolve_desktop_dir(desktop_dir, plat)
    safe_name = "".join(c for c in name if c not in r'\/:*?"<>|').strip() or "SynapseVault"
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
    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    _, target = _shortcut_path(name, desktop_dir=desktop_dir, platform_name=plat)
    ddir = resolve_data_dir(data_dir)
    py = resolve_pythonw(python_exe) if plat == "windows" else str(python_exe or sys.executable)
    target.parent.mkdir(parents=True, exist_ok=True)
    args = f'-m llm_memory.clients.cli --data-dir "{ddir}" app launch --host {host} --port {int(port)}'

    if plat == "windows":
        ico = default_icon_path()
        env = dict(os.environ)
        env["SV_LNK_PATH"] = str(target)
        env["SV_LNK_TARGET"] = py
        env["SV_LNK_ARGS"] = args
        env["SV_LNK_WORKDIR"] = str(repo_root())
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
        script = f'#!/bin/sh\ncd "{repo_root()}" && "{py}" {args}\n'
        target.write_text(script, encoding="utf-8")
        os.chmod(target, 0o755)
    else:
        png = default_png_icon_path()
        desktop = (
            "[Desktop Entry]\nType=Application\n"
            f"Name={name}\nComment=SynapseVault Local Multi-Agent Memory\n"
            f'Path={repo_root()}\nExec="{py}" {args}\n'
            f"Icon={png if png.is_file() else ''}\nTerminal=false\n"
        )
        target.write_text(desktop, encoding="utf-8")
        try:
            os.chmod(target, 0o755)
        except OSError:
            pass

    return shortcut_status(name=name, desktop_dir=desktop_dir, platform_name=plat)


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
