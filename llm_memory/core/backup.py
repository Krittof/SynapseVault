"""Cross-platform encrypted & authenticated backup for DSHMemory v2 (pure stdlib).

Supports:
- Hot consistent SQLite WAL snapshot via `sqlite3.Connection.backup()`
- Two authenticated protection modes (zero third-party deps):
  1. `dpapi`: Windows current-user DPAPI authenticated framing (manifest-bound, v1-compatible design)
  2. `passphrase`: Portable cross-platform PBKDF2-HMAC-SHA256 + SHA-256 CTR stream + HMAC-SHA256
     Encrypt-then-MAC (works identically on Windows, Linux, and macOS)
- Strict `verify_backup` and atomic `restore_backup` with `PRAGMA quick_check`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import struct
import tempfile
from typing import Any

from .db import SCHEMA_VERSION, utc_now
from .platform_paths import _dpapi_crypt
from .store import MemoryStore

MAGIC_DPAPI = b"LLMMEM-BAK-DPAPI\x00\x02"
MAGIC_PASS = b"LLMMEM-BAK-PASS!\x00\x02"
PBKDF2_ITERS = 200_000
MAX_DB_BYTES = 256 * 1024 * 1024
MAX_MANIFEST_BYTES = 65_536


class BackupError(RuntimeError):
    """Raised on backup creation, authentication, decryption, or restore failure."""


def _keystream_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    """Deterministic SHA-256 counter-mode XOR stream (pure stdlib)."""
    out = bytearray(len(data))
    total = len(data)
    counter = 0
    offset = 0
    while offset < total:
        block = hashlib.sha256(enc_key + nonce + struct.pack(">Q", counter)).digest()
        n = min(32, total - offset)
        for i in range(n):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += n
        counter += 1
    return bytes(out)


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    if not isinstance(passphrase, str) or len(passphrase) < 8:
        raise ValueError("passphrase must be at least 8 characters")
    material = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, PBKDF2_ITERS, dklen=64)
    return material[:32], material[32:]


def _snapshot_sqlite_bytes(db_path: Path) -> bytes:
    """Take a hot consistent SQLite backup snapshot into bytes without blocking readers."""
    if not db_path.is_file():
        raise BackupError(f"Database file not found: {db_path}")
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="llmmem-snap-", suffix=".sqlite3")
        os.close(fd)
        tmp_path = Path(tmp_name)
        src = sqlite3.connect(str(db_path), timeout=10.0)
        dst = sqlite3.connect(str(tmp_path), timeout=10.0)
        try:
            src.backup(dst)
            check = dst.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                raise BackupError("SQLite snapshot failed PRAGMA quick_check")
        finally:
            dst.close()
            src.close()
        raw = tmp_path.read_bytes()
        if not (1 <= len(raw) <= MAX_DB_BYTES):
            raise BackupError("Database snapshot size out of bounds")
        return raw
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def create_backup(
    store: MemoryStore,
    output_path: str | Path,
    *,
    mode: str | None = None,
    passphrase: str | None = None,
) -> dict[str, Any]:
    """Create an encrypted, manifest-authenticated backup package (.llmmem.bak)."""
    chosen_mode = mode or ("passphrase" if passphrase else ("dpapi" if os.name == "nt" else "passphrase"))
    if chosen_mode not in ("dpapi", "passphrase"):
        raise ValueError("mode must be 'dpapi' or 'passphrase'")
    if chosen_mode == "dpapi" and os.name != "nt":
        raise BackupError("DPAPI backup mode is only available on Windows; use mode='passphrase'")
    if chosen_mode == "passphrase" and not passphrase:
        raise ValueError("passphrase is required for mode='passphrase'")

    db_bytes = _snapshot_sqlite_bytes(store.db_path)
    meta = store.meta()
    manifest = {
        "format": "llm-memory-backup-v2",
        "mode": chosen_mode,
        "schema_version": meta.get("schema_version", SCHEMA_VERSION),
        "library_uuid": meta.get("library_uuid", ""),
        "global_revision": meta.get("global_revision", 0),
        "counts": meta.get("counts", {}),
        "db_bytes": len(db_bytes),
        "db_sha256": hashlib.sha256(db_bytes).hexdigest(),
        "created_at": utc_now(),
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(manifest_bytes) > MAX_MANIFEST_BYTES:
        raise BackupError("Backup manifest exceeds limit")

    if chosen_mode == "dpapi":
        inner = MAGIC_DPAPI + struct.pack(">I", len(manifest_bytes)) + manifest_bytes + db_bytes
        protected = _dpapi_crypt(inner, decrypt=False)
        package = MAGIC_DPAPI + struct.pack(">I", len(manifest_bytes)) + manifest_bytes + protected
    else:
        assert passphrase is not None
        salt = secrets.token_bytes(16)
        nonce = secrets.token_bytes(16)
        enc_key, mac_key = _derive_keys(passphrase, salt)
        ciphertext = _keystream_xor(db_bytes, enc_key, nonce)
        header = MAGIC_PASS + salt + nonce + struct.pack(">I", len(manifest_bytes)) + manifest_bytes
        tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
        package = header + ciphertext + tag

    out_path = Path(output_path).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(out_path.name + ".tmp")
    tmp_path.write_bytes(package)
    if os.name != "nt":
        os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, out_path)
    return {
        "backup_path": str(out_path),
        "package_bytes": len(package),
        "manifest": manifest,
    }


def _unpack_backup(backup_path: str | Path, *, passphrase: str | None = None) -> tuple[dict[str, Any], bytes]:
    path = Path(backup_path).expanduser().resolve()
    if not path.is_file():
        raise BackupError(f"Backup file not found: {path}")
    raw = path.read_bytes()
    if raw.startswith(MAGIC_DPAPI):
        if os.name != "nt":
            raise BackupError("DPAPI backup can only be opened on Windows")
        off = len(MAGIC_DPAPI)
        if len(raw) < off + 4:
            raise BackupError("Truncated DPAPI backup")
        m_len = struct.unpack(">I", raw[off : off + 4])[0]
        if not (1 <= m_len <= MAX_MANIFEST_BYTES) or len(raw) <= off + 4 + m_len:
            raise BackupError("Corrupted DPAPI backup manifest")
        manifest_bytes = raw[off + 4 : off + 4 + m_len]
        encrypted = raw[off + 4 + m_len :]
        try:
            inner = _dpapi_crypt(encrypted, decrypt=True)
        except Exception:
            raise BackupError("DPAPI authentication or decryption failed") from None
        if not inner.startswith(MAGIC_DPAPI) or len(inner) < off + 4:
            raise BackupError("DPAPI inner header mismatch")
        inner_m_len = struct.unpack(">I", inner[off : off + 4])[0]
        if inner_m_len != m_len or not hmac.compare_digest(inner[off + 4 : off + 4 + inner_m_len], manifest_bytes):
            raise BackupError("DPAPI manifest authentication failed")
        db_bytes = inner[off + 4 + inner_m_len :]
    elif raw.startswith(MAGIC_PASS):
        if not passphrase:
            raise BackupError("Passphrase required to open passphrase-encrypted backup")
        off = len(MAGIC_PASS)
        if len(raw) < off + 16 + 16 + 4 + 32:
            raise BackupError("Truncated passphrase backup")
        salt = raw[off : off + 16]
        nonce = raw[off + 16 : off + 32]
        m_len = struct.unpack(">I", raw[off + 32 : off + 36])[0]
        if not (1 <= m_len <= MAX_MANIFEST_BYTES):
            raise BackupError("Invalid manifest length")
        header_end = off + 36 + m_len
        if len(raw) <= header_end + 32:
            raise BackupError("Truncated backup payload")
        header = raw[:header_end]
        manifest_bytes = raw[off + 36 : header_end]
        ciphertext = raw[header_end:-32]
        tag = raw[-32:]
        enc_key, mac_key = _derive_keys(passphrase, salt)
        expected_tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected_tag):
            raise BackupError("Backup HMAC verification failed (wrong passphrase or tampered file)")
        db_bytes = _keystream_xor(ciphertext, enc_key, nonce)
    else:
        raise BackupError("Unrecognized backup format")

    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except Exception:
        raise BackupError("Corrupted backup manifest JSON") from None
    if hashlib.sha256(db_bytes).hexdigest() != manifest.get("db_sha256"):
        raise BackupError("Database SHA-256 mismatch inside backup")
    return manifest, db_bytes


def verify_backup(backup_path: str | Path, *, passphrase: str | None = None) -> dict[str, Any]:
    """Authenticate, decrypt into temp file, and verify SQLite integrity (`PRAGMA quick_check`)."""
    manifest, db_bytes = _unpack_backup(backup_path, passphrase=passphrase)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix="llmmem-verify-", suffix=".sqlite3")
        os.close(fd)
        tmp_path = Path(tmp_name)
        tmp_path.write_bytes(db_bytes)
        conn = sqlite3.connect(str(tmp_path), timeout=5.0)
        try:
            qc = conn.execute("PRAGMA quick_check").fetchone()
            if not qc or qc[0] != "ok":
                raise BackupError("Restored SQLite failed PRAGMA quick_check")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            required = {"library_meta", "memories", "memory_revisions", "memory_tombstones"}
            if not required.issubset(tables):
                raise BackupError("Backup SQLite missing core v2 tables")
        finally:
            conn.close()
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return {"valid": True, "manifest": manifest}


def restore_backup(
    backup_path: str | Path,
    target_db_path: str | Path,
    *,
    passphrase: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Verify and restore an encrypted backup to `target_db_path` atomically."""
    target = Path(target_db_path).expanduser().resolve()
    if target.exists() and not overwrite:
        raise BackupError(f"Target database already exists (pass overwrite=True to replace): {target}")
    manifest, db_bytes = _unpack_backup(backup_path, passphrase=passphrase)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=target.name + ".restore-", suffix=".sqlite3")
        os.close(fd)
        tmp_path = Path(tmp_name)
        tmp_path.write_bytes(db_bytes)
        conn = sqlite3.connect(str(tmp_path), timeout=5.0)
        try:
            qc = conn.execute("PRAGMA quick_check").fetchone()
            if not qc or qc[0] != "ok":
                raise BackupError("Backup failed SQLite integrity check")
        finally:
            conn.close()
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return {"restored": True, "target_db": str(target), "manifest": manifest}
