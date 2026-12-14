"""Layer 1: Pure-stdlib lexical normalization, expanded stopwords, conservative stemming,
query anchor extraction, and corpus-independent BM25 saturation scoring."""

from __future__ import annotations

import re

STOP_TOKENS = frozenset(
    """
    的 了 是 在 我 有 和 就 不 人 都 一 上 也 很 到 说 要 去 你 会 着 没有
    看 好 自己 这 那 这个 那个 我们 他们 什么 怎么 如何 以及 但是 因为
    所以 如果 可以 需要 进行 使用 通过 对于 关于 还有 已经 目前 相关 内容
    为什么 哪些 哪里 什么时候 是否 有没有 是不是 帮我 请问 一下 一下吧
    the a an and or but if then than that this these those is are was were
    be been being am of to in on at by for with from into onto over under
    as it its itself there here what which who whom whose how why when where
    will would can could should may might must do does did done doing
    has have had having he she they him her his their them my your our we you i me
    after before during since while about between through very just really recently
    some any all both each few more most other such own same so too also only
    get got make made take took give gave tell told ask asked say said know knew
    think thought want wanted like liked feel felt go went come came
    """.split()
)

_IRREGULAR_STEMS: dict[str, str] = {
    "ran": "run", "running": "run", "runs": "run",
    "went": "go", "going": "go", "gone": "go", "goes": "go",
    "chose": "choose", "chosen": "choose", "choosing": "choose",
    "gave": "give", "given": "give", "giving": "give",
    "took": "take", "taken": "take", "taking": "take",
    "made": "make", "making": "make",
    "wrote": "write", "written": "write", "writing": "write",
    "spoke": "speak", "spoken": "speak", "speaking": "speak",
    "bought": "buy", "buying": "buy",
    "brought": "bring", "bringing": "bring",
    "thought": "think", "thinking": "think",
    "taught": "teach", "teaching": "teach",
    "caught": "catch", "catching": "catch",
    "built": "build", "building": "build",
    "felt": "feel", "feeling": "feel",
    "kept": "keep", "keeping": "keep",
    "left": "leave", "leaving": "leave",
    "met": "meet", "meeting": "meet",
    "paid": "pay", "paying": "pay",
    "said": "say", "saying": "say",
    "saw": "see", "seen": "see", "seeing": "see",
    "sent": "send", "sending": "send",
    "spent": "spend", "spending": "spend",
    "told": "tell", "telling": "tell",
    "won": "win", "winning": "win",
    "began": "begin", "begun": "begin", "beginning": "begin",
    "drove": "drive", "driven": "drive", "driving": "drive",
    "ate": "eat", "eaten": "eat", "eating": "eat",
    "fell": "fall", "fallen": "fall", "falling": "fall",
    "flew": "fly", "flown": "fly", "flying": "fly",
    "grew": "grow", "grown": "grow", "growing": "grow",
    "knew": "know", "known": "know", "knowing": "know",
    "rode": "ride", "ridden": "ride", "riding": "ride",
    "sang": "sing", "sung": "sing", "singing": "sing",
    "swam": "swim", "swum": "swim", "swimming": "swim",
    "wore": "wear", "worn": "wear", "wearing": "wear",
    "children": "child", "kids": "kid", "people": "person",
    "studies": "study", "studied": "study", "studying": "study",
    "agencies": "agency", "stories": "story", "hobbies": "hobby",
    "families": "family", "activities": "activity", "cities": "city",
    "countries": "country", "movies": "movie", "parties": "party",
    "persue": "pursue", "persuing": "pursue", "educaton": "education",
}

_VOWELS = frozenset("aeiou")
_PROPER_NOUN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Z][a-z]{2,}(?:'s)?)(?![A-Za-z0-9_])")
_SENTENCE_START_RE = re.compile(r"(?:^|[.!?]\s+)([A-Z][a-z]{2,})")
_COMPOUND_AND_RE = re.compile(r"(?:\band\b|以及|并且|\s+和\s+)", re.I)
_NO_ANCHOR_CAPS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "did", "does", "do", "has", "have", "had", "was", "were", "are", "is",
    "can", "could", "will", "would", "should", "may", "might", "the", "this",
    "that", "these", "those", "there", "here", "after", "before", "during",
    "since", "while", "about", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "january", "february", "march", "april",
    "may", "june", "july", "august", "september", "october", "november", "december",
    "summer", "winter", "spring", "autumn", "fall", "english", "chinese",
})


def stem_token(tok: str) -> str:
    """Conservative pure-stdlib English morphological normalizer."""
    if not tok or not tok.isascii() or not tok.isalpha():
        return tok
    low = tok.lower()
    if low in _IRREGULAR_STEMS:
        return _IRREGULAR_STEMS[low]
    n = len(low)
    if n <= 3:
        return low
    if low.endswith("ies") and n >= 5:
        return low[:-3] + "y"
    if low.endswith("ied") and n >= 5:
        return low[:-3] + "y"
    if low.endswith("ing") and n >= 6:
        base = low[:-3]
        if len(base) >= 3 and base[-1] == base[-2] and base[-1] not in "lsz":
            return base[:-1]
        if base.endswith(("at", "bl", "iz", "ur", "nc", "rc", "rg", "ng", "lv", "rv", "rs", "pr", "tr", "dr")):
            return base + "e" if not base.endswith(("ng", "rs")) else base
        return base
    if low.endswith("ed") and n >= 5:
        base = low[:-2]
        if len(base) >= 3 and base[-1] == base[-2] and base[-1] not in "lsz":
            return base[:-1]
        if base.endswith(("at", "bl", "iz", "cid", "mov", "lov", "liv", "hop", "lik", "us", "nam", "shar", "car", "prepar", "inspir", "pursu", "realiz", "organiz", "decid")):
            return base + "e"
        return base
    if low.endswith(("sses", "ches", "shes", "xes", "zes")) and n >= 5:
        return low[:-2]
    if low.endswith("s") and not low.endswith(("ss", "us", "is")) and n >= 4:
        return low[:-1]
    return low


def filter_query_tokens(tokens: list[str] | set[str]) -> set[str]:
    """Strip stopwords and normalize English stems; falls back only if every token was a stopword."""
    raw = [t for t in tokens if t]
    if not raw:
        return set()
    filtered = {stem_token(t) for t in raw if t not in STOP_TOKENS and stem_token(t) not in STOP_TOKENS}
    if filtered:
        return filtered
    return {stem_token(t) for t in raw}


def expand_doc_stems(tokens: list[str]) -> list[str]:
    """Return additional stem variants (only where stem != surface) without duplicating surface tokens."""
    extras: list[str] = []
    for t in tokens:
        st = stem_token(t)
        if st != t:
            extras.append(st)
    return extras


_DIALOGUE_SPEAKER_RE = re.compile(r"^(?:\[[^\]]+\]\s*)?([A-Z][a-zA-Z0-9_-]{1,24})\s*:")


def extract_dialogue_speaker(text: str) -> str | None:
    """Extract normalized speaker prefix from a raw dialogue turn (e.g. '[8 May] Melanie: ...')."""
    m = _DIALOGUE_SPEAKER_RE.match(str(text or "").strip())
    return stem_token(m.group(1).lower()) if m else None


def extract_all_subject_anchors(raw_query: str) -> set[str]:
    """Extract all non-stop proper-noun subject anchors (including sentence-initial possessives)."""
    if not raw_query:
        return set()
    sent_starts = {m.group(1).lower() for m in _SENTENCE_START_RE.finditer(raw_query)}
    anchors: set[str] = set()
    for m in _PROPER_NOUN_RE.finditer(raw_query):
        word = m.group(1)
        is_poss = word.endswith("'s")
        if is_poss:
            word = word[:-2]
        low = word.lower()
        if low in _NO_ANCHOR_CAPS or low in STOP_TOKENS:
            continue
        if low in sent_starts and raw_query.find(word) == 0 and not is_poss:
            continue
        anchors.add(stem_token(low))
    return anchors


def extract_query_anchors(raw_query: str) -> set[str]:
    """Extract explicit single-subject proper-noun anchors (e.g. 'Caroline', 'Melanie') from a raw query."""
    if not raw_query or _COMPOUND_AND_RE.search(raw_query):
        return set()
    anchors = extract_all_subject_anchors(raw_query)
    return anchors if len(anchors) == 1 else set()


def bm25_to_abs_score(raw_bm25: float, query_idf_sum: float) -> float:
    """Corpus-independent saturating BM25 transform in [0, 1); eliminates per-query max-norm inflation."""
    if raw_bm25 <= 0.0:
        return 0.0
    k_norm = max(2.2, 0.45 * max(1.0, query_idf_sum))
    return raw_bm25 / (raw_bm25 + k_norm)


def has_boundary_match(needle: str, haystack: str) -> bool:
    """Word-boundary match for ASCII terms; substring match for CJK / path terms."""
    if not needle or not haystack:
        return False
    if needle.isascii() and needle[0].isalnum() and needle[-1].isalnum():
        return re.search(rf"(?<![a-z0-9_]){re.escape(needle)}(?![a-z0-9_])", haystack) is not None
    return needle in haystack


def compute_lexical_idf(
    doc_data: list[tuple[dict, str, dict[str, int], int]],
    q_set: set[str],
    q_anchors: set[str],
) -> tuple[dict[str, float], float, set[str], float]:
    """Compute scope-local BM25 IDF map, total query IDF mass, known entity anchors, and avg_dl."""
    import math
    from collections import Counter

    n_docs = len(doc_data)
    df: Counter[str] = Counter()
    total_len = 0
    known_anchors: set[str] = set()
    for _row, _norm_c, counts, length in doc_data:
        total_len += length
        for t in q_set:
            if t in counts:
                df[t] += 1
        for a in q_anchors:
            if a in counts:
                known_anchors.add(a)
    avg_dl = max(1.0, total_len / max(1, n_docs))
    idf_map = {t: math.log(1.0 + (n_docs - df[t] + 0.5) / (df[t] + 0.5)) for t in q_set}
    return idf_map, (sum(idf_map.values()) or 1.0), known_anchors, avg_dl

