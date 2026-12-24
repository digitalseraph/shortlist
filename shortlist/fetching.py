"""The job search engine shared by every front end (web/TUI worker and CLI).

`fetch_sources` pulls jobs from every source at once, saves them, keeps each
source's progress row, honours cooldowns and rate-limit pauses, and returns
the run's summary line. Front ends differ only in how they show its lines
(`Report`) and in how they treat Ctrl+C.

Threads: each source runs whole in one worker thread, keeping its own
politeness delays and retries. Browser scrapers share one worker. Workers
never write to the database: they send steps, jobs and how each source ended
over a queue, and the calling thread does every write (SQLite has one writer
at a time anyway, and this keeps "database is locked" out of the search).
Log records from the workers reach the run log because each worker runs in a
copy of the calling thread's context; see `shortlist.store.runs`.
"""

from __future__ import annotations

import contextvars
import queue
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from shortlist.config import Prefs
from shortlist.models import RawJob
from shortlist.ranker.hard_filter import title_may_fit
from shortlist.sources._comp import with_comp_from_description
from shortlist.sources._ratelimit import RateLimitHit
from shortlist.sources.ats.applitrack import AppliTrackSource
from shortlist.sources.ats.ashby import AshbySource
from shortlist.sources.ats.greenhouse import GreenhouseSource
from shortlist.sources.ats.icims import IcimsSource
from shortlist.sources.ats.lever import LeverSource
from shortlist.sources.ats.smartrecruiters import SmartRecruitersSource
from shortlist.sources.ats.workable import WorkableSource
from shortlist.sources.ats.workday import WorkdaySource
from shortlist.sources.base import Source
from shortlist.sources.curated.adzuna import AdzunaSource
from shortlist.sources.curated.hn_who_hiring import HNWhoHiringSource
from shortlist.sources.curated.jooble import JoobleSource
from shortlist.sources.curated.powertofly import PowerToFlySource
from shortlist.sources.curated.remoteok import RemoteOKSource
from shortlist.sources.curated.remotive import RemotiveSource
from shortlist.sources.curated.usajobs import USAJobsSource
from shortlist.sources.curated.workatastartup import WorkAtAStartupSource
from shortlist.sources.curated.workingnomads import WorkingNomadsSource
from shortlist.sources.feeds.boards import (
    JobspressoSource,
    VirtualVocationsSource,
    WeWorkRemotelySource,
)
from shortlist.sources.feeds.rss import RSSSource
from shortlist.sources.scraped.glassdoor import GlassdoorBanDetectedError, GlassdoorSource
from shortlist.sources.scraped.indeed import IndeedBanDetectedError, IndeedSource
from shortlist.sources.scraped.linkedin import LinkedInBanDetectedError, LinkedInSource
from shortlist.sources.scraped.welcometothejungle import (
    WelcomeToTheJungleBanDetectedError,
    WelcomeToTheJungleSource,
)
from shortlist.sources.scraped.wellfound import WellfoundBanDetectedError, WellfoundSource
from shortlist.store import db as store_db
from shortlist.store import pauses
from shortlist.store.progress import BLOCKED, COOLED, FetchProgress, error_label, paused_label
from shortlist.store.runs import CancelCheck, RunCancelled, never_cancelled

# How a front end shows one line: (message, level). Levels: "info",
# "skipped" (a source that did not run), "warning" and "error".
Report = Callable[[str, str], None]

# A scraper that sees a block page raises one of these: cool it down for a day.
BAN_ERRORS: tuple[type[Exception], ...] = (
    IndeedBanDetectedError,
    LinkedInBanDetectedError,
    GlassdoorBanDetectedError,
    WellfoundBanDetectedError,
    WelcomeToTheJungleBanDetectedError,
)
BAN_COOLDOWN = timedelta(hours=24)

# Sources searched at once. Browser scrapers count as one: they share a
# worker and run in turn, so only one browser is open at a time.
MAX_WORKERS = 6

# Longest the calling thread waits for a worker's message before it checks
# for Stop again (that check itself reads the run at most once a second).
POLL_SECONDS = 0.25


def build_sources(prefs: Prefs) -> list[Source]:
    """Every source the person configured and has not switched off."""
    sources: list[Source] = []
    if prefs.greenhouse_companies:
        sources.append(
            GreenhouseSource(companies={t: t.title() for t in prefs.greenhouse_companies})
        )
    if prefs.lever_companies:
        sources.append(LeverSource(companies={t: t.title() for t in prefs.lever_companies}))
    if prefs.ashby_companies:
        sources.append(AshbySource(companies={t: t.title() for t in prefs.ashby_companies}))
    if prefs.workable_companies:
        sources.append(WorkableSource(companies={t: t.title() for t in prefs.workable_companies}))
    if prefs.smartrecruiters_companies:
        sources.append(
            SmartRecruitersSource(companies={t: t for t in prefs.smartrecruiters_companies})
        )
    if prefs.indeed_queries:
        sources.append(IndeedSource(queries=prefs.indeed_queries, locations=prefs.search_locations))
    if prefs.linkedin_queries:
        sources.append(
            LinkedInSource(queries=prefs.linkedin_queries, locations=prefs.search_locations)
        )
    if prefs.glassdoor_queries:
        sources.append(
            GlassdoorSource(queries=prefs.glassdoor_queries, locations=prefs.search_locations)
        )
    if prefs.hn_enabled:
        sources.append(HNWhoHiringSource())
    if prefs.remoteok_enabled:
        sources.append(RemoteOKSource())
    if prefs.remotive_enabled:
        sources.append(RemotiveSource())
    if prefs.weworkremotely_enabled:
        sources.append(WeWorkRemotelySource())
    if prefs.jobspresso_enabled:
        sources.append(JobspressoSource())
    if prefs.virtualvocations_enabled:
        sources.append(VirtualVocationsSource())
    if prefs.workingnomads_enabled:
        sources.append(WorkingNomadsSource())
    if prefs.powertofly_enabled:
        sources.append(PowerToFlySource())
    if prefs.workatastartup_enabled:
        sources.append(WorkAtAStartupSource())
    if prefs.wellfound_queries:
        sources.append(WellfoundSource(queries=prefs.wellfound_queries))
    if prefs.wttj_companies:
        sources.append(WelcomeToTheJungleSource(companies=prefs.wttj_companies))
    if prefs.rss_urls:
        sources.append(RSSSource(urls=prefs.rss_urls))
    if prefs.applitrack_districts:
        sources.append(AppliTrackSource(districts=prefs.applitrack_districts))
    if prefs.usajobs_queries:
        sources.append(
            USAJobsSource(queries=prefs.usajobs_queries, locations=prefs.search_locations)
        )
    if prefs.workday_sites and prefs.workday_queries:
        sources.append(
            WorkdaySource(
                prefs.workday_sites,
                prefs.workday_queries,
                title_filter=lambda title: title_may_fit(title, prefs),
            )
        )
    if prefs.icims_portals and prefs.icims_queries:
        sources.append(IcimsSource(prefs.icims_portals, prefs.icims_queries))
    if prefs.adzuna_queries:
        sources.append(AdzunaSource(queries=prefs.adzuna_queries, locations=prefs.search_locations))
    if prefs.jooble_queries:
        sources.append(JoobleSource(queries=prefs.jooble_queries, locations=prefs.search_locations))
    # A switched-off source keeps its settings; it just doesn't run.
    return [s for s in sources if s.name not in prefs.disabled_sources]


def fetch_sources(
    db_path: Path,
    sources: list[Source],
    report: Report,
    *,
    check_cancel: CancelCheck = never_cancelled,
    run_id: int | None = None,
) -> str:
    """Pull jobs from `sources`, several at once. Returns the summary line.

    Each source runs in a worker thread (browser scrapers share one, in
    turn); the calling thread does every database write. On Stop (or Ctrl+C)
    each running source ends at its next step or job, after any request or
    rate-limit wait it is in; sources not started yet never start. Saved jobs
    stay saved, and `RunCancelled` (its message is the summary) is raised.
    With a `run_id`, each source's progress is kept for the Jobs page.
    """
    report(f"fetch: {len(sources)} sources configured", "info")
    search = _Search(db_path, sources, report, run_id)
    stop = _StopSignal(check_cancel)
    try:
        lanes = search.plan()
        out: queue.Queue[_Message] = queue.Queue()
        with ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="fetch") as pool:
            # Each lane runs in a copy of this context, so the run log takes its records.
            futures = [
                pool.submit(contextvars.copy_context().run, _run_lane, lane, out, stop)
                for lane in lanes
            ]
            try:
                search.drain(out, len(lanes), stop)
            except KeyboardInterrupt:
                stop.set()
                search.drain(out, None, stop)  # let the running sources wind down
                raise
        for future in futures:
            future.result()  # a lane that broke outside a source is a bug: surface it
        # A Stop pressed as the last sources finished still means "no scoring after".
        if stop.requested(force=True):
            raise RunCancelled(search.stopped_summary())
    except (RunCancelled, KeyboardInterrupt):
        search.tracker.stop()
        raise
    return search.summary()


# --- the calling thread: plans the search and does every database write ------


class _Search:
    """One search's state, kept by the calling thread only."""

    def __init__(
        self, db_path: Path, sources: list[Source], report: Report, run_id: int | None
    ) -> None:
        self.db_path = db_path
        self.sources = sources
        self.report = report
        self.tracker = FetchProgress(db_path, run_id, [s.name for s in sources])
        self.saved: dict[str, int] = dict.fromkeys((s.name for s in sources), 0)
        self.total = 0
        self.ended = 0  # sources that ran to an end, or were skipped
        self.cooled: list[str] = []
        self.errors: list[str] = []
        self._lanes_left = 0

    def plan(self) -> list[list[_Planned]]:
        """Skip cooled and paused sources; prepare the rest and group them into
        lanes. Browser scrapers share the first lane: it is usually the slowest."""
        browser: list[_Planned] = []
        lanes: list[list[_Planned]] = []
        for src in self.sources:
            if (planned := self._prepare(src)) is None:
                continue
            if src.browser:
                browser.append(planned)
            else:
                lanes.append([planned])
        return [browser, *lanes] if browser else lanes

    def _prepare(self, src: Source) -> _Planned | None:
        name = src.name
        if store_db.is_source_in_cooldown(self.db_path, name):
            self._skip(name, f"fetch[{name}]: cooled, skipping", COOLED)
            return None
        paused = pauses.active_pauses(self.db_path, name)
        if whole := paused.pop("", None):
            self._skip(name, pauses.describe(whole, skipping=True), paused_label(whole.until))
            return None
        src.skip_targets({target: p.until for target, p in paused.items()})
        try:
            src.remember(store_db.source_urls(self.db_path, name))
            since = store_db.source_last_fetched(self.db_path, name)
        except Exception as e:  # noqa: BLE001 - one source failing never ends the search
            self._failed(name, e)
            return None
        return _Planned(src, since)

    def _skip(self, name: str, line: str, label: str) -> None:
        self.cooled.append(name)
        self.ended += 1
        self.report(line, "skipped")
        self.tracker.finish(name, "skipped", label)

    def drain(self, out: queue.Queue[_Message], lanes: int | None, stop: _StopSignal) -> None:
        """Handle the workers' messages until every lane is done. `lanes` starts
        the count; None carries on after an interruption."""
        if lanes is not None:
            self._lanes_left = lanes
        while self._lanes_left:
            try:
                message: _Message | None = out.get(timeout=POLL_SECONDS)
            except queue.Empty:
                message = None
            stop.requested()  # throttled; workers see a Stop at their next step
            if message is not None:
                self._handle(message)

    def _handle(self, message: _Message) -> None:
        match message:
            case _Started(name):
                self.tracker.start(name)
                self.report(f"fetch[{name}]: starting…", "info")
            case _Step(name, done, total, label):
                self.tracker.step(name, done, total, label)
            case _Found(name, job):
                self._save(name, job)
            case _Ended():
                self._end(message)
            case _LaneDone():
                self._lanes_left -= 1

    def _save(self, name: str, job: RawJob) -> None:
        try:
            store_db.upsert_job(self.db_path, with_comp_from_description(job))
        except Exception as e:  # noqa: BLE001 - one bad job never ends the search
            self.report(f"fetch[{name}]: could not save a job ({job.url}): {e}", "warning")
            return
        self.tracker.saved(name)
        self.saved[name] += 1
        self.total += 1

    def _end(self, ended: _Ended) -> None:
        name = ended.source.name
        if ended.outcome == "done":
            self._done(name, ended.fetched_at or datetime.now(UTC))
        elif ended.outcome == "stopped":
            self.report(f"fetch[{name}]: stopped", "info")
            self.tracker.finish(name, "stopped", self.tracker.row(name).label)
        elif ended.outcome == "banned":
            self._banned(name)
        else:
            self._failed(name, ended.error or RuntimeError("unknown error"))
        self._record_pauses(name, ended)

    def _done(self, name: str, fetched_at: datetime) -> None:
        try:
            store_db.mark_source_fetched(self.db_path, name, fetched_at)
        except Exception as e:  # noqa: BLE001
            self._failed(name, e)
            return
        self.ended += 1
        self.tracker.finish(name, "done")
        self.report(f"fetch[{name}]: +{self.saved[name]} jobs", "info")

    def _banned(self, name: str) -> None:
        self.ended += 1
        try:
            until = datetime.now(UTC) + BAN_COOLDOWN
            store_db.mark_source_cooldown(self.db_path, name, until=until)
        except Exception as e:  # noqa: BLE001
            self.report(f"fetch[{name}]: could not save its cooldown: {e}", "warning")
        self.errors.append(f"{name}: banned, cooled 24h")
        self.report(f"fetch[{name}]: banned, cooled 24h", "error")
        self.tracker.finish(name, "failed", BLOCKED)

    def _failed(self, name: str, error: BaseException) -> None:
        self.ended += 1
        self.errors.append(f"{name}: {error}")
        self.report(f"fetch[{name}]: error: {error}", "error")
        self.tracker.finish(name, "failed", error_label(error))

    def _record_pauses(self, name: str, ended: _Ended) -> None:
        """Save the rate-limit pauses a source ran into, also after Stop or an
        error: what was learned about 429s still holds. A failure is only logged."""
        try:
            if ended.targets_error is not None:
                raise ended.targets_error
            for p in pauses.record_outcomes(self.db_path, name, ended.targets):
                self.report(pauses.describe(p), "warning")
        except Exception as e:  # noqa: BLE001
            self.report(f"fetch[{name}]: could not save its rate-limit pauses: {e}", "warning")

    def stopped_summary(self) -> str:
        return f"Searched {self.ended} of {len(self.sources)} sources. {self.total} jobs saved."

    def summary(self) -> str:
        parts = [f"fetched {self.total} jobs"]
        if self.cooled:
            parts.append(f"({len(self.cooled)} cooled)")
        if self.errors:
            parts.append(f"({len(self.errors)} errors)")
        return " ".join(parts)


# --- worker threads: run sources, never touch the database ----------------------


class _SourceStopped(BaseException):
    """Raised in a source at its next step or job once Stop is seen. Not an
    Exception, so a source's own `except Exception` around a page load lets
    it through."""


class _StopSignal:
    """Stop, as every thread of one search sees it.

    Any thread may ask. One at a time reads the run (through its throttled
    `check_cancel`); once a Stop is seen the event answers everyone at once.
    """

    def __init__(self, check_cancel: CancelCheck) -> None:
        self._check = check_cancel
        self._event = threading.Event()
        self._lock = threading.Lock()

    @property
    def seen(self) -> bool:
        return self._event.is_set()

    def set(self) -> None:
        self._event.set()

    def requested(self, *, force: bool = False) -> bool:
        if self._event.is_set():
            return True
        # Every caller waits its turn: a skipped check could let a source run on
        # past a Stop. Cheap, since `check_cancel` reads the run once a second.
        with self._lock:
            try:
                self._check(force=force)
            except RunCancelled:
                self._event.set()
        return self._event.is_set()


def _run_lane(lane: list[_Planned], out: queue.Queue[_Message], stop: _StopSignal) -> None:
    """Run a lane's sources one after another, in this worker thread."""
    try:
        for planned in lane:
            if stop.requested(force=True):
                return  # never started: the run marks it stopped
            out.put(_search(planned, out, stop))
    finally:
        out.put(_LaneDone())


def _search(planned: _Planned, out: queue.Queue[_Message], stop: _StopSignal) -> _Ended:
    """Run one source; its steps and jobs go to `out`. Returns how it ended."""
    src = planned.source
    name = src.name

    def step(done: int, total: int | None, label: str = "") -> None:
        out.put(_Step(name, done, total, label))
        if stop.requested():
            raise _SourceStopped

    src.set_progress(step)
    out.put(_Started(name))
    ended = _Ended(src, "done")
    try:
        for job in src.fetch(since=planned.since):
            out.put(_Found(name, job))
            if stop.requested():
                raise _SourceStopped
        ended = replace(ended, fetched_at=datetime.now(UTC))
    except _SourceStopped:
        ended = replace(ended, outcome="stopped")
    except BAN_ERRORS as e:
        ended = replace(ended, outcome="banned", error=e)
    except Exception as e:  # noqa: BLE001 - one source failing never ends the search
        ended = replace(ended, outcome="failed", error=e)
    try:
        return replace(ended, targets=src.target_outcomes())
    except Exception as e:  # noqa: BLE001
        return replace(ended, targets_error=e)


# --- what workers tell the calling thread ----------------------------------------


@dataclass(frozen=True)
class _Planned:
    source: Source
    since: datetime | None


@dataclass(frozen=True)
class _Started:
    source: str


@dataclass(frozen=True)
class _Step:
    source: str
    done: int
    total: int | None
    label: str


@dataclass(frozen=True)
class _Found:
    source: str
    job: RawJob


@dataclass(frozen=True)
class _Ended:
    """A source is over: "done", "stopped", "banned" or "failed" (with `error`)."""

    source: Source
    outcome: str
    error: Exception | None = None
    fetched_at: datetime | None = None
    targets: dict[str, RateLimitHit | None] = field(default_factory=dict)
    targets_error: Exception | None = None


@dataclass(frozen=True)
class _LaneDone:
    pass


_Message = _Started | _Step | _Found | _Ended | _LaneDone
