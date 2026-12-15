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
        ("Analyst", "Atlanta, GA", "Telecommuting allowed two days a week.", False),
        ("Aide", "Dayton, OH", "Exposure may range from <b>remote </b>to frequent.", False),
        ("Aide", "Elmira, NY", "Onsite position - no <b>remote </b>opportunities.", False),
        ("Aide", "Los Angeles, CA", "Speaking via <b>remote </b>video teleconferencing.", False),
        ("Aide", "United States", "We are a <b>remote </b>first organization.", True),
        ("Designer", "Atlanta, GA", "This is a fully remote position.", True),
        ("Designer", "Atlanta, GA", "100% remote, US only.", True),
        ("Paraprofessional", "Los Angeles, CA", "Support students in class.", False),
        ("Teacher", "Austin, TX", "This is not a remote position.", False),
        ("Nurse", "Albany, NY", "Non-remote, on site only.", False),
        ("Remote Sensing Analyst", "Denver, CO", "", True),  # wording wins; filter decides fit
        # Employers' own words for remote, trusted only in the location.
        ("Senior SRE", "Home based - Americas", "", True),
        ("Senior Software Engineer", "Distributed", "", True),
        ("Engineer", "Anywhere", "", True),
        ("Distributed Systems Engineer", "Austin, TX", "", False),
    ],
)
def test_says_remote(title: str, location: str, description: str, expected: bool) -> None:
    assert says_remote(title, location, description) is expected
