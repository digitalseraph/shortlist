"""Reading a job posting from its link: what's parsed, and which links are refused."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from shortlist import job_page
from shortlist.job_page import JobPageError, fetch_job_page, parse_job_page


def _ld(data: object) -> str:
    return (
        f'<html><head><script type="application/ld+json">{json.dumps(data)}</script></head></html>'
    )


WORKDAY_LIKE = {
    "@context": "http://schema.org",
    "@type": "JobPosting",
    "title": "MR Clinical Education Specialist",
    "hiringOrganization": {
        "@type": "Organization",
        "name": "563d Siemens Medical Solutions USA, Inc.",
    },
    "jobLocation": {"@type": "Place", "address": {"addressLocality": "WAP C"}},
    "jobLocationType": "TELECOMMUTE",
    "datePosted": "2026-12-14",
    "description": "Train customers on <b>MAGNETOM</b> scanners.<br>Travel 80%.",
}


def test_reads_a_jobposting_block() -> None:
    page = parse_job_page(_ld(WORKDAY_LIKE))
    assert page.title == "MR Clinical Education Specialist"
    # Workday puts a legal-entity code in front of the company name.
    assert page.company == "Siemens Medical Solutions USA, Inc."
    assert page.remote is True
    # "WAP C" is a site code, not a place.
    assert page.location is None
    assert page.description == "Train customers on\nMAGNETOM\nscanners.\nTravel 80%."
    assert page.posted_at is not None and page.posted_at.year == 2026


def test_reads_a_place_and_finds_the_posting_in_a_graph() -> None:
    posting = {
        "@type": ["JobPosting"],
        "title": "MRI Technologist",
        "hiringOrganization": {"name": "Wellstar"},
        "jobLocation": [{"address": {"addressLocality": "Marietta", "addressRegion": "GA"}}],
    }
    page = parse_job_page(
        _ld({"@context": "https://schema.org", "@graph": [{"@type": "WebPage"}, posting]})
    )
    assert (page.title, page.company, page.location) == (
        "MRI Technologist",
        "Wellstar",
        "Marietta, GA",
    )
    assert page.remote is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"minValue": 90000, "maxValue": 120000, "unitText": "YEAR"}, (90_000, 120_000)),
        ({"minValue": 40, "maxValue": 50, "unitText": "HOUR"}, (83_200, 104_000)),
        ({"value": 100000, "unitText": "YEAR"}, (100_000, 100_000)),
        ({"minValue": 5000, "unitText": "MONTH"}, (None, None)),
    ],
)
def test_reads_pay(value: dict[str, object], expected: tuple[int | None, int | None]) -> None:
    posting = WORKDAY_LIKE | {"baseSalary": {"@type": "MonetaryAmount", "value": value}}
    page = parse_job_page(_ld(posting))
    assert (page.comp_min, page.comp_max) == expected


def test_falls_back_to_open_graph_tags() -> None:
    html = """<html><head><title>Ignored | Careers</title>
      <meta property="og:title" content="PACS Administrator">
      <meta property="og:site_name" content="Piedmont Healthcare">
      <meta name="description" content="Run our PACS.">
    </head></html>"""
    page = parse_job_page(html)
    assert (page.title, page.company, page.description) == (
        "PACS Administrator",
        "Piedmont Healthcare",
        "Run our PACS.",
    )


def test_uses_the_page_title_when_nothing_else_says() -> None:
    page = parse_job_page("<html><head><title> Epic Radiant Analyst </title></head></html>")
    assert page.title == "Epic Radiant Analyst"
    assert page.company is None


def test_broken_json_ld_is_ignored() -> None:
    html = '<script type="application/ld+json">{not json</script><title>Job</title>'
    assert parse_job_page(html).title == "Job"


# --- fetching ----------------------------------------------------------------


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """Resolve hosts from a table instead of real DNS."""
    table = {"jobs.example.com": ["93.184.216.34"], "inside.example.com": ["10.0.0.5"]}
    monkeypatch.setattr(job_page, "_resolve", lambda host: table.get(host, []))
    return table


@respx.mock
def test_fetches_a_public_page(public_dns: dict[str, list[str]]) -> None:
    respx.get("https://jobs.example.com/1").mock(
        return_value=httpx.Response(200, html="<title>Job</title>")
    )
    assert "Job" in fetch_job_page("https://jobs.example.com/1")


@pytest.mark.parametrize(
    "url",
    [
        "https://inside.example.com/1",  # resolves to a private address
        "http://127.0.0.1/admin",
        "http://localhost:8765/",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.101.222.62/",  # Tailscale's shared address range
        "http://[::1]/",
        "https://jobs.example.com:8443/1",  # an unusual port
        "ftp://jobs.example.com/1",
        "https://nowhere.example.com/1",  # doesn't resolve
    ],
)
def test_refuses_links_that_are_not_public_web_pages(
    public_dns: dict[str, list[str]], url: str
) -> None:
    with pytest.raises(JobPageError):
        fetch_job_page(url)


@respx.mock
def test_refuses_a_redirect_to_a_private_address(public_dns: dict[str, list[str]]) -> None:
    respx.get("https://jobs.example.com/1").mock(
        return_value=httpx.Response(302, headers={"Location": "http://127.0.0.1/admin"})
    )
    with pytest.raises(JobPageError):
        fetch_job_page("https://jobs.example.com/1")


@respx.mock
def test_follows_a_public_redirect(public_dns: dict[str, list[str]]) -> None:
    respx.get("https://jobs.example.com/1").mock(
        return_value=httpx.Response(301, headers={"Location": "/jobs/1"})
    )
    respx.get("https://jobs.example.com/jobs/1").mock(
        return_value=httpx.Response(200, html="<title>Moved job</title>")
    )
    assert "Moved job" in fetch_job_page("https://jobs.example.com/1")


@respx.mock
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, html="gone"),
        httpx.Response(200, content=b"%PDF-", headers={"Content-Type": "application/pdf"}),
        httpx.Response(200, html="x" * (job_page.MAX_BYTES + 1)),
    ],
)
def test_refuses_pages_that_are_not_readable_html(
    public_dns: dict[str, list[str]], response: httpx.Response
) -> None:
    respx.get("https://jobs.example.com/1").mock(return_value=response)
    with pytest.raises(JobPageError):
        fetch_job_page("https://jobs.example.com/1")


@respx.mock
def test_a_rate_limited_site_says_to_try_later(public_dns: dict[str, list[str]]) -> None:
    respx.get("https://jobs.example.com/1").mock(return_value=httpx.Response(429))
    with pytest.raises(JobPageError, match="Try again in a while"):
        fetch_job_page("https://jobs.example.com/1")


def test_connects_only_to_the_address_it_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    # DNS rebinding: the first answer is public, so the link passes the check,
    # but the answer at connect time is private. The connection must be refused.
    answers = iter([["93.184.216.34"], ["127.0.0.1"]])
    monkeypatch.setattr(job_page, "_resolve", lambda host: next(answers))
    with pytest.raises(JobPageError, match="private address"):
        fetch_job_page("https://jobs.example.com/1")


@respx.mock
def test_gives_up_when_the_whole_fetch_runs_too_long(
    public_dns: dict[str, list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    respx.get("https://jobs.example.com/1").mock(
        return_value=httpx.Response(200, html="<title>Slow job</title>")
    )
    ticks = iter([0.0, 0.0, job_page.TOTAL_SECONDS + 1])
    monkeypatch.setattr(job_page, "_clock", lambda: next(ticks))
    with pytest.raises(JobPageError, match="too long"):
        fetch_job_page("https://jobs.example.com/1")
