"""Jooble result parsing, radius snapping and request bodies."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from shortlist.sources._comp import HOURS_PER_YEAR
from shortlist.sources.curated.jooble import JoobleSource, parse_job, parse_results, snap_radius

FIXTURE = Path(__file__).parent.parent / "fixtures" / "jooble" / "search.json"


def _payload() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def test_parses_results_and_skips_incomplete_ones() -> None:
    jobs = parse_results(_payload())
    assert [j.external_id for j in jobs] == ["-7208465187254012345", "2210345678901234567"]


def test_parses_a_job() -> None:
    job = parse_job(_payload()["jobs"][0])
    assert job is not None
    assert job.source == "jooble"
    assert job.title == "Senior Python Developer"
    assert job.company == "Initech"
    assert job.location == "Atlanta, GA"
    assert str(job.url).startswith("https://jooble.org/desc/-7208465187254012345")
    # Jooble omits the offset and sends 7 fractional digits.
    assert job.posted_at == datetime(2026, 12, 2, tzinfo=UTC)
    assert (job.comp_min, job.comp_max) == (140000, 170000)
    assert job.remote is False


def test_hourly_salary_is_annualised_and_blank_company_is_unknown() -> None:
    job = parse_job(_payload()["jobs"][1])
    assert job is not None
    assert (job.comp_min, job.comp_max) == (45 * HOURS_PER_YEAR, 60 * HOURS_PER_YEAR)
    assert job.company == "Unknown"
    assert job.posted_at == datetime(2026, 11, 30, 12, 30, tzinfo=UTC)


def test_missing_salary_gives_no_comp() -> None:
    job = parse_job({**_payload()["jobs"][0], "salary": ""})
    assert job is not None
    assert (job.comp_min, job.comp_max) == (None, None)


@pytest.mark.parametrize(
    ("km", "snapped"),
    [(0, 0), (5, 4), (6, 8), (25, 26), (40, 40), (50, 40), (64, 80), (500, 80), (-3, 0)],
)
def test_radius_snaps_to_an_allowed_value(km: int, snapped: int) -> None:
    assert snap_radius(km) == snapped


def test_search_bodies_cover_each_query_and_location() -> None:
    src = JoobleSource(queries=["python"], locations=["Atlanta, GA", "Remote"], radius_km=30)
    assert src.search_bodies() == [
        {"keywords": "python", "location": "Atlanta, GA", "ResultOnPage": 50, "radius": "26"},
        {"keywords": "python remote", "location": "", "ResultOnPage": 50},
    ]


def test_no_locations_searches_nationwide() -> None:
    assert JoobleSource(queries=["teacher"]).search_bodies() == [
        {"keywords": "teacher", "location": "", "ResultOnPage": 50}
    ]
