"""Reading a job posting from its link, for the web "Add a job" page.

Most career sites (Workday, Greenhouse, iCIMS, ...) embed a schema.org
JobPosting block for search engines; that is read first, then the page's
Open Graph tags and <title>.

The link comes from a person, so the fetch only reaches public web servers:
every hop's host must resolve to global addresses only, on the default port.
httpx resolves the host again when it connects, so a site that changes its DNS
answer in between could still slip through; the logins in front of the web
app keep that to people who can sign in.
"""

from __future__ import annotations

import html as html_lib
import ipaddress
import json
import re
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, Tag

MAX_BYTES = 3_000_000
TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 5
# Hourly pay is annualised the same way as everywhere else in Shortlist.
HOURS_PER_YEAR = 2080
_PORTS = {"http": 80, "https": 443}
_USER_AGENT = "Mozilla/5.0 (compatible; shortlist/0.1)"
# Workday puts a legal-entity code before the company: "563d Siemens Medical ...".
_ENTITY_CODE = re.compile(r"^\d+[a-z]?\s+(?=\S)")


class JobPageError(Exception):
    """Why a link couldn't be read, worded for the person who pasted it."""


@dataclass(frozen=True)
class JobPage:
    title: str | None = None
    company: str | None = None
    location: str | None = None
    remote: bool = False
    description: str | None = None
    comp_min: int | None = None
    comp_max: int | None = None
    posted_at: datetime | None = None


def read_job_page(url: str) -> JobPage:
    return parse_job_page(fetch_job_page(url))


# --- fetching -------------------------------------------------------------------


def _resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return [str(info[4][0]) for info in infos]


def _check(url: str) -> None:
    """Refuse anything but a public web server on its usual port."""
    parts = urlsplit(url)
    if parts.scheme not in _PORTS or not parts.hostname:
        raise JobPageError("Only web links, starting with https://, can be read.")
    try:
        port = parts.port
    except ValueError as exc:
        raise JobPageError("That link's port isn't valid.") from exc
    if port not in (None, _PORTS[parts.scheme]):
        raise JobPageError("That link uses an unusual port, so Shortlist won't open it.")
    try:
        ipaddress.ip_address(parts.hostname)
        addresses = [parts.hostname]  # the link names an address itself
    except ValueError:
        addresses = _resolve(parts.hostname)
    if not addresses:
        raise JobPageError("That site's address couldn't be found.")
    for address in addresses:
        if not ipaddress.ip_address(address.split("%")[0]).is_global:
            raise JobPageError("That link points to a private address, so Shortlist won't open it.")


def fetch_job_page(url: str) -> str:
    """The page's HTML, following up to MAX_REDIRECTS redirects, each checked."""
    headers = {"User-Agent": _USER_AGENT}
    with httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False, headers=headers) as client:
        for _ in range(MAX_REDIRECTS + 1):
            _check(url)
            try:
                with client.stream("GET", url) as resp:
                    if resp.is_redirect:
                        location = resp.headers.get("location")
                        if not location:
                            raise JobPageError("That site sent a broken redirect.")
                        url = urljoin(url, location)
                        continue
                    return _read_html(resp)
            except httpx.HTTPError as exc:
                raise JobPageError("That site didn't answer. Try again later.") from exc
    raise JobPageError("That link redirected too many times.")


def _read_html(resp: httpx.Response) -> str:
    if resp.status_code == 429:
        raise JobPageError("That site is limiting requests right now. Try again in a while.")
    if resp.status_code != 200:
        raise JobPageError(f"That site answered with an error ({resp.status_code}).")
    if "html" not in resp.headers.get("content-type", ""):
        raise JobPageError("That link isn't a web page.")
    body = bytearray()
    for chunk in resp.iter_bytes():
        body += chunk
        if len(body) > MAX_BYTES:
            raise JobPageError("That page is too large to read.")
    return body.decode(resp.encoding or "utf-8", errors="replace")


# --- parsing --------------------------------------------------------------------


def parse_job_page(html: str) -> JobPage:
    soup = BeautifulSoup(html, "html.parser")
    posting = _posting(soup)
    meta = _meta(soup)
    page_title = soup.title.get_text(strip=True) if soup.title else None
    org = posting.get("hiringOrganization")
    company = _str(org.get("name") if isinstance(org, dict) else org)
    description = _str(posting.get("description"))
    comp_min, comp_max = _pay(posting.get("baseSalary"))
    return JobPage(
        title=_str(posting.get("title")) or meta.get("og:title") or page_title or None,
        company=(_ENTITY_CODE.sub("", company) if company else None) or meta.get("og:site_name"),
        location=_location(posting.get("jobLocation")),
        remote="TELECOMMUTE" in _as_list(posting.get("jobLocationType")),
        description=(_plain(description) if description else None)
        or meta.get("og:description")
        or meta.get("description"),
        comp_min=comp_min,
        comp_max=comp_max,
        posted_at=_date(posting.get("datePosted")),
    )


def _posting(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.get_text())
        except ValueError:
            continue
        for item in _walk(data):
            if "JobPosting" in _as_list(item.get("@type")):
                return item
    return {}


def _walk(data: Any) -> Iterator[dict[str, Any]]:
    """Every object in a JSON-LD block, through lists and @graph."""
    if isinstance(data, list):
        for item in data:
            yield from _walk(item)
    elif isinstance(data, dict):
        yield data
        yield from _walk(data.get("@graph"))


def _meta(soup: BeautifulSoup) -> dict[str, str]:
    out: dict[str, str] = {}
    for tag in soup.find_all("meta"):
        if not isinstance(tag, Tag):
            continue
        key = tag.get("property") or tag.get("name")
        content = tag.get("content")
        if isinstance(key, str) and isinstance(content, str) and content.strip():
            out.setdefault(key.lower(), content.strip())
    return out


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _str(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _plain(text: str) -> str:
    """Description text, one line per block, whether it came as HTML or not."""
    if "<" in text:
        return BeautifulSoup(text, "html.parser").get_text("\n", strip=True)
    return html_lib.unescape(text).strip()


def _location(value: Any) -> str | None:
    names: list[str] = []
    for place in _as_list(value):
        address = place.get("address") if isinstance(place, dict) else None
        if not isinstance(address, dict):
            continue
        town, region = _str(address.get("addressLocality")), _str(address.get("addressRegion"))
        # Workday sometimes gives a site code ("WAP C") as the town; real
        # place names have lowercase letters.
        if town and not any(c.islower() for c in town):
            town = None
        name = ", ".join(p for p in (town, region) if p)
        if name and name not in names:
            names.append(name)
    return "; ".join(names) or None


def _pay(value: Any) -> tuple[int | None, int | None]:
    """Yearly (min, max) from a schema.org baseSalary; hourly is annualised."""
    if not isinstance(value, dict):
        return None, None
    amount = value.get("value")
    if isinstance(amount, dict):
        unit = amount.get("unitText") or value.get("unitText")
        low, high = (
            amount.get("minValue", amount.get("value")),
            amount.get("maxValue", amount.get("value")),
        )
    else:
        unit, low, high = value.get("unitText"), amount, amount
    factor = {"YEAR": 1, "HOUR": HOURS_PER_YEAR}.get(str(unit).upper())
    if factor is None:
        return None, None
    return _money(low, factor), _money(high, factor)


def _money(value: Any, factor: int) -> int | None:
    try:
        return round(float(str(value).replace(",", "")) * factor) if value is not None else None
    except ValueError:
        return None


def _date(value: Any) -> datetime | None:
    text = _str(value)
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)
