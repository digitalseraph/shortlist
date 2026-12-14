"""Whether a posting is remote comes from what the posting says."""

from __future__ import annotations

import pytest

from shortlist.sources._remote import says_remote


@pytest.mark.parametrize(
    ("title", "location", "description", "expected"),
    [
        ("Instructional Designer II - REMOTE", "Penbrook, PA", "", True),
        ("French Interpreter", "Remote", "", True),
        ("Customer Support", "United States", "This is a work from home role.", True),
        ("Analyst", "Atlanta, GA", "Telecommuting allowed two days a week.", True),
        ("Paraprofessional", "Los Angeles, CA", "Support students in class.", False),
        ("Teacher", "Austin, TX", "This is not a remote position.", False),
        ("Nurse", "Albany, NY", "Non-remote, on site only.", False),
        ("Remote Sensing Analyst", "Denver, CO", "", True),  # wording wins; filter decides fit
    ],
)
def test_says_remote(title: str, location: str, description: str, expected: bool) -> None:
    assert says_remote(title, location, description) is expected
