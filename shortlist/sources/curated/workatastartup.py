"""Work at a Startup (Y Combinator) public jobs page.

https://www.workatastartup.com/jobs is an Inertia app: the server puts the
page's data as HTML-escaped JSON in a `data-page` attribute, so one plain
request (with `Accept: text/html`; anything else gets 406) carries the jobs
in `props.jobs`. No browser needed. The public page shows the 30 newest.
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Iterator
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any, ClassVar

import httpx
from pydantic import HttpUrl

from shortlist.models import RawJob
from shortlist.sources._comp import parse_comp_from_text
from shortlist.sources._remote import says_remote
from shortlist.sources.base import Source

logger = logging.getLogger(__name__)

_SITE = "https://www.workatastartup.com"
_DATA_PAGE = re.compile(r'data-page="([^"]*)"')


def parse_job(item: dict[str, Any], *, now: datetime) -> RawJob | None:
    try:
        jid = str(item["id"])
        company = str(item["companyName"])
        title = str(item["title"])
    except KeyError:
        return None
    location = str(item.get("location") or "")
    comp_min, comp_max = parse_comp_from_text(str(item.get("salary") or ""))
    about = " - ".join(
        str(item[k]) for k in ("companyBatch", "companyOneLiner", "jobType") if item.get(k)
    )
    return RawJob(
        source="workatastartup",
        external_id=jid,
        company=company,
        title=title,
        url=HttpUrl(f"{_SITE}/jobs/{jid}"),
        posted_at=now,  # the page gives no posting date
        location=location or None,
        remote=says_remote(title, location),
        comp_min=comp_min,
        comp_max=comp_max,
        description_md=about or None,
    )


def parse_page(text: str) -> list[RawJob]:
    match = _DATA_PAGE.search(text)
    if match is None:
        logger.warning("workatastartup: no page data; the page layout may have changed")
        return []
    try:
        data = json.loads(html.unescape(match.group(1)))
    except json.JSONDecodeError as e:
        logger.warning("workatastartup: page data unreadable: %s", e)
        return []
    jobs = data.get("props", {}).get("jobs") or []
    now = datetime.now(UTC)
    return [rj for it in jobs if (rj := parse_job(it, now=now)) is not None]


class WorkAtAStartupSource(Source):
    name: ClassVar[str] = "workatastartup"

    def __init__(self, *, timeout: float = 30.0):
        self._client = httpx.Client(
            timeout=timeout,
            headers={"User-Agent": "Mozilla/5.0 shortlist/0.1", "Accept": "text/html"},
        )

    def __del__(self) -> None:
        with suppress(Exception):
            self._client.close()

    def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
        self._step(0, 1)
        try:
            resp = self._client.get(f"{_SITE}/jobs")
            resp.raise_for_status()
        except httpx.HTTPError as e:
            logger.warning("workatastartup: fetch failed: %s", e)
            return iter([])
        finally:
            self._step(1, 1)
        return iter(parse_page(resp.text))
