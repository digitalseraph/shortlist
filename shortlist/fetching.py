"""The job search engine shared by every front end (web/TUI worker and CLI).

`fetch_sources` pulls jobs from each source, saves them, keeps each source's
progress row, honours cooldowns and rate-limit pauses, and returns the run's
summary line. Front ends differ only in how they show its lines (`Report`)
and in how they treat Ctrl+C.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

from shortlist.config import Prefs
from shortlist.ranker.hard_filter import title_may_fit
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
from shortlist.sources.curated.remoteok import RemoteOKSource
from shortlist.sources.curated.remotive import RemotiveSource
from shortlist.sources.curated.usajobs import USAJobsSource
from shortlist.sources.feeds.rss import RSSSource
from shortlist.sources.scraped.glassdoor import GlassdoorBanDetectedError, GlassdoorSource
from shortlist.sources.scraped.indeed import IndeedBanDetectedError, IndeedSource
from shortlist.sources.scraped.linkedin import LinkedInBanDetectedError, LinkedInSource
from shortlist.sources.scraped.otta import OttaBanDetectedError, OttaSource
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
    OttaBanDetectedError,
)
BAN_COOLDOWN = timedelta(hours=24)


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
    if prefs.wellfound_queries:
        sources.append(WellfoundSource(queries=prefs.wellfound_queries))
    if prefs.otta_queries:
        sources.append(OttaSource(queries=prefs.otta_queries))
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
    """Pull jobs from `sources`. Returns the summary line.

    Checks for Stop before each source and after each saved job, and raises
    `RunCancelled` (its message is the summary) when asked to stop. A
    source's own rate-limit wait finishes before the stop applies. With a
    `run_id`, each source's progress is kept for the Jobs page.
    """
    report(f"fetch: {len(sources)} sources configured", "info")
    tracker = FetchProgress(db_path, run_id, [s.name for s in sources])
    total = 0
    errors: list[str] = []
    cooled: list[str] = []

    def stopped(done: int) -> str:
        return f"Searched {done} of {len(sources)} sources. {total} jobs saved."

    try:
        for i, src in enumerate(sources):
            check_cancel(stopped(i), force=True)
            name = src.name
            if store_db.is_source_in_cooldown(db_path, name):
                cooled.append(name)
                report(f"fetch[{name}]: cooled, skipping", "skipped")
                tracker.finish(name, "skipped", COOLED)
                continue
            paused = pauses.active_pauses(db_path, name)
            if whole := paused.pop("", None):
                cooled.append(name)
                report(pauses.describe(whole, skipping=True), "skipped")
                tracker.finish(name, "skipped", paused_label(whole.until))
                continue
            src.skip_targets({target: p.until for target, p in paused.items()})
            src.set_progress(partial(tracker.step, name))
            tracker.start(name)
            report(f"fetch[{name}]: starting…", "info")
            try:
                n = 0
                src.remember(store_db.source_urls(db_path, name))
                for raw in src.fetch(since=store_db.source_last_fetched(db_path, name)):
                    store_db.upsert_job(db_path, raw)
                    tracker.saved(name)
                    total += 1
                    n += 1
                    check_cancel(stopped(i))
                store_db.mark_source_fetched(db_path, name, datetime.now(UTC))
                tracker.finish(name, "done")
                report(f"fetch[{name}]: +{n} jobs", "info")
            except RunCancelled:
                raise
            except BAN_ERRORS:
                until = datetime.now(UTC) + BAN_COOLDOWN
                store_db.mark_source_cooldown(db_path, name, until=until)
                errors.append(f"{name}: banned, cooled 24h")
                report(f"fetch[{name}]: banned, cooled 24h", "error")
                tracker.finish(name, "failed", BLOCKED)
            except Exception as e:  # noqa: BLE001 - one source failing never ends the search
                errors.append(f"{name}: {e}")
                report(f"fetch[{name}]: error: {e}", "error")
                tracker.finish(name, "failed", error_label(e))
            finally:
                _record_outcomes(db_path, src, report)
    except (RunCancelled, KeyboardInterrupt):
        tracker.stop()
        raise
    parts = [f"fetched {total} jobs"]
    if cooled:
        parts.append(f"({len(cooled)} cooled)")
    if errors:
        parts.append(f"({len(errors)} errors)")
    return " ".join(parts)


def _record_outcomes(db_path: Path, src: Source, report: Report) -> None:
    """Save the rate-limit pauses a source ran into, also after Stop or an error:
    what was learned about 429s still holds. A failure here is only logged."""
    try:
        for p in pauses.record_outcomes(db_path, src.name, src.target_outcomes()):
            report(pauses.describe(p), "warning")
    except Exception as e:  # noqa: BLE001
        report(f"fetch[{src.name}]: could not save its rate-limit pauses: {e}", "warning")
