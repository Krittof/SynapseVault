"""Layer 1: Four-tier Scoped Token authentication, RBAC matrix & token-bound machine enforcement.

Implements `llm_memory.contracts.AuthProvider`.
Roles:
  - admin:       Full control across all scopes, machines, tokens, governance, forget, dsh host.
  - curator:     Read, capture, consolidate_pull/commit, relate/delete_relation, vectors_missing/upsert.
                 FORBIDDEN: forget (403!), direct add/correct/suppress/restore, dsh host, admin config.
  - contributor: Read (within allowed_scopes), capture (bound to token machine).
                 dsh host ONLY when allow_dsh_host=1.
  - reader:      Read-only (within allowed_scopes). FORBIDDEN: capture and all writes (403!).

Security invariants:
  - `scoped_tokens` stores ONLY SHA-256(token) hex — plaintext is never persisted in SQLite.
  - Non-admin tokens are bound to `tok.machine`: attempting to spoof a different `machine` returns 403.
  - Revoked tokens fail immediately with HTTP 401 (`token_revoked`).
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import secrets
from typing import Any, Iterable

from .db import utc_now
from .platform_paths import load_protected_text, save_protected_text
from .store import MemoryStore, TOKEN_ROLES, normalize_scope, validate_label
from .validators import env_scope_for_machine, scope_matches_patterns

READ_OPS = frozenset({
    "status", "search", "recall_packet", "list", "get", "revisions",
    "topics", "graph", "traces", "export", "modules",
})
_CLIENT_SLUG_RE = re.compile(r"^[a-z][a-z0-9_-]{1,47}$")
_RESERVED_CLIENT_NAMES = frozenset({"all", "custom", "default", "manual", "cli", "unknown", "mcp-offline"})
_ADMIN_ONLY_CLIENT_NAMES = frozenset({"admin", "local-admin"})
CAPTURE_OPS = frozenset({"capture"})
CURATOR_OPS = frozenset({
    "inbox_list", "consolidate_pull", "consolidate_commit",
    "relate", "delete_relation", "vectors_missing", "vectors_upsert",
})
ADMIN_DIRECT_WRITE_OPS = frozenset({
    "add", "correct", "suppress", "restore", "forget", "pin", "reclassify", "promote",
})
DSH_HOST_OPS = frozenset({
    "dsh_source_session", "dsh_source_event",
    "dsh_host_recall_query", "dsh_host_recall_validate",
})
DSH_BRIDGE_OPS = frozenset({"dsh_bridge_query"})
ADMIN_CONFIG_OPS = frozenset({
    "token_manage", "governance_manage", "pause_manage",
    "embedding_config", "persona_manage", "persona_observer_manage",
    "backup_manage", "module_manage", "batch_manage", "update_manage",
})


class AuthError(PermissionError):
    """Authentication (401) or Authorization (403) failure."""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.error_code = error_code


@dataclass(frozen=True)
class TokenRecord:
    token_id: str
    role: str
    client_name: str
    machine: str
    allowed_scopes: tuple[str, ...]
    allow_dsh_host: bool
    note: str
    created_at: str
    last_used_at: str | None
    revoked_at: str | None

    def scope_allowed(self, scope: str | None) -> bool:
        if scope is None:
            return "*" in self.allowed_scopes
        bm = None if self.role == "admin" else self.machine
        return scope_matches_patterns(scope, self.allowed_scopes, bound_machine=bm)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "token_id": self.token_id,
            "role": self.role,
            "client_name": self.client_name,
            "machine": self.machine,
            "allowed_scopes": list(self.allowed_scopes),
            "allow_dsh_host": self.allow_dsh_host,
            "note": self.note,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "revoked_at": self.revoked_at,
            "active": self.revoked_at is None,
        }


def hash_token(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def _parse_allowed_scopes(raw: Any) -> list[str]:
    if raw is None:
        return ["*"]
    if isinstance(raw, str):
        raw = [s.strip() for s in raw.split(",") if s.strip()]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError("allowed_scopes must be a non-empty list of strings")
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip() or "\x00" in item:
            raise ValueError("invalid scope in allowed_scopes")
        val = item.strip()
        if val != "*" and not (val.endswith(":*") and len(val) > 2):
            val = normalize_scope(val)
        if val not in out:
            out.append(val)
    return out


class TokenManager:
    """Issues, authenticates, authorizes, lists, and revokes Scoped Tokens."""

    def __init__(self, store: MemoryStore) -> None:
        self.store = store
        self.db = store.db

    def issue_token(
        self,
        *,
        role: str,
        client_name: str,
        machine: str = "local",
        allowed_scopes: Iterable[str] | None = None,
        allow_dsh_host: bool = False,
        note: str = "",
        plaintext_override: str | None = None,
    ) -> dict[str, Any]:
        if role not in TOKEN_ROLES:
            raise ValueError(f"role must be one of {TOKEN_ROLES}")
        client = validate_label(client_name, "client_name").strip().lower()
        if not _CLIENT_SLUG_RE.fullmatch(client):
            raise ValueError("client_name must match ^[a-z][a-z0-9_-]{1,47}$ (lowercase ASCII slug)")
        if client in _RESERVED_CLIENT_NAMES or (role != "admin" and client in _ADMIN_ONLY_CLIENT_NAMES):
            raise ValueError(f"client_name '{client}' is reserved")
        mach = validate_label(machine, "machine")
        if allowed_scopes is None:
            scopes = ["*"]
        elif isinstance(allowed_scopes, str):
            scopes = _parse_allowed_scopes(allowed_scopes)
        else:
            try:
                scopes = _parse_allowed_scopes(list(allowed_scopes))
            except TypeError as exc:
                raise ValueError("allowed_scopes must be a list of scope strings") from exc
        note_clean = validate_label(note, "note", allow_empty=True, max_len=256)
        if type(allow_dsh_host) is not bool:
            raise ValueError("allow_dsh_host must be a boolean")
        if role == "admin":
            allow_dsh_host = True

        # Format `lm2_<urlsafe>` is 47 chars and satisfies ^[A-Za-z0-9_-]{32,128}$ (dsh adapter compatible).
        plaintext = plaintext_override.strip() if plaintext_override else f"lm2_{secrets.token_urlsafe(32)}"
        if not (32 <= len(plaintext) <= 128):
            raise ValueError("token length must be 32..128")
        tok_id = f"tok_{secrets.token_hex(6)}"
        tok_hash = hash_token(plaintext)
        now = utc_now()

        with self.db.write() as conn:
            conn.execute(
                """
                INSERT INTO scoped_tokens(
                    token_id, token_hash, role, client_name, machine,
                    allowed_scopes, allow_dsh_host, note, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tok_id, tok_hash, role, client, mach,
                    json.dumps(scopes, ensure_ascii=False, separators=(",", ":")),
                    1 if allow_dsh_host else 0, note_clean, now,
                ),
            )
            row = conn.execute("SELECT * FROM scoped_tokens WHERE token_id=?", (tok_id,)).fetchone()
        out = self._row_to_record(row).to_public_dict()
        out["token"] = plaintext
        return out

    @staticmethod
    def _row_to_record(row: Any) -> TokenRecord:
        try:
            scopes = json.loads(row["allowed_scopes"] or '["*"]')
            if not isinstance(scopes, list):
                scopes = ["*"]
        except json.JSONDecodeError:
            scopes = ["*"]
        return TokenRecord(
            token_id=str(row["token_id"]),
            role=str(row["role"]),
            client_name=str(row["client_name"]),
            machine=str(row["machine"]),
            allowed_scopes=tuple(str(s) for s in scopes),
            allow_dsh_host=bool(row["allow_dsh_host"]),
            note=str(row["note"] or ""),
            created_at=str(row["created_at"]),
            last_used_at=row["last_used_at"],
            revoked_at=row["revoked_at"],
        )

    def authenticate(self, credential: str | None) -> TokenRecord:
        if not isinstance(credential, str) or not credential.strip():
            raise AuthError(401, "unauthorized", "Missing or invalid bearer token")
        tok_hash = hash_token(credential.strip())
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM scoped_tokens WHERE token_hash=?", (tok_hash,)).fetchone()
        if row is None:
            raise AuthError(401, "unauthorized", "Invalid bearer token")
        rec = self._row_to_record(row)
        if rec.revoked_at is not None:
            raise AuthError(401, "token_revoked", "Bearer token has been revoked")
        try:
            with self.db.write() as conn:
                conn.execute("UPDATE scoped_tokens SET last_used_at=? WHERE token_id=?", (utc_now(), rec.token_id))
        except Exception:
            pass
        return rec

    def authorize(
        self,
        principal: TokenRecord,
        operation: str,
        *,
        scope: str | None = None,
        machine: str | None = None,
    ) -> None:
        """Enforce 4-tier RBAC, scope isolation, and token-bound machine identity."""
        role = principal.role
        if role == "admin":
            return

        if scope is not None:
            if not principal.scope_allowed(scope):
                raise AuthError(
                    403,
                    "scope_forbidden",
                    f"Token '{principal.token_id}' is not permitted to access scope '{normalize_scope(scope)}'",
                )
            norm_sc = normalize_scope(scope)
            if norm_sc.startswith("env:") and norm_sc != env_scope_for_machine(principal.machine):
                raise AuthError(
                    403,
                    "machine_mismatch",
                    f"Token '{principal.token_id}' is bound to '{env_scope_for_machine(principal.machine)}', cannot access '{norm_sc}'",
                )

        # Enforce token-bound machine identity on write/capture operations
        if machine is not None and machine.strip():
            req_m = machine.strip()
            if operation in (CAPTURE_OPS | CURATOR_OPS) and req_m != principal.machine:
                raise AuthError(
                    403,
                    "machine_mismatch",
                    f"Token '{principal.token_id}' is bound to machine '{principal.machine}', cannot write as '{req_m}'",
                )

        if operation in READ_OPS or operation in DSH_BRIDGE_OPS:
            return
        if operation in CAPTURE_OPS:
            if role in ("curator", "contributor"):
                return
            raise AuthError(403, "forbidden", f"Role '{role}' cannot perform '{operation}'")
        if operation in DSH_HOST_OPS:
            if role == "contributor" and principal.allow_dsh_host:
                return
            raise AuthError(403, "forbidden", f"Token '{principal.token_id}' is not authorized for dsh host bridge")
        if operation in CURATOR_OPS:
            if role == "curator":
                return
            raise AuthError(403, "forbidden", f"Role '{role}' cannot perform '{operation}'")
        if operation in ADMIN_DIRECT_WRITE_OPS:
            raise AuthError(403, "forbidden", f"Role '{role}' is forbidden from '{operation}' (requires admin)")
        if operation in ADMIN_CONFIG_OPS:
            raise AuthError(403, "forbidden", f"Role '{role}' is forbidden from administrative operation '{operation}'")
        raise AuthError(403, "forbidden", f"Unknown or forbidden operation '{operation}'")

    def list_tokens(self, *, include_revoked: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM scoped_tokens ORDER BY created_at DESC"
        if not include_revoked:
            sql = "SELECT * FROM scoped_tokens WHERE revoked_at IS NULL ORDER BY created_at DESC"
        with self.db.read() as conn:
            rows = conn.execute(sql).fetchall()
        return [self._row_to_record(r).to_public_dict() for r in rows]

    def revoke_token(self, token_id: str) -> dict[str, Any]:
        tid = validate_label(token_id, "token_id")
        now = utc_now()
        with self.db.write() as conn:
            row = conn.execute("SELECT * FROM scoped_tokens WHERE token_id=?", (tid,)).fetchone()
            if row is None:
                raise KeyError(f"Token '{tid}' not found")
            if row["revoked_at"] is None:
                conn.execute("UPDATE scoped_tokens SET revoked_at=? WHERE token_id=?", (now, tid))
            updated = conn.execute("SELECT * FROM scoped_tokens WHERE token_id=?", (tid,)).fetchone()
        return self._row_to_record(updated).to_public_dict()

    def ensure_bootstrap_admin_token(self, token_path: str | Path) -> tuple[str, dict[str, Any]]:
        path = Path(token_path).expanduser().resolve()
        existing = load_protected_text(path)
        if existing and len(existing) >= 32:
            try:
                rec = self.authenticate(existing)
                if rec.role == "admin":
                    return existing, rec.to_public_dict()
            except AuthError:
                pass
            with self.db.read() as conn:
                has_admin = conn.execute(
                    "SELECT 1 FROM scoped_tokens WHERE role='admin' AND revoked_at IS NULL LIMIT 1"
                ).fetchone()
            if has_admin is None:
                issued = self.issue_token(
                    role="admin",
                    client_name="local-admin",
                    machine="local",
                    allowed_scopes=["*"],
                    allow_dsh_host=True,
                    note="Bootstrap local admin token",
                    plaintext_override=existing,
                )
                return existing, {k: v for k, v in issued.items() if k != "token"}

        issued = self.issue_token(
            role="admin",
            client_name="local-admin",
            machine="local",
            allowed_scopes=["*"],
            allow_dsh_host=True,
            note="Bootstrap local admin token",
        )
        plaintext = issued.pop("token")
        save_protected_text(path, plaintext)
        return plaintext, issued


def authenticate_direct_client(
    store: MemoryStore,
    token: str | None,
) -> tuple[TokenRecord, str | None]:
    """Authenticate an offline Direct-DB caller and enforce Agent Mount Manager state.

    Returns `(token_record, bound_machine)` where `bound_machine` is `None` for admins.
    """
    from .governance import is_record_included, load_governance

    tok = TokenManager(store).authenticate(token)
    if tok.role != "admin":
        if not is_record_included(
            load_governance(store),
            source_client=tok.client_name,
            machine=tok.machine,
        ):
            raise AuthError(
                403,
                "client_unmounted",
                f"Agent '{tok.client_name}' is currently unmounted. Re-enable it in the Agent Mount Manager.",
            )
    bound_machine = None if tok.role == "admin" else tok.machine
    return tok, bound_machine
