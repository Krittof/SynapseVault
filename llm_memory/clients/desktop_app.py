"""Layer 3: Desktop app launcher, tray runner, and Desktop shortcut installer for SynapseVault.

Turns SynapseVault into a cohesive local desktop application (pure Python 3.11+ stdlib):
- `launch_app`: starts the daemon if stopped, ensures the system tray guard is running,
  and opens the Web Console in the default browser.
- `run_tray`: runs the single-instance Windows system tray guard (optionally starting daemon).
- `install_desktop_shortcut` / `uninstall_desktop_shortcut` / `shortcut_status`:
  creates a Desktop shortcut with the custom SynapseVault icon and zero console window.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
from typing import Any
import urllib.error
import urllib.request
import webbrowser

from ..core.platform_paths import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    default_connection_path,
    default_token_path,
    load_protected_bytes,
    resolve_data_dir,
)
from .tray_win import WindowsTrayGuard, is_tray_running

_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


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


def _load_admin_token(data_dir: Path) -> str:
    tok_path = default_token_path(data_dir)
    if not tok_path.is_file():
        return ""
    try:
        return load_protected_bytes(tok_path).decode("utf-8").strip()
    except Exception:
        return ""


def _http_json(
    origin: str,
    path: str,
    *,
    method: str = "GET",
    token: str = "",
    body: dict[str, Any] | None = None,
    timeout_s: float = 2.0,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{origin}{path}", data=data, headers=headers, method=method)
    try:
        with _NO_PROXY_OPENER.open(req, timeout=timeout_s) as resp:
            return int(resp.status), json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8"))
        except Exception:
            payload = {"ok": False, "error": f"http_{exc.code}"}
        return int(exc.code), payload
    except Exception:
        return 0, {}


def daemon_status_snapshot(data_dir: Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> dict[str, Any]:
    origin = f"http://{host}:{int(port)}"
    code, health = _http_json(origin, "/v1/health", timeout_s=1.2)
    if code != 200 or not health.get("ok"):
        return {"running": False, "paused": False, "rss_mb": None, "version": "", "origin": origin}
    hdata = health.get("data") or {}
    paused = False
    tok = _load_admin_token(data_dir)
    if tok:
        scode, st = _http_json(origin, "/v1/status", token=tok, timeout_s=1.2)
        if scode == 200 and st.get("ok"):
            paused = bool((st.get("data") or {}).get("paused"))
    return {
        "running": True,
        "paused": paused,
        "rss_mb": hdata.get("rss_mb"),
        "version": str(hdata.get("version") or ""),
        "origin": origin,
    }


def _spawn_detached(cmd: list[str]) -> None:
    root_str = str(repo_root())
    env = dict(os.environ)
    existing_pp = env.get("PYTHONPATH", "")
    if root_str not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{root_str}{os.pathsep}{existing_pp}" if existing_pp else root_str
    kwargs: dict[str, Any] = {
        "cwd": root_str,
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def wait_for_daemon(host: str, port: int, timeout_s: float = 8.0) -> bool:
    origin = f"http://{host}:{int(port)}"
    deadline = time.monotonic() + max(0.5, float(timeout_s))
    while time.monotonic() < deadline:
        code, health = _http_json(origin, "/v1/health", timeout_s=0.8)
        if code == 200 and health.get("ok"):
            return True
        time.sleep(0.25)
    return False


def ensure_daemon_running(
    data_dir: Path,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    *,
    timeout_s: float = 8.0,
) -> dict[str, Any]:
    ddir = resolve_data_dir(data_dir)
    st = daemon_status_snapshot(ddir, host, port)
    if st["running"]:
        return {"started": False, "running": True, "origin": st["origin"], "version": st["version"]}
    cmd = [
        resolve_pythonw(), "-m", "llm_memory.clients.cli",
        "--data-dir", str(ddir),
        "daemon", "--host", str(host), "--port", str(int(port)),
    ]
    _spawn_detached(cmd)
    ready = wait_for_daemon(host, port, timeout_s=timeout_s)
    return {"started": True, "running": ready, "origin": f"http://{host}:{int(port)}"}


def ensure_tray_running(data_dir: Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> dict[str, Any]:
    ddir = resolve_data_dir(data_dir)
    if os.name != "nt":
        return {"supported": False, "started": False, "running": False}
    if is_tray_running(ddir):
        return {"supported": True, "started": False, "running": True}
    cmd = [
        resolve_pythonw(), "-m", "llm_memory.clients.cli",
        "--data-dir", str(ddir),
        "app", "tray", "--host", str(host), "--port", str(int(port)),
    ]
    _spawn_detached(cmd)
    return {"supported": True, "started": True, "running": True}


def stop_daemon_completely(data_dir: Path, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> dict[str, Any]:
    ddir = resolve_data_dir(data_dir)
    origin = f"http://{host}:{int(port)}"
    tok = _load_admin_token(ddir)
    graceful = False
    if tok:
        code, res = _http_json(origin, "/v1/daemon/shutdown", method="POST", token=tok, body={}, timeout_s=2.0)
        graceful = code == 200 and bool((res.get("data") or {}).get("stopping"))

    deadline = time.monotonic() + (3.5 if graceful else 0.8)
    while time.monotonic() < deadline:
        code, _ = _http_json(origin, "/v1/health", timeout_s=0.5)
        if code != 200:
            return {"stopped": True, "method": "graceful_http" if graceful else "already_stopped"}
        time.sleep(0.2)

    # Last-resort fallback: check connection.json PID if HTTP shutdown was unavailable
    conn_path = default_connection_path(ddir)
    if conn_path.is_file():
        try:
            conn = json.loads(conn_path.read_text(encoding="utf-8"))
            pid = int(conn.get("pid") or 0)
            if pid > 0 and pid != os.getpid():
                os.kill(pid, signal.SIGTERM)
                return {"stopped": True, "method": "pid_signal", "pid": pid}
        except Exception:
            pass
    return {"stopped": False, "method": "none"}


def find_app_browser(*, platform_name: str | None = None) -> tuple[str, str] | None:
    """Locate a Chromium-family browser (Edge/Chrome/Brave/Vivaldi/Chromium) for isolated --app window mode."""
    override = os.environ.get("SYNAPSEVAULT_APP_BROWSER", "").strip()
    if override and Path(override).is_file():
        return ("custom", str(Path(override)))

    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    candidates: list[tuple[str, str]] = []
    if plat == "windows":
        roots = [p for p in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "")) if p]
        rel_specs = (
            ("edge", ("Microsoft", "Edge", "Application", "msedge.exe")),
            ("chrome", ("Google", "Chrome", "Application", "chrome.exe")),
            ("brave", ("BraveSoftware", "Brave-Browser", "Application", "brave.exe")),
            ("vivaldi", ("Vivaldi", "Application", "vivaldi.exe")),
            ("chromium", ("Chromium", "Application", "chrome.exe")),
        )
        for label, parts in rel_specs:
            for r in roots:
                candidates.append((label, str(Path(r, *parts))))
        for label, exe_name in (("edge", "msedge.exe"), ("chrome", "chrome.exe"), ("brave", "brave.exe"), ("vivaldi", "vivaldi.exe"), ("chromium", "chromium.exe")):
            hit = shutil.which(exe_name)
            if hit:
                candidates.append((label, hit))
    elif plat == "macos":
        candidates.extend([
            ("edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("brave", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            ("vivaldi", "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi"),
            ("chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ])
    else:
        for label, exe_name in (
            ("edge", "microsoft-edge"), ("chrome", "google-chrome"),
            ("brave", "brave-browser"), ("brave", "brave"),
            ("vivaldi", "vivaldi"), ("vivaldi", "vivaldi-stable"),
            ("chromium", "chromium"), ("chromium", "chromium-browser"),
        ):
            hit = shutil.which(exe_name)
            if hit:
                candidates.append((label, hit))

    for label, path_str in candidates:
        if path_str and Path(path_str).is_file():
            return (label, path_str)
    return None


def open_console_window(url: str, *, data_dir: Path) -> dict[str, Any]:
    """Open Web Console in an isolated Edge/Chrome --app window (no personal profile/accounts), falling back to default browser."""
    found = find_app_browser()
    if found is not None:
        browser_name, browser_exe = found
        profile_dir = resolve_data_dir(data_dir) / "webui-profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            browser_exe,
            f"--app={url}",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-extensions",
            "--class=SynapseVault",
        ]
        try:
            _spawn_detached(cmd)
            return {"opened": True, "mode": "standalone_app", "browser": browser_name, "profile_dir": str(profile_dir)}
        except Exception:
            pass
    return {"opened": bool(webbrowser.open(url)), "mode": "default_browser", "browser": "default", "profile_dir": ""}


def launch_app(
    data_dir: Path,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    open_browser: bool = True,
    with_tray: bool = True,
) -> dict[str, Any]:
    ddir = resolve_data_dir(data_dir)
    daemon_res = ensure_daemon_running(ddir, host, port)
    tray_res = ensure_tray_running(ddir, host, port) if with_tray else {"supported": os.name == "nt", "started": False}
    url = f"http://{host}:{int(port)}/"
    win_res = open_console_window(url, data_dir=ddir) if open_browser else {"opened": False, "mode": "skipped"}
    return {
        "ok": bool(daemon_res.get("running")),
        "url": url,
        "opened": bool(win_res.get("opened")),
        "window": win_res,
        "daemon": daemon_res,
        "tray": tray_res,
    }


def run_tray(
    data_dir: Path,
    *,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    ensure_daemon: bool = False,
) -> int:
    ddir = resolve_data_dir(data_dir)
    if ensure_daemon:
        ensure_daemon_running(ddir, host, port)
    if os.name != "nt":
        raise RuntimeError("System tray guard is currently supported on Windows only")

    origin = f"http://{host}:{int(port)}"

    def _on_open() -> None:
        ensure_daemon_running(ddir, host, port)
        open_console_window(f"{origin}/", data_dir=ddir)

    def _on_toggle_pause(next_paused: bool) -> None:
        tok = _load_admin_token(ddir)
        if tok:
            _http_json(origin, "/v1/pause", method="POST", token=tok, body={"paused": bool(next_paused)}, timeout_s=2.0)

    def _on_restart_or_start(was_running: bool) -> None:
        if was_running:
            tok = _load_admin_token(ddir)
            if tok:
                code, res = _http_json(origin, "/v1/daemon/restart", method="POST", token=tok, body={}, timeout_s=2.0)
                if code == 200 and (res.get("data") or {}).get("restarting"):
                    time.sleep(1.0)
                    wait_for_daemon(host, port, timeout_s=8.0)
                    return
        ensure_daemon_running(ddir, host, port)

    guard = WindowsTrayGuard(
        data_dir=ddir,
        icon_path=default_icon_path(),
        get_status=lambda: daemon_status_snapshot(ddir, host, port),
        on_open=_on_open,
        on_toggle_pause=_on_toggle_pause,
        on_restart_or_start=_on_restart_or_start,
        on_quit_all=lambda: stop_daemon_completely(ddir, host, port),
    )
    return guard.run()


def _resolve_desktop_dir(desktop_dir: Path | None = None, platform_name: str | None = None) -> Path:
    if desktop_dir is not None:
        return Path(desktop_dir).expanduser().resolve()
    plat = platform_name or ("windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"))
    if plat == "windows":
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            out = (proc.stdout or "").strip()
            if out and Path(out).is_dir():
                return Path(out)
        except Exception:
            pass
    return Path.home() / "Desktop"


def _shortcut_path(name: str = "SynapseVault", *, desktop_dir: Path | None = None, platform_name: str | None = None) -> tuple[str, Path]:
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
    method, target = _shortcut_path(name, desktop_dir=desktop_dir, platform_name=plat)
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


def register_app_subcommand(sub: Any) -> None:
    ap = sub.add_parser("app", help="Desktop app launcher, system tray guard, and Desktop shortcut")
    ap_sub = ap.add_subparsers(dest="acmd", required=True)

    p_launch = ap_sub.add_parser("launch", help="Start daemon + tray if needed and open Web Console")
    p_launch.add_argument("--host", default=DEFAULT_HOST)
    p_launch.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_launch.add_argument("--no-browser", action="store_true")
    p_launch.add_argument("--no-tray", action="store_true")

    p_tray = ap_sub.add_parser("tray", help="Run Windows system tray guard")
    p_tray.add_argument("--host", default=DEFAULT_HOST)
    p_tray.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_tray.add_argument("--ensure-daemon", action="store_true")

    p_stop = ap_sub.add_parser("stop", help="Gracefully stop the local SynapseVault daemon")
    p_stop.add_argument("--host", default=DEFAULT_HOST)
    p_stop.add_argument("--port", type=int, default=DEFAULT_PORT)

    p_sc = ap_sub.add_parser("shortcut", help="Install, remove, or check the Desktop shortcut")
    p_sc.add_argument("action", choices=["install", "uninstall", "status"])
    p_sc.add_argument("--host", default=DEFAULT_HOST)
    p_sc.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_sc.add_argument("--name", default="SynapseVault")


def run_app_cli(args: argparse.Namespace, data_dir: str | None) -> int:
    ddir = resolve_data_dir(data_dir)
    if args.acmd == "launch":
        out = launch_app(
            ddir, host=args.host, port=args.port,
            open_browser=not args.no_browser, with_tray=not args.no_tray,
        )
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("ok") else 1
    if args.acmd == "tray":
        return run_tray(ddir, host=args.host, port=args.port, ensure_daemon=bool(args.ensure_daemon))
    if args.acmd == "stop":
        out = stop_daemon_completely(ddir, host=args.host, port=args.port)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out.get("stopped") else 1
    if args.acmd == "shortcut":
        if args.action == "install":
            out = install_desktop_shortcut(ddir, host=args.host, port=args.port, name=args.name)
        elif args.action == "uninstall":
            out = uninstall_desktop_shortcut(name=args.name)
        else:
            out = shortcut_status(name=args.name)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    raise SystemExit(2)
