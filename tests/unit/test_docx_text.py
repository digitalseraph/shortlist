"""Word resumes built from layout tables (a common template style) read as markdown."""

from __future__ import annotations

import io

from docx import Document

from shortlist.docx_text import docx_markdown
from shortlist.resume_import import extract_text


def _table_resume() -> bytes:
    doc = Document()
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Jane Doe"
    doc.add_paragraph("Atlanta, GA • jane@example.com", style="Subtitle")
    doc.add_paragraph("Work Experience", style="Heading 1")

    job = doc.add_table(rows=3, cols=2)
    job.cell(0, 0).text = "Senior Engineer"
    job.cell(0, 1).text = "5/2020 - Present"
    company = job.cell(1, 0).merge(job.cell(1, 1))  # spans both columns
    company.text = "Acme Corp, Atlanta, GA"
    details = job.cell(2, 0).merge(job.cell(2, 1))
    details.text = "Led the platform team."
    details.add_paragraph("Built the billing service", style="List Bullet")
    details.add_paragraph("Cut deploy time in half", style="List Bullet")

    doc.add_paragraph("Skills", style="Heading 1")
    outer = doc.add_table(rows=1, cols=1)
    grid = outer.cell(0, 0).add_table(rows=2, cols=2)  # nested table, as in the template
    grid.cell(0, 0).merge(grid.cell(0, 1)).text = "Languages"
    grid.cell(1, 0).text = "PHP"
    grid.cell(1, 0).add_paragraph("Ruby")
    grid.cell(1, 1).text = "SQL"
    grid.cell(1, 1).add_paragraph("HTML")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _markdown() -> str:
    return extract_text(_table_resume(), "resume.docx")


def test_text_inside_layout_tables_is_kept() -> None:
    md = _markdown()
    assert "Jane Doe" in md
    assert "Led the platform team." in md


def test_body_headings_become_markdown_headings() -> None:
    md = _markdown()
    assert "## Work Experience" in md
    assert "## Skills" in md


def test_title_and_date_row_becomes_a_job_heading() -> None:
    assert "### Senior Engineer - 5/2020 - Present" in _markdown()


def test_merged_cells_appear_once() -> None:
    assert _markdown().count("Acme Corp, Atlanta, GA") == 1


def test_list_paragraphs_become_bullets() -> None:
    md = _markdown()
    assert "- Built the billing service" in md
    assert "- Cut deploy time in half" in md


def test_nested_skill_grid_becomes_one_line() -> None:
    md = _markdown()
    assert "Languages" in md
    assert "PHP, Ruby, SQL, HTML" in md


def test_blocks_keep_document_order() -> None:
    md = _markdown()
    order = ["Jane Doe", "## Work Experience", "### Senior Engineer", "Acme Corp", "## Skills"]
    positions = [md.index(s) for s in order]
    assert positions == sorted(positions)


def test_docx_markdown_accepts_a_document() -> None:
    doc = Document(io.BytesIO(_table_resume()))
    assert "Jane Doe" in "\n".join(docx_markdown(doc))


def test_labelled_skill_row_reads_label_colon_items() -> None:
    doc = Document()
    grid = doc.add_table(rows=1, cols=2)
    grid.cell(0, 0).text = "Operating"
    grid.cell(0, 0).add_paragraph("Systems")  # a label wrapped over two lines
    grid.cell(0, 1).text = "Linux"
    for item in ("iOS", "Windows"):
        grid.cell(0, 1).add_paragraph(item)
    plain = doc.add_table(rows=1, cols=2)  # a separate grid of two item columns, no label
    plain.cell(0, 0).text = "PHP"
    plain.cell(0, 0).add_paragraph("Ruby")
    plain.cell(0, 1).text = "SQL"
    plain.cell(0, 1).add_paragraph("HTML")
    lines = list(docx_markdown(doc))
    assert "Operating Systems: Linux, iOS, Windows" in lines
    assert "PHP, Ruby, SQL, HTML" in lines


def test_every_row_of_a_labelled_skill_table_gets_its_label() -> None:
    """Once one row shows a label column, a short row (2 label lines, 2 items) is labelled too."""
    doc = Document()
    grid = doc.add_table(rows=2, cols=2)
    grid.cell(0, 0).text = "Stacks"
    for i, item in enumerate(("LAMP", "AWS", "Heroku")):
        cell = grid.cell(0, 1)
        if i == 0:
            cell.text = item
        else:
            cell.add_paragraph(item)
    grid.cell(1, 0).text = "Virtual"
    grid.cell(1, 0).add_paragraph("Machines")
    grid.cell(1, 1).text = "VirtualBox"
    grid.cell(1, 1).add_paragraph("Vagrant")
    lines = list(docx_markdown(doc))
    assert "Stacks: LAMP, AWS, Heroku" in lines
    assert "Virtual Machines: VirtualBox, Vagrant" in lines
