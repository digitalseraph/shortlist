"""Flags: things in a posting worth knowing before applying (on-call, travel...).

Pure and cheap: a handful of regexes over the title and description, so the
job list can flag every row.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from shortlist.models import Job

FlagKind = Literal["caution", "info"]


@dataclass(frozen=True)
class Flag:
    key: str
    label: str
    kind: FlagKind


def _rx(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE | re.VERBOSE)


# "Within a sentence": up to N characters that aren't a full stop or newline.
_RULES: tuple[tuple[Flag, re.Pattern[str]], ...] = (
    (
        Flag("on_call", "On-call or 24/7", "caution"),
        _rx(
            r"""\b on[- ]call \b | \b 24\s*/\s*7 \b | \b 24\s*x\s*7 \b
            | \b around[- ]the[- ]clock \b"""
        ),
    ),
    (
        Flag("tier3", "Tier 3 support", "info"),
        # "Level 3" alone is too loose ("Level III trauma center").
        _rx(r"\b tier[- ]?(?:iii|3) \b | \b level[- ]?(?:iii|3) \s+ support \b"),
    ),
    (
        Flag("cert_after_hire", "Certification after hire", "info"),
        _rx(
            r"""\b obtain(?:s|ed|ing)? \b [^.\n]{0,60}? \b certifi(?:cation|ed) \b
            | \b certifi(?:cation|ed) \b [^.\n]{0,40}?
                \b within \s+ \w+ \s+ (?:day|week|month|year)s? \b
            | \b become \s+ certified \b"""
        ),
    ),
    (
        Flag("shifts", "Nights or weekends", "caution"),
        _rx(
            r"""\b (?:night|overnight|evening|weekend|rotating)s? \s+
                (?:shifts? | hours | work | rotation | coverage) \b
            | \b nights \s+ and \s+ weekends \b
            | \b weekends \s+ and \s+ holidays \b"""
        ),
    ),
    (Flag("hybrid", "Hybrid", "info"), _rx(r"\b hybrid \b")),
    (
        Flag("onsite_only", "Onsite only", "caution"),
        _rx(
            r"""\b (?:on-?\s?site | in[- ]office | in[- ]person) \s+ only \b
            | \b 100\s*% \s+ (?:on-?\s?site | in[- ]office | in[- ]person) \b
            | \b fully \s+ on-?\s?site \b
            | \b not \s+ (?:a \s+)? remote \b
            | \b no \s+ remote \b"""
        ),
    ),
)

# "25% travel", "travel up to 25% of the time", "Travel: 25%".
_TRAVEL_PCT = _rx(
    r"""(\d{1,3}) \s*% \s* (?:of \s+ (?:the \s+)? time \s+)? travel
    | \b travel \b [^.\n%]{0,40}? (\d{1,3}) \s*%"""
)
_TRAVEL = _rx(
    r"""\b travel \s+ (?:is \s+)? required \b
    | \b requires? \s+ (?:\w+ \s+)? travel \b
    | \b willing(?:ness)? \s+ to \s+ travel \b
    | \b must \s+ (?:be \s+ able \s+ to \s+)? travel \b"""
)
_NO_TRAVEL = _rx(r"\b no \s+ travel \b")


def _travel(text: str) -> Flag | None:
    if m := _TRAVEL_PCT.search(text):
        return Flag("travel", f"Travel {m.group(1) or m.group(2)}%", "caution")
    if _TRAVEL.search(text) and not _NO_TRAVEL.search(text):
        return Flag("travel", "Travel", "caution")
    return None


def job_flags(job: Job) -> list[Flag]:
    """Flags found in the job's title and description, in a fixed order."""
    text = f"{job.title}\n{job.description_md or ''}"
    flags = [flag for flag, rx in _RULES if rx.search(text)]
    if travel := _travel(text):
        flags.append(travel)
    return flags
