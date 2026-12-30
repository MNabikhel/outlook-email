"""A database that is empty, gone or damaged with no copy in order: never silently begun again. And one that is emptied
or removed while CloseDesk runs is said to be so, not taken for a fault of CloseDesk's own."""

from __future__ import annotations

import shutil
import sqlite3

import pytest
from fastapi.testclient import TestClient

from controller_inbox import backups, cli, doctor, folder_mail
from controller_inbox.store import Store
from controller_inbox.web import create_app
from helpers import PAGE
from test_backups import damage, desk, person, window  # noqa: F401 (fixtures)
from test_database_gone_or_damaged import damage_mail, drop, empty, missing, noted, opened  # noqa: F401 (fixtures)

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)


@pytest.fixture
def hollow(desk, mail, store):  # noqa: F811
    """A CloseDesk that has been used, whose only copy is cut short."""
    copy = backups.daily(store, desk)
    copy.write_bytes(copy.read_bytes()[: copy.stat().st_size // 2])
    return copy


def aside(settings) -> list:
    return sorted(settings.data_dir.glob("closedesk-damaged-*.db"))


@pytest.mark.parametrize("ruin", [empty, missing])
def test_with_only_a_damaged_copy_nothing_is_begun_without_a_yes(desk, hollow, monkeypatch, capsys, opened, ruin):  # noqa: F811
    ruin(desk)
    for command in (["run"], ["overnight"], ["doctor"]):
        assert cli.main(command) == 1
    asked = person(monkeypatch, "")
    assert cli.main(["run"]) == 1 and cli.main(["run"]) == 1
    assert not opened and len(asked) == 2 and "empty board" in asked[0]
    assert not desk.db_path.exists() or desk.db_path.stat().st_size == 0
    assert hollow.is_file()
    assert "that is in order" in capsys.readouterr().out


def test_a_yes_begins_again_and_keeps_the_empty_file(desk, hollow, monkeypatch, opened):  # noqa: F811
    empty(desk)
    person(monkeypatch, "y")
    assert cli.main(["run"]) == 0 and opened[0].counts()["emails"] == 0
    assert len(aside(desk)) == 1 and hollow.is_file()


def test_a_damaged_database_with_no_copy_in_order_can_be_set_aside(desk, hollow, monkeypatch, opened):  # noqa: F811
    damage(desk.db_path)
    ruined = desk.db_path.read_bytes()
    person(monkeypatch, "y")
    assert cli.main(["run"]) == 0 and opened
    [kept] = aside(desk)
    assert kept.read_bytes() == ruined


def test_an_emptied_database_with_mail_already_read_is_not_begun_again(desk, mail, store, opened):  # noqa: F811
    drop(desk, "a.eml", "Read before")
    folder_mail.ingest_folder(store, desk)
    empty(desk)
    assert not backups.copies(desk)
    assert cli.main(["run"]) == 1 and not opened


def test_the_changes_beside_an_emptied_database_are_not_thrown_away(desk, hollow):  # noqa: F811
    empty(desk)
    wal = desk.db_path.with_name(desk.db_path.name + "-wal")
    wal.write_bytes(b"changes" * 100)
    doctor.checks(port=False)
    assert wal.read_bytes() == b"changes" * 100


def test_an_empty_file_left_by_a_first_start_is_no_damage(desk, opened):  # noqa: F811
    # What is in it, not the folder itself: Windows keeps the folder this runs in open.
    for path in desk.data_dir.iterdir():
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    shutil.rmtree(desk.inbox_dir, ignore_errors=True)
    desk.ensure_data_dir()
    desk.db_path.write_bytes(b"")
    assert cli.main(["run"]) == 0 and opened


def test_the_window_says_what_to_do_rather_than_open_an_empty_board(window, desk, hollow):  # noqa: F811
    empty(desk)
    assert window.open() is None
    assert window.launched == 0 and "empty board" in window.told[0]


@pytest.mark.parametrize("ruin", [empty, missing])
def test_emptied_or_removed_while_open_is_said_so(desk, mail, store, ruin):  # noqa: F811
    client = TestClient(create_app(desk, Store(desk.db_path)), base_url="http://127.0.0.1", raise_server_exceptions=False)
    ruin(desk)
    api = client.get("/api/mail", headers=PAGE)
    assert api.status_code == 503 and "database" in api.json()["detail"] and "CloseDesk itself" not in api.json()["detail"]
    with pytest.raises(sqlite3.DatabaseError):
        store.counts()
    assert not desk.db_path.exists() or desk.db_path.stat().st_size == 0


def test_a_locked_database_is_not_called_damaged(desk, hollow, monkeypatch):  # noqa: F811
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda path, *a, **k: real(path, *a, **{**k, "timeout": 0.1}))
    monkeypatch.setattr("controller_inbox.store.BUSY_TIMEOUT_SECONDS", 0.1)
    holder = sqlite3.connect(desk.db_path)
    holder.execute("PRAGMA locking_mode=EXCLUSIVE")
    holder.execute("BEGIN EXCLUSIVE")
    holder.execute("UPDATE emails SET subject = subject")
    try:
        check = doctor._database(desk)
    finally:
        holder.close()
    assert "damaged" not in check.text and not check.start_over and check.copy is None


def test_damage_a_start_would_not_read_is_found_and_asked_about(desk, mail, store, monkeypatch, opened):  # noqa: F811
    backups.daily(store, desk)
    damage_mail(desk)
    assert not noted(desk)
    asked = person(monkeypatch, "y")
    assert cli.main(["run"]) == 0 and len(asked) == 1 and "Put the copy back" in asked[0]
    assert opened[0].counts()["emails"] > 0 and len(aside(desk)) == 1


def test_a_large_database_is_looked_over_only_when_damage_was_noted(desk, mail, store, monkeypatch):  # noqa: F811
    damage_mail(desk)
    monkeypatch.setattr(backups, "LOOK_AT_START", 10)
    backups.look_at_start(desk)
    backups._leave_note(desk)
    with pytest.raises(sqlite3.DatabaseError):
        backups.look_at_start(desk)
