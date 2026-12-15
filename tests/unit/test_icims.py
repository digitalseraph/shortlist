"""iCIMS portal-line, search-page and job-page parsing."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from shortlist.sources.ats.icims import (
    IcimsPortal,
    SearchHit,
    page_count,
    parse_job_html,
    parse_portal,
    parse_search_html,
    to_raw_job,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "icims"
NORTHSIDE = IcimsPortal(host="careers-northside.icims.com", company="Northside")


def _read(name: str) -> str:
    return (FIXTURES / name).read_text()


@pytest.mark.parametrize(
    ("line", "host", "company"),
    [
        ("careers-northside.icims.com", "careers-northside.icims.com", "Northside"),
        (
            "https://clinical-emory.icims.com/jobs/search?ss=1&searchKeyword=PACS",
            "clinical-emory.icims.com",
            "Emory",
        ),
        (
            "Emory Healthcare | https://EHCCAREERS-EMORY.icims.com/jobs/1/x/job",
            "ehccareers-emory.icims.com",
            "Emory Healthcare",
        ),
        (
            "  Northside Hospital|careers-northside.icims.com  ",
            "careers-northside.icims.com",
            "Northside Hospital",
        ),
        ("uscareers-fujifilm.icims.com/", "uscareers-fujifilm.icims.com", "Fujifilm"),
    ],
)
def test_parse_portal_accepts_hosts_urls_and_labels(line: str, host: str, company: str) -> None:
    assert parse_portal(line) == IcimsPortal(host=host, company=company)


def test_portal_prefix_is_first_host_label() -> None:
    assert parse_portal("careers-northside.icims.com").prefix == "careers-northside"


@pytest.mark.parametrize(
    "line", ["", "jobs.lever.co/acme", "https://icims.com", "Acme | evil.com/x.icims.com"]
)
def test_parse_portal_rejects_non_icims_hosts(line: str) -> None:
    with pytest.raises(ValueError, match="not an iCIMS portal"):
        parse_portal(line)


def test_parse_search_html_returns_canonical_urls_in_page_order() -> None:
    hits = parse_search_html(_read("northside_search.html"), NORTHSIDE)
    assert hits == [
        SearchHit(
            job_id="122805",
            url="https://careers-northside.icims.com/jobs/122805/"
            "ct-technologist%2c-gwinnett-main---weekend-plan/job",
            title="CT Technologist, Gwinnett Main - Weekend Plan",
        ),
        SearchHit(
            job_id="120652",
            url="https://careers-northside.icims.com/jobs/120652/"
            "ct-technologist-duluth-%28as-needed%29/job",
            title="CT Technologist Duluth (as needed)",
        ),
    ]


def test_parse_search_html_ignores_links_to_other_hosts() -> None:
    """Scraped HTML picks the URLs we then fetch; only the configured portal is allowed."""
    html = """
    <ul>
      <li class="iCIMS_JobCardItem"><div class="title">
        <a href="http://169.254.169.254/jobs/1/x/job"><h3>Metadata</h3></a></div></li>
      <li class="iCIMS_JobCardItem"><div class="title">
        <a href="https://user@careers-northside.icims.com:8443/jobs/2/x/job"><h3>Port</h3></a></div></li>
      <li class="iCIMS_JobCardItem"><div class="title">
        <a href="https://evil.icims.com/jobs/3/x/job"><h3>Other portal</h3></a></div></li>
      <li class="iCIMS_JobCardItem"><div class="title">
        <a href="/jobs/4/pacs-admin/job?in_iframe=1"><h3>PACS Administrator</h3></a></div></li>
    </ul>"""
    hits = parse_search_html(html, NORTHSIDE)
    assert [(h.job_id, h.url) for h in hits] == [
        ("4", f"https://{NORTHSIDE.host}/jobs/4/pacs-admin/job")
    ]


def test_client_refuses_requests_off_icims() -> None:
    """Redirects are followed, so every request (redirect hops included) is checked."""
    import httpx

    from shortlist.sources.ats.icims import _only_icims_hosts

    _only_icims_hosts(httpx.Request("GET", "https://careers-northside.icims.com/jobs"))
    for url in ("http://169.254.169.254/latest", "https://icims.com.evil.example/jobs"):
        with pytest.raises(httpx.RequestError):
            _only_icims_hosts(httpx.Request("GET", url))


def test_parse_search_html_empty_page() -> None:
    assert parse_search_html("<html><body>No jobs</body></html>", NORTHSIDE) == []


def test_page_count_reads_the_results_heading() -> None:
    assert page_count(_read("northside_search.html")) == 1
    assert page_count(_read("northside_search_page2_of_8.html")) == 8
    assert page_count("<html></html>") is None


def test_parse_job_html_prefers_json_ld() -> None:
    job = parse_job_html(_read("northside_job_122805.html"))
    assert job.title == "CT Technologist, Gwinnett Main - Weekend Plan"
    assert job.location == "Lawrenceville, GA"
    assert job.posted_at == datetime(2026, 10, 30, 4, tzinfo=UTC)
    assert job.pay is None
    desc = job.description or ""
    assert desc.startswith("Category: Radiology\nPosition Type: Full - Time")
    assert "## Responsibilities" in desc
    assert "transfers exam to PACS system." in desc
    assert "<" not in desc


def test_parse_job_html_collects_pay_header_items() -> None:
    job = parse_job_html(_read("emory_job_204183.html"))
    assert job.title == "Imaging Workflow Specialist"
    assert job.location == "Atlanta, GA"
    assert job.pay == "Hourly Minimum: USD $26.60/Hr.\nHourly Midpoint: USD $31.62/Hr."
    assert "## Description" in (job.description or "")


def test_parse_job_html_falls_back_to_markup_without_json_ld() -> None:
    html = _read("northside_job_122805.html")
    start = html.index('<script type="application/ld+json">')
    end = html.index("</script>", start) + len("</script>")
    job = parse_job_html(html[:start] + html[end:])
    assert job.title == "CT Technologist, Gwinnett Main - Weekend Plan"
    assert job.location == "Lawrenceville, GA"  # from "US-GA-Lawrenceville"
    assert job.posted_at is None
    assert "## Overview" in (job.description or "")


def test_to_raw_job_maps_fields_and_parses_pay_items_before_body() -> None:
    portal = IcimsPortal(host="clinical-emory.icims.com", company="Emory")
    hit = SearchHit(
        job_id="204183",
        url="https://clinical-emory.icims.com/jobs/204183/imaging-workflow-specialist/job",
        title="search title",
    )
    raw = to_raw_job(portal, hit, parse_job_html(_read("emory_job_204183.html")))
    assert raw.source == "icims"
    assert raw.external_id == "clinical-emory:204183"
    assert raw.company == "Emory"
    assert raw.title == "Imaging Workflow Specialist"
    assert str(raw.url) == hit.url
    assert raw.posted_at == datetime(2024, 12, 13, 22, 3, 59, 286000, tzinfo=UTC)
    # $26.60/hr annualised, cents kept; the body's "20-50 lbs" must not be read as pay.
    assert (raw.comp_min, raw.comp_max) == (55_328, 55_328)
    assert raw.remote is False


def test_to_raw_job_detects_remote_and_defaults_posted_at() -> None:
    hit = SearchHit(job_id="1", url="https://careers-northside.icims.com/jobs/1/x/job", title="t")
    fields = parse_job_html(
        "<div class='iCIMS_JobContent'><h1 class='iCIMS_Header'>PACS Analyst</h1>"
        "<h2 class='iCIMS_InfoMsg iCIMS_InfoField_Job'>Overview</h2>"
        "<div class='iCIMS_InfoMsg iCIMS_InfoMsg_Job'>This is a fully remote role.</div></div>"
    )
    before = datetime.now(UTC)
    raw = to_raw_job(NORTHSIDE, hit, fields)
    assert raw.title == "PACS Analyst"
    assert raw.remote is True
    assert raw.posted_at >= before


def test_remote_patient_monitoring_is_not_a_remote_job() -> None:
    hit = SearchHit(job_id="1", url="https://careers-northside.icims.com/jobs/1/x/job", title="t")
    fields = parse_job_html(
        "<div class='iCIMS_JobContent'><h1 class='iCIMS_Header'>Telemetry Tech</h1>"
        "<h2 class='iCIMS_InfoMsg iCIMS_InfoField_Job'>Overview</h2>"
        "<div class='iCIMS_InfoMsg iCIMS_InfoMsg_Job'>Supports remote patient monitoring.</div>"
        "</div>"
    )
    assert to_raw_job(NORTHSIDE, hit, fields).remote is False
