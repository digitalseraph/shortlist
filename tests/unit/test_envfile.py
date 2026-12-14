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
    for name in ("SL_TEST_A", "SL_TEST_B", "SL_TEST_C"):
        monkeypatch.setenv(name, "")  # records the original so undo removes what dotenv sets
        monkeypatch.delenv(name)
    return project, config


def test_loads_project_then_config_env(dirs: tuple[Path, Path]) -> None:
    project, config = dirs
    (project / ".env").write_text("SL_TEST_A=from-project\n")
    (config / ".env").write_text("SL_TEST_A=from-config\nSL_TEST_B=config-only\n")

    loaded = load_env_files()

    assert os.environ["SL_TEST_A"] == "from-project"
    assert os.environ["SL_TEST_B"] == "config-only"
    assert loaded == [project / ".env", config / ".env"]


def test_real_environment_wins(dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    project, _ = dirs
    monkeypatch.setenv("SL_TEST_C", "from-shell")
    (project / ".env").write_text("SL_TEST_C=from-file\n")

    load_env_files()

    assert os.environ["SL_TEST_C"] == "from-shell"


def test_no_files_is_fine(dirs: tuple[Path, Path]) -> None:
    assert load_env_files() == []


def test_project_env_can_point_at_another_config_dir(
    tmp_path: Path, dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, _ = dirs
    other = tmp_path / "other-config"
    other.mkdir()
    monkeypatch.delenv("SHORTLIST_CONFIG_HOME")
    (project / ".env").write_text(f"SHORTLIST_CONFIG_HOME={other}\n")
    (other / ".env").write_text("SL_TEST_B=from-other\n")

    load_env_files()

    assert os.environ["SL_TEST_B"] == "from-other"


def test_cli_skips_dotenv_when_disabled(dirs: tuple[Path, Path]) -> None:
    from typer.testing import CliRunner

    from shortlist.cli import app

    project, _ = dirs
    (project / ".env").write_text("SL_TEST_A=from-project\n")
    CliRunner().invoke(app, ["profile", "list"])  # conftest sets SHORTLIST_NO_DOTENV=1
    assert "SL_TEST_A" not in os.environ


def test_cli_loads_dotenv(dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from shortlist.cli import app

    project, _ = dirs
    monkeypatch.delenv("SHORTLIST_NO_DOTENV")
    (project / ".env").write_text("SL_TEST_A=from-project\n")
    CliRunner().invoke(app, ["profile", "list"])
    assert os.environ.get("SL_TEST_A") == "from-project"
