"""Playwright browser context with anti-detection patches.

Async API. Use as:

    async with headless_context() as ctx:
        page = await ctx.new_page()
        await page.goto("https://...")

The init script runs in every page created from the context, before any
site code, and patches navigator.webdriver, navigator.languages, etc.
This is best-effort — modern bot-detection (Cloudflare, Datadome,
PerimeterX) layers behavioral fingerprinting on top of these basics.
Sites WILL still detect us; the cooldown layer (T6) handles that.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from playwright.async_api import BrowserContext, Page, async_playwright
from playwright.async_api import Error as PlaywrightError

logger = logging.getLogger(__name__)

# Default Chrome on Linux x86_64. The major version is filled in from the
# launched Chromium: a UA that disagrees with the real browser is a bot signal.
_UA_TEMPLATE = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/{major}.0.0.0 Safari/537.36"
)

# 429 rate limited, 403 forbidden, 999 LinkedIn's own "go away".
_BLOCK_STATUSES = frozenset({403, 429, 999})

# How long a results page gets to show its first result.
_RESULTS_TIMEOUT_MS = 15_000


def user_agent_for(browser_version: str) -> str:
    """Chrome UA string matching the given browser version ("131.0.6778.33")."""
    return _UA_TEMPLATE.format(major=browser_version.split(".", 1)[0])


# Init script: patch known automation tells. Runs before any site JS on
# every page. Keep small and well-tested.
_STEALTH_INIT = """
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['en-US', 'en']});
Object.defineProperty(navigator, 'plugins', {
    get: () => [{name: 'Chrome PDF Viewer'}, {name: 'Native Client'}]
});
window.chrome = window.chrome || {runtime: {}};
const origQuery = window.navigator.permissions && window.navigator.permissions.query;
if (origQuery) {
    window.navigator.permissions.query = (p) => (
        p.name === 'notifications'
            ? Promise.resolve({state: Notification.permission})
            : origQuery(p)
    );
}
"""


@asynccontextmanager
async def headless_context(
    *,
    user_agent: str | None = None,
    timeout_ms: int = 30_000,
) -> AsyncIterator[BrowserContext]:
    """Launch a stealth-patched Chromium context. Always headless.

    Without a `user_agent`, one matching the launched Chromium is used.
    """
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        context = await browser.new_context(
            user_agent=user_agent or user_agent_for(browser.version),
            viewport={"width": 1366, "height": 768},
            locale="en-US",
            timezone_id="America/New_York",
        )
        await context.add_init_script(_STEALTH_INIT)
        context.set_default_timeout(timeout_ms)
        try:
            yield context
        finally:
            await context.close()
            await browser.close()


def block_reason(
    *,
    status: int | None,
    url: str,
    expected_path: str,
    title: str = "",
    html: str = "",
    markers: Iterable[str] = (),
) -> str | None:
    """Why a loaded page looks like a block rather than search results, or None.

    `expected_path` is a fragment every real results URL has in its path; a
    redirect away from it (to a sign-in or auth page) counts as a block.
    """
    if status in _BLOCK_STATUSES:
        return f"HTTP {status} at {url}"
    if expected_path.lower() not in urlparse(url).path.lower():
        return f"redirected to {url}"
    # Cloudflare's "Just a moment..." interstitial.
    if title.strip().lower().startswith("just a moment"):
        return f"bot check at {url}"
    lowered = html.lower()
    for marker in markers:
        if marker.lower() in lowered:
            return f"block marker {marker!r} at {url}"
    return None


async def open_results(
    page: Page,
    url: str,
    *,
    selector: str,
    expected_path: str,
    markers: Iterable[str] = (),
) -> str | None:
    """Open a search page and wait for its first result.

    Returns why the site blocked us, or None once results show. Other load
    failures (network errors, a page with no results) raise as before.
    `markers` are only looked for when no results showed, since some sites
    carry marker-like text on normal results pages.
    """
    response = await page.goto(url, wait_until="domcontentloaded")
    status = response.status if response is not None else None
    reason = block_reason(
        status=status, url=page.url, expected_path=expected_path, title=await page.title()
    )
    if reason:
        return reason
    try:
        await page.wait_for_selector(selector, timeout=_RESULTS_TIMEOUT_MS)
    except PlaywrightError:
        # Sites often redirect by script after the first load, so look again.
        reason = block_reason(
            status=status,
            url=page.url,
            expected_path=expected_path,
            title=await page.title(),
            html=await page.content(),
            markers=markers,
        )
        if reason:
            return reason
        raise
    return None
