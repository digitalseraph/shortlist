"""Suggested titles: generic titles worth adding to a person's prefs."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from shortlist.config import Prefs
from shortlist.models import Job, JobStatus
from shortlist.title_suggestions import normalize_title, suggest_titles


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Sr. Systems Analyst III - Epic Radiant", "Systems Analyst"),
        ("Senior Application Coordinator (Epic Radiant)", "Application Coordinator"),
        ("PACS Administrator | Remote", "PACS Administrator"),
        ("Systems Analyst II, Imaging", "Systems Analyst, Imaging"),
        ("Application Analyst 2", "Application Analyst"),
        ("Jr Imaging Informatics Specialist IV", "Imaging Informatics Specialist"),
        ("  Radiology   IT Analyst  ", "Radiology IT Analyst"),
        ("Clinical Applications Analyst (12345) - Night", "Clinical Applications Analyst"),
        ("Sr.", ""),
        ("Systems Analyst Level 2", "Systems Analyst"),
        ("Senior Systems Analyst - Level III", "Systems Analyst"),
        # Level-like words inside the title are real content.
        ("Tier 3 Support Engineer", "Tier 3 Support Engineer"),
        ("Level 3 Support Analyst", "Level 3 Support Analyst"),
        ("Level Up Engineer", "Level Up Engineer"),
        ("Windows 10 Administrator", "Windows 10 Administrator"),
        ("Tier I Support Analyst", "Tier I Support Analyst"),
        ("Analyst V Team Lead", "Analyst V Team Lead"),
        ("Engineer \u2013 Night Shift", "Engineer"),
    ],
)
def test_normalize_title(raw: str, expected: str) -> None:
    assert normalize_title(raw) == expected


def _prefs(**overrides: object) -> Prefs:
    base: dict[str, object] = {
        "titles": ["PACS"],
        "locations": ["Atlanta"],
        "remote_ok": True,
        "comp_floor_usd": 0,
        "exclude_keywords": [],
        "seniority": [],
        "description_keywords": ["Epic Radiant"],
    }
    return Prefs.model_validate(base | overrides)


def _job(id_: int, title: str, status: JobStatus = "new", desc: str = "") -> Job:
    return Job(
        id=id_,
        source="workday",
        external_id=str(id_),
        company="Acme Health",
        title=title,
        url=f"https://example.com/{id_}",  # type: ignore[arg-type]
        posted_at=datetime(2026, 12, 1, tzinfo=UTC),
        discovered_at=datetime(2026, 12, 2, tzinfo=UTC),
        location="Atlanta, GA",
        status=status,
        description_md=desc,
    )


def test_suggests_titles_of_acted_on_jobs() -> None:
    jobs = [
        _job(1, "Sr. Systems Analyst III", status="applied"),
        _job(2, "Systems Analyst I", status="interview"),  # same once normalized
        _job(3, "Help Desk Technician", status="new"),  # not acted on
        _job(4, "Registered Nurse", status="rejected"),  # rejected is not acting on it
    ]
    assert suggest_titles(jobs, _prefs()) == ["Systems Analyst"]


def test_suggests_titles_that_pass_only_by_description() -> None:
    jobs = [
        _job(1, "Application Coordinator", desc="Supports Epic Radiant."),
        _job(2, "Billing Clerk", desc="Handles invoices."),  # doesn't pass at all
    ]
    assert suggest_titles(jobs, _prefs()) == ["Application Coordinator"]


def test_skips_titles_already_matched_and_dedupes_case_insensitively() -> None:
    jobs = [
        _job(1, "PACS Administrator", status="applied"),  # matched by "PACS"
        _job(2, "Application Coordinator", status="tailored"),
        _job(3, "application coordinator II", status="screen"),
    ]
    assert suggest_titles(jobs, _prefs()) == ["Application Coordinator"]


def test_results_are_sorted() -> None:
    jobs = [_job(1, "Zeta Analyst", status="offer"), _job(2, "Alpha Analyst", status="applied")]
    assert suggest_titles(jobs, _prefs()) == ["Alpha Analyst", "Zeta Analyst"]


def test_drops_titles_that_end_up_as_one_generic_word() -> None:
    jobs = [
        _job(1, "Senior Engineer", status="applied"),
        _job(2, "Analyst II", status="applied"),
        _job(3, "Radiologist", status="applied"),
    ]
    assert suggest_titles(jobs, _prefs()) == ["Radiologist"]
