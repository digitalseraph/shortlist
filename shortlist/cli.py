"""Shortlist Typer CLI.

Subcommand groups:
  config  — view config + write defaults
  db      — init / status / backup
  fetch   — pull jobs from enabled sources
  rank    — hard filter → cosine top-K → Haiku rerank
  list    — print stored jobs
"""

from __future__ import annotations

import importlib.resources as _ir
import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from shortlist import budget, paths, profiles
from shortlist.config import DEFAULT_CONFIG_YAML, Config, Prefs, load_prefs
from shortlist.envfile import load_env_files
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
from shortlist.store import runs as run_store
from shortlist.store.db import (
    add_contact as store_add_contact,
)
from shortlist.store.db import (
    list_contacts as store_list_contacts,
)
from shortlist.store.db import (
    remove_contact as store_remove_contact,
)
from shortlist.store.db import (
    transition_status,
    update_application,
)
from shortlist.store.progress import BLOCKED, COOLED, FetchProgress, error_label, paused_label
from shortlist.store.runs import RunCancelled, recorded_run
from shortlist.study import run_study
from shortlist.tracker.state import InvalidStatusTransitionError

app = typer.Typer(no_args_is_help=True, help="Shortlist — personal job search.")
console = Console()


@app.callback()
def _load_dotenv() -> None:
    """Runs before every command (web and tui included): read .env files first."""
    if not os.environ.get("SHORTLIST_NO_DOTENV"):
        load_env_files()


def _within_budget(cfg: Config, hint: str = "") -> None:
    """Exit 2 before a paid AI call once the daily or monthly budget is spent."""
    message = budget.over_budget(cfg.budget)
    if message:
        console.print("[red]error[/red] ", end="")
        console.print(f"{message} {hint}".strip(), markup=False)
        raise typer.Exit(code=2)


def _resolve(explicit: str | None) -> profiles.Profile:
    """Resolve the active profile or exit with a useful message."""
    try:
        return profiles.resolve(explicit)
    except profiles.ProfileError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc


# --- profile subgroup ------------------------------------------------------

profile_app = typer.Typer(help="Manage people tracked in this installation.")
app.add_typer(profile_app, name="profile")


@profile_app.command("list")
def profile_list() -> None:
    """List every profile."""
    found = profiles.list_profiles()
    if not found:
        typer.echo("no profiles yet — create one with `shortlist profile create <slug>`")
        return
    for prof in found:
        typer.echo(f"{prof.slug}\t{prof.display_name}")


@profile_app.command("create")
def profile_create(
    slug: str = typer.Argument(...),
    name: str = typer.Option(..., "--name", help="Display name, e.g. 'David'"),
) -> None:
    """Create a profile with an empty database."""
    # A whitespace-only name would still pass `--name` and then store unequal
    # to its own `.strip()`-ed delete confirmation, permanently undeletable.
    # Same guard as the web route's create_profile; reject before create()
    # writes anything.
    display_name = name.strip()
    if not display_name:
        typer.echo("display name cannot be blank", err=True)
        raise typer.Exit(1)
    try:
        prof = profiles.create(slug, display_name)
    except profiles.ProfileError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"created {prof.slug} at {prof.db_path.parent}")


@profile_app.command("delete")
def profile_delete(
    slug: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt."),
) -> None:
    """Delete a profile, its database and its cost history."""
    if not yes:
        typer.confirm(f"Delete profile {slug!r} and all of its data?", abort=True)
    try:
        profiles.delete(slug)
    except profiles.ProfileError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"deleted {slug}")


# --- db subgroup ----------------------------------------------------------

db_app = typer.Typer(help="Database admin.")
app.add_typer(db_app, name="db")


@db_app.command("init")
def db_init(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Create the SQLite database and apply migrations."""
    prof = _resolve(profile)
    target = prof.db_path
    target.parent.mkdir(parents=True, exist_ok=True)
    store_db.migrate(target)
    console.print(f"[green]ok[/green] db at {target}")


@db_app.command("status")
def db_status(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Print schema version + db location."""
    prof = _resolve(profile)
    target = prof.db_path
    if not target.exists():
        console.print(f"db not present at {target}")
        console.print("schema version: 0")
        return
    version = store_db.current_version(target)
    console.print(f"db: {target}")
    console.print(f"schema version: {version}")


@db_app.command("backup")
def db_backup(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Copy the SQLite file to a timestamped backup."""
    prof = _resolve(profile)
    src = prof.db_path
    if not src.exists():
        console.print(f"[yellow]no db at {src}[/yellow]")
        raise typer.Exit(code=1)
    backup_dir = prof.db_path.parent / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    dst = backup_dir / f"db-{stamp}.sqlite"
    shutil.copy2(src, dst)
    console.print(f"[green]ok[/green] backup at {dst}")


# --- config subgroup ------------------------------------------------------

config_app = typer.Typer(help="Manage configuration.")
app.add_typer(config_app, name="config")


@config_app.command("init")
def config_init() -> None:
    """Write the shared config.yaml and bundled pdf template if not present."""
    paths.config_dir().mkdir(parents=True, exist_ok=True)
    cfg_path = paths.config_path()
    bundled = _ir.files("shortlist.templates").joinpath("pdf-template.tex")
    template_path = paths.config_dir() / "pdf-template.tex"
    wrote: list[Path] = []
    if not cfg_path.exists():
        cfg_path.write_text(DEFAULT_CONFIG_YAML)
        wrote.append(cfg_path)
    if not template_path.exists():
        template_path.write_text(bundled.read_text())
        wrote.append(template_path)

    if wrote:
        for p in wrote:
            console.print(f"[green]wrote[/green] {p}")
    else:
        console.print(
            "[yellow]no changes — config.yaml and pdf-template.tex already exist[/yellow]"
        )


@config_app.command("show")
def config_show(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Print current config.yaml + the profile's prefs.yaml."""
    prof = _resolve(profile)
    cfg_path = paths.config_path()
    if cfg_path.exists():
        console.rule(str(cfg_path))
        console.print(cfg_path.read_text())
    else:
        console.print(f"[yellow]missing[/yellow] {cfg_path}")

    # prof.prefs_path is always present: _resolve() -> profiles.load() repairs it.
    console.rule(str(prof.prefs_path))
    console.print(prof.prefs_path.read_text())


# --- fetch ----------------------------------------------------------------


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


@contextmanager
def _stoppable() -> Iterator[None]:
    """Exit with the run's summary when Stop is pressed in the web app."""
    try:
        yield
    except RunCancelled as exc:
        console.print(f"Stopped. {exc}".strip(), markup=False)
        raise typer.Exit(code=1) from None


@app.command("fetch")
def fetch(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
    no_rank: bool = typer.Option(
        False, "--no-rank", help="Skip the free cosine rank that runs after fetching."
    ),
) -> None:
    """Pull jobs from all enabled sources, then score them (free cosine rank)."""
    prof = _resolve(profile)
    if not prof.db_path.exists():
        console.print("[red]error[/red] run `shortlist db init` first")
        raise typer.Exit(code=2)

    prefs = load_prefs(prof.prefs_path)
    db = prof.db_path

    total = 0
    with _stoppable(), recorded_run(db, "fetch") as rec:

        def say(message: str, style: str = "") -> None:
            rec(message)
            console.print(message, style=style, markup=False)

        sources = _build_sources(prefs)

        def stopped(done: int) -> str:
            return f"Searched {done} of {len(sources)} sources. {total} jobs saved."

        tracker = FetchProgress(db, rec.run_id, [s.name for s in sources])
        try:
            for i, src in enumerate(sources):
                # Stop can be pressed in the web app while this runs.
                rec.check_cancel(stopped(i), force=True)
                if store_db.is_source_in_cooldown(db, src.name):
                    say(f"{src.name} in cooldown, skipping", "dim")
                    tracker.finish(src.name, "skipped", COOLED)
                    continue
                paused = pauses.active_pauses(db, src.name)
                if whole := paused.pop("", None):
                    say(pauses.describe(whole, skipping=True), "dim")
                    tracker.finish(src.name, "skipped", paused_label(whole.until))
                    continue
                src.skip_targets({target: p.until for target, p in paused.items()})
                src.set_progress(partial(tracker.step, src.name))
                tracker.start(src.name)
                try:
                    n = 0
                    src.remember(store_db.source_urls(db, src.name))
                    for raw in src.fetch(since=store_db.source_last_fetched(db, src.name)):
                        store_db.upsert_job(db, raw)
                        tracker.saved(src.name)
                        n += 1
                        total += 1
                        rec.check_cancel(stopped(i))
                    store_db.mark_source_fetched(db, src.name, datetime.now(UTC))
                    tracker.finish(src.name, "done")
                    say(f"{src.name}: +{n} jobs")
                except RunCancelled:
                    raise
                except (
                    IndeedBanDetectedError,
                    LinkedInBanDetectedError,
                    GlassdoorBanDetectedError,
                    WellfoundBanDetectedError,
                    OttaBanDetectedError,
                ):
                    until = datetime.now(UTC) + timedelta(hours=24)
                    store_db.mark_source_cooldown(db, src.name, until=until)
                    say(f"{src.name} banned — cooled down until {until.isoformat()}", "red")
                    tracker.finish(src.name, "failed", BLOCKED)
                except Exception as e:  # noqa: BLE001 — surface and continue
                    say(f"{src.name} error: {e}", "yellow")
                    tracker.finish(src.name, "failed", error_label(e))
                finally:
                    # Also after Stop or an error: what was learned about 429s still holds.
                    # Saving a pause must never end the search, so a failure is only logged.
                    try:
                        for p in pauses.record_outcomes(db, src.name, src.target_outcomes()):
                            say(pauses.describe(p), "yellow")
                    except Exception as e:  # noqa: BLE001
                        say(f"{src.name}: could not save its rate-limit pauses: {e}", "yellow")
        except (RunCancelled, KeyboardInterrupt):
            tracker.stop()
            raise
        rec.summary = f"fetched {total} jobs"

    console.print(rec.summary)
    if not no_rank:
        from shortlist_tui.workers import auto_rank

        console.print(auto_rank(db, prefs, prof.resume_path), markup=False)


# --- rank -----------------------------------------------------------------

from anthropic import Anthropic  # noqa: E402

from shortlist.config import load_config  # noqa: E402
from shortlist.ranker.embeddings import EmbeddingService  # noqa: E402
from shortlist.ranker.llm_rerank import LLMReranker  # noqa: E402
from shortlist.ranker.pipeline import run_pipeline  # noqa: E402
from shortlist.tailor.orchestrator import TailorOrchestrator  # noqa: E402


@app.command("rank")
def rank(
    top_k: int = typer.Option(30, "--top-k", help="Cosine pre-rank size."),
    no_llm: bool = typer.Option(False, "--no-llm", help="Skip Haiku rerank ($0)."),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Score stored jobs: hard filter → cosine top-K → Haiku rerank."""
    prof = _resolve(profile)
    if not paths.config_path().exists():
        console.print("[red]error[/red] run `shortlist config init` first")
        raise typer.Exit(code=2)
    if not prof.db_path.exists():
        console.print("[red]error[/red] run `shortlist db init` first")
        raise typer.Exit(code=2)

    cfg = load_config(paths.config_path())
    prefs = load_prefs(prof.prefs_path)
    resume = prof.resume_path
    if not resume.exists():
        console.print(f"[red]error[/red] resume not found at {resume}")
        raise typer.Exit(code=2)

    reranker: LLMReranker | None = None
    if not no_llm:
        import os

        key = os.environ.get(cfg.anthropic.key_env_var, "")
        if not key:
            console.print(
                f"[yellow]{cfg.anthropic.key_env_var} not set — running with --no-llm[/yellow]"
            )
        else:
            _within_budget(cfg, "Use --no-llm to rank for free.")
            reranker = LLMReranker(
                client=Anthropic(api_key=key),
                model=cfg.ranker.rerank_model,
            )

    embedder = EmbeddingService(model_name=cfg.ranker.embedding_model)
    with _stoppable(), recorded_run(prof.db_path, "rank") as rec:
        summary = run_pipeline(
            prof.db_path,
            prefs=prefs,
            resume_path=resume,
            embedder=embedder,
            reranker=reranker,
            top_k=top_k,
            progress=rec,
            check_cancel=rec.check_cancel,
        )
        rec.summary = (
            f"ranked: filtered={summary.filtered}, cosine_top_k={summary.cosine_top_k}, "
            f"llm_scored={summary.llm_scored}, cost=${summary.cost_usd:.4f}"
        )
    console.print(rec.summary, markup=False)


@app.command("tailor")
def tailor_cmd(
    job_id: int = typer.Argument(..., help="Job id to tailor materials for."),
    cover_paragraphs: int = typer.Option(3, "--cover-paras"),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Generate per-job resume + cover + notes (Markdown + PDF)."""
    prof = _resolve(profile)
    if not paths.config_path().exists():
        console.print("[red]error[/red] run `shortlist config init` first")
        raise typer.Exit(code=2)
    if not prof.db_path.exists():
        console.print("[red]error[/red] run `shortlist db init` first")
        raise typer.Exit(code=2)

    cfg = load_config(paths.config_path())
    prefs = load_prefs(prof.prefs_path)
    resume = prof.resume_path
    if not resume.exists():
        console.print(f"[red]error[/red] resume not found at {resume}")
        raise typer.Exit(code=2)

    import os

    key = os.environ.get(cfg.anthropic.key_env_var, "")
    if not key:
        console.print(f"[red]error[/red] {cfg.anthropic.key_env_var} not set")
        raise typer.Exit(code=2)
    _within_budget(cfg)

    orch = TailorOrchestrator(
        db_path=prof.db_path,
        output_root=prof.output_dir,
        anthropic_client=Anthropic(api_key=key),
        model=cfg.tailor.model,
        pdf_template=cfg.paths.pdf_template,
        cover_paragraphs=cover_paragraphs,
    )
    with _stoppable(), recorded_run(prof.db_path, "tailor") as rec:
        rec(f"tailor: job {job_id}")
        out = orch.tailor(
            job_id=job_id, resume_path=resume, prefs=prefs, check_cancel=rec.check_cancel
        )
        rec.summary = (
            f"wrote {out.output_dir} (${out.cost_usd:.4f}, {out.tokens_in + out.tokens_out} tok)"
        )
    console.print(f"[green]wrote[/green] {out.output_dir} ", end="")
    console.print(f"(${out.cost_usd:.4f}, {out.tokens_in + out.tokens_out} tok)", markup=False)


_STUDY_GROUPS = (("have", "Have"), ("reframe", "Say it differently"), ("learn", "Learn"))


@app.command("study")
def study_cmd(
    job_id: int = typer.Argument(..., help="Job id to make a study list for."),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """List what the resume already covers for a job, and what to read up on."""
    prof = _resolve(profile)
    if not paths.config_path().exists():
        console.print("[red]error[/red] run `shortlist config init` first")
        raise typer.Exit(code=2)
    cfg = load_config(paths.config_path())
    resume = prof.resume_path
    if not resume.exists():
        console.print(f"[red]error[/red] resume not found at {resume}")
        raise typer.Exit(code=2)

    import os

    key = os.environ.get(cfg.anthropic.key_env_var, "")
    if not key:
        console.print(f"[red]error[/red] {cfg.anthropic.key_env_var} not set")
        raise typer.Exit(code=2)
    _within_budget(cfg)

    try:
        saved = run_study(
            prof.db_path,
            job_id,
            resume_path=resume,
            client=Anthropic(api_key=key),
            model=cfg.ranker.rerank_model,
        )
    except Exception as exc:  # noqa: BLE001 - reported; the run log keeps it too
        console.print("[red]error[/red] ", end="")
        console.print(str(exc), markup=False)
        raise typer.Exit(code=1) from exc

    # LLM text is printed with markup off so "[...]" in it stays literal.
    for status, label in _STUDY_GROUPS:
        group = [i for i in saved.items if i.status == status]
        console.print(f"\n[bold]{label}[/bold] ({len(group)})")
        for item in group:
            console.print(f"- {item.requirement}", markup=False)
            if item.evidence:
                console.print(f"    {item.evidence}", markup=False, style="dim")
            if item.study:
                console.print(f"    Read up on: {item.study}", markup=False)


# --- logs -------------------------------------------------------------------


@app.command("logs")
def logs_cmd(
    run: int | None = typer.Option(None, "--run", help="Show every line of one run."),
    limit: int = typer.Option(20, "--limit", help="How many recent runs to list."),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """List past fetch / rank / tailor runs, or show one run's lines."""
    prof = _resolve(profile)
    if run is None:
        recent = run_store.list_runs(prof.db_path, limit=limit)
        if not recent:
            console.print("no runs yet")
            return
        table = Table("id", "kind", "started (UTC)", "status", "summary")
        for r in recent:
            table.add_row(str(r.id), r.kind, r.started_at, r.status, r.summary or "")
        console.print(table)
        return

    match = [r for r in run_store.list_runs(prof.db_path) if r.id == run]
    if not match:
        console.print(f"[red]error[/red] no run {run}")
        raise typer.Exit(code=2)
    r = match[0]
    console.print(f"run {r.id}: {r.kind}, {r.status}, started {r.started_at}", markup=False)
    for line in run_store.lines(prof.db_path, r.id):
        style = {"warning": "yellow", "error": "red"}.get(line.level, "")
        console.print(f"{line.at}  {line.message}", style=style, markup=False)
    if r.summary:
        console.print(r.summary, markup=False)


# --- resume subgroup --------------------------------------------------------

resume_app = typer.Typer(help="Work with the saved resumes.")
app.add_typer(resume_app, name="resume")


@resume_app.command("list")
def resume_list_cmd(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """List saved resumes; * marks the one ranking and tailoring use."""
    from shortlist import resumes

    prof = _resolve(profile)
    found = resumes.list_resumes(prof)
    if not found:
        typer.echo("no resumes yet; save one on the Resume page")
    for r in found:
        mark = "*" if r.is_active else " "
        typer.echo(f"{mark} {r.name:<12} {r.modified:%Y-%m-%d %H:%M}  {r.path.name}")


@resume_app.command("use")
def resume_use_cmd(
    name: str = typer.Argument(..., help="Resume name, e.g. main or v2."),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Make NAME the resume that ranking and tailoring read."""
    from shortlist import resumes

    prof = _resolve(profile)
    try:
        resumes.set_active(prof, name)
    except resumes.ResumeError as exc:
        console.print(f"[red]error[/red] {exc}", highlight=False)
        raise typer.Exit(code=2) from exc
    typer.echo(f"now using {name!r}; re-rank jobs to reflect it")


@resume_app.command("export")
def resume_export_cmd(
    fmt: str = typer.Option("all", "--format", "-f", help="pdf, docx or all."),
    resume: str | None = typer.Option(
        None, "--resume", "-r", help="Which resume; defaults to the active one."
    ),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Write a formatted PDF and/or Word copy of a resume to output/resume/."""
    from typing import cast

    from shortlist.resume_export import (
        EXPORT_FORMATS,
        ExportFormat,
        ResumeMissingError,
        export_resume,
        pdf_page_count,
    )
    from shortlist.resumes import ResumeError, validate_name
    from shortlist.tailor.pdf import PandocMissingError, PandocRenderError

    if fmt != "all" and fmt not in EXPORT_FORMATS:
        console.print(f"[red]error[/red] --format must be pdf, docx or all, not {fmt!r}")
        raise typer.Exit(code=2)
    if resume is not None:
        try:
            validate_name(resume)
        except ResumeError as exc:
            console.print(f"[red]error[/red] {exc}", highlight=False)
            raise typer.Exit(code=2) from exc
    formats = EXPORT_FORMATS if fmt == "all" else (cast(ExportFormat, fmt),)
    prof = _resolve(profile)
    for one in formats:
        try:
            out = export_resume(prof, one, resume)
        except ResumeMissingError as exc:
            console.print(f"[red]error[/red] {exc}")
            raise typer.Exit(code=2) from exc
        except (PandocMissingError, PandocRenderError) as exc:
            console.print(f"[red]error[/red] {one}: {exc}")
            raise typer.Exit(code=1) from exc
        console.print(f"[green]wrote[/green] {out}")
        if one == "pdf" and (pages := pdf_page_count(out)) > 1:
            console.print(f"[yellow]note[/yellow] {pages} pages; most resumes fit on one")


# --- list -----------------------------------------------------------------


def _format_comp(comp_min: int | None, comp_max: int | None) -> str:
    """Render salary/hourly range. Amounts under 1000 treated as hourly."""

    def one(n: int) -> str:
        if n < 1000:
            return f"${n}/hr"
        if n % 1000 == 0:
            return f"${n // 1000}k"
        return f"${n / 1000:.1f}k"

    if comp_min is None and comp_max is None:
        return "—"
    if comp_min is not None and comp_max is not None and comp_min != comp_max:
        # Drop $ from right side to avoid "$200k–$240k" clutter; keep /hr suffix only on right.
        left = one(comp_min).replace("/hr", "")
        right = one(comp_max).lstrip("$").replace("/hr", "")
        suffix = "/hr" if comp_max < 1000 else ""
        return f"{left}–{right}{suffix}"
    val = comp_max if comp_max is not None else comp_min
    return one(val) if val is not None else "—"


@app.command("list")
def list_jobs_cmd(
    min_score: int = typer.Option(0, "--min-score", help="Hide jobs scoring below."),
    limit: int = typer.Option(50, "--limit", help="Max rows to print."),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Print stored jobs as a table, ordered by score DESC."""
    prof = _resolve(profile)
    if not prof.db_path.exists():
        console.print("[red]error[/red] run `shortlist db init` first")
        raise typer.Exit(code=2)
    rows = store_db.list_jobs(prof.db_path, min_score=min_score, limit=limit)
    if not rows:
        console.print("[dim]no jobs[/dim]")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("Score", justify="right")
    table.add_column("Company")
    table.add_column("Title", no_wrap=True)
    table.add_column("Location")
    table.add_column("Comp", justify="right")
    table.add_column("URL", overflow="fold")
    for j in rows:
        table.add_row(
            "—" if j.score is None else str(j.score),
            j.company,
            j.title,
            j.location or "",
            _format_comp(j.comp_min, j.comp_max),
            str(j.url),
        )
    console.print(table)


# --- track ----------------------------------------------------------------


@app.command("track")
def track_cmd(
    job_id: int = typer.Argument(...),
    status: str = typer.Option(..., "--status", help="Target status."),
    notes: str | None = typer.Option(None, "--notes"),
    applied_via: str | None = typer.Option(None, "--applied-via"),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Transition a job through the application lifecycle."""
    prof = _resolve(profile)
    if not prof.db_path.exists():
        console.print("[red]error[/red] run `shortlist db init` first")
        raise typer.Exit(code=2)
    try:
        transition_status(prof.db_path, job_id, status)  # type: ignore[arg-type]
    except InvalidStatusTransitionError as e:
        console.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=1) from e
    except ValueError as e:
        console.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=2) from e

    if status == "applied":
        update_application(
            prof.db_path,
            job_id,
            applied_at=datetime.now(UTC),
            applied_via=applied_via or "(unspecified)",
        )
    if notes:
        update_application(prof.db_path, job_id, lessons=notes)
    console.print(f"[green]ok[/green] job {job_id} → {status}")


# --- contacts subgroup ----------------------------------------------------

contacts_app = typer.Typer(help="Manage contacts on applications.")
app.add_typer(contacts_app, name="contacts")


@contacts_app.command("add")
def contacts_add(
    job_id: int = typer.Argument(...),
    name: str = typer.Option(..., "--name", prompt="Name"),
    email: str | None = typer.Option(None, "--email"),
    role: str | None = typer.Option(None, "--role"),
    source: str | None = typer.Option(None, "--source"),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Add a contact to a job application."""
    prof = _resolve(profile)
    cid = store_add_contact(
        prof.db_path,
        job_id,
        name=name,
        email=email,
        role=role,
        source=source,
    )
    console.print(f"[green]added[/green] contact {cid} ({name})")


@contacts_app.command("list")
def contacts_list(
    job_id: int = typer.Argument(...),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """List contacts for a job application."""
    prof = _resolve(profile)
    rows = store_list_contacts(prof.db_path, job_id)
    if not rows:
        console.print("[dim]no contacts[/dim]")
        return
    table = Table(show_header=True, header_style="bold")
    table.add_column("ID", justify="right")
    table.add_column("Name")
    table.add_column("Email")
    table.add_column("Role")
    table.add_column("Source")
    for c in rows:
        table.add_row(str(c.id), c.name, c.email or "", c.role or "", c.source or "")
    console.print(table)


@contacts_app.command("remove")
def contacts_remove(
    contact_id: int = typer.Argument(...),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Remove a contact by id."""
    prof = _resolve(profile)
    store_remove_contact(prof.db_path, contact_id)
    console.print(f"[green]removed[/green] contact {contact_id}")


# --- sources subgroup -----------------------------------------------------

sources_app = typer.Typer(help="Manage source cooldown state.")
app.add_typer(sources_app, name="sources")


@sources_app.command("clear-cooldown")
def sources_clear_cooldown(
    name: str = typer.Argument(...),
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Clear the cooldown timestamp for a source."""
    prof = _resolve(profile)
    store_db.clear_source_cooldown(prof.db_path, name)
    console.print(f"[green]cleared[/green] cooldown for {name}")


@sources_app.command("status")
def sources_status(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Print fetch + cooldown state for every source."""
    prof = _resolve(profile)
    table = Table(show_header=True, header_style="bold")
    table.add_column("Source")
    table.add_column("Last fetched")
    table.add_column("Cooldown until")
    table.add_column("Last error")
    with store_db.connect(prof.db_path) as conn:
        rows = conn.execute(
            "SELECT name, last_fetched_at, cooldown_until, last_error FROM sources ORDER BY name"
        ).fetchall()
    for r in rows:
        table.add_row(r[0], r[1] or "—", r[2] or "—", r[3] or "—")
    console.print(table)


# --- tui ------------------------------------------------------------------


@app.command("tui")
def tui_cmd(
    profile: str | None = typer.Option(None, "--profile", "-p", help="Which person."),
) -> None:
    """Launch the Textual TUI."""
    from shortlist_tui import run_tui

    prof = _resolve(profile)
    run_tui(prof)


@app.command("web")
def web_cmd(
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8765, "--port"),
) -> None:
    """Launch the web UI on http://host:port (default 127.0.0.1:8765)."""
    from shortlist_web import run_web

    run_web(host=host, port=port)
