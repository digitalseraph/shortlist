"""Render a profile's resume.md as a formatted PDF or Word document."""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path
from typing import Literal, get_args

from shortlist.profiles import Profile
from shortlist.tailor.pdf import render_md_to_docx, render_md_to_pdf

ExportFormat = Literal["pdf", "docx"]
EXPORT_FORMATS: tuple[ExportFormat, ...] = get_args(ExportFormat)

# Hard line breaks keep stacked lines apart (address over phone, degree over
# school); plain Markdown would join them into one paragraph.
RESUME_MARKDOWN = "markdown+hard_line_breaks"


class ResumeMissingError(FileNotFoundError):
    """The profile has no saved resume.md to export."""


def export_filename(profile: Profile, fmt: ExportFormat) -> str:
    """`Jane_Doe_Resume.pdf`, or the slug when the name has no usable characters."""
    stem = re.sub(r"[^A-Za-z0-9]+", "_", profile.display_name).strip("_") or profile.slug
    return f"{stem}_Resume.{fmt}"


def pdf_page_count(path: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(path).pages)


def _set_docx_properties(path: Path, title: str, author: str) -> None:
    """pandoc's -M title would also print a Title paragraph, so set core properties after."""
    from docx import Document

    doc = Document(str(path))
    doc.core_properties.title = title
    doc.core_properties.author = author
    doc.save(str(path))


def export_resume(profile: Profile, fmt: ExportFormat) -> Path:
    """Write the formatted resume under `output/resume/` and return its path."""
    if not profile.resume_path.exists():
        raise ResumeMissingError(f"resume not found at {profile.resume_path}")
    out = profile.output_dir / "resume" / export_filename(profile, fmt)
    out.parent.mkdir(parents=True, exist_ok=True)
    title = f"{profile.display_name} Resume"
    templates = resources.files("shortlist.templates")
    if fmt == "pdf":
        with resources.as_file(templates.joinpath("resume-template.tex")) as template_path:
            render_md_to_pdf(
                profile.resume_path,
                out,
                template=template_path,
                from_format=RESUME_MARKDOWN,
                variables={"pdftitle": title, "pdfauthor": profile.display_name},
            )
    else:
        with resources.as_file(templates.joinpath("resume-reference.docx")) as reference:
            render_md_to_docx(
                profile.resume_path, out, from_format=RESUME_MARKDOWN, reference_doc=reference
            )
        _set_docx_properties(out, title, profile.display_name)
    return out
