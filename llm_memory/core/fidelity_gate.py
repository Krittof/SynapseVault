"""Layer 1: Post-Expansion Fidelity & Abstention Gate (Blueprint §5.3, §6).

Evaluates ONLY the actual post-expansion, post-reauthorization rendered evidence bytes
before returning an answer. Extracts protected literals (balanced quoted phrases,
CLI flags, filesystem paths, technical identifiers, version strings, ISO dates,
numeric thresholds with units, hex/error codes) and enforces token-boundary matching.
"""

from __future__ import annotations

import re
import time
from typing import Any, Iterable

from .lexical import extract_identifiers, normalize_text, tokenize
from .lexical_norm import (
    extract_all_subject_anchors,
    extract_dialogue_speaker,
    extract_query_anchors,
    filter_query_tokens,
    stem_token,
)

ABSTENTION_TYPES = frozenset({
    "wrong_subject",
    "ambiguous_subject",
    "missing_evidence",
    "unresolved_conflict",
    "deadline",
})

_BALANCED_QUOTE_RES = (
    re.compile(r'"([^"\n]{2,120})"'),
    re.compile(r"`([^`\n]{2,120})`"),
    re.compile(r"(?<![A-Za-z0-9_])'([^'\n]{2,120})'(?![A-Za-z0-9_])"),
    re.compile(r"「([^」\n]{2,120})」"),
    re.compile(r"《([^》\n]{2,120})》"),
    re.compile(r"“([^”\n]{2,120})”"),
)
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_VERSION_RE = re.compile(r"(?<![A-Za-z0-9_.-])v?\d+\.\d+(?:\.\d+){0,2}(?![A-Za-z0-9_.-])", re.IGNORECASE)
_HEX_OR_ERR_RE = re.compile(r"(?<![A-Za-z0-9_])(?:0x[0-9a-fA-F]{2,16}|(?:ERR|HTTP|SQLITE|E)[_-][A-Z0-9_]{2,32})(?![A-Za-z0-9_])")
_CLI_FLAG_RE = re.compile(r"(?:^|(?<=[\s(\[]))(--[a-zA-Z0-9][a-zA-Z0-9_-]{1,48}|-[a-zA-Z][a-zA-Z0-9]?)(?=\s|$|[,.;:)\]])")
_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\[^\s\"'`<>|]{2,120}|(?<![A-Za-z0-9_])/(?:[A-Za-z0-9._-]+/)+[A-Za-z0-9._-]+)"
)
_NUM_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_.])(\d+(?:\.\d+)?)\s*(?:(ms|s|sec|min|h|kb|mb|gb|kib|mib|gib|hz|mhz|ghz|px|b)\b|(%))",
    re.IGNORECASE,
)


def extract_protected_literals(query: str) -> list[dict[str, str]]:
    """Extract high-specificity protected literals that MUST appear in direct evidence."""
    raw = str(query or "")
    seen: set[str] = set()
    literals: list[dict[str, str]] = []

    def _add(kind: str, val: str) -> None:
        cleaned = val.strip()
        key = normalize_text(cleaned)
        if not key or len(key) < 2 or key in seen:
            return
        seen.add(key)
        literals.append({"kind": kind, "value": cleaned, "normalized": key})

    for qre in _BALANCED_QUOTE_RES:
        for m in qre.finditer(raw):
            _add("quoted", m.group(1))
    for m in _PATH_RE.finditer(raw):
        _add("path", m.group(0))
    for m in _CLI_FLAG_RE.finditer(raw):
        _add("flag", m.group(1))
    for m in _ISO_DATE_RE.finditer(raw):
        _add("date", m.group(0))
    for m in _HEX_OR_ERR_RE.finditer(raw):
        _add("code", m.group(0))
    for m in _VERSION_RE.finditer(raw):
        _add("version", m.group(0))
    for m in _NUM_UNIT_RE.finditer(raw):
        _add("number_unit", m.group(0))
    for ident in sorted(extract_identifiers(normalize_text(raw))):
        if ident.startswith("-") and ident in seen:
            continue
        if any(ch in ident for ch in ("_", "-", ".", "/", ":")) or any(ch.isdigit() for ch in ident):
            _add("identifier", ident)
    return literals


def _literal_matches(item: dict[str, str], joined_norm: str) -> bool:
    kind = item["kind"]
    needle = item["normalized"]
    if kind == "quoted":
        return needle in joined_norm
    if kind == "version":
        pat = rf"(?<![a-z0-9_.-]){re.escape(needle)}(?![a-z0-9_.-])"
        return re.search(pat, joined_norm) is not None
    if kind in ("code", "date"):
        pat = rf"(?<![a-z0-9_]){re.escape(needle)}(?![a-z0-9_])"
        return re.search(pat, joined_norm) is not None
    if kind == "flag":
        pat = rf"(?<![a-z0-9_-]){re.escape(needle)}(?![a-z0-9_-])"
        return re.search(pat, joined_norm) is not None
    if kind == "path":
        norm_p = needle.replace("\\", "/")
        return norm_p in joined_norm.replace("\\", "/")
    if kind == "number_unit":
        m = _NUM_UNIT_RE.fullmatch(needle.strip())
        if m:
            num_s = m.group(1)
            unit_s = (m.group(2) or m.group(3) or "").lower()
            tail = r"(?!\d)" if unit_s == "%" else r"(?![a-z0-9_])"
            pat = rf"(?<![a-z0-9_.]){re.escape(num_s)}\s*{re.escape(unit_s)}{tail}"
            return re.search(pat, joined_norm) is not None
        return re.sub(r"\s+", "", needle) in re.sub(r"\s+", "", joined_norm)
    # identifier: enforce alphanumeric boundary so `err_ab` does not match `err_abc`
    pat = rf"(?<![a-z0-9_]){re.escape(needle)}(?![a-z0-9_])"
    return re.search(pat, joined_norm) is not None


def evaluate_fidelity(
    query: str,
    rendered_texts: Iterable[str],
    *,
    min_literal_coverage: float = 1.0,
    require_evidence: bool = True,
) -> dict[str, Any]:
    """Run post-expansion grounding check over actual rendered evidence bytes."""
    evidence_blocks = [str(t) for t in rendered_texts if isinstance(t, str) and t.strip()]
    protected = extract_protected_literals(query)
    if require_evidence and not evidence_blocks:
        return {
            "decision": "abstain", "grounded": False, "reason": "no_authorized_evidence",
            "abstention_type": "missing_evidence",
            "coverage": 0.0, "protected_literals": [p["value"] for p in protected],
            "matched_literals": [], "missing_literals": [p["value"] for p in protected],
            "evidence_block_count": 0,
        }

    joined_norm = normalize_text("\n".join(evidence_blocks))
    matched: list[str] = []
    missing: list[str] = []
    for item in protected:
        if _literal_matches(item, joined_norm):
            matched.append(item["value"])
        else:
            missing.append(item["value"])

    if protected:
        coverage = round(len(matched) / len(protected), 4)
        threshold = max(0.0, min(float(min_literal_coverage), 1.0))
        if coverage + 1e-9 < threshold:
            return {
                "decision": "abstain", "grounded": False, "reason": "missing_protected_literals",
                "abstention_type": "missing_evidence",
                "coverage": coverage, "protected_literals": [p["value"] for p in protected],
                "matched_literals": matched, "missing_literals": missing,
                "evidence_block_count": len(evidence_blocks),
            }
    else:
        coverage = 1.0 if evidence_blocks else 0.0

    return {
        "decision": "answer", "grounded": True, "reason": "direct_evidence_verified",
        "abstention_type": None,
        "coverage": coverage, "protected_literals": [p["value"] for p in protected],
        "matched_literals": matched, "missing_literals": [],
        "evidence_block_count": len(evidence_blocks),
    }


def _zero_dynamic_abstain(
    packet: dict[str, Any],
    *,
    abstention_type: str,
    reason: str,
    fidelity: dict[str, Any],
) -> dict[str, Any]:
    out = dict(packet)
    out["dynamic_packet"] = ""
    out["items"] = []
    out["guaranteed_items"] = []
    out["reason"] = f"abstain:{abstention_type}"
    out["abstention_type"] = abstention_type
    out["fidelity"] = {**fidelity, "decision": "abstain", "grounded": False, "abstention_type": abstention_type, "reason": reason}
    return out


_GENERIC_PREDICATE_STOP = frozenset({
    "plan", "plans", "say", "said", "think", "thought", "feel", "felt", "happen", "happened",
    "realize", "realized", "make", "made", "take", "took", "give", "gave", "get", "got",
    "know", "knew", "want", "wanted", "like", "liked", "use", "used", "kind", "type", "thing",
    "things", "time", "times", "year", "years", "month", "months", "day", "days", "week", "weeks",
    "would", "could", "might", "should", "did", "does", "done", "going", "went", "come", "came",
    "person", "people", "something", "anything", "someone", "anyone", "respect", "mention", "mentioned",
})


def _item_matches_subject(text: str, anchor: str) -> bool:
    norm = normalize_text(text)
    if anchor not in norm:
        return False
    speaker = extract_dialogue_speaker(text)
    if speaker is None or speaker == anchor:
        return True
    body = text.split(":", 1)[1] if ":" in text else text
    cleaned = re.sub(rf"\b(?:hey|hi|hello|oh|wow|thanks|thank you|yes|yeah|no)\s+{re.escape(anchor)}[!,.?\s]*", " ", body, flags=re.IGNORECASE)
    cleaned = re.sub(rf",\s*{re.escape(anchor)}[!,.?]*", " ", cleaned, flags=re.IGNORECASE)
    return anchor in normalize_text(cleaned)


def _evaluate_calibrated_abstention(
    query: str,
    items: list[dict[str, Any]],
    *,
    strict_subject: bool,
    min_rerank_floor: float,
    high_rerank_bypass: float,
) -> tuple[str | None, str | None, dict[str, Any]]:
    has_rr = any(it.get("rerank_score") is not None for it in items if isinstance(it, dict))
    top_rr = max((float(it.get("rerank_score") or 0.0) for it in items if isinstance(it, dict)), default=0.0)
    top_maxsim = max((float(it.get("clause_maxsim") or 0.0) for it in items if isinstance(it, dict)), default=0.0)
    subj_anchors = extract_all_subject_anchors(query)
    q_toks = filter_query_tokens(tokenize(normalize_text(query)))
    pred_toks = {t for t in q_toks if t not in subj_anchors and t not in _GENERIC_PREDICATE_STOP and len(t) >= 3}

    top_texts = [f"{it.get('topic') or ''} {it.get('content') or ''}" for it in items[:3] if isinstance(it, dict)]
    doc_toks: set[str] = set()
    for txt in top_texts:
        raw_t = tokenize(normalize_text(txt))
        doc_toks.update(raw_t)
        doc_toks.update(stem_token(t) for t in raw_t)
    pred_hits = sum(1 for t in pred_toks if t in doc_toks or stem_token(t) in doc_toks)
    pred_recall = round(pred_hits / len(pred_toks), 4) if pred_toks else 1.0
    diag = {"top_rerank": round(top_rr, 4), "predicate_recall": pred_recall, "predicate_count": len(pred_toks)}

    if strict_subject and subj_anchors:
        subj_ok = any(any(_item_matches_subject(txt, anc) for txt in top_texts) for anc in subj_anchors)
        if not subj_ok and (not has_rr or top_rr < high_rerank_bypass):
            return "wrong_subject", "speaker_attributed_subject_mismatch", {**diag, "query_anchors": sorted(subj_anchors)}

    if has_rr:
        if top_rr < min_rerank_floor and not (pred_recall >= 0.67 and top_maxsim >= 0.55):
            return "missing_evidence", "below_rerank_abstention_floor", diag
        if top_rr < 0.58 and len(pred_toks) >= 2 and pred_recall < 0.34:
            return "missing_evidence", "predicate_premise_ungrounded", diag
    return None, None, diag


def apply_recall_packet_fidelity_gate(
    query: str,
    packet: dict[str, Any],
    *,
    rejected_stale: Iterable[dict[str, Any]] = (),
    strict_subject: bool = False,
    require_literal_grounding: bool = False,
    reject_unresolved_conflict: bool = False,
    calibrated_abstention: bool = False,
    min_rerank_floor: float = 0.35,
    high_rerank_bypass: float = 0.68,
    deadline_mono: float | None = None,
) -> dict[str, Any]:
    """Post-reauthorization fidelity & typed-abstention gate over final rendered `/v1/recall-packet` bytes.

    Emits 0 dynamic bytes on any typed abstention (`wrong_subject`, `ambiguous_subject`,
    `missing_evidence`, `unresolved_conflict`, `deadline`).
    """
    stale_list = list(rejected_stale or ())
    if deadline_mono is not None and time.monotonic() > deadline_mono:
        return _zero_dynamic_abstain(
            packet,
            abstention_type="deadline",
            reason="deadline_exceeded",
            fidelity={"coverage": 0.0, "protected_literals": [], "matched_literals": [], "missing_literals": [], "evidence_block_count": 0},
        )

    items = list(packet.get("items") or ())
    rendered_texts = [
        f"{it.get('topic') or ''} {it.get('content') or ''}".strip()
        for it in items
        if isinstance(it, dict) and str(it.get("content") or "").strip()
    ]

    if not items and stale_list:
        return _zero_dynamic_abstain(
            packet,
            abstention_type="missing_evidence",
            reason="stale_code_evidence_rejected",
            fidelity={"coverage": 0.0, "protected_literals": [], "matched_literals": [], "missing_literals": [], "evidence_block_count": 0},
        )

    fid = evaluate_fidelity(
        query,
        rendered_texts,
        min_literal_coverage=1.0,
        require_evidence=bool(require_literal_grounding),
    )

    if require_literal_grounding and fid["decision"] == "abstain":
        return _zero_dynamic_abstain(
            packet,
            abstention_type=str(fid.get("abstention_type") or "missing_evidence"),
            reason=str(fid.get("reason") or "missing_protected_literals"),
            fidelity=fid,
        )

    if calibrated_abstention and items:
        ab_type, ab_reason, ab_diag = _evaluate_calibrated_abstention(
            query,
            items,
            strict_subject=strict_subject,
            min_rerank_floor=min_rerank_floor,
            high_rerank_bypass=high_rerank_bypass,
        )
        if ab_type is not None:
            return _zero_dynamic_abstain(
                packet,
                abstention_type=ab_type,
                reason=str(ab_reason or "calibrated_abstention"),
                fidelity={**fid, **ab_diag},
            )

    if strict_subject and items:
        q_anchors = extract_query_anchors(query)
        if q_anchors:
            joined_norm = normalize_text("\n".join(rendered_texts))
            if not any(anc in joined_norm for anc in q_anchors):
                return _zero_dynamic_abstain(
                    packet,
                    abstention_type="wrong_subject",
                    reason="query_subject_absent_in_evidence",
                    fidelity={**fid, "query_anchors": sorted(q_anchors)},
                )

    if reject_unresolved_conflict and items:
        has_conflict = any(
            bool(it.get("contradiction_hints") or it.get("contradicts"))
            for it in items
            if isinstance(it, dict)
        )
        if has_conflict:
            return _zero_dynamic_abstain(
                packet,
                abstention_type="unresolved_conflict",
                reason="unresolved_conflict_in_evidence",
                fidelity=fid,
            )

    out = dict(packet)
    out["abstention_type"] = None
    out["fidelity"] = fid
    return out
