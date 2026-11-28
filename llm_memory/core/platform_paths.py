"""Layer 1: Cross-platform path resolution, credential protection, and service templates.

Supports Windows 10/11, Linux (x86_64/aarch64), and macOS (arm64/x86_64)
with pure Python 3.11+ standard library and zero hardcoded personal paths.
"""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import platform
import sys
import tempfile
from typing import Any

APP_DIR_NAME = "llm-memory"
CONFIG_VERSION = 2
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8775
ENV_DATA_DIR = "LLM_MEMORY_DATA_DIR"


def default_data_dir() -> Path:
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    system = platform.system().lower()
    if system == "windows" or os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (Path(base) / APP_DIR_NAME).resolve()
    if system == "darwin":
        return (Path.home() / "Library" / "Application Support" / APP_DIR_NAME).resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg:
        return (Path(xdg).expanduser() / APP_DIR_NAME).resolve()
    return (Path.home() / ".local" / "share" / APP_DIR_NAME).resolve()


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    path = Path(data_dir).expanduser().resolve() if data_dir else default_data_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_db_path(data_dir: str | Path | None = None) -> Path:
    return resolve_data_dir(data_dir) / "memory_v2.sqlite3"


def default_token_path(data_dir: str | Path | None = None) -> Path:
    suffix = ".dpapi" if os.name == "nt" else ".token"
    return resolve_data_dir(data_dir) / f"admin_token{suffix}"


def default_lock_path(data_dir: str | Path | None = None) -> Path:
    return resolve_data_dir(data_dir) / "daemon.lock"


def default_connection_path(data_dir: str | Path | None = None) -> Path:
    return resolve_data_dir(data_dir) / "daemon_connection.json"


# --- Credential Protection (Windows DPAPI / POSIX 0600) ---

def _dpapi_crypt(data: bytes, *, decrypt: bool = False) -> bytes:
    if os.name != "nt":
        raise RuntimeError("Windows DPAPI is only available on Windows")
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    buf = ctypes.create_string_buffer(data)
    src = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    out = _DataBlob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    fn = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    fn.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    fn.restype = wintypes.BOOL
    try:
        if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):
            raise RuntimeError("Windows DPAPI credential protection failed")
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.memset(buf, 0, len(data))
        if out.pbData:
            ctypes.memset(out.pbData, 0, out.cbData)
            kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def _atomic_write_bytes(path: Path, data: bytes, *, posix_mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".")
        tmp_path = Path(tmp_name)
        if os.name != "nt":
            os.fchmod(fd, posix_mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, path)
        if os.name != "nt":
            os.chmod(path, posix_mode)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def save_protected_bytes(path: str | Path, payload: bytes, *, use_dpapi: bool | None = None) -> Path:
    target = Path(path).expanduser().resolve()
    want_dpapi = (os.name == "nt" and target.suffix.lower() == ".dpapi") if use_dpapi is None else bool(use_dpapi)
    raw = _dpapi_crypt(payload, decrypt=False) if (want_dpapi and os.name == "nt") else payload
    _atomic_write_bytes(target, raw, posix_mode=0o600)
    return target


def load_protected_bytes(path: str | Path, *, use_dpapi: bool | None = None) -> bytes | None:
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        return None
    raw = target.read_bytes()
    if not raw:
        return None
    want_dpapi = (os.name == "nt" and target.suffix.lower() == ".dpapi") if use_dpapi is None else bool(use_dpapi)
    return _dpapi_crypt(raw, decrypt=True) if (want_dpapi and os.name == "nt") else raw


def save_protected_text(path: str | Path, text: str, *, use_dpapi: bool | None = None) -> Path:
    return save_protected_bytes(path, (text.strip() + "\n").encode("utf-8"), use_dpapi=use_dpapi)


def load_protected_text(path: str | Path, *, use_dpapi: bool | None = None) -> str | None:
    raw = load_protected_bytes(path, use_dpapi=use_dpapi)
    return raw.decode("utf-8").strip() if raw is not None else None


def write_connection_info(
    data_dir: Path,
    *,
    host: str,
    port: int,
    db_path: Path,
    token_path: Path,
    pid: int,
) -> Path:
    info = {
        "config_version": CONFIG_VERSION,
        "origin": f"http://{host}:{port}",
        "host": host,
        "port": int(port),
        "db_path": str(db_path),
        "token_path": str(token_path),
        "pid": int(pid),
    }
    target = default_connection_path(data_dir)
    _atomic_write_bytes(
        target,
        (json.dumps(info, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        posix_mode=0o600,
    )
    return target


def read_connection_info(data_dir: str | Path | None = None) -> dict[str, Any] | None:
    target = default_connection_path(data_dir)
    if not target.is_file():
        return None
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            return None
        parsed.setdefault("config_version", CONFIG_VERSION)
        return parsed
    except (OSError, json.JSONDecodeError):
        return None


def render_systemd_unit(
    *,
    python_exe: str | None = None,
    repo_root: str | Path | None = None,
    data_dir: str | Path | None = None,
    port: int = DEFAULT_PORT,
) -> str:
    py = python_exe or sys.executable or "/usr/bin/python3"
    root = str(Path(repo_root).resolve()) if repo_root else str(Path(__file__).resolve().parent.parent.parent)
    ddir = str(Path(data_dir).expanduser().resolve()) if data_dir else str(default_data_dir())
    return (
        "[Unit]\n"
        "Description=llm-memory-local (DSHMemory v2) loopback memory daemon\n"
        "After=network.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"WorkingDirectory={root}\n"
        f"Environment=PYTHONPATH={root}\n"
        f"ExecStart={py} -m llm_memory.clients.cli daemon --data-dir \"{ddir}\" --port {int(port)}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n"
        "MemoryMax=128M\n"
        "NoNewPrivileges=true\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )


def render_launchd_plist(
    *,
    python_exe: str | None = None,
    repo_root: str | Path | None = None,
    data_dir: str | Path | None = None,
    port: int = DEFAULT_PORT,
    label: str = "io.llmmemory.local.daemon",
) -> str:
    py = python_exe or sys.executable or "/usr/bin/python3"
    root = str(Path(repo_root).resolve()) if repo_root else str(Path(__file__).resolve().parent.parent.parent)
    ddir = str(Path(data_dir).expanduser().resolve()) if data_dir else str(default_data_dir())
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        f"  <key>Label</key><string>{label}</string>\n"
        "  <key>ProgramArguments</key>\n  <array>\n"
        f"    <string>{py}</string>\n    <string>-m</string>\n"
        "    <string>llm_memory.clients.cli</string>\n    <string>daemon</string>\n"
        f"    <string>--data-dir</string>\n    <string>{ddir}</string>\n"
        f"    <string>--port</string>\n    <string>{int(port)}</string>\n"
        "  </array>\n"
        f"  <key>EnvironmentVariables</key>\n  <dict><key>PYTHONPATH</key><string>{root}</string></dict>\n"
        "  <key>RunAtLoad</key><true/>\n  <key>KeepAlive</key><true/>\n"
        f"  <key>StandardOutPath</key><string>{Path(ddir) / 'daemon.stdout.log'}</string>\n"
        f"  <key>StandardErrorPath</key><string>{Path(ddir) / 'daemon.stderr.log'}</string>\n"
        "</dict>\n</plist>\n"
    )
