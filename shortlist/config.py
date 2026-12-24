"""Configuration loading + validation for Shortlist."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shortlist import places

DEFAULT_CONFIG_YAML = """\
# Shortlist configuration. See docs/spec.md for the full reference.
anthropic:
  key_source: env
  key_env_var: ANTHROPIC_API_KEY
budget:
  daily_usd: 5.00
  monthly_usd: 60.00
paths:
  pdf_template: ~/.config/shortlist/pdf-template.tex
ranker:
  top_k_for_llm_rerank: 30
  embedding_model: BAAI/bge-small-en-v1.5
  rerank_model: claude-haiku-4-5-20251001
tailor:
  model: claude-sonnet-4-6
  cover_paragraphs: 3
"""

DEFAULT_PREFS_YAML = """\
# Shortlist preferences. Edit these to taste.
titles:
  - "Senior Backend Engineer"
  - "Staff Engineer"
locations:
  - "Remote - US"
  - "Atlanta, GA"
remote_ok: true
comp_floor_usd: 180000
exclude_keywords: []
seniority:
  - senior
  - staff
greenhouse_companies: []
lever_companies: []
ashby_companies: []
workable_companies: []
smartrecruiters_companies: []
indeed_queries: []
linkedin_queries: []
glassdoor_queries: []
hn_enabled: false
remoteok_enabled: false
wellfound_queries: []
rss_urls: []
"""


class AnthropicConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key_source: Literal["env", "keyring"] = "env"
    key_env_var: str = "ANTHROPIC_API_KEY"


class BudgetConfig(BaseModel):
    """Limits on paid AI spend across everyone (see shortlist.budget). 0 = no limit."""

    model_config = ConfigDict(extra="forbid")
    daily_usd: float = Field(default=0, ge=0)
    monthly_usd: float = Field(default=0, ge=0)


class PathsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Legacy and unused: per-person resume/output paths now come from the
    # active Profile (shortlist.profiles.Profile.resume_path/output_dir).
    # Kept optional, not deleted, so an existing config.yaml with these keys
    # still loads.
    resume: Path | None = None
    # Legacy and unused: see `resume` above; output now comes from
    # Profile.output_dir.
    output_dir: Path | None = None
    pdf_template: Path | None = None


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    rate_limit_rpm: int = Field(default=30, ge=1)
    urls: list[str] = Field(default_factory=list)  # for RSS


class RankerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    top_k_for_llm_rerank: int = Field(default=30, ge=1)
    embedding_model: str
    rerank_model: str


class TailorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str
    cover_paragraphs: int = Field(default=3, ge=1, le=10)


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")
    anthropic: AnthropicConfig
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    paths: PathsConfig
    # Ignored: which sources run is chosen per person (prefs / Sources page).
    # Kept so config files written before that still load.
    sources: dict[str, SourceConfig] = Field(default_factory=dict)
    ranker: RankerConfig
    tailor: TailorConfig


# Prefs of sources that were removed: otta_queries (Otta search now needs an account).
RETIRED_PREFS = frozenset({"otta_queries"})


class Prefs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    titles: list[str] = Field(min_length=1)
    locations: list[str]
    remote_ok: bool
    comp_floor_usd: int = Field(ge=0)
    exclude_keywords: list[str]
    seniority: list[str]
    # Substrings of a job's location that always fail it, even from a local employer.
    exclude_locations: list[str] = Field(default_factory=list)
    # Phrases that let a job with a generic title ("Systems Analyst III") pass
    # the title check when its description mentions one.
    description_keywords: list[str] = Field(default_factory=list)
    greenhouse_companies: list[str] = Field(default_factory=list)
    lever_companies: list[str] = Field(default_factory=list)
    ashby_companies: list[str] = Field(default_factory=list)
    workable_companies: list[str] = Field(default_factory=list)
    smartrecruiters_companies: list[str] = Field(default_factory=list)
    indeed_queries: list[str] = Field(default_factory=list)
    linkedin_queries: list[str] = Field(default_factory=list)
    glassdoor_queries: list[str] = Field(default_factory=list)
    hn_enabled: bool = False
    remoteok_enabled: bool = False
    remotive_enabled: bool = False
    weworkremotely_enabled: bool = False
    jobspresso_enabled: bool = False
    virtualvocations_enabled: bool = False
    workingnomads_enabled: bool = False
    powertofly_enabled: bool = False
    workatastartup_enabled: bool = False
    wellfound_queries: list[str] = Field(default_factory=list)
    # Welcome to the Jungle company slugs, e.g. "doctolib" in .../companies/doctolib/jobs.
    wttj_companies: list[str] = Field(default_factory=list)
    rss_urls: list[str] = Field(default_factory=list)
    # AppliTrack district codes, e.g. "glynnco" in applitrack.com/glynnco/.
    applitrack_districts: list[str] = Field(default_factory=list)
    usajobs_queries: list[str] = Field(default_factory=list)
    # Employer career sites: Workday URLs / iCIMS portals, searched with the queries.
    workday_sites: list[str] = Field(default_factory=list)
    workday_queries: list[str] = Field(default_factory=list)
    icims_portals: list[str] = Field(default_factory=list)
    icims_queries: list[str] = Field(default_factory=list)
    # Aggregator APIs; searched in each of search_locations.
    adzuna_queries: list[str] = Field(default_factory=list)
    jooble_queries: list[str] = Field(default_factory=list)
    # Where Indeed, LinkedIn, Glassdoor and USAJOBS search. Unlike `locations` (a
    # substring filter on fetched jobs), each entry must be a known place.
    search_locations: list[str] = Field(default_factory=list)
    # Sources switched off on the Sources page; their settings above are kept.
    disabled_sources: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _drop_retired(cls, data: Any) -> Any:
        """Keys of removed sources, ignored so old prefs files still load."""
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k not in RETIRED_PREFS}
        return data

    @field_validator("search_locations")
    @classmethod
    def _known_places(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for raw in v:
            if not raw.strip():
                continue
            name = places.canonical(raw)
            if name is None:
                raise ValueError(f"not a known place: {raw.strip()!r}")
            out.append(name)
        return out

    @field_validator(
        "titles",
        "locations",
        "exclude_keywords",
        "exclude_locations",
        "description_keywords",
        "seniority",
        "greenhouse_companies",
        "lever_companies",
        "ashby_companies",
        "workable_companies",
        "smartrecruiters_companies",
        "indeed_queries",
        "linkedin_queries",
        "glassdoor_queries",
        "wellfound_queries",
        "wttj_companies",
        "rss_urls",
        "applitrack_districts",
        "usajobs_queries",
        "workday_sites",
        "workday_queries",
        "icims_portals",
        "icims_queries",
        "adzuna_queries",
        "jooble_queries",
        "disabled_sources",
    )
    @classmethod
    def _strip(cls, v: list[str]) -> list[str]:
        return [s.strip() for s in v if s.strip()]


def load_config(path: Path) -> Config:
    with path.expanduser().open() as f:
        data = yaml.safe_load(f)
    return Config.model_validate(data)


def load_prefs(path: Path) -> Prefs:
    with path.expanduser().open() as f:
        data = yaml.safe_load(f)
    return Prefs.model_validate(data)
