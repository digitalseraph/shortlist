"""Turn an uploaded resume into the plain text the ranking pipeline reads.

`embed_resume_cached` calls `read_text()` on the stored file, so every accepted
format is normalised to text here. PDF extraction is lossy - the caller is
expected to show the result for review before saving it.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from pathlib import Path

from shortlist.pdf_markdown import pdf_markdown

MAX_RESUME_BYTES = 2 * 1024 * 1024
# A resume runs a few thousand characters. This is generous headroom while
# still refusing a small, highly compressible file (a zip/docx "bomb") that
# would otherwise expand into megabytes of text during extraction.
MAX_RESUME_TEXT_CHARS = 1_000_000
# python-docx parses a .docx's whole XML tree into memory before yielding a
# single paragraph, so MAX_RESUME_TEXT_CHARS alone is too late: a small zip
# can already have cost hundreds of MB by the time the first paragraph is
# checked. Reading the zip's central directory (no decompression) catches
# that before `Document(...)` is ever called.
MAX_RESUME_UNCOMPRESSED_BYTES = 32 * 1024 * 1024

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"  # a .docx is a zip container
# What PDF extractors emit for a glyph they cannot map to a character: NUL from
# a broken ToUnicode entry, or the replacement/non-characters some substitute.
_UNREADABLE = re.compile("[\x00�￾]")


class UnsupportedResumeError(ValueError):
    """The upload is not a resume we can read."""


def _as_text(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsupportedResumeError("file is not valid UTF-8 text") from exc


def _join_capped(parts: Iterable[str], sep: str) -> str:
    """Join `parts`, raising as soon as the running total exceeds the cap.

    Checks the running total piece by piece instead of joining first and
    measuring after, so a file that decompresses into something huge is
    rejected before that huge string is ever fully materialised.
    """
    out: list[str] = []
    total = 0
    for part in parts:
        total += len(part)
        if total > MAX_RESUME_TEXT_CHARS:
            raise UnsupportedResumeError(
                f"extracted text is larger than {MAX_RESUME_TEXT_CHARS:,} characters"
            )
        out.append(part)
    return sep.join(out).strip()


def _tidy_layout(text: str) -> str:
    """Drop the column padding layout mode adds, keeping at most one blank line."""
    lines = (" ".join(line.split()) for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _pypdf_pages(data: bytes) -> Iterator[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    # Plain mode starts a new line for every separately placed run of text,
    # and Google Docs places each word on its own, giving one word per line.
    # Layout mode groups text by position on the page instead.
    for page in reader.pages:
        yield _tidy_layout(page.extract_text(extraction_mode="layout") or "")


def _pdfium_pages(data: bytes) -> Iterator[str]:
    import pypdfium2 as pdfium  # type: ignore[import-untyped]

    pdf = pdfium.PdfDocument(data)
    try:
        for page in pdf:
            yield _tidy_layout(page.get_textpage().get_text_range())
    finally:
        pdf.close()


def _unreadable_count(text: str) -> int:
    return len(_UNREADABLE.findall(text))


def _from_pdf(data: bytes) -> str:
    if not data.startswith(_PDF_MAGIC):
        raise UnsupportedResumeError("file does not look like a PDF")

    try:
        text = _join_capped(_pypdf_pages(data), "\n\n")
        if _UNREADABLE.search(text):
            # Word exports small caps as glyphs mapped to NUL, keeping the real
            # letters in /ActualText. pypdf ignores ActualText; pdfium reads it.
            fallback = _join_capped(_pdfium_pages(data), "\n\n")
            if _unreadable_count(fallback) < _unreadable_count(text):
                text = fallback
        return pdf_markdown(_UNREADABLE.sub("", text))
    except UnsupportedResumeError:
        raise
    except Exception as exc:
        raise UnsupportedResumeError("file could not be read as a PDF") from exc


def _from_docx(data: bytes) -> str:
    if not data.startswith(_ZIP_MAGIC):
        raise UnsupportedResumeError("file does not look like a .docx")
    from docx import Document

    from shortlist.docx_text import docx_markdown

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            uncompressed = sum(info.file_size for info in zf.infolist())
        if uncompressed > MAX_RESUME_UNCOMPRESSED_BYTES:
            raise UnsupportedResumeError(
                "uncompressed content is larger than "
                f"{MAX_RESUME_UNCOMPRESSED_BYTES // (1024 * 1024)} MB"
            )
        doc = Document(io.BytesIO(data))
        # Reads tables too: many resume templates put everything in layout tables.
        return _join_capped(docx_markdown(doc), "\n")
    except UnsupportedResumeError:
        raise
    except Exception as exc:
        raise UnsupportedResumeError("file could not be read as a .docx") from exc


def extract_text(data: bytes, filename: str) -> str:
    """Extract resume text, validating by extension and by leading bytes."""
    if len(data) > MAX_RESUME_BYTES:
        raise UnsupportedResumeError(f"file is larger than {MAX_RESUME_BYTES // (1024 * 1024)} MB")
    suffix = Path(filename).suffix.lower()
    if suffix in (".md", ".txt"):
        return _as_text(data)
    if suffix == ".pdf":
        return _from_pdf(data)
    if suffix == ".docx":
        return _from_docx(data)
    raise UnsupportedResumeError(f"unsupported file type {suffix or filename!r}")
