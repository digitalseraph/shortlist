"""Plain text pulled from a PDF resume becomes readable markdown."""

from __future__ import annotations

from shortlist.pdf_markdown import pdf_markdown

PDF_TEXT = """JANE DOE

Atlanta, Georgia
555.123.4567 | jane@example.com

PROFESSIONAL SUMMARY

Certified educator with over seven years of classroom experience in secondary education and
additional experience in elementary instructional support. Skilled in curriculum design and
differentiated instruction.

PROFESSIONAL EXPERIENCE

French Teacher (Teacher of Record) - 2021-2025
Lincoln High School – Atlanta, GA

● Designed and delivered standards-based instruction for French I–IV
● Built a positive classroom culture centered on immersion and cultural
literacy
• Collaborated in curriculum planning

SKILLS

Standards-Based Instruction | Curriculum Design | Classroom Management
Cross-Cultural Communication | Technology Integration
"""


def _md() -> str:
    return pdf_markdown(PDF_TEXT)


def test_name_becomes_the_title() -> None:
    assert _md().splitlines()[0] == "# Jane Doe"


def test_all_caps_lines_become_section_headings() -> None:
    md = _md()
    assert "## Professional Summary" in md
    assert "## Professional Experience" in md
    assert "## Skills" in md


def test_role_with_years_becomes_a_job_heading() -> None:
    assert "### French Teacher (Teacher of Record) - 2021-2025" in _md()


def test_bullet_glyphs_become_markdown_bullets() -> None:
    md = _md()
    assert "- Designed and delivered standards-based instruction for French I–IV" in md
    assert "- Collaborated in curriculum planning" in md
    assert "●" not in md and "•" not in md


def test_wrapped_lines_are_joined() -> None:
    md = _md()
    assert (
        "Certified educator with over seven years of classroom experience in secondary education "
        "and additional experience in elementary instructional support."
    ) in md
    assert "- Built a positive classroom culture centered on immersion and cultural literacy" in md


def test_short_lines_and_pipe_lists_stay_separate() -> None:
    md = _md()
    assert "Lincoln High School – Atlanta, GA" in md.splitlines()
    assert "Cross-Cultural Communication | Technology Integration" in md.splitlines()


def test_existing_markdown_is_left_alone() -> None:
    text = "# Jane Doe\n\n## Skills\n\n- Teaching\n"
    assert pdf_markdown(text) == text.strip()
