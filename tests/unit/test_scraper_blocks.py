"""Scrapers keep jobs found before a block and still raise their ban error."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import HttpUrl

from shortlist.models import RawJob
from shortlist.sources.scraped import glassdoor, indeed, linkedin
from shortlist.sources.scraped.glassdoor import GlassdoorBanDetectedError, GlassdoorSource
from shortlist.sources.scraped.indeed import IndeedBanDetectedError, IndeedSource
from shortlist.sources.scraped.linkedin import LinkedInBanDetectedError, LinkedInSource

FIXTURES = Path(__file__).parent.parent / "fixtures/scraped"

_JOB = RawJob(
    source="test",
    external_id="1",
    company="Acme",
    title="Engineer",
    url=HttpUrl("https://example.com/jobs/1"),
    posted_at=datetime(2026, 1, 1, tzinfo=UTC),
)

_SOURCES = [
    (LinkedInSource, LinkedInBanDetectedError),
    (IndeedSource, IndeedBanDetectedError),
    (GlassdoorSource, GlassdoorBanDetectedError),
]


@pytest.mark.parametrize(("source_cls", "error"), _SOURCES)
def test_fetch_yields_partial_jobs_then_raises_ban(
    monkeypatch: pytest.MonkeyPatch,
    source_cls: type[LinkedInSource | IndeedSource | GlassdoorSource],
    error: type[RuntimeError],
) -> None:
    async def fake_fetch_all(_self: object) -> tuple[list[RawJob], str | None]:
        return [_JOB], "HTTP 429 at https://example.com"

    monkeypatch.setattr(source_cls, "_fetch_all", fake_fetch_all)
    stored: list[RawJob] = []
    # Callers store each job as it is yielded, then catch the ban.
    with pytest.raises(error, match="HTTP 429"):
        for job in source_cls(queries=["python"]).fetch(since=None):
            stored.append(job)
    assert stored == [_JOB]


@pytest.mark.parametrize(("source_cls", "_error"), _SOURCES)
def test_fetch_without_ban_yields_all_jobs(
    monkeypatch: pytest.MonkeyPatch,
    source_cls: type[LinkedInSource | IndeedSource | GlassdoorSource],
    _error: type[RuntimeError],
) -> None:
    async def fake_fetch_all(_self: object) -> tuple[list[RawJob], str | None]:
        return [_JOB], None

    monkeypatch.setattr(source_cls, "_fetch_all", fake_fetch_all)
    assert list(source_cls(queries=["python"]).fetch(since=None)) == [_JOB]


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status


class _Page:
    """Fake page: each URL answers with the next (status, html) in `answers`."""

    def __init__(self, answers: list[tuple[int, str]]) -> None:
        self._answers = answers
        self._html = ""
        self.visited: list[str] = []
        self.url = "about:blank"

    async def goto(self, url: str, **_: object) -> _Response:
        self.visited.append(url)
        self.url = url
        status, self._html = self._answers[len(self.visited) - 1]
        return _Response(status)

    async def title(self) -> str:
        return ""

    async def wait_for_selector(self, *_: object, **__: object) -> None:
        return None

    async def content(self) -> str:
        return self._html


def _use_page(monkeypatch: pytest.MonkeyPatch, module: object, page: _Page) -> None:
    class _Ctx:
        async def new_page(self) -> _Page:
            return page

    @asynccontextmanager
    async def fake_context() -> AsyncIterator[_Ctx]:
        yield _Ctx()

    monkeypatch.setattr(module, "headless_context", fake_context)


def test_linkedin_keeps_jobs_found_before_a_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    html = (FIXTURES / "linkedin_search.html").read_text()
    page = _Page([(200, html), (429, ""), (200, html)])
    _use_page(monkeypatch, linkedin, page)
    src = LinkedInSource(queries=["a", "b", "c"], rate_limit_seconds=0, max_pages=1)

    jobs, ban = asyncio.run(src._fetch_all())

    assert len(jobs) == 2
    assert ban is not None
    assert ban.startswith("HTTP 429 at https://www.linkedin.com/jobs/search")
    assert len(page.visited) == 2  # stopped at the block


def test_indeed_stops_at_a_block_page(monkeypatch: pytest.MonkeyPatch) -> None:
    html = (FIXTURES / "indeed_search.html").read_text()
    page = _Page([(200, html), (200, "Verify you are human"), (200, html)])
    _use_page(monkeypatch, indeed, page)
    src = IndeedSource(queries=["a", "b", "c"], rate_limit_seconds=0)

    jobs, ban = asyncio.run(src._fetch_all())

    assert len(jobs) == 2
    assert ban is not None
    assert ban.startswith("ban / captcha marker found in HTML at https://www.indeed.com/jobs")
    assert len(page.visited) == 2


def test_glassdoor_stops_at_a_forbidden_page(monkeypatch: pytest.MonkeyPatch) -> None:
    html = (FIXTURES / "glassdoor_search.html").read_text()
    page = _Page([(200, html), (403, ""), (200, html)])
    _use_page(monkeypatch, glassdoor, page)
    src = GlassdoorSource(queries=["a", "b", "c"], rate_limit_seconds=0)

    jobs, ban = asyncio.run(src._fetch_all())

    assert [j.external_id for j in jobs] == [
        j.external_id for j in glassdoor.parse_search_html(html)
    ]
    assert jobs
    assert ban is not None
    assert ban.startswith("HTTP 403 at https://www.glassdoor.com/Job/jobs.htm")
    assert len(page.visited) == 2
