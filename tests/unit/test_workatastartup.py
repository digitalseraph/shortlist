"""Work at a Startup (YC) jobs page parsing."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from shortlist.sources.curated.workatastartup import WorkAtAStartupSource, parse_page

FIXTURES = Path(__file__).parent.parent / "fixtures/curated"


def _page() -> str:
    return (FIXTURES / "workatastartup_jobs.html").read_text()


def test_parse_jobs_from_the_page_data() -> None:
    jobs = parse_page(_page())
    assert len(jobs) == 3
    job = jobs[0]
    assert job.source == "workatastartup"
    assert job.external_id == "30657"
    assert job.company == "Mason"
    assert job.title == "Full Stack Software Engineer"
    assert str(job.url) == "https://www.workatastartup.com/jobs/30657"
    assert job.location == "Seattle, WA"
    assert job.remote is False
    assert (job.comp_min, job.comp_max) == (None, None)
    assert "W16" in (job.description_md or "")
    assert job.posted_at.tzinfo is not None


def test_salary_and_remote_come_from_the_listing() -> None:
    job = parse_page(_page())[1]
    assert (job.comp_min, job.comp_max) == (126000, 175000)
    assert job.remote is True  # "... / Remote (US)"


def test_page_without_data_yields_nothing_and_says_so(caplog: pytest.LogCaptureFixture) -> None:
    assert parse_page("<html><body>Sign in</body></html>") == []
    assert "no page data" in caplog.text


@respx.mock
def test_fetch_asks_for_html() -> None:
    route = respx.get("https://www.workatastartup.com/jobs").mock(
        return_value=httpx.Response(200, text=_page())
    )
    assert len(list(WorkAtAStartupSource().fetch(None))) == 3
    assert route.calls.last.request.headers["Accept"] == "text/html"
