"""Flags: things in a posting worth knowing before applying (on-call, travel...).

A handful of regexes over the title and description. Each rule first checks
for a plain word it cannot match without ("travel", "hybrid"), which skips
most regex work, and results are remembered per job and text, so filtering
thousands of jobs by flag is slow only the first time.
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
# Each rule: the flag, words its regex cannot match without (lowercase), the regex.
_RULES: tuple[tuple[Flag, tuple[str, ...], re.Pattern[str]], ...] = (
    (
        Flag("on_call", "On-call or 24/7", "caution"),
        ("call", "24", "clock"),
        _rx(
            # Not "no on-call required".
            r"""(?<! \bno \s) (?<! \bnot \s) \b on[- ]call \b | \b 24\s*/\s*7 \b | \b 24\s*x\s*7 \b
            | \b around[- ]the[- ]clock \b"""
        ),
    ),
    (
        Flag("tier3", "Tier 3 support", "info"),
        ("tier", "level"),
        # "Level 3" alone is too loose ("Level III trauma center").
        _rx(r"\b tier[- ]?(?:iii|3) \b | \b level[- ]?(?:iii|3) \s+ support \b"),
    ),
    (
        Flag("cert_after_hire", "Certification after hire", "info"),
        ("certif",),
        _rx(
            r"""\b obtain(?:s|ed|ing)? \b [^.\n]{0,60}? \b certifi(?:cation|ed) \b
            | \b certifi(?:cation|ed) \b [^.\n]{0,40}?
                \b within \s+ \w+ \s+ (?:day|week|month|year)s? \b
            | \b become \s+ certified \b"""
        ),
    ),
    (
        Flag("shifts", "Nights or weekends", "caution"),
        ("night", "evening", "weekend", "rotating"),
        _rx(
            r"""\b (?:night|overnight|evening|weekend|rotating)s? \s+
                (?:shifts? | hours | work | rotation | coverage) \b
            | \b nights \s+ and \s+ weekends \b
            | \b weekends \s+ and \s+ holidays \b"""
        ),
    ),
    (
        Flag("hybrid", "Hybrid", "info"),
        ("hybrid",),
        _rx(r"\b hybrid \b (?! \s+ (?:cloud|infrastructure|architecture) \b)"),
    ),
    (
        Flag("onsite_only", "Onsite only", "caution"),
        ("only", "100", "fully", "remote"),
        _rx(
            r"""\b (?:on-?\s?site | in[- ]office | in[- ]person) \s+ only \b
            | \b 100\s*% \s+ (?:on-?\s?site | in[- ]office | in[- ]person) \b
            | \b fully \s+ on-?\s?site \b
            | \b not \s+ (?:a \s+)? remote \b
            | \b no \s+ remote \b (?! \s+ (?:work \s+)? restrictions? \b)"""
        ),
    ),
)

# "25% travel", "travel up to 25% of the time", "Travel: 25%". The percent
# sits right by the word travel, so "travel to office, bonus 10%" is no match.
_TRAVEL_PCT = _rx(
    r"""(?<![\d.]) (\d{1,3}) \s*% \s* (?:of \s+ (?:the \s+)? time \s+)? travel
    | \b travel \s* (?:(?:is|required|requirements?) \s*)? :? \s*
        (?:(?:up \s+ to | approximately | about | around) \s+)? (\d{1,3}) \s*%"""
)
_TRAVEL = _rx(
    r"""\b travel \s+ (?:is \s+)? required \b
    | \b requires? \s+ (?:\w+ \s+)? travel \b
    | \b willing(?:ness)? \s+ to \s+ travel \b
    | \b must \s+ (?:be \s+ able \s+ to \s+)? travel \b"""
)
_NO_TRAVEL = _rx(r"\b no \s+ travel \b")
# Full stops that end a sentence, not the one in "2.5%".
_SENTENCE_END = re.compile(r"(?<!\d)\.|\.(?!\d)|[!?;\n]")


def _travel(text: str) -> Flag | None:
    """A travel flag, with its percent when one is given. "No travel" or "0%"
    rules out travel only in its own sentence."""
    mentioned = False
    for sentence in _SENTENCE_END.split(text):
        pcts = [int(a or b) for a, b in _TRAVEL_PCT.findall(sentence)]
        if _NO_TRAVEL.search(sentence) or 0 in pcts:
            continue
        if pcts:
            return Flag("travel", f"Travel {pcts[0]}%", "caution")
        mentioned = mentioned or bool(_TRAVEL.search(sentence))
    return Flag("travel", "Travel", "caution") if mentioned else None


# Flags already found, by (job id, hash of its text). Only small keys are
# kept, never the text; cleared when it grows past _CACHE_MAX.
_CACHE: dict[tuple[int | None, int], tuple[Flag, ...]] = {}
_CACHE_MAX = 100_000

# Flag keys the job list can hide jobs by, with their labels.
CAUTIONS: tuple[tuple[str, str], ...] = (
    ("on_call", "On-call"),
    ("travel", "Travel"),
    ("shifts", "Nights or weekends"),
    ("onsite_only", "Onsite only"),
)


def _find(text: str) -> tuple[Flag, ...]:
    low = text.lower()
    flags = [flag for flag, words, rx in _RULES if any(w in low for w in words) and rx.search(text)]
    if "travel" in low and (travel := _travel(text)):
        flags.append(travel)
    return tuple(flags)


def job_flags(job: Job) -> list[Flag]:
    """Flags found in the job's title and description, in a fixed order."""
    text = f"{job.title}\n{job.description_md or ''}"
    key = (job.id, hash(text))
    found = _CACHE.get(key)
    if found is None:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        found = _CACHE[key] = _find(text)
    return list(found)
