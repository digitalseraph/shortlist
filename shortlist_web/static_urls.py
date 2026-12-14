"""Versioned static URLs, so a browser never keeps a stale stylesheet or script.

Each file's URL carries a short hash of its bytes, worked out once at start.
A changed file gets a new URL, which the browser has never cached.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

_HASH_CHARS = 10


def versions(static_dir: Path) -> dict[str, str]:
    """A short content hash for every file under `static_dir`, keyed by its relative path."""
    return {
        path.relative_to(static_dir).as_posix(): _short_hash(path)
        for path in sorted(static_dir.rglob("*"))
        if path.is_file()
    }


def _short_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:_HASH_CHARS]


def url(name: str, known: dict[str, str]) -> str:
    """`/static/<name>?v=<hash>`, or the bare URL for a file that wasn't there at start."""
    version = known.get(name)
    return f"/static/{name}?v={version}" if version else f"/static/{name}"
