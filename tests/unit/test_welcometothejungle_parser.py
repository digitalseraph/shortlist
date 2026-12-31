"""Welcome to the Jungle company jobs page parsing (no browser)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from shortlist.models import RawJob
from shortlist.sources.scraped.welcometothejungle import (
    block_reason_for,
    company_slug,
    is_fully_remote,
    is_missing_page,
    parse_company_html,
)

FIXTURES = Path(__file__).parent.parent / "fixtures/scraped"


def _jobs() -> list[RawJob]:
    return parse_company_html((FIXTURES / "welcometothejungle_doctolib.html").read_text())


def test_each_card_is_one_job_although_its_link_appears_twice() -> None:
    assert [j.external_id for j in _jobs()] == ["uhtp55qe", "k3x9a1bd", "q7w2e5rt"]


def test_card_fields() -> None:
    job = _jobs()[0]
    assert job.source == "welcometothejungle"
    assert job.title == "Staff AI Engineer - Python (x/f/m)"
    assert job.company == "Doctolib"
    assert str(job.url) == (
        "https://www.welcometothejungle.com/en/companies/doctolib/jobs/"
        "staff-ai-engineer-python-x-f-m_nantes_uhtp55qe"
    )
    assert job.location == "Nantes"
    assert job.posted_at == datetime(2026, 12, 23, tzinfo=UTC)
    assert job.remote is False  # "A few days home" is hybrid
    description = job.description_md or ""
    assert "Plateforme de santé" in description
    assert "Permanent" in description and "A few days home" in description


def test_only_fully_remote_counts_as_remote() -> None:
    jobs = _jobs()
    assert [j.remote for j in jobs] == [False, False, True]
    assert jobs[1].location == "Paris"
    assert "No remote" in (jobs[1].description_md or "")


def test_page_config_mentioning_recaptcha_is_not_a_block() -> None:
    """Older-layout pages carry a recaptcha key in their config on every load."""
    html = (
        (FIXTURES / "welcometothejungle_spendesk_v1.html")
        .read_text()
        .replace("</body>", '<script>window.env = {"recaptcha_key":"x"}</script></body>')
    )
    assert len(parse_company_html(html)) == 2
    url = "https://www.welcometothejungle.com/en/companies-v1/spendesk/jobs"
    assert block_reason_for(status=200, url=url, title="Spendesk jobs", html=html) is None


@pytest.mark.parametrize(
    ("status", "url", "title", "html"),
    [
        (403, "https://www.welcometothejungle.com/en/companies/doctolib/jobs", "", ""),
        (429, "https://www.welcometothejungle.com/en/companies/doctolib/jobs", "", ""),
        (200, "https://www.welcometothejungle.com/en/signin", "Sign in", ""),
        (
            200,
            "https://www.welcometothejungle.com/en/companies/doctolib/jobs",
            "Just a moment...",
            "",
        ),
        (
            200,
            "https://www.welcometothejungle.com/en/companies/doctolib/jobs",
            "",
            "<p>Verify you are human by completing the action below.</p>",
        ),
    ],
)
def test_block_pages_are_recognised(status: int, url: str, title: str, html: str) -> None:
    assert block_reason_for(status=status, url=url, title=title, html=html) is not None


def test_both_layouts_pass_the_block_check() -> None:
    for path in ("companies/doctolib/jobs", "companies-v1/spendesk/jobs"):
        url = f"https://www.welcometothejungle.com/en/{path}"
        assert block_reason_for(status=200, url=url, title="Jobs", html="") is None


def test_page_without_cards_yields_nothing() -> None:
    assert parse_company_html("<html><body>No jobs right now</body></html>") == []


@pytest.mark.parametrize(
    "entry",
    ["doctolib", " doctolib ", "https://www.welcometothejungle.com/en/companies/doctolib/jobs"],
)
def test_company_slug_accepts_a_slug_or_its_page(entry: str) -> None:
    assert company_slug(entry) == "doctolib"


def _v1_jobs() -> list[RawJob]:
    return parse_company_html((FIXTURES / "welcometothejungle_spendesk_v1.html").read_text())


def test_older_layout_cards_are_read() -> None:
    """Some companies still use the companies-v1 page, with job-thumb cards."""
    jobs = _v1_jobs()
    assert [j.external_id for j in jobs] == [
        "a44901a2-844b-4a71-97f4-a58ea0ff5241",
        "5c2e7f10-3b9d-4e8a-9f61-0d4b2a7c9e33",
    ]
    job = jobs[0]
    assert job.source == "welcometothejungle"
    assert job.title == "Account Executive Iberia"
    assert job.company == "Spendesk"  # v1 cards carry no company name
    assert str(job.url) == (
        "https://www.welcometothejungle.com/en/companies/spendesk/jobs/"
        "account-executive-full-stack-spain_barcelona"
    )
    assert job.location == "Barcelona"
    assert job.posted_at == datetime(2026, 12, 24, 0, 4, tzinfo=UTC)
    assert job.remote is False
    description = job.description_md or ""
    assert "Permanent contract" in description and "A few days at home" in description


def test_older_layout_fully_remote_card() -> None:
    job = _v1_jobs()[1]
    assert job.remote is True
    assert job.location == "Paris"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Fully remote", True),
        ("Full remote", True),
        ("A few days at home", False),
        ("A few days home", False),
        ("No remote", False),
        ("Occasional remote", False),
        ("", False),
    ],
)
def test_remote_wording(text: str, expected: bool) -> None:
    assert is_fully_remote(text) is expected


_NOT_FOUND = "<html><head><title>Error 404</title></head><body>Page not found</body></html>"


@pytest.mark.parametrize(
    ("url", "html", "expected"),
    [
        ("https://www.welcometothejungle.com/en/404", "<html></html>", True),
        ("https://www.welcometothejungle.com/en/companies/alan/jobs", _NOT_FOUND, True),
        ("https://www.welcometothejungle.com/en/companies/doctolib/jobs", "<html></html>", False),
    ],
)
def test_wrong_slug_lands_on_the_404_page(url: str, html: str, expected: bool) -> None:
    assert is_missing_page(url, html) is expected


def test_fetch_pauses_between_companies_whatever_each_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 404 or empty company still waits before the next; no pause after the last."""
    from contextlib import asynccontextmanager
    from typing import Any

    from shortlist.sources.scraped import welcometothejungle as wttj

    class _Ctx:
        async def new_page(self) -> object:
            return object()

    @asynccontextmanager
    async def fake_context() -> Any:
        yield _Ctx()

    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    async def no_jobs(self: object, page: object, slug: str) -> list[RawJob]:
        return []

    monkeypatch.setattr(wttj, "headless_context", fake_context)
    monkeypatch.setattr(wttj.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(wttj.WelcomeToTheJungleSource, "_company", no_jobs)
    source = wttj.WelcomeToTheJungleSource(companies=["a", "b", "c"], rate_limit_seconds=3)
    assert list(source.fetch(None)) == []
    assert sleeps == [3, 3]


def _v1_page() -> str:
    return (FIXTURES / "welcometothejungle_spendesk_v1.html").read_text()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026-12-24T00:04:00", datetime(2026, 12, 24, 0, 4, tzinfo=UTC)),
        ("2026-12-24", datetime(2026, 12, 24, tzinfo=UTC)),
    ],
)
def test_older_layout_date_without_offset_is_utc(value: str, expected: datetime) -> None:
    html = _v1_page().replace("2026-12-24T00:04:00Z", value)
    assert parse_company_html(html)[0].posted_at == expected


def test_one_bad_card_does_not_drop_the_rest() -> None:
    html = _v1_page().replace(
        'href="/en/companies/spendesk/jobs/account-executive-full-stack-spain_barcelona"',
        'href="http://exa mple/companies/spendesk/jobs/bad url"',
    )
    assert [j.title for j in parse_company_html(html)] == ["Senior Backend Engineer"]


def test_stray_job_thumb_does_not_hide_current_layout_cards() -> None:
    """An empty v1 result falls through to the current-layout parser."""
    html = (
        (FIXTURES / "welcometothejungle_doctolib.html")
        .read_text()
        .replace("<ul>", '<ul><div data-testid="job-thumb-promo"></div>')
    )
    assert len(parse_company_html(html)) == 3


def test_job_links_without_a_card_are_reported(caplog: pytest.LogCaptureFixture) -> None:
    html = (
        (FIXTURES / "welcometothejungle_doctolib.html")
        .read_text()
        .replace('<use href="#calendar"></use>', "", 1)
    )
    assert len(parse_company_html(html)) == 2
    assert "1 job link(s) without a card" in caplog.text


def test_query_string_does_not_end_up_in_the_id() -> None:
    html = (
        (FIXTURES / "welcometothejungle_doctolib.html")
        .read_text()
        .replace("_nantes_uhtp55qe", "_nantes_uhtp55qe?q=abc#top")
    )
    assert parse_company_html(html)[0].external_id == "uhtp55qe"
