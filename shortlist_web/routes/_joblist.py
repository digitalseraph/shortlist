"""The jobs list's query: filters, sort and page, read from and written to URLs.

Every filter and the sort run over all of a person's jobs; only then is one
page cut out. Flags (on-call, travel...) are found for the shown page alone,
or for every row when a "hide jobs that mention" filter needs them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urlencode

from starlette.datastructures import QueryParams

from shortlist.job_flags import CAUTIONS
from shortlist.models import MANUAL_SOURCE, JobStatus
from shortlist.sources import catalog
from shortlist_tui.data import JobRow, with_flags
from shortlist_web.routes._shared import DEFAULT_MAX_AGE

MAX_AGE_CHOICES = (7, 30, 90, 365, 0)  # 0 = "all"
PER_PAGE_CHOICES = (25, 50, 100, 200, 500, 1000)
DEFAULT_PER_PAGE = 50
PAY_CHOICES = (50_000, 75_000, 100_000, 125_000, 150_000, 175_000, 200_000, 250_000)
STATUSES: tuple[JobStatus, ...] = (
    "new",
    "tailored",
    "applied",
    "screen",
    "interview",
    "offer",
    "rejected",
    "withdrawn",
)
STATUS_LABELS: dict[str, str] = {
    s: ("Phone screen" if s == "screen" else s.capitalize()) for s in STATUSES
}
_CAUTION_LABELS = dict(CAUTIONS)
_SOURCE_KEYS = frozenset(info.key for info in catalog.CATALOG) | {MANUAL_SOURCE}


def _pay(r: JobRow) -> int | None:
    """The most a job pays, or None when it doesn't say."""
    return r.comp_max if r.comp_max is not None else r.comp_min


# A key returning None means "no value" (unranked, no pay, no posted date):
# those rows go last in either direction.
SORT_KEYS: dict[str, Callable[[JobRow], Any]] = {
    "score": lambda r: r.score,
    "company": lambda r: r.company.lower(),
    "title": lambda r: r.title.lower(),
    "location": lambda r: (r.location or "").lower(),
    "comp": _pay,
    "status": lambda r: STATUSES.index(r.status) if r.status in STATUSES else None,
    "posted": lambda r: r.posted_at,
}


def _int(raw: str | None, default: int) -> int:
    """A whole number from a query string, or `default` when blank or not a number."""
    try:
        return int((raw or "").strip())
    except ValueError:
        return default


def _true(raw: str | None) -> bool:
    return (raw or "").lower() in ("true", "1", "on")


@dataclass(frozen=True)
class ListQuery:
    q: str = ""
    min_score: int = 0
    max_age_days: int = DEFAULT_MAX_AGE
    remote_only: bool = False
    show_unfit: bool = False
    statuses: tuple[str, ...] = ()
    source: str = ""
    has_pay: bool = False
    min_pay: int = 0
    hide: tuple[str, ...] = ()
    sort: str = "score"
    dir: str = "desc"
    page: int = 1
    per_page: int = DEFAULT_PER_PAGE

    @classmethod
    def parse(cls, params: QueryParams) -> ListQuery:
        """Read a query from URL parameters; anything unknown falls back to its default."""
        max_age = _int(params.get("max_age_days"), DEFAULT_MAX_AGE)
        per_page = _int(params.get("per_page"), DEFAULT_PER_PAGE)
        sort = params.get("sort") or "score"
        source = (params.get("source") or "").strip()
        min_pay = _int(params.get("min_pay"), 0)
        return cls(
            q=(params.get("q") or "").strip(),
            min_score=max(0, min(_int(params.get("min_score"), 0), 100)),
            max_age_days=max_age if max_age in MAX_AGE_CHOICES else DEFAULT_MAX_AGE,
            remote_only=_true(params.get("remote_only")),
            show_unfit=_true(params.get("show_unfit")),
            statuses=tuple(s for s in STATUSES if s in params.getlist("status")),
            source=source if source in _SOURCE_KEYS else "",
            has_pay=_true(params.get("has_pay")),
            min_pay=min_pay if min_pay in PAY_CHOICES else 0,
            hide=tuple(k for k, _ in CAUTIONS if k in params.getlist("hide")),
            sort=sort if sort in SORT_KEYS else "score",
            dir="asc" if params.get("dir") == "asc" else "desc",
            page=max(1, _int(params.get("page"), 1)),
            per_page=per_page if per_page in PER_PAGE_CHOICES else DEFAULT_PER_PAGE,
        )

    def params(self) -> list[tuple[str, str]]:
        """URL parameters for every setting that isn't its default."""
        out: list[tuple[str, str]] = []
        if self.q:
            out.append(("q", self.q))
        if self.min_score:
            out.append(("min_score", str(self.min_score)))
        if self.max_age_days != DEFAULT_MAX_AGE:
            out.append(("max_age_days", str(self.max_age_days)))
        if self.remote_only:
            out.append(("remote_only", "true"))
        if self.show_unfit:
            out.append(("show_unfit", "true"))
        out += [("status", s) for s in self.statuses]
        if self.source:
            out.append(("source", self.source))
        if self.has_pay:
            out.append(("has_pay", "true"))
        if self.min_pay:
            out.append(("min_pay", str(self.min_pay)))
        out += [("hide", k) for k in self.hide]
        if self.sort != "score":
            out.append(("sort", self.sort))
        if self.dir != "desc":
            out.append(("dir", self.dir))
        if self.per_page != DEFAULT_PER_PAGE:
            out.append(("per_page", str(self.per_page)))
        if self.page != 1:
            out.append(("page", str(self.page)))
        return out

    def url(self, base: str, **changes: Any) -> str:
        """`base` with this query, `changes` applied. Any change but a page turn
        goes back to page 1."""
        changed = replace(self, **changes)
        if "page" not in changes:
            changed = replace(changed, page=1)
        query = urlencode(changed.params())
        return f"{base}?{query}" if query else base

    @property
    def filtered(self) -> bool:
        """True when a filter (not the sort or page) narrows the list."""
        return bool(
            self.q
            or self.min_score
            or self.max_age_days != DEFAULT_MAX_AGE
            or self.remote_only
            or self.statuses
            or self.source
            or self.has_pay
            or self.min_pay
            or self.hide
        )

    def chips(self, base: str) -> list[tuple[str, str]]:
        """(label, link that removes it) for each active filter."""
        out: list[tuple[str, str]] = []
        if self.q:
            out.append((f"Search: {self.q}", self.url(base, q="")))
        if self.min_score:
            out.append((f"Match {self.min_score}+", self.url(base, min_score=0)))
        if self.max_age_days != DEFAULT_MAX_AGE:
            age = "any time" if self.max_age_days == 0 else f"within {self.max_age_days} days"
            out.append((f"Posted {age}", self.url(base, max_age_days=DEFAULT_MAX_AGE)))
        if self.remote_only:
            out.append(("Remote only", self.url(base, remote_only=False)))
        for s in self.statuses:
            rest = tuple(x for x in self.statuses if x != s)
            out.append((f"Status: {STATUS_LABELS[s]}", self.url(base, statuses=rest)))
        if self.source:
            out.append((f"From {catalog.label(self.source)}", self.url(base, source="")))
        if self.has_pay:
            out.append(("Pay listed", self.url(base, has_pay=False)))
        if self.min_pay:
            out.append((f"Pay ${self.min_pay // 1000}k+", self.url(base, min_pay=0)))
        for k in self.hide:
            rest = tuple(x for x in self.hide if x != k)
            out.append((f"No {_CAUTION_LABELS[k].lower()}", self.url(base, hide=rest)))
        return out

    def clear_url(self, base: str) -> str:
        """`base` with every filter cleared, keeping the sort and page size."""
        return ListQuery(sort=self.sort, dir=self.dir, per_page=self.per_page).url(base)


@dataclass(frozen=True)
class ListPage:
    rows: list[JobRow]
    total: int  # jobs matching the filters, on every page
    page: int
    pages: int
    first: int  # 1-based position of the first shown row (0 when none)
    last: int
    unfit_count: int
    status_counts: dict[str, int] = field(default_factory=dict)
    sources: list[tuple[str, str]] = field(default_factory=list)  # (key, label) present


def _matches(r: JobRow, query: ListQuery) -> bool:
    if query.q:
        ql = query.q.lower()
        description = (r.job.description_md if r.job else None) or ""
        # Short fields first, so the long description is read only when they miss.
        if not any(ql in s.lower() for s in (r.company, r.title, r.location or "", description)):
            return False
    if query.remote_only and not r.remote:
        return False
    if query.source and r.source != query.source:
        return False
    pay = _pay(r)
    if query.has_pay and pay is None:
        return False
    # A job that doesn't say what it pays stays unless "Pay listed" is ticked.
    return not (query.min_pay and pay is not None and pay < query.min_pay)


def _sorted(rows: list[JobRow], sort: str, direction: str) -> list[JobRow]:
    key_fn = SORT_KEYS[sort]
    have = [r for r in rows if key_fn(r) is not None]
    missing = [r for r in rows if key_fn(r) is None]
    return sorted(have, key=key_fn, reverse=direction == "desc") + missing


def page_of(rows: list[JobRow], query: ListQuery) -> ListPage:
    """Filter and sort all `rows`, then cut out the query's page."""
    present = sorted({r.source for r in rows if r.source in _SOURCE_KEYS})
    rows = [r for r in rows if _matches(r, query)]
    # Jobs that fail the person's prefs stay stored (a prefs change can
    # bring them back) but are hidden unless asked for.
    unfit_count = sum(not r.fits for r in rows)
    if not query.show_unfit:
        rows = [r for r in rows if r.fits]
    status_counts = Counter[str](r.status for r in rows)
    if query.statuses:
        rows = [r for r in rows if r.status in query.statuses]
    if query.hide:
        rows = [with_flags(r) for r in rows]
        rows = [r for r in rows if not any(f.key in query.hide for f in r.flags)]
    rows = _sorted(rows, query.sort, query.dir)

    total = len(rows)
    pages = max(1, -(-total // query.per_page))
    page = min(query.page, pages)
    start = (page - 1) * query.per_page
    shown = [with_flags(r) for r in rows[start : start + query.per_page]]
    return ListPage(
        rows=shown,
        total=total,
        page=page,
        pages=pages,
        first=start + 1 if shown else 0,
        last=start + len(shown),
        unfit_count=unfit_count,
        status_counts=dict(status_counts),
        sources=[(k, catalog.label(k)) for k in present],
    )


def page_numbers(page: int, pages: int, around: int = 2) -> list[int | None]:
    """Page numbers to link, with None for a gap: 1 … 4 5 [6] 7 8 … 20."""
    keep = {1, pages, *range(page - around, page + around + 1)}
    out: list[int | None] = []
    for n in range(1, pages + 1):
        if n in keep:
            out.append(n)
        elif out and out[-1] is not None:
            out.append(None)
    return out
