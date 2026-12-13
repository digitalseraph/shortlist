"""Build shortlist/templates/resume-reference.docx, the Word styles for resume export.

    python scripts/build_resume_reference_docx.py

Starts from pandoc's own reference.docx (so every style pandoc emits exists)
and sets US Letter, 0.6 in margins, Arial body text and blue headings to match
resume-template.tex. Rerun after changing the values below.
"""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

from docx import Document
from docx.shared import Inches, Pt, RGBColor

OUT = Path(__file__).resolve().parents[1] / "shortlist" / "templates" / "resume-reference.docx"
ACCENT = RGBColor(31, 74, 125)  # same as \definecolor{accent} in resume-template.tex
FONT = "Arial"
# style name -> (size in pt, bold, accent colour)
STYLES = {
    "Normal": (10.5, False, False),
    "Body Text": (10.5, False, False),
    "First Paragraph": (10.5, False, False),
    "Compact": (10.5, False, False),
    "Heading 1": (20, True, True),
    "Heading 2": (13, True, True),
    "Heading 3": (11, True, False),
}


def main() -> None:
    default = subprocess.run(
        ["pandoc", "--print-default-data-file", "reference.docx"],
        check=True,
        capture_output=True,
    ).stdout
    doc = Document(io.BytesIO(default))

    for section in doc.sections:
        section.page_width, section.page_height = Inches(8.5), Inches(11)
        for side in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
            setattr(section, side, Inches(0.6))

    for name, (size, bold, accent) in STYLES.items():
        font = doc.styles[name].font
        font.name, font.size, font.bold = FONT, Pt(size), bold
        font.color.rgb = ACCENT if accent else RGBColor(0, 0, 0)

    doc.save(str(OUT))
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
