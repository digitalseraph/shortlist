"""Load Shortlist's environment variables from `.env` files.

Order (first one to set a variable wins):
1. The real environment (your shell, systemd, etc.).
2. `.env` in the current directory, for running from the repo.
3. `.env` in the Shortlist config dir (e.g. ~/.config/shortlist/.env).

Only Shortlist's own variables are taken from these files (see ALLOWED,
CONFIG_DIR_ONLY and `.env.example`). Anything else, such as ANTHROPIC_BASE_URL,
proxy or HF_* settings, is ignored with a warning: a `.env` in some other
project you run `shortlist` from must not be able to send your API key
elsewhere. Path overrides (SHORTLIST_CONFIG_HOME / SHORTLIST_DATA_HOME) stay
shell-only, and SHORTLIST_ALLOWED_HOSTS is read only from the config dir's
`.env`, for the same reason.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import dotenv_values

from shortlist import paths

logger = logging.getLogger(__name__)

ALLOWED = frozenset(
    {
        "ANTHROPIC_API_KEY",
        "USAJOBS_API_KEY",
        "USAJOBS_EMAIL",
        "ADZUNA_APP_ID",
        "ADZUNA_APP_KEY",
        "JOOBLE_API_KEY",
        "SHORTLIST_PROFILE",
        "SHORTLIST_EMBED_DEVICE",
    }
)


# Security settings: trusted only from the shell or the config dir's .env, never
# from a .env in whatever folder shortlist happens to run in.
CONFIG_DIR_ONLY = frozenset({"SHORTLIST_ALLOWED_HOSTS"})


def _allowed(name: str, *, trusted: bool) -> bool:
    if name in CONFIG_DIR_ONLY:
        return trusted
    # *_API_KEY also covers a custom anthropic.key_env_var name in config.yaml.
    return name in ALLOWED or name.endswith("_API_KEY")


def load_env_files() -> list[Path]:
    """Apply allowed variables from the `.env` files that exist; return their paths."""
    loaded: list[Path] = []
    for path, trusted in ((Path.cwd() / ".env", False), (paths.config_dir() / ".env", True)):
        if not path.is_file():
            continue
        loaded.append(path)
        for name, value in dotenv_values(path).items():
            if not _allowed(name, trusted=trusted):
                logger.warning("ignoring %s from %s: not a Shortlist variable", name, path)
            elif value is not None and name not in os.environ:
                os.environ[name] = value
    return loaded
