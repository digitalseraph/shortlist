"""Adzuna job search API source: a large US job-ad aggregator.

API: https://developer.adzuna.com/docs/search (parameters in the spec behind
https://developer.adzuna.com/activedocs). Needs a free app id and key, read
from the ADZUNA_APP_ID and ADZUNA_APP_KEY environment variables unless passed.
A free app has a daily call limit; a 429 stops the run and reports the source
for a pause until 00:00 UTC, or for as long as Retry-After asks.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import httpx
from pydantic import HttpUrl

from shortlist import places
from shortlist.models import RawJob
from shortlist.sources._ratelimit import RateLimitHit, next_utc_midnight, retry_after
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_API = "https://api.adzuna.com/v1/api/jobs/us/search/{page}"
APP_ID_ENV = "ADZUNA_APP_ID"
APP_KEY_ENV = "ADZUNA_APP_KEY"
_PAGE_SIZE = 50


def _reason(e: httpx.HTTPError) -> str:
    """Why a request failed, without the URL: httpx quotes it, keys included."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"HTTP {e.response.status_code}"
    return type(e).__name__


def _salary(item: dict[str, Any]) -> tuple[int | None, int | None]:
    # Adzuna estimates a salary when the ad has none; an estimate is not an
    # offer, so it must not pass or fail the pay floor.
    if str(item.get("salary_is_predicted")) == "1":
        return (None, None)

    def _int(v: Any) -> int | None:
        with contextlib.suppress(TypeError, ValueError):
            return int(float(v))
        return None

    return _int(item.get("salary_min")), _int(item.get("salary_max"))


def parse_job(item: dict[str, Any], *, remote: bool = False) -> RawJob | None:
    try:
        jid = str(item["id"])
        title = str(item["title"])
        url = str(item["redirect_url"])
        posted = datetime.fromisoformat(str(item["created"]).replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    if posted.tzinfo is None:
        posted = posted.replace(tzinfo=UTC)
    comp_min, comp_max = _salary(item)
    description = str(item.get("description") or "")
    return RawJob(
        source="adzuna",
        external_id=jid,
        company=str((item.get("company") or {}).get("display_name") or "Unknown"),
        title=title,
        url=HttpUrl(url),
        posted_at=posted,
        location=str((item.get("location") or {}).get("display_name") or "") or None,
        remote=remote,
        comp_min=comp_min,
        comp_max=comp_max,
        description_md=description[:2000] or None,
    )


def parse_results(payload: dict[str, Any], *, remote: bool = False) -> list[RawJob]:
    items = payload.get("results") or []
    return [rj for it in items if (rj := parse_job(it, remote=remote)) is not None]


class AdzunaSource(Source):
    name: ClassVar[str] = "adzuna"

    def __init__(
        self,
        *,
        queries: list[str],
        locations: list[str] | None = None,
        distance_km: int = 40,
        max_days_old: int = 30,
        max_pages: int = 2,
        app_id: str | None = None,
        app_key: str | None = None,
        timeout: float = 30.0,
    ):
        self._queries = queries
        # No locations means one nationwide search per query.
        self._locations: list[str | None] = list(locations or []) or [None]
        self._distance_km = distance_km
        self._max_days_old = max_days_old
        self._max_pages = max_pages
        self._app_id = app_id
        self._app_key = app_key
        self._client = httpx.Client(timeout=timeout)
        self._outcomes: dict[str, RateLimitHit | None] = {}  # "" is the whole source

    def __del__(self) -> None:
        with contextlib.suppress(Exception):
            self._client.close()

    def target_outcomes(self) -> dict[str, RateLimitHit | None]:
        return dict(self._outcomes)

    def search_params(self) -> list[dict[str, str]]:
        """Query parameters (without keys or page) for every query in every location."""
        out: list[dict[str, str]] = []
        for q in self._queries:
            for loc in self._locations:
                params = {
                    "what": q,
                    "max_days_old": str(self._max_days_old),
                    "results_per_page": str(_PAGE_SIZE),
                    "content-type": "application/json",
                }
                if loc == places.REMOTE:
                    # Adzuna has no remote filter: search nationwide for the keyword.
                    params["what"] = f"{q} remote"
                elif loc:
                    params["where"] = loc
                    params["distance"] = str(self._distance_km)
                out.append(params)
        return out

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        app_id = self._app_id or os.environ.get(APP_ID_ENV)
        app_key = self._app_key or os.environ.get(APP_KEY_ENV)
        if not app_id or not app_key:
            raise RuntimeError(f"set {APP_ID_ENV} and {APP_KEY_ENV} to search Adzuna")
        return iter(self._fetch_all({"app_id": app_id, "app_key": app_key}))

    def _fetch_all(self, keys: dict[str, str]) -> list[RawJob]:
        out: list[RawJob] = []
        # search_params() runs queries x locations in this same order.
        remote_flags = [loc == places.REMOTE for _ in self._queries for loc in self._locations]
        searches = list(zip(self.search_params(), remote_flags, strict=True))
        labels = self._searches(self._queries, self._locations)
        for params, remote in self._each(searches, labels):
            for page in range(1, self._max_pages + 1):
                try:
                    resp = self._client.get(_API.format(page=page), params={**keys, **params})
                    if resp.status_code == 429:
                        self._outcomes[""] = _quota_hit(resp)
                        logger.warning(
                            "adzuna: daily request limit reached; stopping with %d jobs", len(out)
                        )
                        return out
                    resp.raise_for_status()
                except httpx.HTTPError as e:
                    logger.warning("adzuna: search failed for %s: %s", params, _reason(e))
                    break
                payload = resp.json()
                out.extend(parse_results(payload, remote=remote))
                if len(payload.get("results") or []) < _PAGE_SIZE:
                    break  # last page
        self._outcomes[""] = None
        return out


def _quota_hit(resp: httpx.Response) -> RateLimitHit:
    """Pause until the daily reset at 00:00 UTC, unless Retry-After says otherwise."""
    wait = retry_after(resp)
    if wait is None:
        return RateLimitHit(until=next_utc_midnight())
    return RateLimitHit(retry_after=wait, until=datetime.now(UTC) + timedelta(seconds=wait))
