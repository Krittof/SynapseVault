"""Layer 1: Deterministic UTC/Offset Temporal Operations & Relative Date Resolution (v4.0b).

Pure Python 3.11+ stdlib (`datetime`, `calendar`, `re`; optional `zoneinfo` only when
trusted system tzdata exists). Provides exact temporal parsing, relative date resolution
against session anchors, interval overlap checks, and duration calculations for both
bi-temporal fact indexing and temporal query reasoning (LoCoMo Cat 2 / LongMemEval-S).
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone
import re
from typing import Any

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_WEEKDAYS: dict[str, int] = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
_NUM_WORDS: dict[str, int] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "couple": 2, "few": 3,
}

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})(?:[T\s](\d{1,2}):(\d{2})(?::(\d{2}))?)?\b")
_ZH_DATE_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号])?")
_DMY_ENG_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r",?\s+(\d{4})\b",
    re.IGNORECASE,
)
_MDY_ENG_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+"
    r"(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
    re.IGNORECASE,
)
_MY_ENG_RE = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{4})\b",
    re.IGNORECASE,
)
_REL_AGO_RE = re.compile(
    r"\b(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|couple(?:\s+of)?|few)\s+"
    r"(day|week|month|year)s?\s+(ago|earlier|before|later|after)\b",
    re.IGNORECASE,
)
_REL_LAST_NEXT_RE = re.compile(
    r"\b(last|previous|past|next|this)\s+"
    r"(week|month|year|monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|wed|thu|fri|sat|sun)\b",
    re.IGNORECASE,
)
_ZH_REL_RE = re.compile(r"(\d+)\s*(天|周|星期|个?月|年)\s*(前|后|以前|之后)")


def dt_to_epoch_us(dt: datetime) -> int:
    """Convert timezone-aware (or naive UTC) datetime to integer epoch microseconds."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(round(dt.timestamp() * 1_000_000))


def epoch_us_to_dt(epoch_us: int) -> datetime:
    """Convert integer epoch microseconds to UTC datetime."""
    return datetime.fromtimestamp(int(epoch_us) / 1_000_000.0, tz=timezone.utc)


def resolve_tz(tz_name: str | None) -> timezone | Any:
    """Resolve fixed UTC offset (`+08:00`, `UTC`) or IANA zone when trusted tzdata exists."""
    raw = str(tz_name or "UTC").strip()
    if not raw or raw.upper() in ("UTC", "Z"):
        return timezone.utc
    m = re.fullmatch(r"([+-])(\d{2}):?(\d{2})", raw)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        return timezone(timedelta(hours=sign * int(m.group(2)), minutes=sign * int(m.group(3))))
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(raw)
    except Exception:
        return timezone.utc


def _add_months(dt: datetime, months: int) -> datetime:
    total = dt.year * 12 + (dt.month - 1) + months
    y, m0 = divmod(total, 12)
    m = m0 + 1
    d = min(dt.day, calendar.monthrange(y, m)[1])
    return dt.replace(year=y, month=m, day=d)


def parse_absolute_date(text: str, *, tz: Any = timezone.utc) -> tuple[datetime, datetime, str] | None:
    """Parse an absolute ISO, English, or Chinese date into `(start_dt, end_dt, time_precision)`."""
    raw = str(text or "")
    m = _ISO_DATE_RE.search(raw)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y <= 2200 and 1 <= mo <= 12 and 1 <= d <= calendar.monthrange(y, mo)[1]:
            if m.group(4) is not None:
                start = datetime(y, mo, d, int(m.group(4)), int(m.group(5)), int(m.group(6) or 0), tzinfo=tz)
                return start, start + timedelta(seconds=1), "exact"
            start = datetime(y, mo, d, tzinfo=tz)
            return start, start + timedelta(days=1), "day"

    m = _ZH_DATE_RE.search(raw)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1900 <= y <= 2200 and 1 <= mo <= 12:
            if m.group(3):
                d = int(m.group(3))
                if 1 <= d <= calendar.monthrange(y, mo)[1]:
                    start = datetime(y, mo, d, tzinfo=tz)
                    return start, start + timedelta(days=1), "day"
            start = datetime(y, mo, 1, tzinfo=tz)
            return start, _add_months(start, 1), "month"

    for pat, order in ((_DMY_ENG_RE, "dmy"), (_MDY_ENG_RE, "mdy")):
        m = pat.search(raw)
        if m:
            if order == "dmy":
                d, mo, y = int(m.group(1)), _MONTHS[m.group(2).lower()], int(m.group(3))
            else:
                mo, d, y = _MONTHS[m.group(1).lower()], int(m.group(2)), int(m.group(3))
            if 1900 <= y <= 2200 and 1 <= d <= calendar.monthrange(y, mo)[1]:
                start = datetime(y, mo, d, tzinfo=tz)
                return start, start + timedelta(days=1), "day"

    m = _MY_ENG_RE.search(raw)
    if m:
        mo, y = _MONTHS[m.group(1).lower()], int(m.group(2))
        if 1900 <= y <= 2200:
            start = datetime(y, mo, 1, tzinfo=tz)
            return start, _add_months(start, 1), "month"
    return None


def resolve_relative_date(text: str, anchor_dt: datetime) -> tuple[datetime, datetime, str] | None:
    """Resolve relative date expressions against an anchor timestamp."""
    if anchor_dt.tzinfo is None:
        anchor_dt = anchor_dt.replace(tzinfo=timezone.utc)
    day_start = anchor_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    low = str(text or "").lower()

    if re.search(r"\byesterday\b|昨天|昨日", low):
        s = day_start - timedelta(days=1)
        return s, day_start, "day"
    if re.search(r"\btoday\b|今天|今日", low):
        return day_start, day_start + timedelta(days=1), "day"
    if re.search(r"\btomorrow\b|明天|明日", low):
        s = day_start + timedelta(days=1)
        return s, s + timedelta(days=1), "day"

    m = _REL_AGO_RE.search(low)
    if m:
        qty_s = m.group(1).replace(" of", "").strip()
        qty = int(qty_s) if qty_s.isdigit() else _NUM_WORDS.get(qty_s, 1)
        unit = m.group(2).lower()
        sign = -1 if m.group(3).lower() in ("ago", "earlier", "before") else 1
        if unit == "day":
            s = day_start + timedelta(days=sign * qty)
            return s, s + timedelta(days=1), "day"
        if unit == "week":
            s = day_start + timedelta(weeks=sign * qty)
            return s, s + timedelta(days=7), "relative"
        if unit == "month":
            s = _add_months(day_start, sign * qty).replace(day=1)
            return s, _add_months(s, 1), "month"
        if unit == "year":
            s = day_start.replace(year=day_start.year + sign * qty, month=1, day=1)
            return s, s.replace(year=s.year + 1), "year"

    m = _ZH_REL_RE.search(str(text or ""))
    if m:
        qty = int(m.group(1))
        unit = m.group(2)
        sign = -1 if m.group(3) in ("前", "以前") else 1
        if unit == "天":
            s = day_start + timedelta(days=sign * qty)
            return s, s + timedelta(days=1), "day"
        if unit in ("周", "星期"):
            s = day_start + timedelta(weeks=sign * qty)
            return s, s + timedelta(days=7), "relative"
        if "月" in unit:
            s = _add_months(day_start, sign * qty).replace(day=1)
            return s, _add_months(s, 1), "month"
        if unit == "年":
            s = day_start.replace(year=day_start.year + sign * qty, month=1, day=1)
            return s, s.replace(year=s.year + 1), "year"

    m = _REL_LAST_NEXT_RE.search(low)
    if m:
        dir_w, target = m.group(1).lower(), m.group(2).lower()
        if target in _WEEKDAYS:
            wd = _WEEKDAYS[target]
            delta = (day_start.weekday() - wd) % 7
            if dir_w in ("last", "previous", "past"):
                delta = delta or 7
                s = day_start - timedelta(days=delta)
            elif dir_w == "next":
                fwd = (wd - day_start.weekday()) % 7 or 7
                s = day_start + timedelta(days=fwd)
            else:
                s = day_start + timedelta(days=(wd - day_start.weekday()))
            return s, s + timedelta(days=1), "day"
        step = -1 if dir_w in ("last", "previous", "past") else (1 if dir_w == "next" else 0)
        if target == "week":
            mon = day_start - timedelta(days=day_start.weekday()) + timedelta(weeks=step)
            return mon, mon + timedelta(days=7), "relative"
        if target == "month":
            s = _add_months(day_start.replace(day=1), step)
            return s, _add_months(s, 1), "month"
        if target == "year":
            s = day_start.replace(year=day_start.year + step, month=1, day=1)
            return s, s.replace(year=s.year + 1), "year"
    return None


def extract_temporal_bounds(
    text: str,
    *,
    anchor_dt: datetime | None = None,
    tz_name: str | None = None,
) -> dict[str, Any] | None:
    """Extract deterministic `[valid_from_us, valid_until_us)` and `time_precision` from text."""
    tz = resolve_tz(tz_name)
    parsed = parse_absolute_date(text, tz=tz)
    if parsed is None and anchor_dt is not None:
        parsed = resolve_relative_date(text, anchor_dt)
    if parsed is None:
        return None
    s_dt, e_dt, prec = parsed
    return {
        "valid_from_us": dt_to_epoch_us(s_dt),
        "valid_until_us": dt_to_epoch_us(e_dt),
        "time_precision": prec,
        "start_iso": s_dt.isoformat(),
        "end_iso": e_dt.isoformat(),
    }


def intervals_overlap(
    a_start: int,
    a_end: int | None,
    b_start: int,
    b_end: int | None,
) -> bool:
    """Return True if half-open intervals `[a_start, a_end)` and `[b_start, b_end)` overlap."""
    if a_end is not None and a_end <= b_start:
        return False
    if b_end is not None and b_end <= a_start:
        return False
    return True


def compute_duration_days(start_us: int, end_us: int) -> float:
    """Compute exact signed duration in days between two microsecond timestamps."""
    return round((int(end_us) - int(start_us)) / 86_400_000_000.0, 4)


_BARE_YEAR_RE = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")
_LATEST_CUE_RE = re.compile(r"\b(currently|latest|right now|nowadays|still|current)\b|(?:目前|现在|最新|如今)", re.IGNORECASE)
_ORDER_DUR_CUE_RE = re.compile(
    r"\b(how long|how many (?:days|weeks|months|years)|before|after|earliest|first time|last time)\b|(?:多久|之前|之后|最早|第一次)",
    re.IGNORECASE,
)
_WHEN_CUE_RE = re.compile(r"\b(when|what date|what year|what month|which year|which month)\b|(?:什么时候|哪年|哪个月|哪天)", re.IGNORECASE)


def parse_query_temporal_intent(
    query: str,
    *,
    anchor_dt: datetime | None = None,
    tz_name: str | None = None,
) -> dict[str, Any]:
    """Classify query temporal intent and extract optional `[valid_from_us, valid_until_us)` window."""
    q = str(query or "").strip()
    if not q:
        return {"intent": "none", "disable_recency_decay": False, "valid_from_us": None, "valid_until_us": None, "time_precision": None}

    bounds = extract_temporal_bounds(q, anchor_dt=anchor_dt, tz_name=tz_name)
    if bounds is None:
        ym = _BARE_YEAR_RE.search(q)
        if ym:
            yr = int(ym.group(1))
            tz = resolve_tz(tz_name)
            s_dt = datetime(yr, 1, 1, tzinfo=tz)
            e_dt = datetime(yr + 1, 1, 1, tzinfo=tz)
            bounds = {
                "valid_from_us": dt_to_epoch_us(s_dt),
                "valid_until_us": dt_to_epoch_us(e_dt),
                "time_precision": "year",
            }

    if _LATEST_CUE_RE.search(q) and bounds is None:
        intent = "latest"
    elif _ORDER_DUR_CUE_RE.search(q):
        intent = "ordering_or_duration"
    elif bounds is not None:
        intent = "range" if bounds["time_precision"] in ("month", "year", "relative") else "point_in_time"
    elif _WHEN_CUE_RE.search(q):
        intent = "point_in_time"
    else:
        intent = "none"

    return {
        "intent": intent,
        "disable_recency_decay": intent in ("point_in_time", "range", "ordering_or_duration"),
        "valid_from_us": bounds["valid_from_us"] if bounds else None,
        "valid_until_us": bounds["valid_until_us"] if bounds else None,
        "time_precision": bounds["time_precision"] if bounds else None,
    }
