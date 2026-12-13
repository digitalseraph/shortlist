import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pytest

from shortlist.tailor.pdf import PandocMissingError, render_md_to_docx, render_md_to_pdf

FIXTURES = Path(__file__).parent.parent / "fixtures"


def _have(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _pdflatex_functional() -> bool:
    """Return True only if pdflatex can actually produce a PDF (format file present)."""
    if not (_have("pandoc") and _have("pdflatex")):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        md = Path(tmp) / "probe.md"
        md.write_text("hello")
        result = subprocess.run(
            ["pandoc", str(md), "-o", str(Path(tmp) / "probe.pdf"), "--pdf-engine=pdflatex"],
            capture_output=True,
            timeout=30,
        )
        return result.returncode == 0


@pytest.mark.skipif(not _pdflatex_functional(), reason="pandoc + functional pdflatex required")
def test_render_md_to_pdf_writes_pdf(tmp_path: Path):
    md = tmp_path / "in.md"
    md.write_text("# Hello\n\nThis is a test.\n")
    pdf = tmp_path / "out.pdf"
    render_md_to_pdf(md, pdf, template=FIXTURES / "pdf-template.tex")
    assert pdf.exists()
    assert pdf.stat().st_size > 0


@pytest.mark.skipif(not _pdflatex_functional(), reason="pandoc + functional pdflatex required")
def test_bundled_template_renders_bullet_lists(tmp_path: Path):
    """pandoc emits \\tightlist for compact lists; the shipped template must define it."""
    template = Path(__file__).parents[2] / "shortlist" / "templates" / "pdf-template.tex"
    md = tmp_path / "in.md"
    md.write_text("# Jane Doe\n\n## Skills\n\n- Epic Radiant\n- PACS\n  - Sectra\n")
    pdf = tmp_path / "out.pdf"
    render_md_to_pdf(md, pdf, template=template)
    assert pdf.stat().st_size > 0


@pytest.mark.skipif(not _pdflatex_functional(), reason="pandoc + functional pdflatex required")
def test_resume_template_renders_a_resume(tmp_path: Path):
    """The resume layout loads titlesec/helvet; a real render proves they resolve."""
    template = Path(__file__).parents[2] / "shortlist" / "templates" / "resume-template.tex"
    md = tmp_path / "resume.md"
    md.write_text(
        "# Jane Doe\n\nAtlanta, GA\njane@example.com\n\n## Work History\n\n"
        "### Analyst - 2024 to Current\nAcme\n\n- Did things\n  - Nested detail\n"
    )
    pdf = tmp_path / "out.pdf"
    render_md_to_pdf(md, pdf, template=template, from_format="markdown+hard_line_breaks")
    assert pdf.read_bytes().startswith(b"%PDF-")


RESUME_TEMPLATE = Path(__file__).parents[2] / "shortlist" / "templates" / "resume-template.tex"
RESUME_REFERENCE_DOCX = (
    Path(__file__).parents[2] / "shortlist" / "templates" / "resume-reference.docx"
)


@pytest.mark.skipif(not _pdflatex_functional(), reason="pandoc + functional pdflatex required")
def test_resume_template_never_hyphenates_words(tmp_path: Path):
    """A hyphen at a line end splits a keyword for parsers that don't rejoin it (pypdf)."""
    from pypdf import PdfReader

    md = tmp_path / "resume.md"
    md.write_text(
        "# Jane Doe\n\n"
        + " ".join(["Maintained documentation for interdisciplinary initiatives."] * 40)
        + "\n"
    )
    pdf = tmp_path / "out.pdf"
    render_md_to_pdf(md, pdf, template=RESUME_TEMPLATE, from_format="markdown+hard_line_breaks")
    text = "".join(page.extract_text() for page in PdfReader(pdf).pages)
    assert not re.search(r"\w-\n\w", text)


@pytest.mark.skipif(not _pdflatex_functional(), reason="pandoc + functional pdflatex required")
def test_resume_template_sets_pdf_metadata(tmp_path: Path):
    from pypdf import PdfReader

    md = tmp_path / "resume.md"
    md.write_text("# Jane Doe\n\nAnalyst\n")
    pdf = tmp_path / "out.pdf"
    render_md_to_pdf(
        md,
        pdf,
        template=RESUME_TEMPLATE,
        variables={"pdftitle": "Jane Doe Resume", "pdfauthor": "Jane Doe"},
    )
    meta = PdfReader(pdf).metadata
    assert meta is not None
    assert meta.title == "Jane Doe Resume"
    assert meta.author == "Jane Doe"


@pytest.mark.skipif(not _have("pandoc"), reason="pandoc required")
def test_resume_reference_docx_sets_letter_page_and_margins(tmp_path: Path):
    """Without a reference doc the .docx has no page setup and opens as A4 abroad."""
    md = tmp_path / "resume.md"
    md.write_text("# Jane Doe\n\n- Did things\n")
    docx = tmp_path / "out.docx"
    render_md_to_docx(md, docx, reference_doc=RESUME_REFERENCE_DOCX)
    with zipfile.ZipFile(docx) as zf:
        xml = zf.read("word/document.xml").decode()
    page_size = re.search(r"<w:pgSz [^>]*>", xml)
    margins = re.search(r"<w:pgMar [^>]*>", xml)
    assert page_size and margins
    assert 'w:w="12240"' in page_size[0] and 'w:h="15840"' in page_size[0]  # 8.5 x 11 in
    assert 'w:top="864"' in margins[0] and 'w:left="864"' in margins[0]  # 0.6 in


@pytest.mark.skipif(not _have("pandoc"), reason="pandoc required")
def test_render_md_to_docx_writes_word_file(tmp_path: Path):
    md = tmp_path / "resume.md"
    md.write_text("# Jane Doe\n\n- Did things\n")
    docx = tmp_path / "out.docx"
    render_md_to_docx(md, docx, from_format="markdown+hard_line_breaks")
    assert docx.read_bytes().startswith(b"PK")  # .docx is a zip container


def test_render_md_to_docx_raises_when_pandoc_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _c: None)
    md = tmp_path / "in.md"
    md.write_text("# x")
    with pytest.raises(PandocMissingError):
        render_md_to_docx(md, tmp_path / "out.docx")


def test_render_md_to_pdf_raises_when_pandoc_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("shutil.which", lambda _c: None)
    md = tmp_path / "in.md"
    md.write_text("# x")
    pdf = tmp_path / "out.pdf"
    with pytest.raises(PandocMissingError):
        render_md_to_pdf(md, pdf)
