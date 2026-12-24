"""Welcome to the Jungle company job pages (formerly Otta).

Job search on the site now needs an account, but each company's page,
https://www.welcometothejungle.com/en/companies/<slug>/jobs, is public. Plain
HTTP gets a redirect loop, so a headless browser loads it. Only the first
page is read (the 30 newest jobs on most pages): robots.txt disallows the
`?page=2` query string.

Two page layouts are in use. Most companies have the current one; some
redirect to /companies-v1/<slug>/jobs, whose cards are `job-thumb-<uuid>`
elements without the company name.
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
_V1_CARD = '[data-testid^="job-thumb-"]'
_FULLY_REMOTE = re.compile(r"\bfull(y)?[- ]remote\b", re.IGNORECASE)


class WelcomeToTheJungleBanDetectedError(RuntimeError):
    pass


def company_slug(entry: str) -> str:
    """A company's slug from the slug itself or a link to its page."""
    m = _SLUG.search(entry)
    return m.group(1) if m else entry.strip().strip("/")


def is_fully_remote(text: str) -> bool:
    """Only full remote counts: "A few days (at) home" and "Occasional remote" are hybrid."""
    return bool(_FULLY_REMOTE.search(text))


def is_missing_page(url: str, html: str) -> bool:
    """A wrong company slug lands on /en/404, titled "Error 404"."""
    if url.rstrip("/").endswith("/404"):
        return True
    title = BeautifulSoup(html, "html.parser").title
    return title is not None and "Error 404" in title.get_text()


def _url(href: str) -> HttpUrl:
    return HttpUrl(f"{_SITE}{href}" if href.startswith("/") else href)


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
    """A card in the current layout."""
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
        url=_url(href),
        posted_at=_posted(card),
        location=location or None,
        remote=is_fully_remote(remote),
        description_md="\n\n".join(t for t in (summary, details) if t) or None,
    )


def _parse_v1_card(thumb: Tag) -> RawJob | None:
    """A card in the older layout: tags in order contract, location, remote."""
    link = thumb.select_one('a[href*="/jobs/"]')
    if link is None:
        return None
    href = str(link.get("href") or "")
    heading = link.select_one("h2") or link
    tags_el = link.find_next_sibling("div")
    tags = (
        [d.get_text(strip=True) for d in tags_el.find_all("div", recursive=False)]
        if tags_el
        else []
    )
    contract, location, remote = (tags + ["", "", ""])[:3]
    time_el = thumb.select_one("time[datetime]")
    try:
        posted = datetime.fromisoformat(str(time_el["datetime"])) if time_el else None
    except ValueError:
        posted = None
    return RawJob(
        source="welcometothejungle",
        # The href ends in a city, not an id, so the card's UUID identifies it.
        external_id=str(thumb.get("data-object-id") or href),
        company=company_slug(href).replace("-", " ").title(),
        title=heading.get_text(strip=True),
        url=_url(href),
        posted_at=posted or datetime.now(UTC),
        location=location or None,
        remote=is_fully_remote(remote),
        description_md=" · ".join(t for t in (contract, remote, location) if t) or None,
    )


def parse_company_html(html: str) -> list[RawJob]:
    if any(m.lower() in html.lower() for m in _BAN_MARKERS):
        raise WelcomeToTheJungleBanDetectedError("ban marker in page")
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one(_V1_CARD) is not None:
        return [rj for t in soup.select(_V1_CARD) if (rj := _parse_v1_card(t)) is not None]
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
                    if is_missing_page(page.url, await page.content()):
                        logger.warning("welcometothejungle: no company page for %s", slug)
                        continue
                    await page.wait_for_selector(f"{_JOB_LINK}, {_V1_CARD}", timeout=15_000)
                except Exception as e:  # noqa: BLE001 - a company with no jobs times out too
                    logger.warning("welcometothejungle: %s load failed: %s", slug, e)
                    continue
                out.extend(parse_company_html(await page.content()))
                await asyncio.sleep(self._rate)
        return out
