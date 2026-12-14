"""Background work: fetch, rank, tailor.

Each function is a synchronous, side-effecting wrapper over shortlist.*
suitable for Textual `@work(thread=True)`. They return summary strings
that screens can display, or raise `RunCancelled` (its message is the
summary) when someone pressed Stop; see `shortlist.store.runs`.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

from shortlist import paths
from shortlist.config import Config, Prefs, load_config
from shortlist.ranker.embeddings import EmbeddingService
from shortlist.ranker.hard_filter import title_may_fit
from shortlist.ranker.llm_rerank import LLMReranker
from shortlist.ranker.pipeline import rerank_jobs, run_pipeline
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
from shortlist.store import pauses, runs
from shortlist.store.progress import BLOCKED, COOLED, FetchProgress, error_label, paused_label
from shortlist.store.runs import (
    CancelCheck,
    Recorder,
    RunCancelled,
    never_cancelled,
    recorded_run,
)
from shortlist.tailor.orchestrator import TailorOrchestrator

ProgressFn = Callable[[str], None]


def _noop(_: str) -> None:
    return None


def _tee(rec: Recorder, progress: ProgressFn | None) -> ProgressFn:
    """Send each progress line to the caller and to the saved run history."""
    on = progress or _noop

    def both(message: str) -> None:
        rec(message)
        on(message)

    return both


def _build_sources(prefs: Prefs) -> list[Source]:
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


def _fetch_all(
    db_path: Path,
    prefs: Prefs,
    *,
    progress: ProgressFn | None = None,
    check_cancel: CancelCheck = never_cancelled,
    run_id: int | None = None,
) -> str:
    """Pull jobs from every configured source. Returns a summary line.

    Checks for Stop before each source and after each saved job. A source's
    own rate-limit wait (up to a minute) finishes before the stop applies.
    With a `run_id`, each source's progress is kept for the Jobs page.
    """
    on = progress or _noop
    sources = _build_sources(prefs)
    on(f"fetch: {len(sources)} sources configured")
    tracker = FetchProgress(db_path, run_id, [s.name for s in sources])
    try:
        return _fetch_sources(db_path, sources, tracker, on, check_cancel)
    except RunCancelled:
        tracker.stop()
        raise


def _fetch_sources(
    db_path: Path,
    sources: list[Source],
    tracker: FetchProgress,
    on: ProgressFn,
    check_cancel: CancelCheck,
) -> str:
    total = 0
    errors: list[str] = []
    cooled: list[str] = []

    def stopped(done: int) -> str:
        return f"Searched {done} of {len(sources)} sources. {total} jobs saved."

    for i, src in enumerate(sources):
        check_cancel(stopped(i), force=True)
        if store_db.is_source_in_cooldown(db_path, src.name):
            cooled.append(src.name)
            on(f"fetch[{src.name}]: cooled, skipping")
            tracker.finish(src.name, "skipped", COOLED)
            continue
        paused = pauses.active_pauses(db_path, src.name)
        if whole := paused.pop("", None):
            cooled.append(src.name)
            on(pauses.describe(whole, skipping=True))
            tracker.finish(src.name, "skipped", paused_label(whole.until))
            continue
        src.skip_targets({target: p.until for target, p in paused.items()})
        src.set_progress(partial(tracker.step, src.name))
        tracker.start(src.name)
        on(f"fetch[{src.name}]: starting…")
        try:
            n = 0
            src.remember(store_db.source_urls(db_path, src.name))
            for raw in src.fetch(since=store_db.source_last_fetched(db_path, src.name)):
                store_db.upsert_job(db_path, raw)
                tracker.saved(src.name)
                total += 1
                n += 1
                check_cancel(stopped(i))
            store_db.mark_source_fetched(db_path, src.name, datetime.now(UTC))
            tracker.finish(src.name, "done")
            on(f"fetch[{src.name}]: +{n} jobs")
        except RunCancelled:
            raise
        except (
            IndeedBanDetectedError,
            LinkedInBanDetectedError,
            GlassdoorBanDetectedError,
            WellfoundBanDetectedError,
            OttaBanDetectedError,
        ):
            store_db.mark_source_cooldown(
                db_path,
                src.name,
                until=datetime.now(UTC) + timedelta(hours=24),
            )
            errors.append(f"{src.name}: banned, cooled 24h")
            on(f"fetch[{src.name}]: banned, cooled 24h")
            tracker.finish(src.name, "failed", BLOCKED)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{src.name}: {e}")
            on(f"fetch[{src.name}]: error — {e}")
            tracker.finish(src.name, "failed", error_label(e))
        finally:
            # Also after Stop or an error: what was learned about 429s still holds.
            # Saving a pause must never end the search, so a failure is only logged.
            try:
                for p in pauses.record_outcomes(db_path, src.name, src.target_outcomes()):
                    on(pauses.describe(p))
            except Exception as e:  # noqa: BLE001
                on(f"fetch[{src.name}]: could not save its rate-limit pauses: {e}")
    parts = [f"fetched {total} jobs"]
    if cooled:
        parts.append(f"({len(cooled)} cooled)")
    if errors:
        parts.append(f"({len(errors)} errors)")
    return " ".join(parts)


def _rank_all(
    db_path: Path,
    *,
    cfg: Config,
    prefs: Prefs,
    resume_path: Path,
    anthropic_client: Any | None,
    top_k: int = 30,
    progress: ProgressFn | None = None,
    check_cancel: CancelCheck = never_cancelled,
) -> str:
    on = progress or _noop
    on("rank: loading embedding model…")
    embedder = EmbeddingService(model_name=cfg.ranker.embedding_model)
    reranker = (
        LLMReranker(client=anthropic_client, model=cfg.ranker.rerank_model)
        if anthropic_client is not None
        else None
    )
    summary = run_pipeline(
        db_path,
        prefs=prefs,
        resume_path=resume_path,
        embedder=embedder,
        reranker=reranker,
        top_k=top_k,
        progress=on,
        check_cancel=check_cancel,
    )
    return (
        f"cosine_scored={summary.cosine_scored} | filtered={summary.filtered} | "
        f"llm_top_k={summary.cosine_top_k} | llm={summary.llm_scored} | "
        f"cost=${summary.cost_usd:.4f}"
    )


def _rerank_selected(
    db_path: Path,
    job_ids: list[int],
    *,
    cfg: Config,
    prefs: Prefs,
    resume_path: Path,
    anthropic_client: Any,
    progress: ProgressFn | None = None,
    check_cancel: CancelCheck = never_cancelled,
) -> str:
    """LLM rerank a specific list of job IDs. Caller supplies a real client."""
    on = progress or _noop
    on(f"rerank: {len(job_ids)} job(s) → Claude Haiku")
    reranker = LLMReranker(client=anthropic_client, model=cfg.ranker.rerank_model)
    summary = rerank_jobs(
        db_path,
        job_ids,
        prefs=prefs,
        resume_path=resume_path,
        reranker=reranker,
        progress=on,
        check_cancel=check_cancel,
    )
    return (
        f"reranked {summary.scored}/{summary.requested} | "
        f"cost=${summary.cost_usd:.4f} | tokens={summary.tokens_in}/{summary.tokens_out}"
    )


def _tailor_one(
    db_path: Path,
    job_id: int,
    *,
    cfg: Config,
    prefs: Prefs,
    resume_path: Path,
    output_root: Path,
    anthropic_client: Any,
    check_cancel: CancelCheck = never_cancelled,
) -> str:
    orch = TailorOrchestrator(
        db_path=db_path,
        output_root=output_root,
        anthropic_client=anthropic_client,
        model=cfg.tailor.model,
        pdf_template=cfg.paths.pdf_template,
    )
    out = orch.tailor(
        job_id=job_id, resume_path=resume_path, prefs=prefs, check_cancel=check_cancel
    )
    return f"tailored → {out.output_dir} (${out.cost_usd:.4f})"


# --- public entry points: each run is saved to the profile's run history ---


def fetch_all(db_path: Path, prefs: Prefs, *, progress: ProgressFn | None = None) -> str:
    """Pull jobs from every configured source. Returns a summary line."""
    with recorded_run(db_path, "fetch") as rec:
        rec.summary = _fetch_all(
            db_path,
            prefs,
            progress=_tee(rec, progress),
            check_cancel=rec.check_cancel,
            run_id=rec.run_id,
        )
    return rec.summary


def rank_all(
    db_path: Path,
    *,
    cfg: Config,
    prefs: Prefs,
    resume_path: Path,
    anthropic_client: Any | None,
    top_k: int = 30,
    progress: ProgressFn | None = None,
) -> str:
    with recorded_run(db_path, "rank") as rec:
        rec.summary = _rank_all(
            db_path,
            cfg=cfg,
            prefs=prefs,
            resume_path=resume_path,
            anthropic_client=anthropic_client,
            top_k=top_k,
            progress=_tee(rec, progress),
            check_cancel=rec.check_cancel,
        )
    return rec.summary


def rerank_selected(
    db_path: Path,
    job_ids: list[int],
    *,
    cfg: Config,
    prefs: Prefs,
    resume_path: Path,
    anthropic_client: Any,
    progress: ProgressFn | None = None,
) -> str:
    """LLM rerank a specific list of job IDs. Caller supplies a real client."""
    with recorded_run(db_path, "rerank") as rec:
        rec.summary = _rerank_selected(
            db_path,
            job_ids,
            cfg=cfg,
            prefs=prefs,
            resume_path=resume_path,
            anthropic_client=anthropic_client,
            progress=_tee(rec, progress),
            check_cancel=rec.check_cancel,
        )
    return rec.summary


def tailor_one(
    db_path: Path,
    job_id: int,
    *,
    cfg: Config,
    prefs: Prefs,
    resume_path: Path,
    output_root: Path,
    anthropic_client: Any,
) -> str:
    with recorded_run(db_path, "tailor") as rec:
        rec(f"tailor: job {job_id}")
        rec.summary = _tailor_one(
            db_path,
            job_id,
            cfg=cfg,
            prefs=prefs,
            resume_path=resume_path,
            output_root=output_root,
            anthropic_client=anthropic_client,
            check_cancel=rec.check_cancel,
        )
    return rec.summary


def auto_rank(
    db_path: Path, prefs: Prefs, resume_path: Path, *, progress: ProgressFn | None = None
) -> str:
    """The free cosine rank run after a successful fetch, as its own run.

    Never the paid LLM rerank. Returns the rank summary, or why it was skipped.
    """
    if not paths.config_path().exists():
        return "auto-rank skipped: no config.yaml yet"
    if not resume_path.exists():
        return "auto-rank skipped: no resume yet"
    if runs.active(db_path, "rank") is not None:
        return "auto-rank skipped: a rank is already running"
    cfg = load_config(paths.config_path())
    return rank_all(
        db_path,
        cfg=cfg,
        prefs=prefs,
        resume_path=resume_path,
        anthropic_client=None,
        progress=progress,
    )
