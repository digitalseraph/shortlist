"""Welcome to the Jungle company job pages (formerly Otta).

Job search on the site now needs an account, but each company's page,
https://www.welcometothejungle.com/en/companies/<slug>/jobs, is public. Plain
HTTP gets a redirect loop, so a headless browser loads it. Only the first
page (30 newest jobs) is read: robots.txt disallows the `?page=2` query string.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import ClassVar

from bs4 import BeautifulSoup, Tag
from pydantic import HttpUrl

from shortlist.models import RawJob
from shortlist.sources._browser import headless_context
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_SITE = "https://www.welcometothejungle.com"
_BAN_MARKERS = ("captcha", "Access Denied")
_JOB_LINK = 'a[href*="/companies/"][href*="/jobs/"]'
_CALENDAR = 'use[href="#calendar"]'
_TAGS = ("contract-type", "remote", "location")
_SLUG = re.compile(r"/companies/([^/?#]+)")


class WelcomeToTheJungleBanDetectedError(RuntimeError):
    pass


def company_slug(entry: str) -> str:
    """A company's slug from the slug itself or a link to its page."""
    m = _SLUG.search(entry)
    return m.group(1) if m else entry.strip().strip("/")


def _card_of(link: Tag) -> Tag | None:
    """The smallest element around a job link that holds the job's date, or
    None if that would take in another job (a card without a date)."""
    for parent in link.parents:
        if len({a.get("href") for a in parent.select(_JOB_LINK)}) > 1:
            return None
        if parent.select_one(_CALENDAR) is not None:
            return parent
    return None


def _tag(card: Tag, name: str) -> str:
    el = card.select_one(f'[data-testid="job-card-tag-{name}"] span')
    return el.get_text(strip=True) if el else ""


def _posted(card: Tag) -> datetime:
    icon = card.select_one(_CALENDAR)
    holder = icon.find_parent("div") if icon else None
    text = holder.get_text(strip=True) if holder else ""
    try:
        return datetime.strptime(text, "%B %d, %Y").replace(tzinfo=UTC)
    except ValueError:
        return datetime.now(UTC)


def _parse_card(link: Tag, card: Tag) -> RawJob:
    href = str(link.get("href") or "")
    company_el = link.find_next("p")
    paragraphs = [p.get_text(strip=True) for p in card.select("p")]
    company = company_el.get_text(strip=True) if company_el else company_slug(href)
    summary = next((p for p in paragraphs if p != company), "")
    contract, remote, location = (_tag(card, name) for name in _TAGS)
    details = " · ".join(t for t in (contract, remote, location) if t)
    return RawJob(
        source="welcometothejungle",
        external_id=href.rsplit("_", 1)[-1],  # .../staff-ai-engineer_nantes_uhtp55qe
        company=company,
        title=link.get_text(strip=True),
        url=HttpUrl(f"{_SITE}{href}" if href.startswith("/") else href),
        posted_at=_posted(card),
        location=location or None,
        remote="fully remote" in remote.lower(),  # "A few days home" is hybrid
        description_md="\n\n".join(t for t in (summary, details) if t) or None,
    )


def parse_company_html(html: str) -> list[RawJob]:
    if any(m.lower() in html.lower() for m in _BAN_MARKERS):
        raise WelcomeToTheJungleBanDetectedError("ban marker in page")
    soup = BeautifulSoup(html, "html.parser")
    out: list[RawJob] = []
    seen: set[str] = set()
    for link in soup.select(_JOB_LINK):  # each card links its title twice
        href = str(link.get("href") or "")
        card = _card_of(link)
        if href in seen or card is None:
            continue
        seen.add(href)
        out.append(_parse_card(link, card))
    return out


class WelcomeToTheJungleSource(Source):
    name: ClassVar[str] = "welcometothejungle"
    browser: ClassVar[bool] = True

    def __init__(self, *, companies: list[str], rate_limit_seconds: float = 8.0):
        self._slugs = [company_slug(c) for c in companies]
        self._rate = rate_limit_seconds

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        return iter(asyncio.run(self._fetch_all()))

    async def _fetch_all(self) -> list[RawJob]:
        out: list[RawJob] = []
        async with headless_context() as ctx:
            page = await ctx.new_page()
            for slug in self._each(self._slugs):
                url = f"{_SITE}/en/companies/{slug}/jobs"
                logger.info("welcometothejungle: fetching %s", url)
                try:
                    await page.goto(url, wait_until="domcontentloaded")
                    await page.wait_for_selector(_JOB_LINK, timeout=15_000)
                except Exception as e:  # noqa: BLE001 - a company with no jobs times out too
                    logger.warning("welcometothejungle: %s load failed: %s", slug, e)
                    continue
                out.extend(parse_company_html(await page.content()))
                await asyncio.sleep(self._rate)
        return out
