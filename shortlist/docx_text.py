"""Read a Word resume as markdown, tables included.

Many resume templates lay everything out in tables: a one-cell table for the
name, one small table per job ("title | dates" on top, then rows merged across
both columns for the company and the description), and a grid of nested
tables for skills. `Document.paragraphs` only sees text outside tables, so
this walks the body in document order and reads tables too:

- Heading styles outside tables become `## ` headings; the first short line
  (usually the name) becomes `# `.
- List paragraphs become `- ` bullets.
- A merged cell is read once (python-docx returns it once per spanned column).
- A row of a title and a date becomes `### Title - Dates`.
- A row of short one-item-per-line columns (a skills grid) becomes one
  comma-separated line.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from docx.document import Document
from docx.table import Table, _Cell, _Row
from docx.text.paragraph import Paragraph

_DATE = re.compile(r"\b(\d{1,2}/\d{2,4}|(19|20)\d{2}|present|current)\b", re.IGNORECASE)
_SHORT = 40  # longest "item" in a skills column or a date cell


def _blocks(parent: Document | _Cell) -> Iterator[Paragraph | Table]:
    """Paragraphs and tables of a document body or a cell, in document order."""
    element = parent.element.body if isinstance(parent, Document) else parent._tc
    for child in element.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield Paragraph(child, parent)
        elif tag == "tbl":
            yield Table(child, parent)


def _is_list(p: Paragraph) -> bool:
    ppr = p._p.pPr
    numbered = ppr is not None and ppr.numPr is not None
    return numbered or (p.style is not None and p.style.name.startswith("List"))


def _paragraph_lines(p: Paragraph, *, in_body: bool) -> list[str]:
    style = p.style.name if p.style is not None else ""
    lines = [" ".join(part.split()) for part in p.text.split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return []
    if style == "Title":
        return [f"# {lines[0]}", *lines[1:]]
    if in_body and style.startswith("Heading"):
        return [f"## {' '.join(lines)}"]
    if _is_list(p):
        return [f"- {line}" for line in lines]
    return lines


def _cell_lines(cell: _Cell) -> list[str]:
    lines: list[str] = []
    for block in _blocks(cell):
        if isinstance(block, Paragraph):
            lines.extend(_paragraph_lines(block, in_body=False))
        else:
            lines.extend(_table_lines(block))
    return lines


def _unique_cells(row: _Row) -> list[_Cell]:
    seen: set[int] = set()
    cells: list[_Cell] = []
    for cell in row.cells:
        if id(cell._tc) not in seen:
            seen.add(id(cell._tc))
            cells.append(cell)
    return cells


def _is_heading_row(columns: list[list[str]]) -> bool:
    if len(columns) != 2 or len(columns[0]) != 1 or len(columns[1]) != 1:
        return False
    when = columns[1][0]
    return len(when) <= _SHORT and _DATE.search(when) is not None


def _is_item_grid(columns: list[list[str]]) -> bool:
    items = [line for col in columns for line in col]
    return (
        len(columns) > 1
        and any(len(col) > 1 for col in columns)
        and all(len(line) <= _SHORT and not line.startswith(("- ", "#")) for line in items)
    )


def _has_label_column(columns: list[list[str]]) -> bool:
    """A short first column (a label, maybe wrapped over lines) beside a longer list."""
    rest = sum(len(col) for col in columns[1:])
    return len(columns[0]) < rest and len(" ".join(columns[0])) <= 30


def _table_lines(table: Table) -> list[str]:
    rows = [
        [col for col in (_cell_lines(c) for c in _unique_cells(row)) if col] for row in table.rows
    ]
    # Labels belong to the table: once one row clearly has a label column, a
    # row like "Virtual / Machines | VirtualBox / Vagrant" is labelled too.
    labelled = any(_is_item_grid(cols) and _has_label_column(cols) for cols in rows)
    lines: list[str] = []
    for columns in rows:
        if not columns:
            continue
        if _is_heading_row(columns):
            lines.append(f"### {columns[0][0]} - {columns[1][0]}")
        elif _is_item_grid(columns) or (labelled and len(columns) > 1):
            label = " ".join(columns[0]).rstrip(":") if labelled else ""
            items = [line for col in (columns[1:] if label else columns) for line in col]
            joined = ", ".join(items)
            lines.append(f"{label}: {joined}" if label else joined)
        else:
            lines.extend(line for col in columns for line in col)
    return lines


def _looks_like_a_name(line: str) -> bool:
    return (
        len(line.split()) <= 4
        and not line.startswith(("#", "-"))
        and not re.search(r"[\d:,@]", line)
    )


def docx_markdown(doc: Document) -> Iterator[str]:
    """Yield the resume's markdown lines, with a blank line before each heading."""
    first = True
    for block in _blocks(doc):
        if isinstance(block, Paragraph):
            lines = _paragraph_lines(block, in_body=True)
        else:
            lines = _table_lines(block)
        for line in lines:
            if first and _looks_like_a_name(line):
                line = f"# {line}"
            if line.startswith("#") and not first:
                yield ""
            first = False
            yield line
