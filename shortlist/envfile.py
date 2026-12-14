"""Load environment variables from `.env` files.

Order (first one to set a variable wins):
1. The real environment (your shell, systemd, etc.).
2. `.env` in the current directory, for running from the repo.
3. `.env` in the Shortlist config dir (e.g. ~/.config/shortlist/.env), for
   running from anywhere.

The config dir is resolved after step 2, so a project `.env` may set
SHORTLIST_CONFIG_HOME. See `.env.example` for the variables Shortlist reads.
"""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv

from shortlist import paths


def load_env_files() -> list[Path]:
    """Load the `.env` files that exist and return their paths, in load order."""
    loaded: list[Path] = []

    def load(path: Path) -> None:
        if path.is_file():
            load_dotenv(path, override=False)
            loaded.append(path)

    load(Path.cwd() / ".env")
    load(paths.config_dir() / ".env")  # resolved now, after the project file
    return loaded
