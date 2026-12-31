"""The local development containers keep real keys out and use the project's Python."""

import re
from pathlib import Path

import yaml

from shortlist import envfile

ROOT = Path(__file__).resolve().parents[2]
OPTIONAL = {"SHORTLIST_PROFILE", "SHORTLIST_EMBED_DEVICE"}  # no keys


def test_compose_leaves_every_key_empty() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    settings = compose["services"]["web"]["environment"]

    assert settings["SHORTLIST_NO_DOTENV"] == "1"
    for name in envfile.ALLOWED - OPTIONAL:
        assert settings.get(name) == "", f"set {name} to an empty value in compose.yaml"


def test_the_app_is_open_to_this_computer_only() -> None:
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())

    for port in compose["services"]["web"]["ports"]:  # there is no login in the container
        assert port.startswith("127.0.0.1:")


def test_image_has_the_python_of_the_project() -> None:
    wanted = (ROOT / ".python-version").read_text().strip()
    images = re.findall(r"library/python:([\d.]+)-", (ROOT / "docker/dev.Dockerfile").read_text())

    assert images == [wanted]
