"""Costs: paid AI spend per person and feature, budget left, and whether the key is set."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment

from shortlist import budget, paths, profiles
from shortlist.config import AnthropicConfig, BudgetConfig, load_config
from shortlist.profiles import Profile
from shortlist.store import db as store_db
from shortlist_web.routes._shared import get_env, page_context, profile_dep

router = APIRouter()


def _get_env(request: Request) -> Environment:
    env = get_env(request)
    env.filters["usd"] = usd
    return env


def usd(amount: float) -> str:
    """Dollars for people: cents, unless the amount is too small to show in cents."""
    if 0 < amount < 0.01:
        return f"${amount:.4f}"
    return f"${amount:.2f}"


@dataclass(frozen=True)
class RunRow:
    started_at: datetime | None
    model: str
    job_count: int
    cost_usd: float
    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class TailorRow:
    job_id: int
    company: str
    title: str
    rendered_at: datetime | None
    cost_usd: float
    tokens_in: int
    tokens_out: int


@dataclass(frozen=True)
class ModelTotal:
    model: str
    runs: int
    cost_usd: float
    tokens_in: int
    tokens_out: int


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


_STUDY_TOTAL_SQL = (
    "SELECT COALESCE(SUM(cost_usd), 0) AS cost, COALESCE(SUM(tokens), 0) AS tokens, "
    "       COUNT(*) AS n "
    "FROM events WHERE type = 'study.complete'"
)


def _aggregate(db_path: Path) -> dict[str, object]:
    """Run-by-run detail for the operator: recent runs and totals by model."""
    with store_db.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row

        rank_runs = [
            RunRow(
                started_at=_parse(r["started_at"]),
                model=r["model"],
                job_count=r["job_count"],
                cost_usd=r["cost_usd"] or 0.0,
                tokens_in=r["tokens_in"] or 0,
                tokens_out=r["tokens_out"] or 0,
            )
            for r in conn.execute(
                "SELECT started_at, model, job_count, cost_usd, tokens_in, tokens_out "
                "FROM scoring_runs ORDER BY started_at DESC LIMIT 20"
            ).fetchall()
        ]

        tailor_rows = [
            TailorRow(
                job_id=r["job_id"],
                company=r["company"],
                title=r["title"],
                rendered_at=_parse(r["rendered_at"]),
                cost_usd=r["cost_usd"] or 0.0,
                tokens_in=r["tokens_in"] or 0,
                tokens_out=r["tokens_out"] or 0,
            )
            for r in conn.execute(
                "SELECT t.job_id, j.company, j.title, t.rendered_at, "
                "       t.cost_usd, t.tokens_in, t.tokens_out "
                "FROM tailor_outputs t JOIN jobs j ON j.id = t.job_id "
                "ORDER BY t.rendered_at DESC LIMIT 20"
            ).fetchall()
        ]

        by_model = [
            ModelTotal(
                model=r["model"],
                runs=r["runs"],
                cost_usd=r["cost"] or 0.0,
                tokens_in=r["tin"] or 0,
                tokens_out=r["tout"] or 0,
            )
            for r in conn.execute(
                "SELECT model, COUNT(*) AS runs, SUM(cost_usd) AS cost, "
                "       SUM(tokens_in) AS tin, SUM(tokens_out) AS tout "
                "FROM scoring_runs GROUP BY model ORDER BY cost DESC"
            ).fetchall()
        ]

    return {
        "rank_runs": rank_runs,
        "tailor_rows": tailor_rows,
        "by_model": by_model,
    }


# The paid features, in the words the buttons use. Free scoring is shown
# beside them so a person can see it ran and cost nothing.
FEATURES = (
    ("ai_scoring", "Scoring with AI"),
    ("tailoring", "Tailoring"),
    ("study", "Study lists"),
)
_FREE_MODEL = "cosine_only"


@dataclass(frozen=True)
class FeatureTotal:
    uses: int = 0
    cost: float = 0.0


def feature_totals(db_path: Path) -> dict[str, FeatureTotal]:
    """Uses and spend per feature for one person, plus free scoring runs."""
    with store_db.connect(db_path) as conn:
        free, ai_n, ai_cost = conn.execute(
            "SELECT COALESCE(SUM(model = ?), 0), COALESCE(SUM(model != ?), 0), "
            "       COALESCE(SUM(cost_usd), 0) FROM scoring_runs",
            (_FREE_MODEL, _FREE_MODEL),
        ).fetchone()
        tailor_n, tailor_cost = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(cost_usd), 0) FROM tailor_outputs"
        ).fetchone()
        study_cost, _tokens, study_n = conn.execute(_STUDY_TOTAL_SQL).fetchone()
    return {
        "free_scoring": FeatureTotal(int(free), 0.0),
        "ai_scoring": FeatureTotal(int(ai_n), float(ai_cost)),
        "tailoring": FeatureTotal(int(tailor_n), float(tailor_cost)),
        "study": FeatureTotal(int(study_n), float(study_cost)),
    }


def spent(totals: dict[str, FeatureTotal]) -> float:
    return sum(t.cost for t in totals.values())


def combined_totals() -> list[tuple[Profile, dict[str, FeatureTotal]]]:
    """Per-feature spend for every person, read from each database.

    A fan-out read rather than a shared ledger: cost rows stay attached to the
    scoring run and tailor output that caused them, so this view cannot drift
    from the per-person numbers.
    """
    rows: list[tuple[Profile, dict[str, FeatureTotal]]] = []
    for prof in profiles.list_profiles():
        if not prof.db_path.exists():
            rows.append((prof, {}))  # nobody has spent anything yet: a $0 row
            continue
        try:
            rows.append((prof, feature_totals(prof.db_path)))
        except sqlite3.Error:
            # A present-but-unreadable database (e.g. missing schema) must not
            # blank the page for everyone else - skip just this profile.
            continue
    return rows


@dataclass(frozen=True)
class KeyStatus:
    # "found", "missing", "no-config" or "unreadable". Never holds the key itself.
    state: str
    env_var: str


@dataclass(frozen=True)
class BudgetLine:
    limit: float  # 0 means no limit
    used: float

    @property
    def left(self) -> float:
        return max(self.limit - self.used, 0.0)


def _shared_config() -> tuple[KeyStatus, BudgetConfig | None]:
    """Whether the API key named in config.yaml is set, and the budget limits."""
    cfg_path = paths.config_path()
    default_var = AnthropicConfig().key_env_var
    if not cfg_path.exists():
        return KeyStatus("no-config", default_var), BudgetConfig()
    try:
        cfg = load_config(cfg_path)
    except (OSError, ValueError, yaml.YAMLError):  # ValidationError is a ValueError
        return KeyStatus("unreadable", default_var), None
    var = cfg.anthropic.key_env_var
    return KeyStatus("found" if os.environ.get(var) else "missing", var), cfg.budget


@router.get("/costs", response_class=HTMLResponse)
def costs(request: Request, profile: Profile = Depends(profile_dep)) -> HTMLResponse:
    everyone = combined_totals()
    key, limits = _shared_config()
    used = budget.spend()
    mine = feature_totals(profile.db_path) if profile.db_path.exists() else {}
    ctx = page_context(
        request,
        profile,
        features=FEATURES,
        mine=mine,
        mine_total=spent(mine),
        paid_uses=sum(mine[k].uses for k, _label in FEATURES) if mine else 0,
        everyone=[(prof, totals, spent(totals)) for prof, totals in everyone],
        everyone_sum=sum(spent(totals) for _prof, totals in everyone),
        key=key,
        today=BudgetLine(limits.daily_usd, used.today) if limits else None,
        month=BudgetLine(limits.monthly_usd, used.month) if limits else None,
        **(_aggregate(profile.db_path) if profile.db_path.exists() else {}),
    )
    html = _get_env(request).get_template("costs.html").render(**ctx)
    return HTMLResponse(html)
