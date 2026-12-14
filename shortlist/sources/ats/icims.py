"""iCIMS career-site job postings.

Public, unauthenticated, server-rendered HTML (no JSON API). Many hospital
systems (Northside, Emory Healthcare) post here:
  GET https://{host}/jobs/search?ss=1&searchKeyword={q}&in_iframe=1&pr={page}
  GET https://{host}/jobs/{id}/{slug}/job?in_iframe=1

`in_iframe=1` returns the bare listing without the site chrome. `pr` is the
0-based results page (50 cards a page). Job pages embed a schema.org
JobPosting JSON-LD block, which is preferred over the visible markup for the
title, location and posted date.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Tag
from pydantic import HttpUrl
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from shortlist.models import RawJob
from shortlist.sources._comp import parse_comp_from_text
from shortlist.sources._ratelimit import RateLimited, RateLimitHit, clock, retry_after
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_HOST_RE = re.compile(r"^[a-z0-9-]+\.icims\.com$")
_JOB_PATH_RE = re.compile(r"^/jobs/(\d+)/[^/]+/job$")
_PAGE_RE = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)")
# "US-GA-Atlanta" -> country, region, city.
_ICIMS_LOC_RE = re.compile(r"^[A-Z]{2}-([A-Z]{2})-(.+)$")
# Description wording that means the job itself is remote. A bare "remote"
# would also match e.g. "remote patient monitoring" in clinical postings.
_REMOTE_DESC_RE = re.compile(
    r"\b(?:fully|100%)\s+remote\b|\bremote\s+(?:position|role|opportunity)\b|\bwork\s+from\s+home\b",
    re.IGNORECASE,
)
_REMOTE_RE = re.compile(r"\bremote\b", re.IGNORECASE)
# Header items that state pay, e.g. Emory's "Hourly Minimum: USD $26.60/Hr.".
_PAY_LABEL_RE = re.compile(r"pay|salary|hourly|wage|compensation", re.IGNORECASE)


@dataclass(frozen=True)
class IcimsPortal:
    host: str
    company: str

    @property
    def prefix(self) -> str:
        """First host label, e.g. "careers-northside"; namespaces job ids."""
        return self.host.split(".", 1)[0]


@dataclass(frozen=True)
class SearchHit:
    job_id: str
    url: str  # canonical job URL, without in_iframe
    title: str


@dataclass(frozen=True)
class IcimsJobFields:
    title: str | None
    location: str | None
    posted_at: datetime | None
    description: str | None
    pay: str | None  # pay header items, a safer comp source than the body text


def _company_from_host(host: str) -> str:
    """ "careers-northside.icims.com" -> "Northside" (last dash part of the label)."""
    return host.split(".", 1)[0].rsplit("-", 1)[-1].title()


def parse_portal(line: str) -> IcimsPortal:
    """Parse a config line: a host or any URL on it, optionally "Company | " first."""
    company, sep, rest = line.rpartition("|")
    target = (rest if sep else line).strip()
    if "://" not in target:
        target = f"https://{target}"
    host = (urlsplit(target).hostname or "").lower()
    if not _HOST_RE.match(host):
        raise ValueError(f"not an iCIMS portal: {line!r}")
    return IcimsPortal(host=host, company=company.strip() or _company_from_host(host))


def search_url(host: str) -> str:
    return f"https://{host}/jobs/search"


def search_params(query: str, page: int) -> dict[str, str]:
    return {"ss": "1", "searchKeyword": query, "in_iframe": "1", "pr": str(page)}


def _only_icims_hosts(request: httpx.Request) -> None:
    """httpx request hook: refuse any request, redirect hops included, off *.icims.com."""
    host = request.url.host.lower()
    if request.url.scheme != "https" or not host.endswith(".icims.com"):
        raise httpx.RequestError(f"refusing non-iCIMS URL {request.url}", request=request)


def parse_search_html(html: str, portal: IcimsPortal) -> list[SearchHit]:
    """The job cards on one results page, in page order."""
    soup = BeautifulSoup(html, "html.parser")
    out: list[SearchHit] = []
    for card in soup.select("li.iCIMS_JobCardItem"):
        link = card.select_one("div.title a[href]")
        if link is None:
            continue
        parts = urlsplit(urljoin(f"https://{portal.host}/", str(link["href"])))
        # The page chooses the URLs we fetch next, so only follow links that stay
        # on this portal: exact host, no userinfo, no port.
        if parts.netloc.lower() != portal.host:
            continue
        m = _JOB_PATH_RE.match(parts.path)
        if m is None:
            continue
        heading = link.find("h3")
        title = (heading or link).get_text(" ", strip=True)
        out.append(
            SearchHit(job_id=m.group(1), url=f"https://{portal.host}{parts.path}", title=title)
        )
    return out


def page_count(html: str) -> int | None:
    """Total results pages from the "Page N of M" heading, if shown."""
    m = _PAGE_RE.search(BeautifulSoup(html, "html.parser").get_text(" "))
    return int(m.group(2)) if m else None


def _json_ld(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "JobPosting":
            return data
    return {}


def _ld_location(ld: dict[str, Any]) -> str | None:
    places = ld.get("jobLocation") or []
    if isinstance(places, dict):
        places = [places]
    names: list[str] = []
    for place in places:
        addr = place.get("address") if isinstance(place, dict) else None
        if not isinstance(addr, dict):
            continue
        name = ", ".join(str(addr[k]) for k in ("addressLocality", "addressRegion") if addr.get(k))
        if name and name not in names:
            names.append(name)
    return "; ".join(names) or None


def _ld_posted(ld: dict[str, Any]) -> datetime | None:
    raw = ld.get("datePosted")
    if not isinstance(raw, str):
        return None
    try:
        posted = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return posted if posted.tzinfo else posted.replace(tzinfo=UTC)


def _text(el: Tag) -> str:
    """Element text with one line per block/<br>, blank lines dropped."""
    return el.get_text("\n", strip=True)


def _header_fields(content: Tag) -> list[tuple[str, str]]:
    """(label, value) for the "Category", "Hourly Minimum", ... header items."""
    out: list[tuple[str, str]] = []
    for tag in content.select("div.iCIMS_JobHeaderTag"):
        dt, dd = tag.find("dt"), tag.find("dd")
        if isinstance(dt, Tag) and isinstance(dd, Tag):
            label = dt.get_text(" ", strip=True).rstrip(":")
            value = dd.get_text(" ", strip=True)
            if label and value:
                out.append((label, value))
    return out


def _html_location(content: Tag, fields: list[tuple[str, str]]) -> str | None:
    """Fallback when there is no JSON-LD: "US-GA-Atlanta" -> "Atlanta, GA"."""
    right = content.select_one("div.header.right span:not(.field-label)")
    raw = right.get_text(strip=True) if right else ""
    raw = raw or next((v for k, v in fields if k == "Job Locations"), "")
    m = _ICIMS_LOC_RE.match(raw)
    return f"{m.group(2)}, {m.group(1)}" if m else (raw or None)


def _description(content: Tag, fields: list[tuple[str, str]], ld: dict[str, Any]) -> str | None:
    """Header fields (pay, schedule, ...) then each "## Section" of the posting."""
    lines = [f"{label}: {value}" for label, value in fields]
    for heading in content.select("h2.iCIMS_InfoField_Job"):
        body = heading.find_next_sibling("div", class_="iCIMS_InfoMsg_Job")
        text = _text(body) if isinstance(body, Tag) else ""
        if text:
            lines += ["", f"## {heading.get_text(' ', strip=True)}", "", text]
    if len(lines) == len(fields) and isinstance(ld.get("description"), str):
        text = _text(BeautifulSoup(ld["description"], "html.parser"))
        if text:
            lines += ["", text]
    return "\n".join(lines).strip() or None


def parse_job_html(html: str) -> IcimsJobFields:
    soup = BeautifulSoup(html, "html.parser")
    ld = _json_ld(soup)
    content = soup.select_one("div.iCIMS_JobContent") or soup
    fields = _header_fields(content)
    h1 = content.select_one("h1.iCIMS_Header")
    title = ld.get("title") if isinstance(ld.get("title"), str) else None
    title = title or (h1.get_text(" ", strip=True) if h1 else None)
    return IcimsJobFields(
        title=title or None,
        location=_ld_location(ld) or _html_location(content, fields),
        posted_at=_ld_posted(ld),
        description=_description(content, fields, ld),
        pay="\n".join(f"{k}: {v}" for k, v in fields if _PAY_LABEL_RE.search(k)) or None,
    )


def _is_remote(title: str, location: str | None, description: str | None) -> bool:
    if _REMOTE_RE.search(f"{title} {location or ''}"):
        return True
    return bool(description and _REMOTE_DESC_RE.search(description))


def to_raw_job(portal: IcimsPortal, hit: SearchHit, fields: IcimsJobFields) -> RawJob:
    title = fields.title or hit.title
    comp_min, comp_max = parse_comp_from_text(fields.pay or "")
    if comp_min is None and comp_max is None:
        comp_min, comp_max = parse_comp_from_text(fields.description or "")
    return RawJob(
        source="icims",
        external_id=f"{portal.prefix}:{hit.job_id}",
        company=portal.company,
        title=title,
        url=HttpUrl(hit.url),
        posted_at=fields.posted_at or datetime.now(UTC),
        location=fields.location,
        remote=_is_remote(title, fields.location, fields.description),
        comp_min=comp_min,
        comp_max=comp_max,
        description_md=fields.description,
    )


class IcimsSource(Source):
    """Keyword searches on a set of iCIMS career portals.

    Each portal line is a host or any URL on it, optionally prefixed with a
    display name: "Northside Hospital | careers-northside.icims.com".
    Every job found needs its own page fetch, so `max_pages` and `delay_s`
    keep a run polite.
    """

    name: ClassVar[str] = "icims"

    def __init__(
        self,
        portals: list[str],
        queries: list[str],
        *,
        max_pages: int = 3,
        delay_s: float = 2.0,
        client: httpx.Client | None = None,
    ):
        self._portals = portals
        self._queries = queries
        self._max_pages = max_pages
        self._delay_s = delay_s
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 shortlist/0.1"},
            event_hooks={"request": [_only_icims_hosts]},
        )
        self._next_request_at = 0.0
        self._paused: dict[str, datetime] = {}  # portal host -> paused until (UTC)
        self._outcomes: dict[str, RateLimitHit | None] = {}

    def __del__(self) -> None:
        if self._owns_client:
            with contextlib.suppress(Exception):
                self._client.close()

    def skip_targets(self, paused: Mapping[str, datetime]) -> None:
        self._paused = dict(paused)

    def target_outcomes(self) -> dict[str, RateLimitHit | None]:
        return dict(self._outcomes)

    @retry(
        retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.TransportError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential_jitter(initial=1, max=8),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _get(self, url: str, params: dict[str, str]) -> httpx.Response:
        # Every request, retries included, waits delay_s after the last one.
        wait = self._next_request_at - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            resp = self._client.get(url, params=params)
        finally:
            self._next_request_at = time.monotonic() + self._delay_s
        if resp.status_code == 429:
            # Not retried: the portal is paused for a later search instead.
            raise RateLimited(resp.url.host, retry_after(resp))
        if resp.status_code >= 500:
            resp.raise_for_status()
        return resp

    def _search(self, portal: IcimsPortal, query: str) -> Iterator[SearchHit]:
        for page in range(self._max_pages):
            resp = self._get(search_url(portal.host), search_params(query, page))
            resp.raise_for_status()
            hits = parse_search_html(resp.text, portal)
            yield from hits
            total = page_count(resp.text)
            if not hits or total is None or page + 1 >= total:
                return

    def _job(self, portal: IcimsPortal, hit: SearchHit) -> RawJob:
        resp = self._get(hit.url, {"in_iframe": "1"})
        resp.raise_for_status()
        return to_raw_job(portal, hit, parse_job_html(resp.text))

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        seen: set[str] = set()
        progress = {"progress": True}  # kept in the run log; see shortlist.store.runs
        total = len(self._portals)
        # One step per search: every query on every portal. A portal that is
        # skipped or stops early still counts all of its searches.
        per = len(self._queries)
        steps = total * per
        for n, line in enumerate(self._portals, start=1):
            first = (n - 1) * per
            try:
                portal = parse_portal(line)
            except ValueError as e:
                logger.warning("icims: skipping portal: %s", e)
                self._step(first + per, steps)
                continue
            if until := self._paused.get(portal.host):
                logger.info(
                    "icims: %s paused until %s (rate limited); skipping",
                    portal.company,
                    clock(until),
                    extra=progress,
                )
                self._step(first + per, steps, f"{portal.company}, paused")
                continue
            logger.info("icims: searching %s (%d of %d)", portal.company, n, total, extra=progress)
            found = 0
            try:
                for job in self._fetch_portal(portal, seen, first, steps):
                    found += 1
                    yield job
            except RateLimited as e:
                self._outcomes[portal.host] = RateLimitHit(portal.company, e.retry_after)
                logger.warning("icims: %s is rate limiting requests; pausing it", portal.company)
            else:
                self._outcomes[portal.host] = None
            logger.info("icims: %s: %d jobs", portal.company, found, extra=progress)
            self._step(first + per, steps, portal.company)

    def _fetch_portal(
        self, portal: IcimsPortal, seen: set[str], first: int = 0, steps: int | None = None
    ) -> Iterator[RawJob]:
        """Every query on one portal. A 429 (RateLimited) ends the portal.
        `first` of `steps` searches were done before it."""
        progress = {"progress": True}
        for q, query in enumerate(self._queries, start=1):
            label = f"{portal.company}, search {q} of {len(self._queries)}"
            self._step(first + q - 1, steps, label)
            logger.info(
                'icims: %s: search %d of %d, "%s"',
                portal.company,
                q,
                len(self._queries),
                query,
                extra=progress,
            )
            # Keep the pages read before a failure; their jobs are still good.
            hits: list[SearchHit] = []
            try:
                hits.extend(self._search(portal, query))
            except httpx.HTTPError as e:
                logger.warning("icims: search failed for %s %r: %s", portal.host, query, e)
            new = [h for h in hits if f"{portal.prefix}:{h.job_id}" not in seen]
            seen.update(f"{portal.prefix}:{h.job_id}" for h in new)
            logger.info(
                'icims: %s: "%s" found %d jobs, %d not seen yet in this search',
                portal.company,
                query,
                len(hits),
                len(new),
                extra=progress,
            )
            for i, hit in enumerate(new, start=1):
                try:
                    job = self._job(portal, hit)
                except (httpx.HTTPError, ValueError) as e:
                    logger.warning("icims: job %s failed: %s", hit.url, e)
                    continue
                finally:
                    if i % 5 == 0 or i == len(new):
                        logger.info(
                            "icims: %s: read %d of %d job pages",
                            portal.company,
                            i,
                            len(new),
                            extra=progress,
                        )
                yield job
