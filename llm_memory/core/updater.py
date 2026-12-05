"""Layer 1: Opt-out release update checker (GitHub Releases) with persisted state and a
low-overhead background scheduler.

Privacy: a check is a single anonymous GET to ``api.github.com/repos/<repo>/releases/latest``.
No memory content, token, or machine identifier is ever sent. Auto-check can be disabled in
Settings or with the ``SYNAPSEVAULT_DISABLE_UPDATE_CHECK=1`` environment variable.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Callable
import urllib.request

DEFAULT_REPO = "Krittof/SynapseVault"
DEFAULT_INTERVAL_H = 24
MIN_INTERVAL_H = 1
MAX_INTERVAL_H = 24 * 30
STARTUP_DELAY_S = 15.0
MAX_NOTES_CHARS = 6000
STATE_FILENAME = "update_state.json"
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_VER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+.]?([0-9A-Za-z.-]+))?$")

FetchJson = Callable[[str, float], dict[str, Any]]


def parse_version(raw: str) -> tuple[int, int, int, int, str] | None:
    """Parse 'v2.1.0' / '2.1.0-rc1' -> sortable tuple. Pre-releases sort below the final release."""
    m = _VER_RE.match(str(raw or "").strip())
    if not m:
        return None
    major, minor, patch, pre = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4) or ""
    return (major, minor, patch, 0 if pre else 1, pre)


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    return a > b


def normalize_tag(raw: str) -> str:
    v = str(raw or "").strip()
    return v[1:] if v[:1] in ("v", "V") else v


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _default_fetch_json(url: str, timeout_s: float) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SynapseVault-UpdateCheck", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - fixed https host
        raw = resp.read(2 * 1024 * 1024)
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Unexpected GitHub API response")
    return data


def env_disables_auto_check() -> bool:
    flag = os.environ.get("SYNAPSEVAULT_DISABLE_UPDATE_CHECK", "").strip().lower()
    return flag in ("1", "true", "yes", "on")


class UpdateManager:
    """Owns update config + last-check state (JSON file next to the SQLite vault)."""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        current_version: str,
        repo_root: str | Path | None = None,
        fetch_json: FetchJson | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.state_path = self.data_dir / STATE_FILENAME
        self.current_version = normalize_tag(current_version)
        self.repo_root = Path(repo_root) if repo_root else Path(__file__).resolve().parent.parent.parent
        self._fetch_json = fetch_json or _default_fetch_json
        self._lock = threading.RLock()
        self._apply_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = self._load()

    # ------------------------------------------------------------------ state
    def _defaults(self) -> dict[str, Any]:
        return {
            "auto_check": True,
            "interval_h": DEFAULT_INTERVAL_H,
            "repo": DEFAULT_REPO,
            "skipped_version": "",
            "last_checked_at": "",
            "last_checked_ts": 0.0,
            "last_error": "",
            "latest": {},
            "last_upgrade": {},
        }

    def _load(self) -> dict[str, Any]:
        st = self._defaults()
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in st:
                    if k in raw and raw[k] is not None:
                        st[k] = raw[k]
        except (OSError, ValueError):
            pass
        st["auto_check"] = bool(st["auto_check"])
        try:
            st["interval_h"] = max(MIN_INTERVAL_H, min(int(st["interval_h"]), MAX_INTERVAL_H))
        except (TypeError, ValueError):
            st["interval_h"] = DEFAULT_INTERVAL_H
        if not _REPO_RE.match(str(st["repo"] or "")):
            st["repo"] = DEFAULT_REPO
        if not isinstance(st["latest"], dict):
            st["latest"] = {}
        if not isinstance(st["last_upgrade"], dict):
            st["last_upgrade"] = {}
        return st

    def _save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def record_upgrade(self, info: dict[str, Any]) -> None:
        with self._lock:
            self._state["last_upgrade"] = dict(info)
            self._save()

    # ----------------------------------------------------------------- views
    def install_mode(self) -> str:
        from .update_apply import detect_install_mode

        return detect_install_mode(self.repo_root)

    def _available(self) -> bool:
        latest = self._state.get("latest") or {}
        return bool(latest.get("version")) and is_newer(str(latest["version"]), self.current_version)

    def summary(self) -> dict[str, Any]:
        """Cheap in-memory snapshot for /v1/status (no network)."""
        with self._lock:
            latest = self._state.get("latest") or {}
            available = self._available()
            skipped = str(self._state.get("skipped_version") or "")
            return {
                "current_version": self.current_version,
                "latest_version": str(latest.get("version") or ""),
                "available": available,
                "skipped": bool(available and skipped and skipped == str(latest.get("version") or "")),
                "release_url": str(latest.get("html_url") or ""),
                "auto_check": bool(self._state["auto_check"]),
            }

    def public_status(self) -> dict[str, Any]:
        with self._lock:
            out = self.summary()
            out.update(
                {
                    "interval_h": int(self._state["interval_h"]),
                    "repo": str(self._state["repo"]),
                    "skipped_version": str(self._state.get("skipped_version") or ""),
                    "last_checked_at": str(self._state.get("last_checked_at") or ""),
                    "last_error": str(self._state.get("last_error") or ""),
                    "latest": dict(self._state.get("latest") or {}),
                    "last_upgrade": dict(self._state.get("last_upgrade") or {}),
                    "install_mode": self.install_mode(),
                    "env_disabled": env_disables_auto_check(),
                }
            )
            return out

    # ---------------------------------------------------------------- config
    def update_config(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if "auto_check" in body:
                if type(body["auto_check"]) is not bool:
                    raise ValueError("auto_check must be a boolean")
                self._state["auto_check"] = body["auto_check"]
            if "interval_h" in body and body["interval_h"] is not None:
                self._state["interval_h"] = max(MIN_INTERVAL_H, min(int(body["interval_h"]), MAX_INTERVAL_H))
            if "skipped_version" in body:
                self._state["skipped_version"] = normalize_tag(str(body["skipped_version"] or ""))[:40]
            self._save()
        return self.public_status()

    # ----------------------------------------------------------------- check
    def check_now(self, *, timeout_s: float = 8.0) -> dict[str, Any]:
        url = f"https://api.github.com/repos/{self._state['repo']}/releases/latest"
        try:
            data = self._fetch_json(url, timeout_s)
            tag = str(data.get("tag_name") or "").strip()
            if not tag or parse_version(tag) is None:
                raise ValueError(f"Latest release has an unrecognized tag: {tag!r}")
            if data.get("draft") or data.get("prerelease"):
                raise ValueError("Latest release is a draft or pre-release; skipped")
            notes = str(data.get("body") or "")
            latest = {
                "version": normalize_tag(tag),
                "tag": tag,
                "name": str(data.get("name") or tag)[:200],
                "html_url": str(data.get("html_url") or ""),
                "published_at": str(data.get("published_at") or ""),
                "notes": notes[:MAX_NOTES_CHARS] + ("\n..." if len(notes) > MAX_NOTES_CHARS else ""),
            }
            with self._lock:
                self._state["latest"] = latest
                self._state["last_error"] = ""
        except Exception as exc:  # network errors must never break the daemon
            with self._lock:
                self._state["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
        with self._lock:
            self._state["last_checked_at"] = _now_iso()
            self._state["last_checked_ts"] = time.time()
            self._save()
        return self.public_status()

    def is_check_due(self) -> bool:
        with self._lock:
            if not self._state["auto_check"] or env_disables_auto_check():
                return False
            last = float(self._state.get("last_checked_ts") or 0.0)
            return (time.time() - last) >= int(self._state["interval_h"]) * 3600

    # ------------------------------------------------------------- scheduler
    def start_background(self, *, startup_delay_s: float = STARTUP_DELAY_S) -> bool:
        """Start the auto-check thread (checks on startup if due, then hourly due-checks)."""
        if env_disables_auto_check() or self._thread is not None:
            return False

        def _loop() -> None:
            if self._stop.wait(startup_delay_s):
                return
            while not self._stop.is_set():
                if self.is_check_due():
                    self.check_now()
                if self._stop.wait(3600.0):
                    return

        self._thread = threading.Thread(target=_loop, name="synapsevault-update-check", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    # ----------------------------------------------------------------- apply
    def apply(self, *, db_path: str | Path, dry_run: bool = True) -> dict[str, Any]:
        """Backup-first upgrade to the latest checked release (see update_apply)."""
        from .update_apply import apply_update

        with self._lock:
            latest = dict(self._state.get("latest") or {})
            repo = str(self._state["repo"])
        if not latest.get("version"):
            raise ValueError("No release information yet; run an update check first")
        if not is_newer(str(latest["version"]), self.current_version):
            raise ValueError(f"Already up to date (current {self.current_version}, latest {latest['version']})")
        if not self._apply_lock.acquire(blocking=False):
            raise PermissionError("An update is already in progress")
        try:
            res = apply_update(
                self.repo_root,
                repo=repo,
                tag=str(latest.get("tag") or f"v{latest['version']}"),
                target_version=str(latest["version"]),
                current_version=self.current_version,
                db_path=Path(db_path),
                work_dir=self.data_dir / "updates",
                dry_run=dry_run,
            )
            if not dry_run and res.get("applied"):
                self.record_upgrade(
                    {
                        "from_version": self.current_version,
                        "to_version": str(latest["version"]),
                        "mode": res.get("mode"),
                        "previous_commit": res.get("previous_commit", ""),
                        "db_backup_path": res.get("db_backup_path", ""),
                        "code_backup_path": res.get("code_backup_path", ""),
                        "at": _now_iso(),
                    }
                )
            return res
        finally:
            self._apply_lock.release()
