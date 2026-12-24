"""PowerToFly jobs feed parsing."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from shortlist.sources.curated.powertofly import parse_job, parse_payload

FIXTURES = Path(__file__).parent.parent / "fixtures/curated"


def test_parse_powertofly_payload() -> None:
    jobs = parse_payload(json.loads((FIXTURES / "powertofly.json").read_text()))
    assert len(jobs) == 3
    job = jobs[0]
    assert job.source == "powertofly"
    assert job.external_id == "2696028"
    assert job.company == "AbbVie"  # the feed's "description" is the employer
    assert job.title == "Supply Chain Planner"
    assert str(job.url) == "https://powertofly.com/jobs/detail/2696028"
    assert job.posted_at == datetime(2026, 12, 23, tzinfo=UTC)
    assert job.location == "Sligo, C, Ireland"
    assert job.remote is False  # type "Onsite"
    assert job.description_md is None


def test_remote_type_marks_the_job_remote() -> None:
    item = {
        "link": "https://powertofly.com/jobs/detail/1",
        "title": "Engineer",
        "description": "Acme",
        "published_on": "2026-12-23",
        "job_location": "United States",
        "type": "Remote",
    }
    job = parse_job(item)
    assert job is not None and job.remote is True


def test_item_without_a_link_is_skipped() -> None:
    assert parse_job({"title": "Engineer", "description": "Acme"}) is None


def test_one_bad_item_does_not_drop_the_rest() -> None:
    payload = json.loads((FIXTURES / "powertofly.json").read_text())
    good, bad = payload["items"][0], payload["items"][1] | {"link": "not a url"}
    assert [j.external_id for j in parse_payload({"items": [bad, good]})] == ["2696028"]


def test_dated_published_on_keeps_its_offset() -> None:
    item = json.loads((FIXTURES / "powertofly.json").read_text())["items"][0]
    job = parse_job(item | {"published_on": "2026-12-23T10:00:00+02:00"})
    assert job is not None
    assert job.posted_at == datetime(2026, 12, 23, 8, 0, tzinfo=UTC)
