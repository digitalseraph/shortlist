"""Compensation parsing from free-form text.

Extracts (comp_min, comp_max) as yearly figures from strings like:
  "$200k - $240k"                → (200000, 240000)
  "$200,000 to $240,000"         → (200000, 240000)
  "$150-180k"                    → (150000, 180000)  k on one side counts for both
  "$45/hr", "$45-75 per hour"    → hourly x HOURS_PER_YEAR
  "Pay Range: $22.97 - $42.73"   → hourly: a dollar range under $500 has no other reading
  "Monthly salary: $8,000"       → x 12
  "Salary: 150-180 USD"          → (150000, 180000)  bare small numbers mean thousands

Every result is yearly, comparable with Prefs.comp_floor_usd.

Text may be HTML ("<span>$180,000&mdash;$220,000</span>"): tags and entities
are removed first. A range needs a "$" or a currency code, so "teams of 50-60"
is not pay. A range near a pay word ("salary", "compensation") beats one
earlier in the text, and hourly or monthly words count only next to the
amount, not anywhere in the posting.

Returns (None, None) if no plausible amount is found. Heuristic only —
some text contains revenue, head-count, or other dollar amounts that get
misread. Use the structured field when a source provides one and fall
back here for description-text mining.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from shortlist.models import RawJob

# Full-time hours in a year (40 h x 52 weeks), the usual annualising factor.
HOURS_PER_YEAR = 2080
MONTHS_PER_YEAR = 12

# One amount: optional "$", "€" or "£" (captured), digits with optional commas and
# decimals (must start with a digit, or bare commas match), optional k/m.
_AMOUNT = r"([$€£])?\s*(\d[\d,]*(?:\.\d+)?)\s*([kKmM])?"

# Range: AMOUNT separator AMOUNT (-, –, —, "to").
_RANGE_RE = re.compile(rf"{_AMOUNT}\s*(?:-|–|—|to)\s*{_AMOUNT}")

# Single amount right after a money word ("salary", "comp", "$", "USD"…).
_SINGLE_RE = re.compile(
    rf"(?:salary|compensation|comp|pay|rate|usd|eur|gbp|cad|[$€£])[\s:]*{_AMOUNT}\b",
    re.IGNORECASE,
)

_CURRENCY_RE = re.compile(r"\b(usd|eur|gbp|cad|aud)\b", re.IGNORECASE)
_HOURLY_RE = re.compile(r"/\s*hr|/\s*hour|(?:per|an|a)\s+hour|hourly", re.IGNORECASE)
_MONTHLY_RE = re.compile(r"/\s*mo(?:nth)?\b|(?:per|a)\s+month|monthly", re.IGNORECASE)

# Words that say the next amount is pay, not a budget or a deal size.
_PAY_RE = re.compile(
    r"\b(salary|salaries|compensation|pay|wage|wages|base|earnings?)\b", re.IGNORECASE
)

# Company-scale numbers, not pay: "$50M ARR", "500 employees", "Series B".
_REJECT_RE = re.compile(
    r"\b(employees|users|customers|revenue|arr|mrr|valuation|funded|raised|"
    r"members|seed|series\s+[a-z])\b",
    re.IGNORECASE,
)

_TAG_RE = re.compile(r"<[^>]+>")

# How far around an amount to look for each kind of word, in characters.
_UNIT_BEFORE = 40
_UNIT_AFTER = 20
_PAY_BEFORE = 80
_REJECT_AROUND = 30

_YEARLY = (30_000, 5_000_000)
_HOURLY = (5, 500)
_THOUSANDS_BELOW = 1000  # a bare "150" in a pay range means 150k


@dataclass(frozen=True)
class _Amount:
    signed: bool  # written with $, € or £
    value: float
    suffixed: bool  # had k or m


def _clean(text: str) -> str:
    """Plain text: entities decoded (twice, for double-escaped feeds), tags removed."""
    text = html.unescape(html.unescape(text))
    return " ".join(_TAG_RE.sub(" ", text).split())


def _amount(sign: str | None, num: str, suffix: str | None) -> _Amount | None:
    """The captured amount with its k/m suffix applied, or None if it has no digits."""
    cleaned = num.replace(",", "").strip()
    if not cleaned or not any(ch.isdigit() for ch in cleaned):
        return None
    n = float(cleaned)
    if suffix and suffix.lower() == "k":
        n *= 1000
    elif suffix and suffix.lower() == "m":
        n *= 1_000_000
    return _Amount(signed=bool(sign), value=n, suffixed=bool(suffix))


def _yearly(amounts: list[_Amount], text: str, start: int, end: int) -> list[int]:
    """Yearly figures for one match, or [] when it is not plausible pay."""
    near = text[max(0, start - _UNIT_BEFORE) : end + _UNIT_AFTER]
    small = all(a.value < _THOUSANDS_BELOW and not a.suffixed for a in amounts)

    if small and _HOURLY_RE.search(near):
        values = [a.value for a in amounts]
        if all(_HOURLY[0] <= v <= _HOURLY[1] for v in values):
            return [round(v * HOURS_PER_YEAR) for v in values]
        return []

    if _MONTHLY_RE.search(near):
        values = [a.value * MONTHS_PER_YEAR for a in amounts]
    elif small and len(amounts) > 1 and all(a.signed for a in amounts):
        # "$22.97 - $42.73": a dollar range this small is an hourly rate.
        values = [a.value for a in amounts]
        if all(_HOURLY[0] <= v <= _HOURLY[1] for v in values):
            return [round(v * HOURS_PER_YEAR) for v in values]
        return []
    else:
        any_k = any(a.suffixed for a in amounts)
        values = [
            a.value * 1000
            if a.value < _THOUSANDS_BELOW and not a.suffixed and (any_k or not a.signed)
            else a.value
            for a in amounts
        ]
    years = [round(v) for v in values]
    return years if all(_YEARLY[0] <= y <= _YEARLY[1] for y in years) else []


def _rejected(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - _REJECT_AROUND) : end + _REJECT_AROUND]
    return bool(_REJECT_RE.search(window))


def _near_pay(text: str, start: int) -> bool:
    return bool(_PAY_RE.search(text[max(0, start - _PAY_BEFORE) : start]))


def _has_currency(amounts: list[_Amount], text: str, start: int, end: int) -> bool:
    near = text[max(0, start - _UNIT_AFTER) : end + _UNIT_AFTER]
    return any(a.signed for a in amounts) or bool(_CURRENCY_RE.search(near))


def parse_comp_from_text(text: str) -> tuple[int | None, int | None]:
    """Return (min, max) extracted from free-form text, or (None, None)."""
    if not text:
        return None, None
    text = _clean(text)

    # Ranges first (most postings give one); one near a pay word wins.
    ranges: list[tuple[bool, int, int]] = []
    for m in _RANGE_RE.finditer(text):
        found = [_amount(*m.group(1, 2, 3)), _amount(*m.group(4, 5, 6))]
        amounts = [a for a in found if a is not None]
        if len(amounts) != len(found) or _rejected(text, m.start(), m.end()):
            continue
        if not _has_currency(amounts, text, m.start(), m.end()):
            continue
        years = _yearly(amounts, text, m.start(), m.end())
        if years:
            ranges.append((_near_pay(text, m.start()), min(years), max(years)))
    if ranges:
        _, lo, hi = next((r for r in ranges if r[0]), ranges[0])
        return lo, hi

    # Fall back: single amount after a money word.
    for m in _SINGLE_RE.finditer(text):
        # The money word may itself be the "$" ("$500 stipend").
        prefix = text[m.start() : m.start(2)]
        sign = "$" if any(s in prefix for s in "$€£") else None
        amount = _amount(sign, m.group(2), m.group(3))
        if amount is None or _rejected(text, m.start(), m.end()):
            continue
        years = _yearly([amount], text, m.start(), m.end())
        if years:
            return years[0], years[0]

    return None, None


def with_comp_from_description(raw: RawJob) -> RawJob:
    """`raw` with pay read from its description when the source gave none.

    Many boards (Ashby, RSS feeds, Adzuna) print the salary only in the
    description. The source's own figure always wins.
    """
    if raw.comp_min is not None or raw.comp_max is not None or not raw.description_md:
        return raw
    lo, hi = parse_comp_from_text(raw.description_md)
    if hi is None:
        return raw
    return raw.model_copy(update={"comp_min": lo, "comp_max": hi})
