"""RSS feeds of remote-only job boards, each its own source.

They reuse the generic RSS parsing, then fill in what each board's feed puts
somewhere odd: We Work Remotely prefixes the title with "Company: ", Jobspresso
puts "Company<br>⚲&nbsp;Place" in the author, Virtual Vocations hides it.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime
from typing import Any, ClassVar

import feedparser  # type: ignore[import-untyped]
import httpx

from shortlist.models import RawJob
from shortlist.sources.base import Source
from shortlist.sources.feeds.rss import entry_to_rawjob

logger = logging.getLogger(__name__)


class BoardFeedSource(Source):
    """One board's feed. Subclasses set `name`, `url` and `board`."""

    url: ClassVar[str]
    board: ClassVar[str]  # the company to show when the feed names none
    company_in_title: ClassVar[bool] = False

    def __init__(self, *, timeout: float = 30.0):
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 shortlist/0.1"},
        )

    def __del__(self) -> None:
        with suppress(Exception):
            self._client.close()

    @classmethod
    def parse(cls, content: bytes) -> list[RawJob]:
        parsed = feedparser.parse(content)
        out: list[RawJob] = []
        for entry in parsed.entries:
            job = entry_to_rawjob(entry, channel_title=cls.board, feed_url=cls.url, source=cls.name)
            if job is not None:
                out.append(cls._refine(job, entry))
        return out

    @classmethod
    def _refine(cls, job: RawJob, entry: Any) -> RawJob:
        company, title, place = job.company, job.title, str(entry.get("region") or "")
        author = html.unescape(str(entry.get("author") or ""))
        if author:
            company, _, where = author.partition("<br>")
            place = where.strip("⚲ \xa0")
        elif cls.company_in_title and ": " in title:
            company, title = title.split(": ", 1)
        return job.model_copy(
            update={
                "company": company.strip() or cls.board,
                "title": title.strip(),
                "location": place or job.location,
                "remote": True,  # remote-only boards
            }
        )

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        self._step(0, 1)
        try:
            resp = self._client.get(self.url)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            logger.warning("%s: fetch failed: %s", self.name, e)
            return iter([])
        finally:
            self._step(1, 1)
        return iter(self.parse(resp.content))


class WeWorkRemotelySource(BoardFeedSource):
    name: ClassVar[str] = "weworkremotely"
    url: ClassVar[str] = "https://weworkremotely.com/remote-jobs.rss"
    board: ClassVar[str] = "We Work Remotely"
    company_in_title: ClassVar[bool] = True


class JobspressoSource(BoardFeedSource):
    name: ClassVar[str] = "jobspresso"
    # The job post type's own feed; robots.txt disallows URLs with a "?".
    url: ClassVar[str] = "https://jobspresso.co/jobs/feed/"
    board: ClassVar[str] = "Jobspresso"


class VirtualVocationsSource(BoardFeedSource):
    name: ClassVar[str] = "virtualvocations"
    url: ClassVar[str] = "https://www.virtualvocations.com/rss"
    board: ClassVar[str] = "Virtual Vocations"
