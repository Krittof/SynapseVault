"""Layer 1: Backup-first, fail-closed self-upgrade for SynapseVault installs.

Supported install modes:
  * ``git``     - a git checkout: ``git fetch --tags`` + fast-forward-only merge to the release tag.
                  Refuses when tracked files are modified or the local branch has diverged.
  * ``archive`` - a plain source folder: download the GitHub release zipball, validate every entry
                  (no absolute paths / ``..``), back up every file it overwrites, then replace files.
  * ``unsupported`` - e.g. a pip-installed wheel; the UI shows manual instructions instead.

Every applied upgrade first snapshots the SQLite vault with the sqlite3 backup API, and after
switching code it imports the new package in a child interpreter. If that verification fails the
code is rolled back automatically (``git reset --keep`` or restoring the code backup zip).
"""

from __future__ import annotations

import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from typing import Any, Callable
import urllib.request
import zipfile

MAX_ARCHIVE_BYTES = 80 * 1024 * 1024
_VERSION_LINE = re.compile(r"""^__version__\s*=\s*["']([^"']+)["']""", re.M)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
_SKIP_TOP = {".git", ".github"}

Downloader = Callable[[str], bytes]

_VERIFY_SCRIPT = (
    "import importlib, pathlib, sys\n"
    "root = pathlib.Path(sys.argv[1]).resolve()\n"
    "sys.path.insert(0, str(root))\n"
    "import llm_memory\n"
    "for m in ('llm_memory.server.daemon', 'llm_memory.clients.cli'):\n"
    "    if (root / (m.replace('.', '/') + '.py')).is_file():\n"
    "        importlib.import_module(m)\n"
    "print(llm_memory.__version__)\n"
)


class UpdateBlockedError(ValueError):
    """Pre-check failed; nothing was changed."""


def read_version_text(text: str) -> str:
    m = _VERSION_LINE.search(text or "")
    return m.group(1).strip() if m else ""


def detect_install_mode(repo_root: Path) -> str:
    root = Path(repo_root)
    if not (root / "llm_memory" / "__init__.py").is_file():
        return "unsupported"
    if (root / ".git").exists() and shutil.which("git"):
        return "git"
    if any(p in ("site-packages", "dist-packages") for p in root.parts) or not (root / "pyproject.toml").is_file():
        return "unsupported"
    return "archive"


def _run(cmd: list[str], cwd: Path, *, timeout: float = 120.0, check: bool = True) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    proc = subprocess.run(
        cmd, cwd=str(cwd), env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout, creationflags=_NO_WINDOW,
    )
    if check and proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(f"`{' '.join(cmd[:3])}` failed: {msg[-1] if msg else proc.returncode}")
    return proc


def backup_database(db_path: Path, current: str, target: str) -> str:
    """Consistent online snapshot of the vault (sqlite3 backup API) next to the DB."""
    db_path = Path(db_path)
    if not db_path.is_file():
        return ""
    out_dir = db_path.parent / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"pre-update-{current}-to-{target}-{int(time.time())}.sqlite3"
    src = sqlite3.connect(str(db_path))
    try:
        dst = sqlite3.connect(str(out))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return str(out)


def verify_code(repo_root: Path, expected_version: str) -> str:
    proc = subprocess.run(
        [sys.executable, "-I", "-c", _VERIFY_SCRIPT, str(repo_root)],
        cwd=str(repo_root), capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=90, creationflags=_NO_WINDOW,
    )
    got = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise RuntimeError(f"New version failed to import: {tail[0]}")
    if got[0].strip() != expected_version:
        raise RuntimeError(f"Version mismatch after update: expected {expected_version}, got {got[0]!r}")
    return got[0].strip()


# ---------------------------------------------------------------------- git mode
def _git_precheck(root: Path, git: str, tag: str, target: str) -> dict[str, Any]:
    dirty = _run([git, "status", "--porcelain", "--untracked-files=no"], root).stdout.strip()
    if dirty:
        files = [ln[3:] for ln in dirty.splitlines()][:12]
        raise UpdateBlockedError("Local tracked files are modified; commit or stash them first: " + ", ".join(files))
    head = _run([git, "rev-parse", "HEAD"], root).stdout.strip()
    up = _run([git, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], root, check=False)
    remote = up.stdout.strip().split("/", 1)[0] if up.returncode == 0 and "/" in up.stdout else "origin"
    if _run([git, "remote", "get-url", remote], root, check=False).returncode != 0:
        raise UpdateBlockedError(f"Git remote '{remote}' is not configured")
    _run([git, "fetch", "--quiet", "--tags", remote], root, timeout=180)
    rev = _run([git, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}"], root, check=False)
    if rev.returncode != 0 or not rev.stdout.strip():
        raise UpdateBlockedError(f"Release tag {tag} was not found on remote '{remote}'")
    tag_commit = rev.stdout.strip()
    if tag_commit == head:
        raise UpdateBlockedError(f"Checkout is already at {tag}")
    if _run([git, "merge-base", "--is-ancestor", "HEAD", tag_commit], root, check=False).returncode != 0:
        raise UpdateBlockedError(f"Local branch has diverged from {tag}; a fast-forward update is not possible")
    tag_ver = read_version_text(_run([git, "show", f"{tag_commit}:llm_memory/__init__.py"], root).stdout)
    if tag_ver != target:
        raise UpdateBlockedError(f"Tag {tag} declares version {tag_ver!r}, expected {target}")
    return {"previous_commit": head, "tag_commit": tag_commit, "remote": remote}


def _apply_git(root: Path, tag: str, target: str, current: str, db_path: Path, dry_run: bool) -> dict[str, Any]:
    git = shutil.which("git") or "git"
    info = _git_precheck(root, git, tag, target)
    plan = [
        "Snapshot the SQLite vault (sqlite3 backup API)",
        f"git merge --ff-only {tag} ({info['previous_commit'][:7]} -> {info['tag_commit'][:7]})",
        "Import-check the new code in a child interpreter (auto rollback on failure)",
        "Restart the daemon",
    ]
    out: dict[str, Any] = {"mode": "git", "dry_run": dry_run, "applied": False, "plan": plan, **info}
    if dry_run:
        return out
    out["db_backup_path"] = backup_database(db_path, current, target)
    _run([git, "merge", "--ff-only", "--quiet", info["tag_commit"]], root)
    try:
        verify_code(root, target)
    except Exception:
        _run([git, "reset", "--keep", info["previous_commit"]], root, check=False)
        raise
    out["applied"] = True
    return out


# ------------------------------------------------------------------ archive mode
def _default_download(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "SynapseVault-Updater"})
    with urllib.request.urlopen(req, timeout=120) as resp:  # noqa: S310 - fixed https host
        data = resp.read(MAX_ARCHIVE_BYTES + 1)
    if len(data) > MAX_ARCHIVE_BYTES:
        raise UpdateBlockedError("Release archive exceeds the size limit")
    return data


def safe_archive_members(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """Map repo-relative POSIX path -> ZipInfo, stripping GitHub's top folder. Rejects unsafe entries."""
    out: dict[str, zipfile.ZipInfo] = {}
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if info.is_dir() or not name.strip("/"):
            continue
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
            raise UpdateBlockedError(f"Unsafe path in release archive: {info.filename!r}")
        rel_parts = parts[1:]
        if not rel_parts or rel_parts[0] in _SKIP_TOP:
            continue
        if ((info.external_attr >> 16) & 0o170000) == 0o120000:
            raise UpdateBlockedError(f"Symlink entries are not allowed: {info.filename!r}")
        out["/".join(rel_parts)] = info
    return out


def _restore_code_backup(root: Path, backup_zip: Path) -> None:
    with zipfile.ZipFile(backup_zip) as bz:
        manifest = json.loads(bz.read("__synapsevault_manifest__.json").decode("utf-8"))
        for rel in manifest.get("overwritten", []):
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(bz.read(f"files/{rel}"))
        for rel in manifest.get("added", []):
            try:
                (root / rel).unlink()
            except OSError:
                pass


def _apply_archive(
    root: Path, repo: str, tag: str, target: str, current: str, db_path: Path,
    work_dir: Path, dry_run: bool, downloader: Downloader | None,
) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{repo}/zipball/{tag}"
    if not os.access(root / "llm_memory", os.W_OK):
        raise UpdateBlockedError(f"Install folder is not writable: {root}")
    plan = [
        f"Download release archive {tag} from GitHub",
        "Validate archive entries and declared version",
        "Snapshot the SQLite vault and back up every file that will be overwritten",
        "Replace program files, then import-check (auto restore on failure)",
        "Restart the daemon",
    ]
    out: dict[str, Any] = {"mode": "archive", "dry_run": dry_run, "applied": False, "plan": plan, "archive_url": url}
    if dry_run:
        return out
    data = (downloader or _default_download)(url)
    zf = zipfile.ZipFile(io.BytesIO(data))
    members = safe_archive_members(zf)
    init = members.get("llm_memory/__init__.py")
    if init is None:
        raise UpdateBlockedError("Release archive does not contain llm_memory/__init__.py")
    got = read_version_text(zf.read(init).decode("utf-8", errors="replace"))
    if got != target:
        raise UpdateBlockedError(f"Archive declares version {got!r}, expected {target}")

    out["db_backup_path"] = backup_database(db_path, current, target)
    work_dir.mkdir(parents=True, exist_ok=True)
    backup_zip = work_dir / f"code-backup-{current}-{int(time.time())}.zip"
    overwritten = [rel for rel in members if (root / rel).is_file()]
    added = [rel for rel in members if rel not in set(overwritten)]
    with zipfile.ZipFile(backup_zip, "w", zipfile.ZIP_DEFLATED) as bz:
        bz.writestr("__synapsevault_manifest__.json", json.dumps({"from": current, "to": target, "overwritten": overwritten, "added": added}))
        for rel in overwritten:
            bz.write(root / rel, f"files/{rel}")
    out["code_backup_path"] = str(backup_zip)
    try:
        for rel, info in members.items():
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".svupd.tmp")
            tmp.write_bytes(zf.read(info))
            os.replace(tmp, dest)
        verify_code(root, target)
    except Exception:
        _restore_code_backup(root, backup_zip)
        raise
    out["applied"] = True
    out["files_written"] = len(members)
    return out


def apply_update(
    repo_root: Path,
    *,
    repo: str,
    tag: str,
    target_version: str,
    current_version: str,
    db_path: Path,
    work_dir: Path,
    dry_run: bool = True,
    downloader: Downloader | None = None,
) -> dict[str, Any]:
    root = Path(repo_root).resolve()
    mode = detect_install_mode(root)
    if mode == "git":
        return _apply_git(root, tag, target_version, current_version, Path(db_path), dry_run)
    if mode == "archive":
        return _apply_archive(root, repo, tag, target_version, current_version, Path(db_path), Path(work_dir), dry_run, downloader)
    raise UpdateBlockedError(
        "This install cannot self-update (e.g. pip-installed). Upgrade manually from the GitHub release page."
    )
