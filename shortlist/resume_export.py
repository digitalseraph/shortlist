"""Render a profile's resume.md as a formatted PDF or Word document."""

from __future__ import annotations

import re
from importlib import resources
from pathlib import Path
from typing import Literal, get_args

from shortlist import resumes
from shortlist.profiles import Profile
from shortlist.tailor.pdf import render_md_to_docx, render_md_to_pdf

ExportFormat = Literal["pdf", "docx"]
EXPORT_FORMATS: tuple[ExportFormat, ...] = get_args(ExportFormat)

# Hard line breaks keep stacked lines apart (address over phone, degree over
# school); plain Markdown would join them into one paragraph.
RESUME_MARKDOWN = "markdown+hard_line_breaks"


class ResumeMissingError(FileNotFoundError):
    """The profile has no saved resume.md to export."""


def export_filename(profile: Profile, fmt: ExportFormat, resume: str | None = None) -> str:
    """`Jane_Doe_Resume.pdf` for "main", `Jane_Doe_Resume_v2.pdf` for v2.

    `resume` defaults to the active one. Every resume gets its own file, so
    exporting one never overwrites another's. The name falls back to the slug
    when the display name has no usable characters.
    """
    name = resume or profile.active_resume
    stem = re.sub(r"[^A-Za-z0-9]+", "_", profile.display_name).strip("_") or profile.slug
    suffix = "" if name == resumes.MAIN else f"_{resumes.validate_name(name)}"
    return f"{stem}_Resume{suffix}.{fmt}"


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


def export_resume(profile: Profile, fmt: ExportFormat, resume: str | None = None) -> Path:
    """Write resume `resume` (default: the active one) formatted under `output/resume/`."""
    source = profile.resume_path if resume is None else resumes.path_for(profile, resume)
    if not source.exists():
        raise ResumeMissingError(f"resume not found at {source}")
    out = profile.output_dir / "resume" / export_filename(profile, fmt, resume)
    out.parent.mkdir(parents=True, exist_ok=True)
    title = f"{profile.display_name} Resume"
    templates = resources.files("shortlist.templates")
    if fmt == "pdf":
        with resources.as_file(templates.joinpath("resume-template.tex")) as template_path:
            render_md_to_pdf(
                source,
                out,
                template=template_path,
                from_format=RESUME_MARKDOWN,
                variables={"pdftitle": title, "pdfauthor": profile.display_name},
            )
    else:
        with resources.as_file(templates.joinpath("resume-reference.docx")) as reference:
            render_md_to_docx(source, out, from_format=RESUME_MARKDOWN, reference_doc=reference)
        _set_docx_properties(out, title, profile.display_name)
    return out
