"""Static asset URLs carry a content hash, so browsers fetch changed files."""

from __future__ import annotations

from pathlib import Path

from shortlist_web import static_urls


def test_url_carries_a_version_that_changes_with_the_content(tmp_path: Path) -> None:
    css = tmp_path / "style.css"
    css.write_text("body { color: black; }")
    before = static_urls.url("style.css", static_urls.versions(tmp_path))

    css.write_text("body { color: navy; }")
    after = static_urls.url("style.css", static_urls.versions(tmp_path))

    assert before.startswith("/static/style.css?v=")
    assert after.startswith("/static/style.css?v=")
    assert before != after


def test_nested_files_are_keyed_by_their_relative_path(tmp_path: Path) -> None:
    (tmp_path / "fonts").mkdir()
    (tmp_path / "fonts" / "a.woff2").write_bytes(b"font")
    assert "fonts/a.woff2" in static_urls.versions(tmp_path)


def test_unknown_file_gets_a_bare_url() -> None:
    assert static_urls.url("missing.js", {}) == "/static/missing.js"
