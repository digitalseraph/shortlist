"""Workday site-line and posted-date parsing."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from shortlist.sources.ats.workday import WorkdaySite, parse_posted_on, parse_site

WELLSTAR = WorkdaySite(
    host="wellstar.wd1.myworkdayjobs.com",
    tenant="wellstar",
    site="wellstarcareers",
    company="Wellstar",
)


@pytest.mark.parametrize(
    "line",
    [
        "https://wellstar.wd1.myworkdayjobs.com/wellstarcareers",
        "https://wellstar.wd1.myworkdayjobs.com/wellstarcareers/",
        "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers",
        "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers/",
        "wellstar.wd1.myworkdayjobs.com/wellstarcareers",
        "  https://WELLSTAR.wd1.myworkdayjobs.com/wellstarcareers  ",
        # A pasted posting link still names the site first.
        "https://wellstar.wd1.myworkdayjobs.com/en-US/wellstarcareers/job/X/Some-Job_JR-1",
    ],
)
def test_parse_site_accepts_common_url_forms(line: str) -> None:
    assert parse_site(line) == WELLSTAR


def test_parse_site_keeps_site_case_and_other_data_centers() -> None:
    site = parse_site("https://gmh.wd12.myworkdayjobs.com/External_Careers")
    assert (site.host, site.tenant, site.site) == (
        "gmh.wd12.myworkdayjobs.com",
        "gmh",
        "External_Careers",
    )


def test_parse_site_company_prefix_sets_label() -> None:
    site = parse_site(
        "Children's Healthcare of Atlanta | https://choa.wd12.myworkdayjobs.com/externalcareers"
    )
    assert site.company == "Children's Healthcare of Atlanta"
    assert site.tenant == "choa"
    assert site.site == "externalcareers"


def test_parse_site_derives_label_from_tenant() -> None:
    assert parse_site("https://nordic.wd1.myworkdayjobs.com/Nordic").company == "Nordic"


@pytest.mark.parametrize(
    "line",
    [
        "https://boards.greenhouse.io/acme",
        "https://example.com/wellstarcareers",
        "https://myworkdayjobs.com/wellstarcareers",
        "https://wellstar.wd1.myworkdayjobs.com/",
        "https://wellstar.wd1.myworkdayjobs.com/en-US",
        "not a url",
    ],
)
def test_parse_site_rejects_non_workday_urls(line: str) -> None:
    with pytest.raises(ValueError):
        parse_site(line)


NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("text", "days_back"),
    [
        ("Posted Today", 0),
        ("Posted Yesterday", 1),
        ("Posted 1 Day Ago", 1),
        ("Posted 3 Days Ago", 3),
        ("Posted 30+ Days Ago", 30),
    ],
)
def test_parse_posted_on_relative_phrases(text: str, days_back: int) -> None:
    assert parse_posted_on(text, NOW) == NOW - timedelta(days=days_back)


@pytest.mark.parametrize("text", [None, "", "Posted recently"])
def test_parse_posted_on_unknown_returns_none(text: str | None) -> None:
    assert parse_posted_on(text, NOW) is None
