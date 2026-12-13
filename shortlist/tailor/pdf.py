"""Pandoc subprocess wrapper.

If pandoc (or, for PDF, pdflatex) is missing on PATH, raise PandocMissingError.
Callers treat that as a soft failure — MD outputs are still useful.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


class PandocMissingError(RuntimeError):
    pass


class PandocRenderError(RuntimeError):
    pass


def _check_tools(*, latex: bool = True) -> None:
    if not shutil.which("pandoc"):
        raise PandocMissingError("pandoc not found on PATH")
    if latex and not shutil.which("pdflatex"):
        raise PandocMissingError("pdflatex not found on PATH (install texlive-core)")


def _run_pandoc(cmd: list[str]) -> None:
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=60)
    except subprocess.CalledProcessError as e:
        raise PandocRenderError(f"pandoc failed: {e.stderr.strip()}") from e


def render_md_to_pdf(
    md_path: Path,
    pdf_path: Path,
    *,
    template: Path | None = None,
    from_format: str = "markdown",
    variables: dict[str, str] | None = None,
) -> None:
    """`variables` fill `$name$` slots in the template (pandoc `-V`)."""
    _check_tools()
    cmd = ["pandoc", "-f", from_format, str(md_path), "-o", str(pdf_path), "--pdf-engine=pdflatex"]
    if template is not None:
        cmd.extend(["--template", str(template)])
    for name, value in (variables or {}).items():
        cmd.extend(["-V", f"{name}={value}"])
    _run_pandoc(cmd)


def render_md_to_docx(
    md_path: Path,
    docx_path: Path,
    *,
    from_format: str = "markdown",
    reference_doc: Path | None = None,
) -> None:
    """Word output needs only pandoc, no LaTeX. `reference_doc` supplies styles and page setup."""
    _check_tools(latex=False)
    cmd = ["pandoc", "-f", from_format, str(md_path), "-o", str(docx_path)]
    if reference_doc is not None:
        cmd.extend(["--reference-doc", str(reference_doc)])
    _run_pandoc(cmd)
