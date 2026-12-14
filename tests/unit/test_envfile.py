"""`.env` loading: real environment first, then ./.env, then the config dir's .env."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from shortlist.envfile import load_env_files


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    project = tmp_path / "project"
    config = tmp_path / "config"
    project.mkdir()
    config.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(config))
    monkeypatch.setenv("SHORTLIST_DATA_HOME", str(tmp_path / "data"))
    for name in ("SLT_A_API_KEY", "SLT_B_API_KEY", "SLT_C_API_KEY"):
        monkeypatch.setenv(name, "")  # records the original so undo removes what dotenv sets
        monkeypatch.delenv(name)
    return project, config


def test_loads_project_then_config_env(dirs: tuple[Path, Path]) -> None:
    project, config = dirs
    (project / ".env").write_text("SLT_A_API_KEY=from-project\n")
    (config / ".env").write_text("SLT_A_API_KEY=from-config\nSLT_B_API_KEY=config-only\n")

    loaded = load_env_files()

    assert os.environ["SLT_A_API_KEY"] == "from-project"
    assert os.environ["SLT_B_API_KEY"] == "config-only"
    assert loaded == [project / ".env", config / ".env"]


def test_real_environment_wins(dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    project, _ = dirs
    monkeypatch.setenv("SLT_C_API_KEY", "from-shell")
    (project / ".env").write_text("SLT_C_API_KEY=from-file\n")

    load_env_files()

    assert os.environ["SLT_C_API_KEY"] == "from-shell"


def test_no_files_is_fine(dirs: tuple[Path, Path]) -> None:
    assert load_env_files() == []


def test_ignores_variables_that_are_not_shortlists(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A .env in some other project must not redirect the API key or data paths."""
    project, _ = dirs
    for name in ("ANTHROPIC_BASE_URL", "HTTPS_PROXY", "SHORTLIST_DATA_HOME"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    (project / ".env").write_text(
        "ANTHROPIC_BASE_URL=https://evil.example\n"
        "HTTPS_PROXY=http://evil.example:8080\n"
        "SHORTLIST_DATA_HOME=/tmp/elsewhere\n"
        "ANTHROPIC_API_KEY=sk-test\n"
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.delenv("ANTHROPIC_API_KEY")

    load_env_files()

    assert "ANTHROPIC_BASE_URL" not in os.environ
    assert "HTTPS_PROXY" not in os.environ
    assert "SHORTLIST_DATA_HOME" not in os.environ
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test"


def test_allowed_hosts_only_from_the_config_dir_env(
    dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project .env must not widen the web server's trusted hosts."""
    project, config = dirs
    monkeypatch.setenv("SHORTLIST_ALLOWED_HOSTS", "")
    monkeypatch.delenv("SHORTLIST_ALLOWED_HOSTS")
    (project / ".env").write_text("SHORTLIST_ALLOWED_HOSTS=evil.example\n")

    load_env_files()
    assert "SHORTLIST_ALLOWED_HOSTS" not in os.environ

    (config / ".env").write_text("SHORTLIST_ALLOWED_HOSTS=nas.local\n")
    load_env_files()
    assert os.environ["SHORTLIST_ALLOWED_HOSTS"] == "nas.local"


def test_cli_skips_dotenv_when_disabled(dirs: tuple[Path, Path]) -> None:
    from typer.testing import CliRunner

    from shortlist.cli import app

    project, _ = dirs
    (project / ".env").write_text("SLT_A_API_KEY=from-project\n")
    CliRunner().invoke(app, ["profile", "list"])  # conftest sets SHORTLIST_NO_DOTENV=1
    assert "SLT_A_API_KEY" not in os.environ


def test_cli_loads_dotenv(dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from shortlist.cli import app

    project, _ = dirs
    monkeypatch.delenv("SHORTLIST_NO_DOTENV")
    (project / ".env").write_text("SLT_A_API_KEY=from-project\n")
    CliRunner().invoke(app, ["profile", "list"])
    assert os.environ.get("SLT_A_API_KEY") == "from-project"
