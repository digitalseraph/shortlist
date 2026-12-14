"""Source base class — every fetcher implements this contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from datetime import datetime
from typing import ClassVar

from shortlist.models import RawJob
from shortlist.sources._ratelimit import RateLimitHit


class Source(ABC):
    """A pull-mode job source.

    Implementations set `name` to a short identifier matching the
    `sources.<name>` key in `config.yaml` and implement `fetch()`.
    """

    name: ClassVar[str]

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
