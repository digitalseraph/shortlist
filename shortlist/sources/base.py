"""Source base class — every fetcher implements this contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import ClassVar, TypeVar

from shortlist import places
from shortlist.models import RawJob
from shortlist.sources._ratelimit import RateLimitHit

T = TypeVar("T")

# (done, total, label): `done` of `total` steps finished, `label` is the current one.
ProgressCallback = Callable[[int, int | None, str], None]


def search_label(query: str, location: str | None) -> str:
    """How one query-in-a-location search reads in progress: '"Analyst" in Atlanta'."""
    if location == places.REMOTE:
        return f'"{query}", remote'
    return f'"{query}" in {location}' if location else f'"{query}"'


class Source(ABC):
    """A pull-mode job source.

    Implementations set `name` to a short identifier matching the
    `sources.<name>` key in `config.yaml` and implement `fetch()`.
    """

    name: ClassVar[str]
    # Drives a headless browser. A job search runs these one at a time, so
    # only one browser is open however many sources run at once.
    browser: ClassVar[bool] = False
    _progress: ProgressCallback | None = None  # nobody watching until set_progress()

    @abstractmethod
    def fetch(self, since: datetime | None) -> Iterator[RawJob]:
        """Yield jobs posted/updated at-or-after `since`. Iterator, not list,
        so callers can persist as they go."""

    def remember(self, urls: set[str]) -> None:  # noqa: B027 - optional hook
        """Tell the source which posting URLs are already stored.

        Sources with a costly per-posting request use this to skip only those,
        instead of trusting `since`, which skips postings a failed run missed.
        """

    def skip_targets(self, paused: Mapping[str, datetime]) -> None:  # noqa: B027 - optional hook
        """Tell the source which of its targets (sites, portals) are paused, and
        until when (UTC), after rate limiting. It skips those this fetch."""

    def target_outcomes(self) -> dict[str, RateLimitHit | None]:
        """After fetch(): each target it reached, with the 429 it hit or None
        when it was searched without one. "" stands for the whole source."""
        return {}

    def set_progress(self, callback: ProgressCallback) -> None:
        """Have `fetch()` report each step (a search, a company, a feed) to `callback`."""
        self._progress = callback

    def _step(self, done: int, total: int | None, label: str = "") -> None:
        if self._progress is not None:
            self._progress(done, total, label)

    def _each(self, items: Sequence[T], labels: Sequence[str] | None = None) -> Iterator[T]:
        """Yield `items`, one step each: report the step before it runs and the
        full count after the last. `labels` (default str(item)) name each step."""
        total = len(items)
        for n, item in enumerate(items):
            self._step(n, total, labels[n] if labels is not None else str(item))
            yield item
        self._step(total, total, "")

    def _searches(self, queries: Sequence[str], locations: Sequence[str | None]) -> list[str]:
        """Labels for every query in every location, in the order sources run them."""
        return [search_label(q, loc) for q in queries for loc in locations]
