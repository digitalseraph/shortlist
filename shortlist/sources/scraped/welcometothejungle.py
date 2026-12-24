"""Welcome to the Jungle company job pages (formerly Otta).

Job search on the site now needs an account, but each company's page,
https://www.welcometothejungle.com/en/companies/<slug>/jobs, is public. Plain
HTTP gets a redirect loop, so a headless browser loads it. Only the first
page is read (the 30 newest jobs on most pages): robots.txt disallows the
`?page=2` query string.

Two page layouts are in use. Most companies have the current one; some
redirect to /companies-v1/<slug>/jobs, whose cards are `job-thumb-<uuid>`
elements without the company name.

Ids differ by layout: the current one takes the suffix of the job URL
(`..._nantes_uhtp55qe`), the older one the card's UUID, because its URLs end
in a city. The site shows no id common to both, so a company that moves
between layouts shows its open jobs once more under new ids.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import ClassVar

from bs4 import BeautifulSoup, Tag
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from pydantic import HttpUrl

from shortlist.models import RawJob
from shortlist.sources._browser import block_reason, headless_context
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_SITE = "https://www.welcometothejungle.com"
# Text only a challenge page shows. Never bare "captcha": older-layout pages
# carry a "recaptcha_key" in their config on every normal load.
_BLOCK_MARKERS = ("Verify you are human", "Access Denied</title>")
_EXPECTED_PATH = "/companies"  # both /companies/ and /companies-v1/
_CARDS_TIMEOUT_MS = 15_000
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


def block_reason_for(*, status: int | None, url: str, title: str, html: str = "") -> str | None:
    """Why a loaded company page looks like a block or challenge, or None."""
    return block_reason(
        status=status,
        url=url,
        expected_path=_EXPECTED_PATH,
        title=title,
        html=html,
        markers=_BLOCK_MARKERS,
    )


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
        # .../staff-ai-engineer_nantes_uhtp55qe, without any query or fragment
        external_id=re.split(r"[?#]", href, maxsplit=1)[0].rsplit("_", 1)[-1],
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
    if posted is not None and posted.tzinfo is None:
        posted = posted.replace(tzinfo=UTC)  # site times are UTC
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


def _or_skip(parse: Callable[..., RawJob | None], *tags: Tag) -> RawJob | None:
    """One malformed card is logged and skipped, not the whole page."""
    try:
        return parse(*tags)
    except ValueError as e:  # pydantic's ValidationError is a ValueError
        logger.warning("welcometothejungle: skipped a job card: %s", e)
        return None


def _v1_jobs(soup: BeautifulSoup) -> list[RawJob]:
    return [
        rj for thumb in soup.select(_V1_CARD) if (rj := _or_skip(_parse_v1_card, thumb)) is not None
    ]


def _current_jobs(soup: BeautifulSoup) -> list[RawJob]:
    out: list[RawJob] = []
    seen: set[str] = set()
    cardless: set[str] = set()
    for link in soup.select(_JOB_LINK):  # each card links its title twice
        href = str(link.get("href") or "")
        if href in seen:
            continue
        card = _card_of(link)
        if card is None:
            cardless.add(href)
            continue
        seen.add(href)
        if (rj := _or_skip(_parse_card, link, card)) is not None:
            out.append(rj)
    if missed := cardless - seen:
        logger.warning(
            "welcometothejungle: %d job link(s) without a card; the layout may have changed",
            len(missed),
        )
    return out


def parse_company_html(html: str) -> list[RawJob]:
    """Jobs on a company page, in either layout (older one first)."""
    soup = BeautifulSoup(html, "html.parser")
    return _v1_jobs(soup) or _current_jobs(soup)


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
            for n, slug in enumerate(self._each(self._slugs)):
                if n:  # pause between companies, whatever the last one did
                    await asyncio.sleep(self._rate)
                out.extend(await self._company(page, slug))
        return out

    async def _company(self, page: Page, slug: str) -> list[RawJob]:
        """One company's jobs. Raises the ban error on a block page."""
        url = f"{_SITE}/en/companies/{slug}/jobs"
        logger.info("welcometothejungle: fetching %s", url)
        try:
            response = await page.goto(url, wait_until="domcontentloaded")
        except PlaywrightError as e:
            logger.warning("welcometothejungle: %s load failed: %s", slug, e)
            return []
        status = response.status if response is not None else None
        if is_missing_page(page.url, await page.content()):
            logger.warning("welcometothejungle: no company page for %s", slug)
            return []
        if reason := block_reason_for(status=status, url=page.url, title=await page.title()):
            raise WelcomeToTheJungleBanDetectedError(reason)
        try:
            await page.wait_for_selector(f"{_JOB_LINK}, {_V1_CARD}", timeout=_CARDS_TIMEOUT_MS)
        except PlaywrightError:
            # Markers are looked for only now: a challenge shows no job cards.
            html = await page.content()
            title = await page.title()
            if reason := block_reason_for(status=status, url=page.url, title=title, html=html):
                raise WelcomeToTheJungleBanDetectedError(reason) from None
            logger.warning("welcometothejungle: no jobs shown for %s", slug)
            return []
        return parse_company_html(await page.content())
