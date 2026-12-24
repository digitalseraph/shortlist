"""PowerToFly jobs feed source.

https://powertofly.com/jobs/rss/ answers JSON ({items, status}) despite the
name. It returns only 3 jobs a request, and page, limit, per_page and size
do not change that (checked 2026-12-24), so each fetch adds a few.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
from pydantic import HttpUrl

from shortlist.models import RawJob
from shortlist.sources._remote import says_remote
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_API = "https://powertofly.com/jobs/rss/"


def _utc(dt: datetime) -> datetime:
    """Dates without an offset are read as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_job(item: dict[str, Any]) -> RawJob | None:
    try:
        link = str(item["link"])
        title = str(item["title"])
        company = str(item["description"])  # the feed puts the employer here
        published = str(item["published_on"])
    except KeyError:
        return None
    location = str(item.get("job_location") or "")
    return RawJob(
        source="powertofly",
        external_id=link.rstrip("/").rsplit("/", 1)[-1],  # .../jobs/detail/2696028
        company=company,
        title=title,
        url=HttpUrl(link),
        posted_at=_utc(datetime.fromisoformat(published)),
        location=location or None,
        remote=says_remote(title, f"{item.get('type') or ''} {location}"),
    )


def _parse_or_skip(item: dict[str, Any]) -> RawJob | None:
    """One malformed item (bad date or URL) is logged and skipped, not the whole feed."""
    try:
        return parse_job(item)
    except ValueError as e:  # pydantic's ValidationError is a ValueError
        logger.warning("powertofly: skipped an item: %s", e)
        return None


def parse_payload(payload: dict[str, Any]) -> list[RawJob]:
    items = payload.get("items") or []
    return [rj for it in items if (rj := _parse_or_skip(it)) is not None]


class PowerToFlySource(Source):
    name: ClassVar[str] = "powertofly"

    def __init__(self, *, timeout: float = 30.0):
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 shortlist/0.1"},
        )

    def __del__(self) -> None:
        with suppress(Exception):
            self._client.close()

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        self._step(0, 1)
        try:
            resp = self._client.get(_API)
            resp.raise_for_status()
        except httpx.HTTPError as e:
            logger.warning("powertofly: fetch failed: %s", e)
            return iter([])
        finally:
            self._step(1, 1)
        return iter(parse_payload(resp.json()))
