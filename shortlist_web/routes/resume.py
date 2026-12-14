"""Resumes: list, switch, edit, upload, copy, delete and download.

A person can keep several resumes (see `shortlist.resumes`); `?resume=name`
picks the one shown, and the active one is what ranking and tailoring read.

Upload never writes a resume. It extracts the text and hands it back for
review, because PDF extraction interleaves multi-column layouts and the only
other symptom would be quietly worse job scores - that text becomes the
embedding.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from shortlist import profiles, resumes
from shortlist.profiles import Profile
from shortlist.resume_export import (
    EXPORT_FORMATS,
    ResumeMissingError,
    export_filename,
    export_resume,
    pdf_page_count,
)
from shortlist.resume_import import MAX_RESUME_BYTES, UnsupportedResumeError, extract_text
from shortlist.resumes import ResumeError
from shortlist.tailor.pdf import PandocMissingError, PandocRenderError
from shortlist_web.routes._shared import get_env, page_context, profile_dep, saved_redirect

router = APIRouter()

UPLOAD_NOTE = (
    "We pulled this text out of your file. Check it, fix anything that looks jumbled, "
    "then press Save."
)
RERANK_NOTE = "Press Score jobs on the Jobs page so scores reflect it."


def _last_pdf_pages(profile: Profile, name: str) -> int | None:
    """Page count of the last PDF export, so the page can flag a long resume."""
    pdf = profile.output_dir / "resume" / export_filename(profile, "pdf", name)
    return pdf_page_count(pdf) if pdf.exists() else None


def _saved_text(profile: Profile, name: str) -> str:
    path = resumes.path_for(profile, name)
    return path.read_text() if path.exists() else ""


def _render(
    request: Request,
    profile: Profile,
    name: str,
    text: str,
    *,
    note: str = "",
    error: str = "",
    confirm_delete: bool = False,
    code: int = 200,
) -> HTMLResponse:
    html = (
        get_env(request)
        .get_template("resume.html")
        .render(
            **page_context(
                request,
                profile,
                resume=name,
                resumes=resumes.list_resumes(profile),
                text=text,
                note=note,
                error=error,
                confirm_delete=confirm_delete,
                pdf_pages=_last_pdf_pages(profile, name),
            )
        )
    )
    return HTMLResponse(html, status_code=code)


def _name_or_404(name: str) -> str:
    try:
        return resumes.validate_name(name)
    except ResumeError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _error(
    request: Request,
    profile: Profile,
    exc: Exception,
    name: str | None = None,
    text: str | None = None,
    *,
    code: int = 400,
) -> HTMLResponse:
    """Re-show resume `name` with the problem, writing nothing.

    `text` keeps the editor's unsaved text. An invalid `name` falls back to
    the active resume, since it can't be shown.
    """
    try:
        name = resumes.validate_name(name or profile.active_resume)
    except ResumeError:
        name = profile.active_resume
    if text is None:
        text = _saved_text(profile, name)
    return _render(request, profile, name, text, error=str(exc), code=code)


@router.get("/resume", response_class=HTMLResponse)
def resume_editor(
    request: Request,
    profile: Profile = Depends(profile_dep),
    resume: str | None = None,
    delete: bool = False,
) -> HTMLResponse:
    name = _name_or_404(resume or profile.active_resume)
    return _render(request, profile, name, _saved_text(profile, name), confirm_delete=delete)


@router.post("/resume/upload", response_class=HTMLResponse)
def upload_resume(
    request: Request,
    profile: Profile = Depends(profile_dep),
    file: UploadFile = File(...),
    resume: str = Form(resumes.MAIN),
    new_name: str = Form(""),
) -> HTMLResponse:
    """Extract and show the text for `new_name`, or else `resume`. Writes no resume."""
    name = new_name.strip() or resume
    try:
        if resumes.path_for(profile, name).exists() and new_name.strip():
            raise ResumeError(f"a resume named {name!r} already exists")
    except ResumeError as exc:
        return _error(request, profile, exc, resume)
    # Read at most one byte past the cap: extract_text's own size check is
    # its first line, before any parsing, so a too-large read already
    # triggers the same rejection without ever buffering the whole upload.
    data = file.file.read(MAX_RESUME_BYTES + 1)
    try:
        text = extract_text(data, file.filename or "")
    except UnsupportedResumeError as exc:
        return _error(request, profile, exc, resume)
    # The uploaded filename is never used to build a path.
    profile.original_resume_path.parent.mkdir(parents=True, exist_ok=True)
    profile.original_resume_path.write_bytes(data)
    return _render(request, profile, name, text, note=UPLOAD_NOTE)


_MEDIA_TYPES: dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@router.get("/resume/export.{fmt}", response_model=None)
def export_resume_file(
    request: Request,
    fmt: str,
    profile: Profile = Depends(profile_dep),
    resume: str | None = None,
) -> FileResponse | HTMLResponse:
    """Render a saved resume (default: the active one) and send it as a download."""
    if fmt not in EXPORT_FORMATS:
        raise HTTPException(status_code=404)
    name = _name_or_404(resume or profile.active_resume)
    try:
        path = export_resume(profile, fmt, name)
    except ResumeMissingError as exc:
        raise HTTPException(status_code=404, detail="save a resume first") from exc
    except PandocMissingError as exc:
        return _error(request, profile, exc, name, code=503)
    except PandocRenderError as exc:
        return _error(request, profile, exc, name, code=500)
    # The active resume is the one you send out, so its download keeps the
    # plain name even though it has its own file on disk.
    download_as = resumes.MAIN if name == profile.active_resume else name
    return FileResponse(
        path, media_type=_MEDIA_TYPES[fmt], filename=export_filename(profile, fmt, download_as)
    )


@router.post("/resume", response_class=HTMLResponse, response_model=None)
def save_resume(
    request: Request,
    profile: Profile = Depends(profile_dep),
    text: str = Form(...),
    resume: str | None = Form(None),
    next: str = Form(""),  # noqa: A002 - the form field's name
) -> HTMLResponse | RedirectResponse:
    name = resume or profile.active_resume
    try:
        resumes.save(profile, name, text)
    except ResumeError as exc:
        return _error(request, profile, exc, name, text)
    if next:
        return saved_redirect(profile, next, f"/p/{profile.slug}/resume?resume={name}")
    note = (
        "Saved. Scores update the next time you score jobs."
        if name == profile.active_resume
        else "Saved. Scores still use the resume marked in use."
    )
    return _render(request, profile, name, text, note=note)


@router.post("/resume/copy", response_class=HTMLResponse)
def copy_resume(
    request: Request,
    profile: Profile = Depends(profile_dep),
    text: str = Form(...),
    new_name: str = Form(""),
    resume: str | None = Form(None),
) -> HTMLResponse:
    """Save the editor's text under a new name, leaving the original as it was."""
    name = new_name.strip()
    try:
        resumes.save(profile, name, text, new=True)
    except ResumeError as exc:
        return _error(request, profile, exc, resume, text)
    return _render(request, profile, name, text, note=f"Saved as {name}.")


@router.post("/resume/use", response_class=HTMLResponse)
def use_resume(
    request: Request,
    profile: Profile = Depends(profile_dep),
    resume: str = Form(...),
) -> HTMLResponse:
    """Make `resume` the one ranking and tailoring read."""
    try:
        resumes.set_active(profile, resume)
    except ResumeError as exc:
        return _error(request, profile, exc)
    profile = profiles.load(profile.slug)
    note = f"Now using {resume}. {RERANK_NOTE}"
    return _render(request, profile, resume, _saved_text(profile, resume), note=note)


@router.post("/resume/delete", response_class=HTMLResponse)
def delete_resume(
    request: Request,
    profile: Profile = Depends(profile_dep),
    resume: str = Form(...),
    confirm: str = Form(""),
) -> HTMLResponse:
    """Delete a spare resume. The typed name is the confirmation."""
    try:
        if confirm.strip() != resume:
            raise ResumeError(f"type {resume} exactly to confirm")
        resumes.delete(profile, resume)
    except ResumeError as exc:
        return _error(request, profile, exc, resume)
    name = profile.active_resume
    return _render(request, profile, name, _saved_text(profile, name), note=f"Deleted {resume}.")
