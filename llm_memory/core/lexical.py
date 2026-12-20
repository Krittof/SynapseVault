"""Layer 1: Pure lexical text normalization, CJK bigram tokenization, clause MaxSim,
small-talk detection, and conservative contradiction hints."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

STANDALONE_SMALL_TALK = frozenset({
    "你好", "您好", "hi", "hello", "hey", "在吗", "在不在", "好的", "好",
    "收到", "ok", "okay", "嗯", "嗯嗯", "哦", "哈哈", "哈哈哈", "谢谢",
    "多谢", "thanks", "thank you", "再见", "拜拜", "bye", "1", "继续", "行",
    "可以", "没问题",
})
_SMALL_TALK_STRIP = "!！?？.。,，~～ "
_COLLAPSED_SMALL_TALK = frozenset(x.replace(" ", "") for x in STANDALONE_SMALL_TALK)

_CLAUSE_SEP_RE = re.compile(r"\r?\n+|[。！？；]|(?<![.!?;])[.!?;](?=\s|$)")
_IDENTIFIER_RE = re.compile(
    r"[a-z]:\\[^\s，。；！？、,;]+"
    r"|(?:[a-z0-9_.-]+/)+[a-z0-9_.-]+"
    r"|(?<![a-z0-9_.-])v?\d+(?:\.\d+){1,3}(?![a-z0-9_.-])"
    r"|(?<![a-z0-9_.-])\d+(?:[.,]\d+)*(?![a-z0-9_.-])"
    r"|(?<![a-z0-9_-])[a-z][a-z0-9]*(?:[-_][a-z0-9]+)+(?![a-z0-9_-])"
)
_STOP_TOKENS = frozenset(
    """
    的 了 是 在 我 有 和 就 不 人 都 一 上 也 很 到 说 要 去 你 会 着 没有
    看 好 自己 这 那 这个 那个 我们 他们 什么 怎么 如何 以及 但是 因为
    所以 如果 可以 需要 进行 使用 通过 对于 关于 还有 已经 目前 相关 内容
    the a an and or but if then than that this these those is are was were
    be been being of to in on at by for with from into as it its there here
    what which who whom whose how why when where will would can could should
    """.split()
)
_POS_CUES = ("开启", "打开", "启用", "允许", "保留", "改用", "改为", "enable", "enabled", "allow", "keep")
_NEG_CUES = ("关闭", "停用", "禁用", "禁止", "删除", "不允许", "不再", "disable", "disabled", "deny", "never", "remove")


DEICTIC_LOW_INFO_QUERIES = frozenset({
    "这些是什么", "这是什么", "那些是什么", "那是什么", "那个呢", "这个呢",
    "不急", "怎么弄", "看下", "看一下", "帮我看下", "帮我看看",
    "what is this", "what are these", "what is that", "what about that", "what about this",
})
_TECH_SINGLE_CHAR_RE = re.compile(r"^[A-Za-z][?？]$")


def is_small_talk(text: str) -> bool:
    raw = str(text or "").strip()
    if _TECH_SINGLE_CHAR_RE.match(raw):
        return False
    cleaned = "".join(ch for ch in raw.lower() if ch not in _SMALL_TALK_STRIP)
    compact = cleaned.replace(" ", "")
    return len(compact) <= 1 or cleaned in STANDALONE_SMALL_TALK or compact in _COLLAPSED_SMALL_TALK


def is_deictic_low_info_query(text: str) -> bool:
    """True for zero-context deictic prompts that should suppress dynamic auto-injection without triggering handoffs."""
    cleaned = "".join(ch for ch in str(text or "").strip().lower() if ch not in _SMALL_TALK_STRIP)
    compact = " ".join(cleaned.split())
    return compact in DEICTIC_LOW_INFO_QUERIES or compact.replace(" ", "") in {
        q.replace(" ", "") for q in DEICTIC_LOW_INFO_QUERIES
    }


def _is_han(ch: str) -> bool:
    code = ord(ch)
    return (
        0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x2FA1F
    )


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def tokenize(normalized: str) -> list[str]:
    tokens: list[str] = []
    han: list[str] = []
    word: list[str] = []

    def flush_han() -> None:
        if len(han) >= 2:
            tokens.extend(han[i] + han[i + 1] for i in range(len(han) - 1))
        elif len(han) == 1:
            tokens.append(han[0])
        han.clear()

    def flush_word() -> None:
        if word:
            tokens.append("".join(word))
            word.clear()

    for ch in normalized:
        if _is_han(ch):
            flush_word()
            han.append(ch)
        elif ch.isalnum():
            flush_han()
            word.append(ch)
        else:
            flush_han()
            flush_word()
    flush_han()
    flush_word()
    return tokens


def split_clauses(text: str, max_clauses: int = 24) -> list[str]:
    parts = [p.strip() for p in _CLAUSE_SEP_RE.split(text) if p and p.strip()]
    return parts[:max_clauses] if parts else ([text.strip()] if text.strip() else [])


def extract_identifiers(normalized: str) -> set[str]:
    return {m.group(0) for m in _IDENTIFIER_RE.finditer(normalized) if len(m.group(0)) >= 2}


def clause_maxsim_score(
    query_norm: str, query_tokens: set[str], query_ids: set[str], content: str, terms: list[str]
) -> float:
    if not query_tokens and not query_ids:
        return 0.0
    clauses = split_clauses(content)
    if terms:
        clauses.append(" ".join(terms))
    best = 0.0
    q_eff = {t for t in query_tokens if t not in _STOP_TOKENS} or query_tokens
    for clause in clauses:
        cn = normalize_text(clause)
        ct = set(tokenize(cn))
        overlap = len(q_eff & ct) / max(1, len(q_eff))
        id_bonus = 0.0
        if query_ids:
            c_ids = extract_identifiers(cn)
            matched_ids = sum(1 for qid in query_ids if qid in c_ids or qid in cn)
            id_bonus = 0.45 * (matched_ids / len(query_ids))
        exact_bonus = 0.25 if (len(query_norm) >= 2 and query_norm in cn) else 0.0
        score = overlap + id_bonus + exact_bonus
        if score > best:
            best = score
    return round(best, 4)


def _polarity(norm_text: str) -> tuple[bool, bool]:
    has_neg = any(c in norm_text for c in _NEG_CUES)
    stripped = norm_text
    if has_neg:
        for cue in _NEG_CUES:
            if cue in stripped:
                stripped = stripped.replace(cue, " ")
    has_pos = any(c in stripped for c in _POS_CUES)
    return (has_pos, has_neg)


def detect_contradictions(results: list[dict[str, Any]]) -> None:
    n = len(results)
    if n < 2:
        return
    norms = [normalize_text(r["content"]) for r in results]
    tok_sets = [{t for t in tokenize(nm) if t not in _STOP_TOKENS} for nm in norms]
    pols = [_polarity(nm) for nm in norms]
    for i in range(n):
        conflicts: list[int] = []
        for j in range(n):
            if i == j or not tok_sets[i] or not tok_sets[j]:
                continue
            overlap = len(tok_sets[i] & tok_sets[j]) / min(len(tok_sets[i]), len(tok_sets[j]))
            if overlap < 0.35:
                continue
            pos_i, neg_i = pols[i]
            pos_j, neg_j = pols[j]
            if (pos_i and not neg_i and neg_j and not pos_j) or (neg_i and not pos_i and pos_j and not neg_j):
                conflicts.append(results[j]["id"])
        if conflicts:
            results[i]["contradiction_hints"] = conflicts
