"""Working Nomads exposed_jobs parsing."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from shortlist.sources.curated.workingnomads import parse_job, parse_payload

FIXTURES = Path(__file__).parent.parent / "fixtures/curated"


def test_parse_workingnomads_payload() -> None:
    jobs = parse_payload(json.loads((FIXTURES / "workingnomads.json").read_text()))
    assert len(jobs) == 2
    job = jobs[0]
    assert job.source == "workingnomads"
    assert job.external_id == "2115893"
    assert job.company == "lemon.io"
    assert job.title == "Senior Data Engineer"
    assert str(job.url) == "https://www.workingnomads.com/job/go/2115893/"
    assert job.posted_at == datetime(2026, 12, 21, 19, 42, 35, tzinfo=UTC)
    assert job.location and job.location.startswith("Europe, Latin America")
    assert job.remote is True
    assert "Lemon.io" in (job.description_md or "")


def test_item_without_a_url_is_skipped() -> None:
    assert parse_job({"title": "Engineer", "company_name": "Acme"}) is None
