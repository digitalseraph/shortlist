from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from shortlist.config import Config, Prefs, load_config, load_prefs

FIXTURES = Path(__file__).parent.parent / "fixtures"


def test_load_config_defaults():
    cfg = load_config(FIXTURES / "config_default.yaml")
    assert cfg.anthropic.key_env_var == "ANTHROPIC_API_KEY"
    assert cfg.budget.daily_usd == 5.0
    # An older file with a per-source block still loads; the block is ignored.
    assert cfg.sources["greenhouse"].enabled is True


def test_default_config_has_no_sources_block():
    from shortlist.config import DEFAULT_CONFIG_YAML, Config

    data = yaml.safe_load(DEFAULT_CONFIG_YAML)
    assert "sources" not in data
    assert Config.model_validate(data).sources == {}


def test_load_prefs_defaults():
    prefs = load_prefs(FIXTURES / "prefs_default.yaml")
    assert "Senior Backend Engineer" in prefs.titles
    assert prefs.comp_floor_usd == 180000
    assert "acme" in prefs.greenhouse_companies


def test_config_rejects_negative_budget():
    with pytest.raises(ValidationError):
        Config.model_validate(
            {
                "anthropic": {"key_source": "env", "key_env_var": "X"},
                "budget": {"daily_usd": -1.0, "monthly_usd": 60.0},
                "paths": {"resume": "~/r.md", "output_dir": "~/jobs"},
                "sources": {},
                "ranker": {
                    "top_k_for_llm_rerank": 30,
                    "embedding_model": "bge",
                    "rerank_model": "x",
                },
                "tailor": {"model": "x", "cover_paragraphs": 3},
            }
        )


def test_prefs_rejects_empty_titles():
    with pytest.raises(ValidationError):
        Prefs.model_validate(
            {
                "titles": [],
                "locations": ["Remote"],
                "remote_ok": True,
                "comp_floor_usd": 100000,
                "exclude_keywords": [],
                "seniority": [],
                "greenhouse_companies": [],
            }
        )


def test_load_prefs_includes_all_ats_company_lists():
    prefs = load_prefs(FIXTURES / "prefs_default.yaml")
    assert prefs.lever_companies == ["acme"]
    assert prefs.ashby_companies == ["acme"]
    assert prefs.workable_companies == ["acme"]
    assert prefs.smartrecruiters_companies == ["Acme"]


def test_prefs_defaults_to_empty_lists_when_omitted():
    p = Prefs.model_validate(
        {
            "titles": ["Eng"],
            "locations": ["Remote"],
            "remote_ok": True,
            "comp_floor_usd": 100000,
            "exclude_keywords": [],
            "seniority": [],
            "greenhouse_companies": [],
        }
    )
    assert p.lever_companies == []
    assert p.ashby_companies == []
    assert p.workable_companies == []
    assert p.smartrecruiters_companies == []


def test_prefs_includes_scraped_queries():
    p = Prefs.model_validate(
        {
            "titles": ["Eng"],
            "locations": ["Remote"],
            "remote_ok": True,
            "comp_floor_usd": 100000,
            "exclude_keywords": [],
            "seniority": [],
            "greenhouse_companies": [],
        }
    )
    assert p.indeed_queries == []
    assert p.linkedin_queries == []
    assert p.glassdoor_queries == []


def _prefs_data(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "titles": ["French Teacher"],
        "locations": [],
        "remote_ok": True,
        "comp_floor_usd": 0,
        "exclude_keywords": [],
        "seniority": [],
    }
    return base | overrides


def test_search_locations_default_empty() -> None:
    assert Prefs.model_validate(_prefs_data()).search_locations == []


def test_search_locations_are_canonicalised() -> None:
    prefs = Prefs.model_validate(_prefs_data(search_locations=["brunswick, ga", "REMOTE", " "]))
    assert prefs.search_locations == ["Brunswick, GA", "Remote"]


def test_unknown_search_location_is_named_in_the_error() -> None:
    with pytest.raises(ValidationError, match="not a known place: 'Brunswik, GA'"):
        Prefs.model_validate(_prefs_data(search_locations=["Brunswik, GA"]))


def test_retired_otta_queries_are_ignored(tmp_path: Path) -> None:
    """Otta search needs an account now; old prefs files that list it still load."""
    path = tmp_path / "prefs.yaml"
    path.write_text(yaml.safe_dump(_prefs_data(otta_queries=["Backend Engineer"])))
    prefs = load_prefs(path)
    assert "otta_queries" not in prefs.model_dump()


def test_prefs_reads_welcome_to_the_jungle_companies() -> None:
    prefs = Prefs.model_validate(_prefs_data(wttj_companies=[" doctolib ", ""]))
    assert prefs.wttj_companies == ["doctolib"]


def test_other_unknown_prefs_keys_are_still_rejected() -> None:
    with pytest.raises(ValidationError):
        Prefs.model_validate(_prefs_data(otta_querys=["typo"]))
