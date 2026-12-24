"""RSS feeds of remote job boards: We Work Remotely, Jobspresso, Virtual Vocations."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import respx

from shortlist.sources.feeds.boards import (
    JobspressoSource,
    VirtualVocationsSource,
    WeWorkRemotelySource,
)

FIXTURES = Path(__file__).parent.parent / "fixtures/feeds"


def test_we_work_remotely_splits_company_from_title() -> None:
    jobs = WeWorkRemotelySource.parse((FIXTURES / "weworkremotely.rss").read_bytes())
    assert len(jobs) == 2
    job = jobs[0]
    assert job.source == "weworkremotely"
    assert job.company == "Lemon.io"
    assert job.title == "Senior React Full-stack Developer"
    assert job.location == "Anywhere in the World"
    assert job.remote is True
    assert job.posted_at == datetime(2026, 12, 22, 18, 58, 7, tzinfo=UTC)
    assert jobs[1].company == "NetworkTigers, Inc."


def test_jobspresso_reads_company_and_place_from_the_author() -> None:
    jobs = JobspressoSource.parse((FIXTURES / "jobspresso.rss").read_bytes())
    assert len(jobs) == 2
    job = jobs[0]
    assert job.source == "jobspresso"
    assert job.company == "Five9"
    assert job.title == "Associate Customer Success Manager"
    assert job.location == "Latin America"
    assert job.remote is True


def test_virtual_vocations_names_the_board_when_the_company_is_hidden() -> None:
    jobs = VirtualVocationsSource.parse((FIXTURES / "virtualvocations.rss").read_bytes())
    assert len(jobs) == 2
    job = jobs[0]
    assert job.source == "virtualvocations"
    assert job.company == "Virtual Vocations"
    assert job.title == "HR Consultant for Theft Cases"
    assert job.remote is True


@respx.mock
def test_fetch_failure_yields_nothing() -> None:
    respx.get(WeWorkRemotelySource.url).mock(return_value=httpx.Response(503))
    assert list(WeWorkRemotelySource().fetch(None)) == []


@respx.mock
def test_fetch_reads_the_feed() -> None:
    body = (FIXTURES / "jobspresso.rss").read_bytes()
    respx.get(JobspressoSource.url).mock(return_value=httpx.Response(200, content=body))
    assert [j.company for j in JobspressoSource().fetch(None)] == ["Five9", "Five9"]
