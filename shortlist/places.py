"""US place names for search-location validation and autocomplete.

The list is shortlist/data/us_places.txt, built by scripts/build_us_places.py
from GeoNames (CC BY 4.0): one "City, ST" per line, largest places first.
"""

from __future__ import annotations

import importlib.resources
import re
from functools import cache

REMOTE = "Remote"
MIN_QUERY_CHARS = 2


def _normalise(text: str) -> str:
    return " ".join(text.split()).lower()


@cache
def _index() -> tuple[tuple[str, str], ...]:
    """(lowercase, display) pairs: Remote first, then largest places first."""
    data = importlib.resources.files("shortlist").joinpath("data/us_places.txt")
    names = [REMOTE, *data.read_text(encoding="utf-8").splitlines()]
    return tuple((n.lower(), n) for n in names if n)


@cache
def _lookup() -> dict[str, str]:
    # Built from the end so that, for names differing only in case, the
    # earlier (larger) place wins.
    return {low: name for low, name in reversed(_index())}


def canonical(name: str) -> str | None:
    """The list's spelling of `name`, or None when it is not a known place."""
    return _lookup().get(_normalise(name))


def suggest(query: str, limit: int = 10) -> list[str]:
    """Places starting with `query`, then places containing it."""
    q = _normalise(query)
    if len(q) < MIN_QUERY_CHARS:
        return []
    prefix = [name for low, name in _index() if low.startswith(q)]
    contains = [name for low, name in _index() if q in low and not low.startswith(q)]
    return (prefix + contains)[:limit]


# A location naming the US anywhere is open to the US: "Remote, Canada; Remote,
# United States", "London, UK; San Francisco, CA". State codes and "US" are
# matched in capitals so "Remote, Canada" is not read as California.
_US = re.compile(
    r"\b(?:US|USA|U\.S\.(?:A\.)?|U\.S|"
    r"AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|"
    r"MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)"
    r"(?![\w.])|(?i:\bunited states\b|(?<!latin )(?<!south )\bamericas?\b)"
)
# Countries, regions and cities that tech job boards list for remote roles abroad.
_ABROAD = re.compile(
    r"\b(?:united kingdom|uk|england|scotland|london|ireland|dublin|europe|emea|eu|apac|"
    r"asia|latam|latin america|south america|canada|toronto|vancouver|montreal|mexico|"
    r"brazil|argentina|colombia|chile|peru|costa rica|india|bengaluru|bangalore|hyderabad|"
    r"pune|gurugram|gurgaon|singapore|japan|tokyo|australia|sydney|melbourne|new zealand|"
    r"germany|berlin|munich|france|paris|spain|madrid|barcelona|portugal|lisbon|poland|"
    r"warsaw|netherlands|amsterdam|sweden|stockholm|switzerland|zurich|austria|vienna|"
    r"israel|tel aviv|south korea|korea|seoul|philippines|greece|italy|denmark|norway|"
    r"finland|belgium|czech republic|czechia|romania|ukraine|serbia|belgrade|china|"
    r"hong kong|taiwan|vietnam|indonesia|malaysia|thailand|turkey|uae|dubai|"
    r"south africa|nigeria|kenya|egypt|estonia|lithuania|latvia|hungary|bulgaria|croatia)\b",
    re.IGNORECASE,
)


def outside_us(location: str) -> bool:
    """True when `location` names places abroad and nowhere in the US.

    "Remote", "Worldwide" and "" name no country, so they are not abroad.
    """
    return bool(_ABROAD.search(location)) and not _US.search(location)
