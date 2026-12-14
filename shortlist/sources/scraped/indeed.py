"""Indeed scraped source."""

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

_BASE = "https://www.indeed.com/jobs"
# Every results URL has this in its path (/jobs, or /q-...-jobs.html);
# a block redirects elsewhere, e.g. to an auth page.
_RESULTS_PATH = "jobs"
# Text of Indeed's block pages. Not "challenge-platform" or "blocked": every
# normal results page loads Cloudflare's challenge-platform script and carries
# JSON flags such as "isProfileInsightsBlocked".
_BAN_MARKERS = ("Verify you are human", "Additional Verification Required")
# One job card on a results page.
_CARD = "div.job_seen_beacon"


class IndeedBanDetectedError(RuntimeError):
    pass


def _parse_relative_date(text: str, *, now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    s = text.lower()
    if "just posted" in s or "today" in s:
        return now
    m = re.search(r"(\d+)\s*(hour|day|week|month)s?\s*ago", s)
    if not m:
        return now
    n = int(m.group(1))
    unit = m.group(2)
    if unit == "hour":
        return now - timedelta(hours=n)
    if unit == "day":
        return now - timedelta(days=n)
    if unit == "week":
        return now - timedelta(weeks=n)
    return now - timedelta(days=n * 30)


def _normalize_card(card: Tag) -> RawJob | None:
    title_a = card.select_one(".jobTitle a")
    if title_a is None:
        return None
    title = title_a.get_text(strip=True)
    href = str(title_a.get("href") or "")
    if href.startswith("/"):
        href = f"https://www.indeed.com{href}"
    jk_match = re.search(r"jk=([a-zA-Z0-9]+)", href) or re.search(
        r"job_([a-zA-Z0-9]+)", str(title_a.get("id") or "")
    )
    if jk_match is None:
        return None
    external_id = jk_match.group(1)

    company_el = card.select_one('[data-testid="company-name"]')
    location_el = card.select_one('[data-testid="text-location"]')
    snippet_el = card.select_one(".job-snippet")
    date_el = card.select_one(".date")

    location = location_el.get_text(strip=True) if location_el else ""
    posted_at = _parse_relative_date(date_el.get_text(strip=True) if date_el else "")

    return RawJob(
        source="indeed",
        external_id=external_id,
        company=(company_el.get_text(strip=True) if company_el else "Unknown"),
        title=title,
        url=HttpUrl(href),
        posted_at=posted_at,
        location=location or None,
        remote="remote" in location.lower(),
        description_md=snippet_el.get_text(strip=True) if snippet_el else None,
    )


def parse_search_html(html: str, *, query: str) -> list[RawJob]:  # noqa: ARG001
    if any(m.lower() in html.lower() for m in _BAN_MARKERS):
        raise IndeedBanDetectedError("ban / captcha marker found in HTML")
    soup = BeautifulSoup(html, "html.parser")
    return [rj for card in soup.select(_CARD) if (rj := _normalize_card(card)) is not None]


class IndeedSource(Source):
    name: ClassVar[str] = "indeed"
    browser: ClassVar[bool] = True

    def __init__(
        self,
        *,
        queries: list[str],
        locations: list[str] | None = None,
        rate_limit_seconds: float = 8.0,
    ):
        self._queries = queries
        self._locations = locations or ["Remote"]
        self._rate = rate_limit_seconds

    def search_urls(self) -> list[tuple[str, str]]:
        """(query, url) for every query in every location."""
        return [
            (q, f"{_BASE}?{urlencode({'q': q, 'l': loc})}")
            for q in self._queries
            for loc in self._locations
        ]

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        # Jobs found before a block are still yielded (and stored by the
        # caller); the ban is raised afterwards so the source cools down.
        jobs, ban = asyncio.run(self._fetch_all())
        yield from jobs
        if ban:
            raise IndeedBanDetectedError(ban)

    async def _fetch_all(self) -> tuple[list[RawJob], str | None]:
        """All jobs found, and why Indeed blocked us (None if it did not).

        A block stops the remaining searches: once a site starts challenging,
        every later request in the run is challenged too.
        """
        out: list[RawJob] = []
        async with headless_context() as ctx:
            page = await ctx.new_page()
            labels = self._searches(self._queries, self._locations)
            for q, url in self._each(self.search_urls(), labels):
                logger.info("indeed: fetching %s", url)
                try:
                    blocked = await open_results(
                        page,
                        url,
                        selector=_CARD,
                        expected_path=_RESULTS_PATH,
                        markers=_BAN_MARKERS,
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning("indeed: page load failed for %r: %s", q, e)
                    continue
                if blocked:
                    logger.warning("indeed: blocked (%s); stopping", blocked)
                    return out, blocked
                try:
                    out.extend(parse_search_html(await page.content(), query=q))
                except IndeedBanDetectedError as e:
                    return out, f"{e} at {page.url}"
                await asyncio.sleep(self._rate)
        return out, None
