"""Glassdoor public job search."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import ClassVar
from urllib.parse import urlencode

from bs4 import BeautifulSoup, Tag
from pydantic import HttpUrl

from shortlist.models import RawJob
from shortlist.sources._browser import headless_context, open_results
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_BASE = "https://www.glassdoor.com/Job/jobs.htm"
_BAN_MARKERS = ("captcha", "Access Denied", "blocked")
# Every results URL has this in its path (/Job/jobs.htm, /Job/...-SRCH_...);
# a block redirects elsewhere.
_RESULTS_PATH = "/Job/"
_CARD = 'li[data-test="jobListing"]'


class GlassdoorBanDetectedError(RuntimeError):
    pass


def _parse_age(s: str, *, now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    m = re.match(r"^(\d+)\s*([hdmw])", s.strip().lower())
    if not m:
        return now
    n = int(m.group(1))
    unit = m.group(2)
    if unit == "h":
        return now - timedelta(hours=n)
    if unit == "d":
        return now - timedelta(days=n)
    if unit == "w":
        return now - timedelta(weeks=n)
    if unit == "m":
        return now - timedelta(days=n * 30)
    return now


def _parse_card(card: Tag) -> RawJob | None:
    a = card.select_one('a[data-test="job-title"]')
    company_el = card.select_one('[data-test="employer-name"]')
    location_el = card.select_one('[data-test="emp-location"]')
    snippet_el = card.select_one(".JobCard_jobDescriptionSnippet")
    age_el = card.select_one('[data-test="job-age"]')

    if a is None:
        return None
    title = a.get_text(strip=True)
    href = str(a.get("href") or "")
    if href.startswith("/"):
        href = f"https://www.glassdoor.com{href}"
    external_id = str(a.get("data-id") or "")
    if not external_id:
        m = re.search(r"jl=(\d+)", href)
        if m is None:
            return None
        external_id = m.group(1)

    location = location_el.get_text(strip=True) if location_el else ""
    return RawJob(
        source="glassdoor",
        external_id=external_id,
        company=company_el.get_text(strip=True) if company_el else "Unknown",
        title=title,
        url=HttpUrl(href),
        posted_at=_parse_age(age_el.get_text(strip=True) if age_el else ""),
        location=location or None,
        remote="remote" in location.lower(),
        description_md=snippet_el.get_text(strip=True) if snippet_el else None,
    )


def parse_search_html(html: str) -> list[RawJob]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select(_CARD)
    # Normal results pages also load reCAPTCHA and carry "blocked" JSON flags,
    # so a marker only means a ban when the page has no listings at all.
    if not cards and any(m.lower() in html.lower() for m in _BAN_MARKERS):
        raise GlassdoorBanDetectedError("ban marker found")
    return [rj for card in cards if (rj := _parse_card(card)) is not None]


class GlassdoorSource(Source):
    name: ClassVar[str] = "glassdoor"
    browser: ClassVar[bool] = True

    def __init__(
        self,
        *,
        queries: list[str],
        locations: list[str] | None = None,
        rate_limit_seconds: float = 10.0,
    ):
        self._queries = queries
        self._locations = locations or ["Remote"]
        self._rate = rate_limit_seconds

    def search_urls(self) -> list[str]:
        """One URL for every query in every location."""
        return [
            f"{_BASE}?{urlencode({'sc.keyword': q, 'locKeyword': loc})}"
            for q in self._queries
            for loc in self._locations
        ]

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        # Jobs found before a block are still yielded (and stored by the
        # caller); the ban is raised afterwards so the source cools down.
        jobs, ban = asyncio.run(self._fetch_all())
        yield from jobs
        if ban:
            raise GlassdoorBanDetectedError(ban)

    async def _fetch_all(self) -> tuple[list[RawJob], str | None]:
        """All jobs found, and why Glassdoor blocked us (None if it did not).

        A block stops the remaining searches: once a site starts challenging,
        every later request in the run is challenged too.
        """
        out: list[RawJob] = []
        async with headless_context() as ctx:
            page = await ctx.new_page()
            labels = self._searches(self._queries, self._locations)
            for url in self._each(self.search_urls(), labels):
                logger.info("glassdoor: fetching %s", url)
                try:
                    blocked = await open_results(
                        page,
                        url,
                        selector=_CARD,
                        expected_path=_RESULTS_PATH,
                        markers=_BAN_MARKERS,
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("glassdoor: load failed: %s", e)
                    continue
                if blocked:
                    logger.warning("glassdoor: blocked (%s); stopping", blocked)
                    return out, blocked
                try:
                    out.extend(parse_search_html(await page.content()))
                except GlassdoorBanDetectedError as e:
                    return out, f"{e} at {page.url}"
                await asyncio.sleep(self._rate)
        return out, None
