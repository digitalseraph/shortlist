"""Recognising block pages (rate limits, sign-in redirects, bot checks)."""

from __future__ import annotations

import asyncio

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from shortlist.sources._browser import block_reason, open_results, user_agent_for

RESULTS = "https://www.linkedin.com/jobs/search?keywords=python"


@pytest.mark.parametrize("status", [403, 429, 999])
def test_block_status_is_a_block(status: int) -> None:
    reason = block_reason(status=status, url=RESULTS, expected_path="/jobs")
    assert reason == f"HTTP {status} at {RESULTS}"


@pytest.mark.parametrize("status", [200, None])
def test_ok_results_page_is_not_a_block(status: int | None) -> None:
    assert block_reason(status=status, url=RESULTS, expected_path="/jobs") is None


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com/",
        "https://www.linkedin.com/authwall?sessionRedirect=%2Fjobs%2Fsearch",
    ],
)
def test_redirect_away_from_results_is_a_block(url: str) -> None:
    # The query may still mention /jobs; only the path counts.
    reason = block_reason(status=200, url=url, expected_path="/jobs")
    assert reason == f"redirected to {url}"


def test_cloudflare_interstitial_is_a_block() -> None:
    reason = block_reason(status=200, url=RESULTS, expected_path="/jobs", title="Just a moment...")
    assert reason == f"bot check at {RESULTS}"


def test_results_title_is_not_a_block() -> None:
    title = "French Teacher Jobs, Employment in Brunswick, GA | Indeed"
    assert block_reason(status=200, url=RESULTS, expected_path="/jobs", title=title) is None


def test_marker_in_page_is_a_block() -> None:
    reason = block_reason(
        status=200,
        url=RESULTS,
        expected_path="/jobs",
        html="<p>Please VERIFY you are human</p>",
        markers=("Verify you are human",),
    )
    assert reason == f"block marker 'Verify you are human' at {RESULTS}"


def test_page_without_markers_is_not_a_block() -> None:
    reason = block_reason(
        status=200,
        url=RESULTS,
        expected_path="/jobs",
        html="<ul>results</ul>",
        markers=("captcha",),
    )
    assert reason is None


def test_user_agent_matches_browser_major_version() -> None:
    ua = user_agent_for("131.0.6778.33")
    assert "Chrome/131.0.0.0 Safari/537.36" in ua
    assert ua.startswith("Mozilla/5.0 (X11; Linux x86_64)")


class _Response:
    def __init__(self, status: int) -> None:
        self.status = status


class _Page:
    """Fake Playwright page: loads with `status`, then may move to `later_url`."""

    def __init__(
        self,
        *,
        status: int = 200,
        has_results: bool = True,
        later_url: str | None = None,
        html: str = "<ul></ul>",
    ) -> None:
        self._status = status
        self._has_results = has_results
        self._later_url = later_url
        self._html = html
        self.url = "about:blank"

    async def goto(self, url: str, **_: object) -> _Response:
        self.url = url
        return _Response(self._status)

    async def title(self) -> str:
        return ""

    async def wait_for_selector(self, *_: object, **__: object) -> None:
        if self._later_url:
            self.url = self._later_url
        if not self._has_results:
            raise PlaywrightTimeoutError("Timeout 15000ms exceeded.")

    async def content(self) -> str:
        return self._html


def _open(page: _Page, markers: tuple[str, ...] = ()) -> str | None:
    return asyncio.run(
        open_results(
            page,  # type: ignore[arg-type]
            RESULTS,
            selector="ul",
            expected_path="/jobs",
            markers=markers,
        )
    )


def test_open_results_reports_rate_limit() -> None:
    assert _open(_Page(status=429, has_results=False)) == f"HTTP 429 at {RESULTS}"


def test_open_results_catches_redirect_after_first_load() -> None:
    page = _Page(has_results=False, later_url="https://www.linkedin.com/")
    assert _open(page) == "redirected to https://www.linkedin.com/"


def test_open_results_checks_markers_when_results_never_show() -> None:
    page = _Page(has_results=False, html="Access Denied")
    assert _open(page, ("Access Denied",)) == f"block marker 'Access Denied' at {RESULTS}"


def test_open_results_ignores_markers_on_a_results_page() -> None:
    # Normal results pages can carry marker-like text (e.g. reCAPTCHA scripts).
    assert _open(_Page(html="captcha"), ("captcha",)) is None


def test_open_results_reraises_a_plain_load_failure() -> None:
    with pytest.raises(PlaywrightTimeoutError):
        _open(_Page(has_results=False))
