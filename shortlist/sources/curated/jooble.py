"""Jooble REST API source: a job aggregator with a free, tightly capped key.

API: https://jooblehelpcenter.freshdesk.com/en/support/solutions/articles/60001448238-rest-api-documentation
The key is read from the JOOBLE_API_KEY environment variable unless passed.
A free key allows 100 requests a day (reset at midnight UTC); past that the API
answers 429, so the run stops there, keeps what it already collected, and
reports the source for a pause until the quota resets.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
from pydantic import HttpUrl

from shortlist import places
from shortlist.models import RawJob
from shortlist.sources._comp import parse_comp_from_text
from shortlist.sources._ratelimit import RateLimitHit, next_utc_midnight, retry_after
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_API = "https://jooble.org/api/{key}"
KEY_ENV = "JOOBLE_API_KEY"
_PAGE_SIZE = 50
# The only radius values (km) the API accepts.
ALLOWED_RADII_KM = (0, 4, 8, 16, 26, 40, 80)
# Every later request with the same key fails the same way.
_STOP_STATUSES = {403: "API key rejected", 429: "daily request quota used up"}


def _reason(e: httpx.HTTPError) -> str:
    """Why a request failed, without the URL: httpx quotes it, key included."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}"
    return type(e).__name__


def snap_radius(km: int) -> int:
    """The allowed radius nearest to `km`; ties go to the wider one."""
    return min(ALLOWED_RADII_KM, key=lambda r: (abs(r - km), -r))


def parse_job(item: dict[str, Any], *, remote: bool = False) -> RawJob | None:
    try:
        jid = str(item["id"])
        title = str(item["title"])
        url = str(item["link"])
        posted = datetime.fromisoformat(str(item["updated"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    if posted.tzinfo is None:  # assume UTC when Jooble omits the offset
        posted = posted.replace(tzinfo=UTC)
    comp_min, comp_max = parse_comp_from_text(str(item.get("salary") or ""))
    snippet = str(item.get("snippet") or "")
    return RawJob(
        source="jooble",
        external_id=jid,
        company=str(item.get("company") or "") or "Unknown",
        title=title,
        url=HttpUrl(url),
        posted_at=posted,
        location=str(item.get("location") or "") or None,
        remote=remote,
        comp_min=comp_min,
        comp_max=comp_max,
        description_md=snippet[:2000] or None,
    )


def parse_results(payload: dict[str, Any], *, remote: bool = False) -> list[RawJob]:
    items = payload.get("jobs") or []
    return [rj for it in items if (rj := parse_job(it, remote=remote)) is not None]


class _StopRun(Exception):
    def __init__(self, reason: str, hit: RateLimitHit | None = None) -> None:
        super().__init__(reason)
        self.hit = hit  # set when the daily quota ran out


class JoobleSource(Source):
    name: ClassVar[str] = "jooble"

    def __init__(
        self,
        *,
        queries: list[str],
        locations: list[str] | None = None,
        radius_km: int = 40,
        max_pages: int = 1,
        api_key: str | None = None,
        timeout: float = 30.0,
    ):
        self._queries = queries
        # No locations means one nationwide search per query.
        self._locations: list[str | None] = list(locations or []) or [None]
        self._radius = snap_radius(radius_km)
        # Each page is one request against the 100-a-day quota.
        self._max_pages = max_pages
        self._api_key = api_key
        self._client = httpx.Client(timeout=timeout)
        self._outcomes: dict[str, RateLimitHit | None] = {}  # "" is the whole source

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self._client.close()

    def target_outcomes(self) -> dict[str, RateLimitHit | None]:
        return dict(self._outcomes)

    def search_bodies(self) -> list[dict[str, Any]]:
        """Request bodies (page 1) for every query in every location."""
        out: list[dict[str, Any]] = []
        for q in self._queries:
            for loc in self._locations:
                body: dict[str, Any] = {"keywords": q, "location": "", "ResultOnPage": _PAGE_SIZE}
                if loc == places.REMOTE:
                    # Jooble has no remote filter: search nationwide for the keyword.
                    body["keywords"] = f"{q} remote"
                elif loc:
                    body["location"] = loc
                    body["radius"] = str(self._radius)
                out.append(body)
        return out

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        key = self._api_key or os.environ.get(KEY_ENV)
        if not key:
            raise RuntimeError(f"set {KEY_ENV} to search Jooble")
        return iter(self._fetch_all(key))

    def _fetch_all(self, key: str) -> list[RawJob]:
        out: list[RawJob] = []
        # search_bodies() runs queries x locations in this same order.
        remote_flags = [loc == places.REMOTE for _ in self._queries for loc in self._locations]
        try:
            searches = list(zip(self.search_bodies(), remote_flags, strict=True))
            labels = self._searches(self._queries, self._locations)
            for body, remote in self._each(searches, labels):
                out.extend(self._search(key, body, remote=remote))
        except _StopRun as e:
            logger.warning("jooble: %s; stopping with %d jobs", e, len(out))
            if e.hit:
                self._outcomes[""] = e.hit
        else:
            self._outcomes[""] = None
        return out

    def _search(self, key: str, body: dict[str, Any], *, remote: bool) -> list[RawJob]:
        out: list[RawJob] = []
        for page in range(1, self._max_pages + 1):
            try:
                resp = self._client.post(_API.format(key=key), json={**body, "page": page})
                if resp.status_code == 429:
                    hit = RateLimitHit(retry_after=retry_after(resp), until=next_utc_midnight())
                    raise _StopRun(_STOP_STATUSES[429], hit)
                if resp.status_code in _STOP_STATUSES:
                    raise _StopRun(_STOP_STATUSES[resp.status_code])
                resp.raise_for_status()
            except httpx.HTTPError as e:
                logger.warning("jooble: search failed for %s: %s", body, _reason(e))
                break
            payload = resp.json()
            out.extend(parse_results(payload, remote=remote))
            if len(payload.get("jobs") or []) < _PAGE_SIZE:
                break  # last page
        return out
