"""Background work: fetch, rank, tailor.

Each function is a synchronous, side-effecting wrapper over shortlist.*
suitable for Textual `@work(thread=True)`. They return summary strings
that screens can display, or raise `RunCancelled` (its message is the
summary) when someone pressed Stop; see `shortlist.store.runs`.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from shortlist import paths
from shortlist.config import Config, Prefs, load_config
from shortlist.fetching import build_sources as _build_sources
from shortlist.fetching import fetch_sources
from shortlist.ranker.embeddings import EmbeddingService
from shortlist.ranker.llm_rerank import LLMReranker
from shortlist.ranker.pipeline import rerank_jobs, run_pipeline
from shortlist.store import runs
from shortlist.store.runs import (
    CancelCheck,
    Recorder,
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


def _fetch_all(
    db_path: Path,
    prefs: Prefs,
    *,
    progress: ProgressFn | None = None,
    check_cancel: CancelCheck = never_cancelled,
    run_id: int | None = None,
) -> str:
    """Pull jobs from every configured source. Returns a summary line.

    See `shortlist.fetching.fetch_sources`; Stop raises `RunCancelled`.
    """
    on = progress or _noop
    return fetch_sources(
        db_path,
        _build_sources(prefs),
        lambda message, _level: on(message),
        check_cancel=check_cancel,
        run_id=run_id,
    )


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
