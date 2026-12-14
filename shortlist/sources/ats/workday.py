"""Workday career-site client (the public "CXS" JSON API).

Many hospital systems and health-IT vendors host careers on Workday. Every
career site at https://{tenant}.wdN.myworkdayjobs.com/{site} is backed by an
unauthenticated JSON API:

  POST https://{host}/wday/cxs/{tenant}/{site}/jobs
       {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "..."}
       -> {"total": N, "jobPostings": [{title, externalPath, locationsText,
                                        postedOn, bulletFields}, ...]}
  GET  https://{host}/wday/cxs/{tenant}/{site}{externalPath}
       -> {"jobPostingInfo": {jobDescription (HTML), location, startDate,
                              postedOn, jobReqId, externalUrl, ...}}

Search has no "list everything" mode worth using (hundreds of postings per
hospital), so the source runs each configured query against each site.
Search is fuzzy ("PACS" also matches "PACU"); ranking filters later.
"""

from __future__ import annotations

import contextlib
import html
import logging
import re
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, ClassVar
from urllib.parse import urlparse

import httpx
from pydantic import HttpUrl
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception,
    wait_exponential_jitter,
)

from shortlist.models import LOCAL_EMPLOYER_TAG, RawJob
from shortlist.sources._comp import parse_comp_from_text
from shortlist.sources._ratelimit import RateLimited, RateLimitHit, clock, retry_after
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

# Workday caps a search page at 20 postings; larger values are rejected.
PAGE_SIZE = 20

_USER_AGENT = "Mozilla/5.0 (compatible; job-search-client)"
_HOST_RE = re.compile(r"^(?P<tenant>[a-z0-9-]+)\.wd\d+\.myworkdayjobs\.com$")
_LOCALE_RE = re.compile(r"^[a-z]{2}-[A-Z]{2}$")
_POSTED_DAYS_RE = re.compile(r"(\d+)\+?\s+days?\s+ago", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAG_RE = re.compile(r"</?(?:p|div|h[1-6]|ul|ol|br|tr)\b[^>]*>", re.IGNORECASE)
_LI_TAG_RE = re.compile(r"<li\b[^>]*>", re.IGNORECASE)
_BLANK_LINES_RE = re.compile(r"\n{3,}")


@dataclass(frozen=True)
class WorkdaySite:
    host: str
    tenant: str
    site: str
    company: str
    local: bool = False  # jobs here count as in the person's area

    @property
    def key(self) -> str:
        """Names the site in rate-limit pauses: "wellstar.wd1.myworkdayjobs.com/careers"."""
        return f"{self.host}/{self.site}"


def parse_site(line: str) -> WorkdaySite:
    """Parse `[Company Name | ]https://t.wd1.myworkdayjobs.com/[en-US/]site[ | local]`.

    `| local` marks an employer in the person's area: its postings name
    facilities, not cities, so they're tagged to pass the location filter.

    Raises ValueError when the URL is not a Workday career site.
    """
    parts = [part.strip() for part in line.split("|")]
    local = len(parts) == 3 and parts[2].lower() == "local"
    if len(parts) > 3 or (len(parts) == 3 and not local):
        raise ValueError(f"expected 'Name | URL | local', got {line!r}")
    company, url = (parts[0], parts[1]) if len(parts) > 1 else ("", parts[0])
    if "://" not in url:
        url = f"https://{url}"
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    match = _HOST_RE.match(host)
    if not match:
        raise ValueError(f"not a Workday career-site URL: {line!r}")
    segments = [s for s in parsed.path.split("/") if s and not _LOCALE_RE.match(s)]
    if not segments:
        raise ValueError(f"Workday URL has no career-site name: {line!r}")
    tenant = match["tenant"]
    return WorkdaySite(
        host=host,
        tenant=tenant,
        site=segments[0],
        company=company or tenant.replace("-", " ").title(),
        local=local,
    )


def parse_posted_on(text: str | None, now: datetime) -> datetime | None:
    """Turn Workday's relative "Posted 3 Days Ago" into a datetime.

    "30+ Days Ago" maps to 30 days back: the real date is at least that old.
    """
    if not text:
        return None
    lowered = text.lower()
    if "today" in lowered:
        return now
    if "yesterday" in lowered:
        return now - timedelta(days=1)
    m = _POSTED_DAYS_RE.search(text)
    return now - timedelta(days=int(m.group(1))) if m else None


def _parse_start_date(value: str | None) -> datetime | None:
    """`startDate` is an ISO date ("2026-12-11"); read it as midnight UTC."""
    if not value:
        return None
    try:
        return datetime.combine(date.fromisoformat(value[:10]), datetime.min.time(), tzinfo=UTC)
    except ValueError:
        return None


def _html_to_text(s: str) -> str:
    """Strip tags like the other ATS sources, but keep paragraph and list breaks."""
    s = _LI_TAG_RE.sub("\n- ", s)
    s = _BLOCK_TAG_RE.sub("\n", s)
    s = html.unescape(_TAG_RE.sub("", s))
    lines = (line.strip() for line in s.splitlines())
    return _BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()


def _is_remote(*, remote_type: str, location: str, title: str) -> bool:
    # Workday tenants often model remote work as a "VIRTUAL-<state>" location.
    loc = location.lower()
    return any("remote" in s.lower() for s in (remote_type, location, title)) or "virtual" in loc


def _normalize(
    site: WorkdaySite, posting: dict[str, Any], info: dict[str, Any], *, now: datetime
) -> RawJob:
    """Map a search hit plus its detail (`jobPostingInfo`) to a RawJob."""
    path = posting["externalPath"]
    title = info.get("title") or posting["title"]
    location = info.get("location") or posting.get("locationsText") or ""
    description = _html_to_text(info.get("jobDescription") or "") or None
    comp_min, comp_max = parse_comp_from_text(description) if description else (None, None)
    posted_at = (
        _parse_start_date(info.get("startDate"))
        or parse_posted_on(info.get("postedOn"), now)
        or parse_posted_on(posting.get("postedOn"), now)
        or now
    )
    return RawJob(
        source="workday",
        external_id=f"{site.tenant}:{info.get('jobReqId') or path}",
        company=site.company,
        title=title,
        url=HttpUrl(info.get("externalUrl") or f"https://{site.host}/{site.site}{path}"),
        posted_at=posted_at,
        location=(f"{location} {LOCAL_EMPLOYER_TAG}".strip() if site.local else location) or None,
        remote=_is_remote(remote_type=info.get("remoteType") or "", location=location, title=title),
        comp_min=comp_min,
        comp_max=comp_max,
        description_md=description,
    )


_ATTEMPTS = 4  # server and network errors: one try plus three retries
_RATE_LIMIT_ATTEMPTS = 2  # a 429: one try plus one retry, then the site is paused
_RATE_LIMIT_WAIT_S = 15.0  # pause after a 429 that gives no Retry-After
_MAX_RETRY_AFTER_S = 60.0
_backoff = wait_exponential_jitter(initial=1, max=8)


def _is_rate_limit(exc: BaseException | None) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429


def _is_retryable(exc: BaseException) -> bool:
    """Rate limits, server errors and network failures; never other 4xx."""
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code == 429 or code >= 500
    return False


def _outcome(state: RetryCallState) -> BaseException | None:
    return state.outcome.exception() if state.outcome else None


def _give_up(state: RetryCallState) -> bool:
    """A 429 gets one retry. Waiting out a site that keeps refusing costs minutes
    for nothing, so the site is paused for a later search instead."""
    limit = _RATE_LIMIT_ATTEMPTS if _is_rate_limit(_outcome(state)) else _ATTEMPTS
    return state.attempt_number >= limit


def _retry_wait(state: RetryCallState) -> float:
    """Wait out a 429 (Retry-After, capped); otherwise a short jittered backoff.

    Wellstar answered detail calls 1 s apart with 429s (2026-12-13), and a 1-3 s
    backoff only drew more of them.
    """
    exc = _outcome(state)
    if isinstance(exc, httpx.HTTPStatusError) and _is_rate_limit(exc):
        wait = retry_after(exc.response)
        return min(_RATE_LIMIT_WAIT_S if wait is None else wait, _MAX_RETRY_AFTER_S)
    return float(_backoff(state))


def _log_retry(state: RetryCallState) -> None:
    """Say plainly that a site is being waited on, instead of tenacity's own line."""
    exc = _outcome(state)
    url = str(state.args[2]) if len(state.args) > 2 else ""
    tenant = (urlparse(url).hostname or "workday").split(".")[0]
    wait = state.next_action.sleep if state.next_action else 0
    if _is_rate_limit(exc):
        logger.warning(
            "workday: %s is limiting requests; waiting %.0f s, then trying once more", tenant, wait
        )
        return
    logger.warning(
        "workday: %s did not answer (%s); waiting %.0f s, then retry %d of %d",
        tenant,
        exc,
        wait,
        state.attempt_number,
        _ATTEMPTS - 1,
    )


class WorkdayClient:
    def __init__(self, *, timeout: float = 20.0):
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
        )

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self._client.close()

    @retry(
        retry=retry_if_exception(_is_retryable),
        stop=_give_up,
        wait=_retry_wait,
        before_sleep=_log_retry,
        reraise=True,
    )
    def _send(self, method: str, url: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self._client.request(method, url, json=body)
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data

    @staticmethod
    def _api_base(site: WorkdaySite) -> str:
        return f"https://{site.host}/wday/cxs/{site.tenant}/{site.site}"

    def _call(
        self, site: WorkdaySite, method: str, url: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """`_send`, with a 429 that outlasted its retry raised as RateLimited."""
        try:
            return self._send(method, url, body)
        except httpx.HTTPStatusError as e:
            if _is_rate_limit(e):
                raise RateLimited(site.key, retry_after(e.response)) from e
            raise

    def search(self, site: WorkdaySite, query: str, *, offset: int) -> dict[str, Any]:
        body = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": query}
        return self._call(site, "POST", f"{self._api_base(site)}/jobs", body)

    def detail(self, site: WorkdaySite, external_path: str) -> dict[str, Any]:
        return self._call(site, "GET", f"{self._api_base(site)}{external_path}")


def _last_segment(url_or_path: str) -> str:
    return url_or_path.rstrip("/").rsplit("/", 1)[-1]


class WorkdaySource(Source):
    """Searches a set of Workday career sites for each configured query.

    `sites` are career-site URLs as pasted from a browser, optionally
    prefixed with `Company Name | ` to set the company label.
    """

    name: ClassVar[str] = "workday"

    def __init__(
        self,
        sites: list[str],
        queries: list[str],
        *,
        max_pages: int = 3,
        delay_s: float = 2.0,
        client: WorkdayClient | None = None,
        title_filter: Callable[[str], bool] | None = None,
    ):
        self._sites: list[WorkdaySite] = []
        for line in sites:
            try:
                self._sites.append(parse_site(line))
            except ValueError as e:
                logger.warning("workday: skipping site line: %s", e)
        self._queries = queries
        self._max_pages = max_pages
        self._delay_s = delay_s
        self._client = client or WorkdayClient()
        # Skips the detail call for titles that could never pass the person's
        # filter: Workday's search is fuzzy (PACS also finds PACU nursing jobs).
        self._title_filter = title_filter
        self._known: set[str] = set()  # last URL segments of stored postings
        self._requested = False
        self._paused: dict[str, datetime] = {}  # site key -> paused until (UTC)
        self._outcomes: dict[str, RateLimitHit | None] = {}

    def remember(self, urls: set[str]) -> None:
        # Compare by the last path segment ("Title_JR-82078"): the stored URL may be
        # Workday's externalUrl or one built from the posting path.
        self._known = {_last_segment(u) for u in urls}

    def skip_targets(self, paused: Mapping[str, datetime]) -> None:
        self._paused = dict(paused)

    def target_outcomes(self) -> dict[str, RateLimitHit | None]:
        return dict(self._outcomes)

    def _pause(self) -> None:
        """Sleep between requests (not before the first) to stay polite."""
        if self._requested and self._delay_s > 0:
            time.sleep(self._delay_s)
        self._requested = True

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002 - see remember()
        now = datetime.now(UTC)
        seen: set[tuple[str, str]] = set()
        progress = {"progress": True}  # kept in the run log; see shortlist.store.runs
        # One step per search: every query on every site. A site that is paused
        # or stops early still counts all of its searches, so the bar completes.
        steps = len(self._sites) * len(self._queries)
        for n, site in enumerate(self._sites, start=1):
            first = (n - 1) * len(self._queries)
            if until := self._paused.get(site.key):
                logger.info(
                    "workday: %s paused until %s (rate limited); skipping",
                    site.company,
                    clock(until),
                    extra=progress,
                )
                self._step(first + len(self._queries), steps, f"{site.company}, paused")
                continue
            total = len(self._sites)
            logger.info("workday: searching %s (%d of %d)", site.company, n, total, extra=progress)
            found = 0
            try:
                for job in self._fetch_site(site, now, seen, first, steps):
                    found += 1
                    yield job
            except RateLimited as e:
                # Still throttled after its retry: more queries only draw more 429s.
                self._outcomes[site.key] = RateLimitHit(site.company, e.retry_after)
                logger.warning("workday: %s is rate limiting requests; pausing it", site.company)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                logger.warning("workday fetch failed for %s/%s: %s", site.host, site.site, e)
            else:
                self._outcomes[site.key] = None
            logger.info("workday: %s: %d jobs", site.company, found, extra=progress)
            self._step(first + len(self._queries), steps, site.company)

    def _fetch_site(
        self,
        site: WorkdaySite,
        now: datetime,
        seen: set[tuple[str, str]],
        first: int = 0,
        steps: int | None = None,
    ) -> Iterator[RawJob]:
        """Every query on one site; `first` of `steps` searches were done before it."""
        progress = {"progress": True}
        name = site.company
        for n, query in enumerate(self._queries, start=1):
            self._step(first + n - 1, steps, f"{name}, search {n} of {len(self._queries)}")
            logger.info(
                'workday: %s: search %d of %d, "%s"',
                name,
                n,
                len(self._queries),
                query,
                extra=progress,
            )
            try:
                postings = list(self._search_all(site, query))
            except (httpx.HTTPError, ValueError, KeyError) as e:
                # Any other failed search costs that query, not the site.
                logger.warning(
                    "workday search %r failed for %s/%s: %s", query, site.host, site.site, e
                )
                continue
            matching, new = self._triage(site, postings, seen)
            logger.info(
                'workday: %s: "%s" found %d postings, %d match your titles, %d new',
                name,
                query,
                len(postings),
                matching,
                len(new),
                extra=progress,
            )
            saved = 0
            for i, posting in enumerate(new, start=1):
                job = self._fetch_detail(site, posting, now)
                if job:
                    saved += 1
                    yield job
                if i % 5 == 0 or i == len(new):
                    logger.info(
                        "workday: %s: saved %d of %d new jobs",
                        name,
                        saved,
                        len(new),
                        extra=progress,
                    )

    def _triage(
        self, site: WorkdaySite, postings: list[dict[str, Any]], seen: set[tuple[str, str]]
    ) -> tuple[int, list[dict[str, Any]]]:
        """(how many match the titles, the matching ones not stored yet). Each
        posting is looked at once per fetch, whichever query found it first."""
        matching = 0
        new: list[dict[str, Any]] = []
        for posting in postings:
            key = (site.host, posting["externalPath"])
            if key in seen:
                continue
            seen.add(key)
            if self._title_filter and not self._title_filter(posting.get("title") or ""):
                continue
            matching += 1
            if _last_segment(posting["externalPath"]) not in self._known:
                new.append(posting)
        return matching, new

    def _search_all(self, site: WorkdaySite, query: str) -> Iterator[dict[str, Any]]:
        offset, total = 0, None
        for _ in range(self._max_pages):
            self._pause()
            page = self._client.search(site, query, offset=offset)
            # Workday reports the real total on the first page only.
            if total is None:
                total = int(page.get("total") or 0)
            postings = page.get("jobPostings") or []
            yield from postings
            offset += len(postings)
            if not postings or offset >= total:
                return

    def _fetch_detail(
        self, site: WorkdaySite, posting: dict[str, Any], now: datetime
    ) -> RawJob | None:
        """One posting's detail; a closed or broken posting is skipped, not fatal."""
        self._pause()
        try:
            info = self._client.detail(site, posting["externalPath"]).get("jobPostingInfo") or {}
            return _normalize(site, posting, info, now=now)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            logger.warning(
                "workday detail failed for %s%s: %s", site.host, posting.get("externalPath"), e
            )
            return None
