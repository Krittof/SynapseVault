"""Layer 2: Daemon lifecycle helpers (RSS probe, single-instance lock, embed config persistence)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

from ..core.platform_paths import (
    CONFIG_VERSION,
    load_protected_bytes,
    save_protected_bytes,
)


def rss_mb() -> float | None:
    """Best-effort current process private/resident memory in MiB (zero external deps)."""
    try:
        rss_anon: float | None = None
        vm_rss: float | None = None
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("RssAnon:"):
                    rss_anon = round(int(line.split()[1]) / 1024.0, 2)
                elif line.startswith("VmRSS:"):
                    vm_rss = round(int(line.split()[1]) / 1024.0, 2)
        if rss_anon is not None:
            return rss_anon
        if vm_rss is not None:
            return vm_rss
    except OSError:
        pass
    if os.name == "nt":
        try:
            import ctypes

            class _PMC_EX(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]

            pmc = _PMC_EX()
            pmc.cb = ctypes.sizeof(pmc)
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC_EX), ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            h = k32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                return round(pmc.PrivateUsage / (1024.0 * 1024.0), 2)
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            import resource

            return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024.0 * 1024.0), 2)
        except Exception:
            pass
    return None


class SingleInstanceLock:
    """Cross-platform non-blocking OS file lock preventing duplicate daemon instances."""

    def __init__(self, lock_path: str | Path) -> None:
        self.lock_path = Path(lock_path).expanduser().resolve()
        self._fh: Any = None

    def acquire(self) -> None:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = self.lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                if os.path.getsize(self.lock_path) == 0:
                    fh.write(b"0" * 32)
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fh.seek(0)
            fh.truncate()
            fh.write(f"{os.getpid()}\n".encode("ascii"))
            fh.flush()
            self._fh = fh
        except OSError:
            fh.close()
            raise RuntimeError(f"Another llm-memory daemon instance is already running (lock: {self.lock_path})") from None

    def release(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                fh.close()
            except OSError:
                pass


def _embed_config_path(db_path: Path) -> Path:
    suffix = ".dpapi" if os.name == "nt" else ".json"
    return db_path.parent / f"embed_config{suffix}"


def default_embed_config() -> dict[str, Any]:
    return {
        "config_version": CONFIG_VERSION,
        "enabled": False,
        "tier_mode": "tier0",
        "url": "",
        "model": "",
        "dim": 0,
        "model_sha256": "api",
        "pooling": "api",
        "api_key": "",
        "timeout_s": 0.65,
        "llama_server": "",
        "model_path": "",
        "gpu_layers": 99,
        "resident_local": False,
    }


def load_embed_config(db_path: Path) -> dict[str, Any]:
    cfg = default_embed_config()
    raw = load_protected_bytes(_embed_config_path(db_path))
    if not raw:
        return cfg
    try:
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            return cfg
        for k in cfg:
            if k in parsed and parsed[k] is not None:
                cfg[k] = parsed[k]
        cfg["config_version"] = CONFIG_VERSION
        cfg["dim"] = int(cfg["dim"] or 0)
        cfg["gpu_layers"] = int(cfg["gpu_layers"] if cfg["gpu_layers"] is not None else 99)
        cfg["timeout_s"] = max(0.1, min(float(cfg["timeout_s"] or 0.65), 10.0))
        if cfg["tier_mode"] not in ("tier0", "tier1a", "tier1b"):
            cfg["tier_mode"] = "tier0"
        return cfg
    except Exception:
        return cfg


def save_embed_config(db_path: Path, cfg: dict[str, Any]) -> None:
    cfg_copy = dict(cfg)
    cfg_copy["config_version"] = CONFIG_VERSION
    save_protected_bytes(_embed_config_path(db_path), json.dumps(cfg_copy, ensure_ascii=False, indent=2).encode("utf-8"))
