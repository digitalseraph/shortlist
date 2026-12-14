"""Daily and monthly limits on paid AI spend (`budget` in config.yaml).

Checked before every paid AI call: LLM rerank, tailoring and study lists.
Spend is summed across every person from the same three places the Costs
page totals (scoring runs, tailor outputs, study list events), so one shared
API key has one shared budget. A limit of 0 means no limit.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from shortlist import profiles
from shortlist.config import BudgetConfig, Config
from shortlist.store import db as store_db

# (when, cost) for every paid call recorded in one profile's database.
_SPEND_SQL = (
    "SELECT started_at, cost_usd FROM scoring_runs WHERE cost_usd > 0 "
    "UNION ALL SELECT rendered_at, cost_usd FROM tailor_outputs WHERE cost_usd > 0 "
    "UNION ALL SELECT created_at, cost_usd FROM events "
    "WHERE type = 'study.complete' AND cost_usd > 0"
)


class BudgetExceededError(Exception):
    """A paid AI call was refused because a spend limit is reached."""


@dataclass(frozen=True)
class Spend:
    today: float
    month: float


def _when(text: str) -> datetime:
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def spend(now: datetime | None = None) -> Spend:
    """Spend so far today and this month, in local time, across all people."""
    now = (now or datetime.now()).astimezone()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    today = month = 0.0
    for prof in profiles.list_profiles():
        if not prof.db_path.exists():
            continue
        try:
            with store_db.connect(prof.db_path) as conn:
                rows = conn.execute(_SPEND_SQL).fetchall()
        except sqlite3.Error:
            continue  # same as the Costs page: an unreadable database is skipped
        for when_text, cost in rows:
            when = _when(when_text)
            if when >= month_start:
                month += cost
                if when >= day_start:
                    today += cost
    return Spend(today=today, month=month)


def over_budget(budget: BudgetConfig, now: datetime | None = None) -> str | None:
    """Why paid AI calls are paused right now, or None when there is room."""
    if not budget.daily_usd and not budget.monthly_usd:
        return None
    used = spend(now)
    if budget.daily_usd and used.today >= budget.daily_usd:
        return (
            f"Today's AI spend (${used.today:.2f}) has reached the daily budget of "
            f"${budget.daily_usd:.2f}. Paid AI features are paused until tomorrow, "
            "or raise the budget in Settings."
        )
    if budget.monthly_usd and used.month >= budget.monthly_usd:
        return (
            f"This month's AI spend (${used.month:.2f}) has reached the monthly budget of "
            f"${budget.monthly_usd:.2f}. Paid AI features are paused until next month, "
            "or raise the budget in Settings."
        )
    return None


def check(cfg: Config, now: datetime | None = None) -> None:
    """Raise BudgetExceededError if a paid AI call must not run now."""
    message = over_budget(cfg.budget, now)
    if message:
        raise BudgetExceededError(message)
