"""Layer 2: Shared constants and strict payload validators for the frozen DSH v1.0 compat bridge."""

from __future__ import annotations

import re
from typing import Any

MAX_SEQ = 2**53 - 1
MAX_SESSIONS = 128
MAX_PENDING_NONCES = 128
NONCE_TTL_SECONDS = 15.0
HOST_RECALL_DEADLINE_MS = 500.0  # Strict P99 <= 750ms even on loaded CI runners under fault injection
MENTION_POLICY_VERSION = "mention-policy-v1"
ALLOWED_FACT_KINDS = frozenset({"user_profile", "episode", "transient"})
MOUNT_ID_RE = re.compile(r"^[0-9a-f]{32}$")


def valid_label(value: Any) -> bool:
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def valid_seq(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_SEQ


def empty_recall_result(*, nonce: str | None = None, reason: str | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "candidates": [],
        "persona": {"version": None, "content": "", "blocked_terms": []},
        "nonce": nonce,
        "mention_policy": {"version": MENTION_POLICY_VERSION, "proactive": False},
    }
    if reason is not None:
        res["reason"] = reason
    return res


def parse_validate_payload(body: dict[str, Any]) -> tuple[bool, int | None, list[dict[str, Any]], bool]:
    """Validate `/api/host-recall/validate` body; returns `(has_persona, persona_version, ids_in, new_shape)`."""
    legacy = {"session_id", "nonce", "ids"}
    extended = legacy | {"persona_version"}
    if (
        not isinstance(body, dict)
        or set(body) not in (legacy, extended)
        or not valid_label(body["session_id"])
        or not isinstance(body["nonce"], str)
        or not (32 <= len(body["nonce"]) <= 128)
        or not isinstance(body["ids"], list)
    ):
        raise ValueError("invalid recall validation")
    has_persona = "persona_version" in body
    persona_version = body.get("persona_version") if has_persona else None
    if has_persona and persona_version is not None and (type(persona_version) is not int or persona_version < 1):
        raise ValueError("invalid recall validation")

    ids_in = body["ids"]
    if len(ids_in) > 5 or ((not has_persona or persona_version is None) and len(ids_in) < 1):
        raise ValueError("invalid recall validation")

    new_shape: bool | None = None
    seen_pairs: set[tuple[int, int]] = set()
    for item in ids_in:
        if not isinstance(item, dict):
            raise ValueError("invalid recall validation")
        keys = set(item)
        if keys == {"id", "version"}:
            item_shape = False
        elif keys == {"id", "version", "mention"}:
            item_shape = True
        else:
            raise ValueError("invalid recall validation")
        if new_shape is None:
            new_shape = item_shape
        elif new_shape != item_shape:
            raise ValueError("invalid recall validation")
        if any(type(item[k]) is not int or item[k] < 1 for k in ("id", "version")):
            raise ValueError("invalid recall validation")
        if item_shape and item["mention"] not in ("on_topic", "may_volunteer"):
            raise ValueError("invalid recall validation")
        pair = (item["id"], item["version"])
        if pair in seen_pairs:
            raise ValueError("invalid recall validation")
        seen_pairs.add(pair)
    return has_persona, persona_version, ids_in, bool(new_shape)
