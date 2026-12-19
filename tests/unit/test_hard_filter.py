from datetime import UTC, datetime

from hypothesis import given
from hypothesis import strategies as st

from shortlist.config import Prefs
from shortlist.models import MANUAL_SOURCE, Job
from shortlist.ranker.hard_filter import passes


def _prefs(**overrides) -> Prefs:
    base = dict(
        titles=["Senior Backend Engineer", "Staff Engineer"],
        locations=["Remote - US", "Atlanta, GA"],
        remote_ok=True,
        comp_floor_usd=180000,
        exclude_keywords=["C++", "on-site only"],
        seniority=["senior", "staff"],
        greenhouse_companies=["acme"],
    )
    base.update(overrides)
    return Prefs.model_validate(base)


def _job(**overrides) -> Job:
    base = dict(
        id=1,
        source="greenhouse",
        external_id="acme:1",
        company="Acme",
        title="Senior Backend Engineer",
        url="https://example.com/jobs/1",
        posted_at=datetime(2026, 4, 25, 9, 0, tzinfo=UTC),
        discovered_at=datetime(2026, 4, 28, 12, 0, tzinfo=UTC),
        location="Remote - US",
        remote=True,
        comp_min=200000,
        comp_max=240000,
        description_md="Python, Postgres, distributed systems.",
    )
    base.update(overrides)
    return Job.model_validate(base)


def test_passes_happy_path():
    assert passes(_job(), _prefs()) is True


def test_fails_below_comp_floor():
    assert passes(_job(comp_max=150000), _prefs()) is False


def test_passes_when_comp_unknown():
    # Missing comp shouldn't disqualify — many ATS jobs omit it.
    assert passes(_job(comp_min=None, comp_max=None), _prefs()) is True


def test_fails_excluded_keyword_in_description():
    assert passes(_job(description_md="C++ heavy systems"), _prefs()) is False


def test_fails_excluded_keyword_in_title():
    assert passes(_job(title="C++ Engineer"), _prefs()) is False


def test_fails_when_not_remote_and_remote_only_pref():
    assert passes(_job(remote=False, location="Berlin"), _prefs()) is False


def test_passes_when_the_source_marks_a_local_employer():
    """Workday lists facilities ("Kennestone Hospital"), not cities; a site the
    person marked local tags its jobs so they pass the location check."""
    from shortlist.models import LOCAL_EMPLOYER_TAG

    job = _job(remote=False, location=f"Kennestone Hospital {LOCAL_EMPLOYER_TAG}")
    assert passes(job, _prefs()) is True
    assert passes(_job(remote=False, location="Kennestone Hospital"), _prefs()) is False


def test_passes_when_not_remote_but_location_in_allowlist():
    assert passes(_job(remote=False, location="Atlanta, GA"), _prefs()) is True


def test_fails_when_no_seniority_match():
    job = _job(title="Junior Backend Engineer")
    prefs = _prefs(titles=["Junior Backend Engineer"])  # title matches
    # but seniority doesn't include "junior", so still fails
    assert passes(job, prefs) is False


def test_empty_seniority_skips_the_seniority_gate():
    """Fields like teaching have no seniority words in their titles."""
    job = _job(title="French Teacher")
    assert passes(job, _prefs(titles=["French Teacher"], seniority=[])) is True


def test_empty_seniority_still_requires_a_title_match():
    job = _job(title="Math Teacher")
    assert passes(job, _prefs(titles=["French Teacher"], seniority=[])) is False


@given(st.text(min_size=2, max_size=20).filter(lambda s: s.strip()))
def test_random_excluded_keyword_filters(kw: str):
    prefs = _prefs(exclude_keywords=[kw])
    job = _job(description_md=f"This role uses {kw} extensively.")
    assert passes(job, prefs) is False


def test_exclude_locations_beats_the_local_employer_tag():
    from shortlist.models import LOCAL_EMPLOYER_TAG

    prefs = _prefs(exclude_locations=["Augusta", "MCG Health"])
    near = _job(remote=False, location=f"Kennestone Hospital {LOCAL_EMPLOYER_TAG}")
    far = _job(remote=False, location=f"Wellstar MCG Health {LOCAL_EMPLOYER_TAG}")
    assert passes(near, prefs) is True
    assert passes(far, prefs) is False


def _generic_title_job(**overrides) -> Job:
    base: dict[str, object] = dict(
        title="Application Coordinator",
        description_md="Supports Epic Radiant and PACS for the imaging department.",
    )
    base.update(overrides)
    return _job(**base)


def test_description_keyword_passes_generic_title():
    prefs = _prefs(seniority=[], description_keywords=["epic radiant"])
    assert passes(_generic_title_job(), prefs) is True


def test_generic_title_fails_without_description_keywords():
    assert passes(_generic_title_job(), _prefs(seniority=[])) is False


def test_description_keyword_must_appear_in_description():
    prefs = _prefs(seniority=[], description_keywords=["Cerner"])
    assert passes(_generic_title_job(), prefs) is False


def test_description_keyword_does_not_bypass_seniority():
    prefs = _prefs(description_keywords=["Epic Radiant"])  # seniority: senior, staff
    assert passes(_generic_title_job(), prefs) is False


def test_description_keyword_does_not_bypass_exclude():
    prefs = _prefs(seniority=[], description_keywords=["Epic Radiant"], exclude_keywords=["PACS"])
    assert passes(_generic_title_job(), prefs) is False


def test_description_keyword_does_not_bypass_location():
    prefs = _prefs(seniority=[], description_keywords=["Epic Radiant"], remote_ok=False)
    job = _generic_title_job(location="Denver, CO", remote=True)
    assert passes(job, prefs) is False


def test_description_keywords_default_empty_and_stripped():
    assert _prefs().description_keywords == []
    assert _prefs(description_keywords=[" PACS ", ""]).description_keywords == ["PACS"]


def test_title_may_fit_mirrors_the_title_gate():
    from shortlist.ranker.hard_filter import title_may_fit

    prefs = _prefs(titles=["PACS"], seniority=[], exclude_keywords=["Nurse"])
    assert title_may_fit("PACS Administrator", prefs) is True
    assert title_may_fit("RN PACU - Nights", prefs) is False
    assert title_may_fit("PACS Nurse Liaison", prefs) is False  # excluded word in title
    # With description keywords the description decides, so every title stays in play.
    keyword_prefs = _prefs(titles=["PACS"], seniority=[], description_keywords=["Radiant"])
    assert title_may_fit("Systems Analyst III", keyword_prefs) is True


def test_seniority_alone_does_not_pass_the_title_check():
    """'Senior Solutions Architect' is senior, but not a title the person wants."""
    prefs = _prefs(titles=["Software Engineer"])
    assert passes(_job(title="Senior Solutions Architect"), prefs) is False
    assert passes(_job(title="Senior Software Engineer"), prefs) is True


def test_title_may_fit_needs_a_title_match():
    from shortlist.ranker.hard_filter import title_may_fit

    prefs = _prefs(titles=["Software Engineer"])
    assert title_may_fit("Senior Support Engineer", prefs) is False
    assert title_may_fit("Senior Software Engineer", prefs) is True


def test_remote_job_limited_to_another_country_fails():
    assert passes(_job(location="Remote, United Kingdom"), _prefs()) is False
    assert passes(_job(location="Remote - India"), _prefs()) is False


def test_remote_job_open_to_the_us_passes():
    for location in ("Remote", "Remote, Canada; Remote, United States", "North America"):
        assert passes(_job(location=location), _prefs()) is True, location


def test_a_job_you_added_always_passes():
    # Someone added it on purpose, so their preferences never hide it.
    job = _job(source=MANUAL_SOURCE, title="Barista", location="Paris, France", comp_max=10)
    assert passes(job, _prefs()) is True
