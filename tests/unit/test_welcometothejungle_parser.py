"""Welcome to the Jungle company jobs page parsing (no browser)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from shortlist.models import RawJob
from shortlist.sources.scraped.welcometothejungle import (
    WelcomeToTheJungleBanDetectedError,
    company_slug,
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


def test_ban_page_raises() -> None:
    with pytest.raises(WelcomeToTheJungleBanDetectedError):
        parse_company_html("<html><body>Please complete the captcha</body></html>")


def test_page_without_cards_yields_nothing() -> None:
    assert parse_company_html("<html><body>No jobs right now</body></html>") == []


@pytest.mark.parametrize(
    "entry",
    ["doctolib", " doctolib ", "https://www.welcometothejungle.com/en/companies/doctolib/jobs"],
)
def test_company_slug_accepts_a_slug_or_its_page(entry: str) -> None:
    assert company_slug(entry) == "doctolib"
