"""Working Nomads public JSON source.

API: https://www.workingnomads.com/api/exposed_jobs/ (recent remote jobs,
all categories, one request).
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
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_API = "https://www.workingnomads.com/api/exposed_jobs/"


def _utc(dt: datetime) -> datetime:
    """Dates without an offset are read as UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_job(item: dict[str, Any]) -> RawJob | None:
    try:
        url = str(item["url"])
        company = str(item["company_name"])
        title = str(item["title"])
        published = str(item["pub_date"])
    except KeyError:
        return None
    return RawJob(
        source="workingnomads",
        external_id=url.rstrip("/").rsplit("/", 1)[-1],  # .../job/go/2115893/
        company=company,
        title=title,
        url=HttpUrl(url),
        posted_at=_utc(datetime.fromisoformat(published)),
        location=str(item.get("location") or "") or None,
        remote=True,
        description_md=str(item.get("description") or "") or None,
    )


def _parse_or_skip(item: dict[str, Any]) -> RawJob | None:
    """One malformed item (bad date or URL) is logged and skipped, not the whole feed."""
    try:
        return parse_job(item)
    except ValueError as e:  # pydantic's ValidationError is a ValueError
        logger.warning("workingnomads: skipped an item: %s", e)
        return None


def parse_payload(payload: list[dict[str, Any]]) -> list[RawJob]:
    return [rj for it in payload if (rj := _parse_or_skip(it)) is not None]


class WorkingNomadsSource(Source):
    name: ClassVar[str] = "workingnomads"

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
            logger.warning("workingnomads: fetch failed: %s", e)
            return iter([])
        finally:
            self._step(1, 1)
        return iter(parse_payload(resp.json()))
