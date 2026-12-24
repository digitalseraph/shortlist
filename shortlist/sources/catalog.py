"""Every job source Shortlist knows about, described for people choosing them.

`key` matches the Source class's `name`. A built source is on for a person when
every one of its settings has entries (or its flag is set) and it is not listed
in `Prefs.disabled_sources`. Planned sources are shown but can't be switched on.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from shortlist.config import Prefs
from shortlist.models import MANUAL_SOURCE

Access = Literal["Company ATS API", "Job search API", "Feed", "Scraped"]


@dataclass(frozen=True)
class Setting:
    """One prefs list a source reads (companies, searches, URLs...)."""

    name: str
    label: str
    help: str = ""


@dataclass(frozen=True)
class SourceInfo:
    key: str
    label: str
    access: Access
    targets: str  # what kinds of jobs it carries
    description: str
    fields: tuple[Setting, ...] = ()
    flag: str | None = None  # prefs bool, for sources with nothing to list
    env: tuple[str, ...] = ()  # environment variables it needs
    caution: str = ""
    built: bool = True


_SEARCHES_HELP = "One search per line, run in each search location."

CATALOG: tuple[SourceInfo, ...] = (
    # --- employer career sites ---------------------------------------------------
    SourceInfo(
        key="workday",
        label="Workday career sites",
        access="Company ATS API",
        targets=(
            "Hospital systems and health-IT vendors: Wellstar, Children's, Grady, Nordic, "
            "Philips, GE HealthCare, Siemens Healthineers and many more"
        ),
        description=(
            "Searches each employer's own Workday careers site through the public JSON "
            "the site itself uses."
        ),
        fields=(
            Setting(
                "workday_sites",
                "Career sites",
                "One careers URL per line, e.g. https://wellstar.wd1.myworkdayjobs.com/"
                "wellstarcareers. Optionally prefix a name and add | local for an "
                "employer in your area, whose jobs list hospitals rather than cities: "
                "Wellstar | <url> | local",
            ),
            Setting(
                "workday_queries",
                "Searches",
                "One per line. Workday search is fuzzy (PACS also finds PACU); use phrases.",
            ),
        ),
    ),
    SourceInfo(
        key="icims",
        label="iCIMS career sites",
        access="Scraped",
        targets="Hospital systems such as Emory Healthcare and Northside Hospital",
        description="Searches each employer's iCIMS careers portal (plain HTML pages).",
        fields=(
            Setting(
                "icims_portals",
                "Portals",
                "One per line, e.g. careers-northside.icims.com. Optionally prefix a name: "
                "Northside Hospital | careers-northside.icims.com",
            ),
            Setting("icims_queries", "Searches", "One search per line."),
        ),
        caution="Slow on purpose: one page every 2 seconds, so many searches take minutes.",
    ),
    # --- company applicant tracking systems: public JSON, no scraping ---------
    SourceInfo(
        key="greenhouse",
        label="Greenhouse",
        access="Company ATS API",
        targets="Tech companies and startups, some health-tech",
        description="Every open job at the companies you list, from their public Greenhouse board.",
        fields=(
            Setting(
                "greenhouse_companies",
                "Companies",
                "The name in boards.greenhouse.io/<token>, one per line.",
            ),
        ),
    ),
    SourceInfo(
        key="lever",
        label="Lever",
        access="Company ATS API",
        targets="Tech companies and startups",
        description="Every open job at the companies you list, from their public Lever page.",
        fields=(
            Setting(
                "lever_companies", "Companies", "The name in jobs.lever.co/<company>, one per line."
            ),
        ),
    ),
    SourceInfo(
        key="ashby",
        label="Ashby",
        access="Company ATS API",
        targets="Startups and newer tech companies",
        description="Every open job at the companies you list, from their public Ashby board.",
        fields=(
            Setting(
                "ashby_companies",
                "Companies",
                "The name in jobs.ashbyhq.com/<company>, one per line.",
            ),
        ),
    ),
    SourceInfo(
        key="workable",
        label="Workable",
        access="Company ATS API",
        targets="Small and mid-size companies across industries",
        description="Every open job at the companies you list, from their public Workable page.",
        fields=(
            Setting(
                "workable_companies",
                "Companies",
                "The name in apply.workable.com/<company>, one per line.",
            ),
        ),
    ),
    SourceInfo(
        key="smartrecruiters",
        label="SmartRecruiters",
        access="Company ATS API",
        targets="Mid-size and large employers, including health-IT vendors such as Intelerad",
        description="Every open job at the companies you list, from SmartRecruiters' public API.",
        fields=(
            Setting(
                "smartrecruiters_companies",
                "Companies",
                "The id in jobs.smartrecruiters.com/<id>, one per line.",
            ),
        ),
    ),
    SourceInfo(
        key="applitrack",
        label="AppliTrack school districts",
        access="Company ATS API",
        targets="K-12 school districts: teachers, aides and district staff",
        description="Open postings at the school districts you list.",
        fields=(
            Setting(
                "applitrack_districts",
                "Districts (AppliTrack codes)",
                "The code in the district's applitrack.com/<code>/onlineapp link. Add the "
                "district name to your locations to keep its jobs.",
            ),
        ),
    ),
    # --- job search APIs ------------------------------------------------------
    SourceInfo(
        key="usajobs",
        label="USAJOBS",
        access="Job search API",
        targets="US federal jobs, including VA hospitals and clinics",
        description="Searches the official USAJOBS API.",
        fields=(Setting("usajobs_queries", "Searches", _SEARCHES_HELP),),
        env=("USAJOBS_API_KEY", "USAJOBS_EMAIL"),
    ),
    SourceInfo(
        key="adzuna",
        label="Adzuna",
        access="Job search API",
        targets="Broad US job aggregator, all industries",
        description=(
            "Searches Adzuna's official API. Free key at developer.adzuna.com; its terms "
            "allow personal job searches."
        ),
        fields=(Setting("adzuna_queries", "Searches", _SEARCHES_HELP),),
        env=("ADZUNA_APP_ID", "ADZUNA_APP_KEY"),
        caution="Listings carry a short snippet only; open the job for the full description.",
    ),
    SourceInfo(
        key="jooble",
        label="Jooble",
        access="Job search API",
        targets="Broad US job aggregator, all industries",
        description="Searches Jooble's official API. Free key from jooble.org/api/about.",
        fields=(Setting("jooble_queries", "Searches", _SEARCHES_HELP),),
        env=("JOOBLE_API_KEY",),
        caution=(
            "A free key allows 100 requests a day; each search in each location uses one. "
            "Listings carry a short snippet only."
        ),
    ),
    SourceInfo(
        key="remotive",
        label="Remotive",
        access="Job search API",
        targets="Remote jobs, mostly software, product, marketing and support",
        description="Recent remote jobs from Remotive's public API.",
        flag="remotive_enabled",
    ),
    SourceInfo(
        key="remoteok",
        label="RemoteOK",
        access="Job search API",
        targets="Remote tech and startup jobs",
        description="Recent remote jobs from RemoteOK's public feed.",
        flag="remoteok_enabled",
    ),
    SourceInfo(
        key="workingnomads",
        label="Working Nomads",
        access="Job search API",
        targets="Remote jobs: development, finance, customer success, marketing and more",
        description="Recent remote jobs from Working Nomads' public JSON feed.",
        flag="workingnomads_enabled",
    ),
    SourceInfo(
        key="powertofly",
        label="PowerToFly",
        access="Job search API",
        targets="Jobs at employers recruiting for diverse teams, remote and on-site",
        description="Recent jobs from PowerToFly's public jobs feed.",
        flag="powertofly_enabled",
        caution="The feed returns only 3 jobs a request, so each search adds a few.",
    ),
    # --- feeds ----------------------------------------------------------------
    SourceInfo(
        key="hn_who_hiring",
        label="HN Who's Hiring",
        access="Feed",
        targets="Startups and software engineering, often remote",
        description="This month's Hacker News 'Who is hiring?' thread.",
        flag="hn_enabled",
    ),
    SourceInfo(
        key="weworkremotely",
        label="We Work Remotely",
        access="Feed",
        targets="Remote jobs: programming, design, marketing, support and more",
        description="The latest remote jobs from We Work Remotely's RSS feed.",
        flag="weworkremotely_enabled",
    ),
    SourceInfo(
        key="jobspresso",
        label="Jobspresso",
        access="Feed",
        targets="Hand-picked remote jobs in tech, marketing and customer support",
        description="The latest remote jobs from Jobspresso's RSS feed.",
        flag="jobspresso_enabled",
    ),
    SourceInfo(
        key="virtualvocations",
        label="Virtual Vocations",
        access="Feed",
        targets="Remote and work-from-home jobs across industries",
        description="The latest remote jobs from Virtual Vocations' RSS feed.",
        flag="virtualvocations_enabled",
        caution=(
            "Listings carry a teaser only, without the employer; full details need a "
            "paid Virtual Vocations account."
        ),
    ),
    SourceInfo(
        key="rss",
        label="RSS feeds",
        access="Feed",
        targets="Whatever the feed carries, e.g. association job boards (AHRA, AHIMA)",
        description="Jobs from any RSS or Atom feed URL you add.",
        fields=(
            Setting(
                "rss_urls",
                "Feed URLs",
                "One URL per line, e.g. https://careers.ahra.org/jobs/?display=rss",
            ),
        ),
    ),
    # --- scraped job boards -----------------------------------------------------
    SourceInfo(
        key="indeed",
        label="Indeed",
        access="Scraped",
        targets="All industries and levels, including hospitals and healthcare",
        description="Searches Indeed's listings.",
        fields=(Setting("indeed_queries", "Searches", _SEARCHES_HELP),),
        caution="Often shows a bot check; Shortlist then pauses Indeed for 24 hours.",
    ),
    SourceInfo(
        key="linkedin",
        label="LinkedIn",
        access="Scraped",
        targets="All industries, strongest for office, tech and corporate roles",
        description="Searches LinkedIn's public job listings without signing in.",
        fields=(Setting("linkedin_queries", "Searches", _SEARCHES_HELP),),
        caution=(
            "LinkedIn often rate-limits logged-out searches (HTTP 429) and its terms "
            "prohibit scraping; Shortlist then pauses it for 24 hours. Job alert emails "
            "are the reliable alternative."
        ),
    ),
    SourceInfo(
        key="glassdoor",
        label="Glassdoor",
        access="Scraped",
        targets="All industries, with company reviews and pay data",
        description="Searches Glassdoor's listings.",
        fields=(Setting("glassdoor_queries", "Searches", _SEARCHES_HELP),),
        caution="Shows bot checks often; Shortlist then pauses it for 24 hours.",
    ),
    SourceInfo(
        key="wellfound",
        label="Wellfound",
        access="Scraped",
        targets="Startup jobs (formerly AngelList Talent)",
        description="Searches Wellfound's startup job listings.",
        fields=(Setting("wellfound_queries", "Searches", "One search per line."),),
    ),
    SourceInfo(
        key="welcometothejungle",
        label="Welcome to the Jungle",
        access="Scraped",
        targets="Tech and startup jobs in Europe and the US (formerly Otta)",
        description="Every job on the company pages you list, read in a headless browser.",
        fields=(
            Setting(
                "wttj_companies",
                "Companies",
                "The name in welcometothejungle.com/en/companies/<company>/jobs, one per line.",
            ),
        ),
        caution=(
            "Only the first page of each company's jobs, the 30 newest on most pages: "
            "robots.txt disallows later pages. "
            "Job search on the site needs an account, so it isn't used."
        ),
    ),
    SourceInfo(
        key="workatastartup",
        label="Work at a Startup",
        access="Scraped",
        targets="Jobs at Y Combinator startups",
        description="The newest jobs on Y Combinator's Work at a Startup page (plain HTML).",
        flag="workatastartup_enabled",
        caution="Reads the public jobs page, which shows the 30 newest jobs only.",
    ),
    # --- planned: researched, not built yet --------------------------------------
    SourceInfo(
        key="builtin",
        label="Built In",
        access="Scraped",
        targets="Tech jobs at startups and tech companies, by US city",
        description="Built In's job listings (server-rendered HTML).",
        caution="Not built yet.",
        built=False,
    ),
    SourceInfo(
        key="dynamitejobs",
        label="Dynamite Jobs",
        access="Scraped",
        targets="Remote jobs at remote-first companies",
        description="Dynamite Jobs' remote listings (server-rendered HTML).",
        caution="Not built yet. The site blocks job-alert bots.",
        built=False,
    ),
    SourceInfo(
        key="idealist",
        label="Idealist",
        access="Scraped",
        targets="Nonprofit and mission-driven jobs",
        description="Idealist's job search (Algolia-backed).",
        caution="Not built yet. Needs a headless browser.",
        built=False,
    ),
    SourceInfo(
        key="careerhound",
        label="Career Hound",
        access="Scraped",
        targets="Remote jobs by category",
        description="Career Hound's remote job listings.",
        caution="Not built yet. Listings sit behind a category gate that needs a headless browser.",
        built=False,
    ),
)

_BY_KEY = {info.key: info for info in CATALOG}


def get(key: str) -> SourceInfo:
    return _BY_KEY[key]


def label(key: str) -> str:
    """What to call the source a stored job came from, including hand-added jobs."""
    if key == MANUAL_SOURCE:
        return "Added by you"
    info = _BY_KEY.get(key)
    return info.label if info else key


def built() -> list[SourceInfo]:
    return [info for info in CATALOG if info.built]


def is_enabled(prefs: Prefs, info: SourceInfo) -> bool:
    """Whether this source runs on the next fetch for this person."""
    if not info.built or info.key in prefs.disabled_sources:
        return False
    if info.flag:
        return bool(getattr(prefs, info.flag))
    return bool(info.fields) and all(getattr(prefs, f.name) for f in info.fields)
