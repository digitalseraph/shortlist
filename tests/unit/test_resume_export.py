"""Formatted resume export: which renderer runs, with what, and where it writes."""

from __future__ import annotations

from pathlib import Path

import pytest

import shortlist.resume_export as resume_export
from shortlist import profiles
from shortlist.resume_export import ResumeMissingError, export_filename, export_resume


@pytest.fixture
def prof(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> profiles.Profile:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    p = profiles.create("sam", "Samantha Cooper")
    p.resume_path.write_text("# Samantha Cooper\n\n- PACS\n")
    return p


def test_filename_comes_from_display_name(prof: profiles.Profile) -> None:
    assert export_filename(prof, "pdf") == "Samantha_Cooper_Resume.pdf"


def test_filename_falls_back_to_slug_when_name_has_no_letters(prof: profiles.Profile) -> None:
    odd = profiles.Profile(**{**prof.__dict__, "display_name": "!!!"})
    assert export_filename(odd, "docx") == "sam_Resume.docx"


def test_pdf_uses_resume_template_and_hard_line_breaks(
    prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[dict[str, object]] = []

    def fake_pdf(
        md: Path, out: Path, *, template: Path, from_format: str, variables: dict[str, str]
    ) -> None:
        calls.append(
            {
                "md": md,
                "template": template.name,
                "from_format": from_format,
                "variables": variables,
            }
        )
        out.write_bytes(b"%PDF-")

    monkeypatch.setattr(resume_export, "render_md_to_pdf", fake_pdf)
    out = export_resume(prof, "pdf")

    assert out == prof.output_dir / "resume" / "Samantha_Cooper_Resume.pdf"
    assert out.read_bytes() == b"%PDF-"
    assert calls == [
        {
            "md": prof.resume_path,
            "template": "resume-template.tex",
            "from_format": "markdown+hard_line_breaks",
            "variables": {
                "pdftitle": "Samantha Cooper Resume",
                "pdfauthor": "Samantha Cooper",
            },
        }
    ]


def test_docx_uses_reference_doc_and_sets_properties(
    prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docx import Document

    calls: list[tuple[Path, str, str]] = []

    def fake_docx(md: Path, out: Path, *, from_format: str, reference_doc: Path) -> None:
        calls.append((md, from_format, reference_doc.name))
        Document().save(str(out))

    monkeypatch.setattr(resume_export, "render_md_to_docx", fake_docx)
    out = export_resume(prof, "docx")

    assert out.name == "Samantha_Cooper_Resume.docx"
    assert calls == [(prof.resume_path, "markdown+hard_line_breaks", "resume-reference.docx")]
    props = Document(str(out)).core_properties
    assert props.title == "Samantha Cooper Resume"
    assert props.author == "Samantha Cooper"


def test_pdf_page_count(tmp_path: Path) -> None:
    pytest.importorskip("reportlab")
    from reportlab.pdfgen.canvas import Canvas

    pdf = tmp_path / "two.pdf"
    canvas = Canvas(str(pdf))
    canvas.drawString(72, 720, "one")
    canvas.showPage()
    canvas.drawString(72, 720, "two")
    canvas.save()
    assert resume_export.pdf_page_count(pdf) == 2


def test_missing_resume_raises(prof: profiles.Profile) -> None:
    prof.resume_path.unlink()
    with pytest.raises(ResumeMissingError):
        export_resume(prof, "pdf")


def test_filename_names_a_resume_that_is_neither_main_nor_active(prof: profiles.Profile) -> None:
    assert export_filename(prof, "pdf", "v2") == "Samantha_Cooper_Resume_v2.pdf"
    assert export_filename(prof, "pdf", "main") == "Samantha_Cooper_Resume.pdf"


def test_active_resume_gets_its_own_file_on_disk(prof: profiles.Profile) -> None:
    """Main and an active v2 must not share one output file."""
    from shortlist import resumes

    resumes.save(prof, "v2", "# Two")
    resumes.set_active(prof, "v2")
    active = profiles.load("sam")
    assert export_filename(active, "docx", "v2") == "Samantha_Cooper_Resume_v2.docx"
    assert export_filename(active, "docx") == "Samantha_Cooper_Resume_v2.docx"
    assert export_filename(active, "docx", "main") == "Samantha_Cooper_Resume.docx"


def test_export_renders_the_named_resume(
    prof: profiles.Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    from shortlist import resumes

    v2 = resumes.save(prof, "v2", "# Two")
    seen: list[Path] = []

    def fake_pdf(md: Path, out: Path, **_: object) -> None:
        seen.append(md)
        out.write_bytes(b"%PDF-")

    monkeypatch.setattr(resume_export, "render_md_to_pdf", fake_pdf)
    out = export_resume(prof, "pdf", "v2")
    assert seen == [v2]
    assert out.name == "Samantha_Cooper_Resume_v2.pdf"


def test_export_of_a_missing_named_resume_raises(prof: profiles.Profile) -> None:
    with pytest.raises(ResumeMissingError):
        export_resume(prof, "pdf", "nope")
