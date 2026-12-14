"""Turn the plain text pulled from a PDF resume into markdown.

PDF extraction gives lines as they were laid out on the page: ALL CAPS
section titles, bullet glyphs (●, •, ▪), and sentences broken wherever the
line ran out of width. This rebuilds the structure the resume editor and the
PDF/Word export expect:

- the first line (the name) becomes `# Name`
- an ALL CAPS line becomes a `## Section` heading
- a role line ending in years ("Teacher - 2021-2025") becomes `### ...`
- bullet glyphs become `- ` bullets
- a line the page wrapped is joined back onto the line before it

Text that already has markdown headings is returned as is.
"""

from __future__ import annotations

import re

_BULLET = re.compile(r"^\s*[●•▪◦‣∙·*]\s+|^\s*-\s+")
_YEARS_AT_END = re.compile(
    r"(19|20)\d{2}\s*(?:-|–|to)\s*(?:(19|20)\d{2}|present|current)\s*$|(19|20)\d{2}\s*$",
    re.IGNORECASE,
)
_WRAPPED = 60  # a line at least this long most likely ran out of page width
_SMALL_WORDS = {"and", "of", "the", "for", "in", "to", "a", "an", "on", "or"}


def _is_caps_heading(line: str) -> bool:
    letters = [c for c in line if c.isalpha()]
    return (
        len(letters) >= 2
        and line == line.upper()
        and len(line) <= 50
        and "|" not in line
        and not any(c.isdigit() for c in line)
    )


def _title(line: str) -> str:
    words = line.lower().split()
    return " ".join(
        w if (i and w in _SMALL_WORDS) or not w[:1].isalpha() else w[:1].upper() + w[1:]
        for i, w in enumerate(words)
    )


def _looks_like_a_name(line: str) -> bool:
    return len(line.split()) <= 4 and not re.search(r"[\d:,@|]", line)


def _joins(prev: str, line: str) -> bool:
    """Is `line` the rest of `prev`, cut off by the page width?"""
    if " | " in prev or " | " in line:
        return False  # pipe-separated lists are one item group per line
    if line[:1].islower():
        return True
    return len(prev) >= _WRAPPED and not prev.endswith((".", ":", ";", "!", "?"))


def pdf_markdown(text: str) -> str:
    if re.search(r"^#{1,3} ", text, re.MULTILINE):
        return text.strip()
    out: list[str] = []
    kinds: list[str] = []  # what each `out` line is: name, heading, text, bullet, blank
    raw_prev = ""
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            out.append("")
            kinds.append("blank")
            raw_prev = ""
            continue
        if not any(k != "blank" for k in kinds) and _looks_like_a_name(line):
            out.append(f"# {_title(line) if line == line.upper() else line}")
            kinds.append("name")
        elif _BULLET.match(line):
            out.append(f"- {_BULLET.sub('', line, count=1)}")
            kinds.append("bullet")
        elif _is_caps_heading(line):
            out.append(f"## {_title(line)}")
            kinds.append("heading")
        elif kinds and kinds[-1] in ("text", "bullet") and _joins(raw_prev, line):
            out[-1] = f"{out[-1]} {line}"
        elif _YEARS_AT_END.search(line) and len(line) <= 90:
            out.append(f"### {line}")
            kinds.append("heading")
        else:
            out.append(line)
            kinds.append("text")
        raw_prev = line
    return _tidy(out, kinds)


def _tidy(out: list[str], kinds: list[str]) -> str:
    """One blank line before each heading, never two blanks in a row."""
    lines: list[str] = []
    for line, kind in zip(out, kinds, strict=True):
        if kind == "heading" and lines and lines[-1] != "":
            lines.append("")
        if kind == "blank" and (not lines or lines[-1] == ""):
            continue
        lines.append(line)
    return "\n".join(lines).strip()
