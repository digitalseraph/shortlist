"""Fake sources shared by the job search tests."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import datetime

from shortlist.models import RawJob
from shortlist.sources.base import Source

# Longest a fake source waits for something before giving up.
WAIT = 5.0


def waits_for_stop(name: str, job: Callable[[str, int], RawJob]) -> Source:
    """A source that reports steps until the search stops it at one.

    Sources run at once, so a Stop pressed during one source finds this one
    still running. If the Stop never arrives it yields one job after `WAIT`
    seconds, which the test then sees.
    """

    class Waiter(Source):
        def fetch(self, since: datetime | None) -> Iterator[RawJob]:  # noqa: ARG002
            idle = threading.Event()
            for _ in range(int(WAIT / 0.01)):
                self._step(0, None, "waiting")  # the search raises its stop here
                idle.wait(0.01)
            yield job(name, 0)

    Waiter.name = name
    return Waiter()
