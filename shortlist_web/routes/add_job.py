"""Adding a job someone found elsewhere, so it can be scored, tailored and tracked."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import HttpUrl, TypeAdapter, ValidationError

from shortlist import job_page
from shortlist.job_page import JobPage
from shortlist.models import MANUAL_SOURCE, RawJob
from shortlist.profiles import Profile
from shortlist.sources._comp import with_comp_from_description
from shortlist.store import db as store_db
from shortlist_web.routes._shared import get_env, page_context, prefs_or_none, profile_dep
from shortlist_web.routes.actions import score_new_jobs

router = APIRouter()

_URL: TypeAdapter[HttpUrl] = TypeAdapter(HttpUrl)
# "85000", "$85,000" or "85k".
_PAY = re.compile(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*([kK])?")


def _pay(text: str, name: str, errors: dict[str, str]) -> int | None:
    text = text.strip()
    if not text:
        return None
    m = _PAY.fullmatch(text)
    if not m:
        errors[name] = "Pay must be a number, like 85000 or 85k."
        return None
    value = float(m[1].replace(",", ""))
    return int(value * 1000 if m[2] else value)


def fill_from_page(form: dict[str, str], page: JobPage) -> dict[str, str]:
    """`form` with its empty fields taken from the posting; what was typed wins."""
    found = {
        "title": page.title or "",
        "company": page.company or "",
        "location": page.location or "",
        "description": page.description or "",
        "remote": "on" if page.remote else "",
    }
    filled = {k: v if v.strip() else found.get(k, "") for k, v in form.items()}
    if not (form["pay_min"].strip() or form["pay_max"].strip()):
        filled["pay_min"] = str(page.comp_min) if page.comp_min else ""
        filled["pay_max"] = str(page.comp_max) if page.comp_max else ""
    return filled


def parse_job(
    form: dict[str, str], posted_at: datetime | None = None
) -> tuple[RawJob | None, dict[str, str]]:
    """The job the form describes, or the mistakes to show, keyed by field."""
    errors: dict[str, str] = {}
    title, company, url = form["title"].strip(), form["company"].strip(), form["url"].strip()
    if not title:
        errors["title"] = "Enter the job title."
    if not company:
        errors["company"] = "Enter the company."
    link: HttpUrl | None = None
    if not url:
        errors["url"] = "Enter the link to the posting."
    else:
        try:
            link = _URL.validate_python(url)
        except ValidationError:
            errors["url"] = "Enter the full web address, starting with https://."
    low = _pay(form["pay_min"], "pay_min", errors)
    high = _pay(form["pay_max"], "pay_max", errors)
    if low is not None and high is not None and low > high:
        errors["pay_max"] = "The lowest pay is higher than the highest pay."
    if errors or link is None:
        return None, errors
    raw = RawJob(
        source=MANUAL_SOURCE,
        # The link names the job, so adding the same one again updates it.
        external_id=str(link),
        company=company,
        title=title,
        url=link,
        posted_at=posted_at or datetime.now(UTC),
        location=form["location"].strip() or None,
        remote=bool(form["remote"]),
        comp_min=low,
        comp_max=high,
        description_md=form["description"].strip() or None,
    )
    return with_comp_from_description(raw), {}


def _render(
    request: Request,
    profile: Profile,
    values: dict[str, str],
    errors: dict[str, str],
    code: int = 200,
    note: str = "",
) -> HTMLResponse:
    html = (
        get_env(request)
        .get_template("add_job.html")
        .render(
            **page_context(
                request, profile, tour="add_job", values=values, errors=errors, note=note
            )
        )
    )
    return HTMLResponse(html, status_code=code)


@router.get("/jobs/new", response_class=HTMLResponse)
def new_job_form(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    return _render(request, profile, {}, {})


@router.post("/jobs/new", response_model=None)
def add_job(
    request: Request,
    background: BackgroundTasks,
    profile: Profile = Depends(profile_dep),
    title: str = Form(""),
    company: str = Form(""),
    url: str = Form(""),
    location: str = Form(""),
    remote: str = Form(""),
    pay_min: str = Form(""),
    pay_max: str = Form(""),
    description: str = Form(""),
) -> HTMLResponse | RedirectResponse:
    values = {
        "title": title,
        "company": company,
        "url": url,
        "location": location,
        "remote": remote,
        "pay_min": pay_min,
        "pay_max": pay_max,
        "description": description,
    }
    # With just a link (or no title or company), read the rest from the posting.
    note, posted_at = "", None
    if url.strip() and not (title.strip() and company.strip()):
        try:
            page = job_page.read_job_page(url.strip())
        except job_page.JobPageError as exc:
            note = f"Shortlist couldn't read that page. {exc} Fill in the details below."
        else:
            values, posted_at = fill_from_page(values, page), page.posted_at
            note = "Shortlist read what it could from that page. Fill in what's missing."
    raw, errors = parse_job(values, posted_at)
    if raw is None:
        return _render(request, profile, values, errors, code=400, note=note)
    job = store_db.upsert_job(profile.db_path, raw)
    prefs = prefs_or_none(profile)
    if prefs is not None:
        background.add_task(score_new_jobs, request.app, profile, prefs)
    return RedirectResponse(f"/p/{profile.slug}/job/{job.id}", status_code=303)
