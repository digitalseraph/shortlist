"""Logins: password hashing, adding, changing and removing accounts."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest

from shortlist import accounts

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def _config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SHORTLIST_CONFIG_HOME", str(tmp_path))


def test_no_file_means_no_logins_required() -> None:
    assert accounts.load() == []
    assert not accounts.logins_required()


def test_password_hash_verifies_only_the_same_password() -> None:
    stored = accounts.hash_password(PASSWORD)
    assert PASSWORD not in stored
    assert accounts.verify_password(PASSWORD, stored)
    assert not accounts.verify_password("wrong password!", stored)


def test_same_password_hashes_differently_each_time() -> None:
    assert accounts.hash_password(PASSWORD) != accounts.hash_password(PASSWORD)


def test_a_malformed_hash_never_verifies() -> None:
    assert not accounts.verify_password(PASSWORD, "not-a-hash")


def test_add_then_authenticate() -> None:
    accounts.add("Katherine", PASSWORD, admin=False, profile="katherine")
    assert accounts.logins_required()
    account = accounts.authenticate("katherine", PASSWORD)
    assert account is not None
    assert account.profile == "katherine" and not account.admin
    assert accounts.authenticate("katherine", "wrong password!") is None
    assert accounts.authenticate("nobody", PASSWORD) is None


def test_accounts_file_is_private() -> None:
    accounts.add("david", PASSWORD, admin=True, profile=None)
    mode = stat.S_IMODE(accounts.accounts_path().stat().st_mode)
    assert mode == 0o600


def test_admin_has_no_profile_and_sees_everyone() -> None:
    admin = accounts.add("david", PASSWORD, admin=True, profile="david")
    assert admin.profile is None
    assert admin.can_see("anyone")


def test_person_sees_only_their_profile() -> None:
    person = accounts.add("sam", PASSWORD, admin=False, profile="samantha")
    assert person.can_see("samantha")
    assert not person.can_see("katherine")


@pytest.mark.parametrize(
    ("username", "password", "admin", "profile", "message"),
    [
        ("Bad Name", PASSWORD, True, None, "lowercase"),
        ("sam", "short", True, None, "at least"),
        ("sam", PASSWORD, False, None, "Pick the person"),
    ],
)
def test_add_rejects_bad_input(
    username: str, password: str, admin: bool, profile: str | None, message: str
) -> None:
    with pytest.raises(accounts.AccountError, match=message):
        accounts.add(username, password, admin=admin, profile=profile)


def test_usernames_are_unique() -> None:
    accounts.add("sam", PASSWORD, admin=True, profile=None)
    with pytest.raises(accounts.AccountError, match="already"):
        accounts.add("SAM", PASSWORD, admin=True, profile=None)


def test_new_password_gets_a_new_session_id() -> None:
    before = accounts.add("sam", PASSWORD, admin=True, profile=None)
    after = accounts.set_password("sam", "a whole new password")
    assert after.session_id and after.session_id != before.session_id
    assert accounts.authenticate("sam", "a whole new password") is not None
    assert accounts.authenticate("sam", PASSWORD) is None


def test_the_last_admin_cannot_be_removed_while_others_remain() -> None:
    accounts.add("david", PASSWORD, admin=True, profile=None)
    accounts.add("sam", PASSWORD, admin=False, profile="samantha")
    with pytest.raises(accounts.AccountError, match="admin"):
        accounts.remove("david")
    accounts.remove("sam")
    with pytest.raises(accounts.AccountError, match="admin"):
        accounts.remove("david")  # removing it would switch logins off
    assert accounts.logins_required()


def test_a_name_added_again_gets_a_fresh_session_id() -> None:
    first = accounts.add("david", PASSWORD, admin=True, profile=None)
    accounts.add("sam", PASSWORD, admin=True, profile=None)
    accounts.remove("david")
    again = accounts.add("david", PASSWORD, admin=True, profile=None)
    assert again.session_id != first.session_id


def test_deleting_a_profile_drops_its_logins() -> None:
    accounts.add("david", PASSWORD, admin=True, profile=None)
    accounts.add("sam", PASSWORD, admin=False, profile="samantha")
    accounts.remove_for_profile("samantha")
    assert [a.username for a in accounts.load()] == ["david"]
