"""Adzuna result parsing and search parameters."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from shortlist.sources.curated.adzuna import AdzunaSource, parse_job, parse_results

FIXTURE = Path(__file__).parent.parent / "fixtures" / "adzuna" / "search.json"


def _payload() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(FIXTURE.read_text())
    return data


def test_parses_results_and_skips_incomplete_ones() -> None:
    jobs = parse_results(_payload())
    assert [j.external_id for j in jobs] == ["4930912345", "4930954321"]


def test_parses_a_job() -> None:
    job = parse_job(_payload()["results"][0])
    assert job is not None
    assert job.source == "adzuna"
    assert job.title == "Senior Software Engineer"
    assert job.company == "Acme Health"
    assert job.location == "Atlanta, Fulton County"
    assert str(job.url) == "https://www.adzuna.com/land/ad/4930912345?se=abc&v=def"
    assert job.posted_at == datetime(2026, 12, 1, 14, 5, 9, tzinfo=UTC)
    assert (job.comp_min, job.comp_max) == (150000, 180000)
    assert job.description_md is not None
    assert job.description_md.startswith("Build <strong>Vue</strong>")
    assert job.remote is False


def test_predicted_salary_is_ignored() -> None:
    job = parse_job(_payload()["results"][1])
    assert job is not None
    assert (job.comp_min, job.comp_max) == (None, None)


def test_predicted_flag_as_a_number_is_also_ignored() -> None:
    job = parse_job({**_payload()["results"][1], "salary_is_predicted": 1})
    assert job is not None
    assert (job.comp_min, job.comp_max) == (None, None)


def test_missing_salary_and_company_are_tolerated() -> None:
    item = {
        k: v
        for k, v in _payload()["results"][0].items()
        if k not in {"salary_min", "salary_max", "company"}
    }
    job = parse_job(item)
    assert job is not None
    assert (job.comp_min, job.comp_max) == (None, None)
    assert job.company == "Unknown"


def test_remote_comes_from_the_posting_not_the_search() -> None:
    item = _payload()["results"][0]
    assert parse_job(item) is not None and not parse_job(item).remote  # type: ignore[union-attr]
    remote_item = {**item, "title": "Instructional Designer - REMOTE"}
    job = parse_job(remote_item)
    assert job is not None and job.remote


def test_bad_date_is_skipped() -> None:
    assert parse_job({**_payload()["results"][0], "created": "yesterday"}) is None


def test_search_params_cover_each_query_and_location() -> None:
    src = AdzunaSource(queries=["python developer"], locations=["Atlanta, GA", "Remote"])
    base = {"max_days_old": "30", "results_per_page": "50", "content-type": "application/json"}
    assert src.search_params() == [
        {"what": "python developer", **base, "where": "Atlanta, GA", "distance": "40"},
        {"what": "python developer remote", **base},
    ]


def test_no_locations_searches_nationwide() -> None:
    src = AdzunaSource(queries=["teacher"], max_days_old=7)
    assert src.search_params() == [
        {
            "what": "teacher",
            "max_days_old": "7",
            "results_per_page": "50",
            "content-type": "application/json",
        }
    ]
