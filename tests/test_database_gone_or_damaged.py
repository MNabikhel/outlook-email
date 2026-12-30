"""The database is damaged, empty or not there: no mail is lost over it, it is said in words, and a copy that holds mail
is offered and kept. And files read again for a new version: nothing already read gets worse, and new mail goes first."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller_inbox import backups, cli, doctor, folder_mail, overnight, services
from controller_inbox.documents import READER_VERSION
from controller_inbox.folder_mail import READER_KEY, ingest_folder, reread_attachments
from controller_inbox.store import Store
from controller_inbox.web import create_app
from helpers import PAGE
from test_backups import damage, day, desk, names, person, window  # noqa: F401 (fixtures)

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)

LAUNCHER = "open it with CloseDesk."


def drop(settings, name: str, subject: str, body: str = "Notes.") -> None:
    settings.ensure_data_dir()
    (settings.inbox_incoming / name).write_text(
        f"Subject: {subject}\nFrom: Dana <dana@corp.example>\nDate: Tue, 22 Sep 2026 09:00:00 -0400\nMessage-ID: <{name}@corp.example>\n\n{body}\n")


def damage_mail(settings, table: str = "emails") -> None:
    """A page in the middle of the mail: SQLite opens the database, and says so once that page is read."""
    with closing(sqlite3.connect(settings.db_path)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = ?", (table,)).fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    with open(settings.db_path, "r+b") as handle:
        handle.seek((page - 1) * size)
        handle.write(b"\xff" * size)


def noted(settings) -> bool:
    return (backups.folder(settings) / "database-damaged.txt").is_file()


def subjects(store) -> set[str]:
    return {email.subject for email in store.list_emails(limit=200)}


# Damaged while CloseDesk is used -------------------------------------------------------------------------------


@pytest.mark.parametrize("table", ["emails", "idx_emails_received"])
def test_mail_dropped_in_beside_a_damaged_database_waits_and_is_read_after_the_copy_is_put_back(desk, mail, store, table):  # noqa: F811
    copy = backups.daily(store, desk)
    damage_mail(desk, table)
    for number in range(3):
        drop(desk, f"new{number}.eml", f"New mail {number}")
    report: dict = {}
    try:
        ingest_folder(Store(desk.db_path), desk, report=report)
    except sqlite3.DatabaseError:
        pytest.fail("the run goes on to say what is wrong")
    assert len(list(desk.inbox_incoming.glob("*.eml"))) == 3 and not list(desk.inbox_failed.glob("*"))
    assert "is damaged" in report["left"] and noted(desk)
    backups.put_back(desk, copy)
    back = Store(desk.db_path)
    ingest_folder(back, desk)
    assert {"New mail 0", "New mail 1", "New mail 2"} <= subjects(back)


def test_a_damaged_database_is_said_on_the_pages_and_the_next_start_offers_the_copy(desk, mail, store):  # noqa: F811
    copy = backups.daily(store, desk)
    damage_mail(desk)
    client = TestClient(create_app(desk, Store(desk.db_path)), base_url="http://127.0.0.1", raise_server_exceptions=False)
    api = client.get("/api/mail", headers=PAGE)
    assert api.status_code == 503 and "is damaged" in api.json()["detail"] and LAUNCHER in api.json()["detail"]
    page = client.get("/inbox", headers={"accept": "text/html"})
    assert page.status_code == 503 and "is damaged" in page.text and "Internal Server Error" not in page.text
    assert noted(desk)
    # An address that isn't there has a page of its own, with the menu, whose counts are in the database too.
    page = client.get("/email/gone", headers={"accept": "text/html"})
    assert page.status_code == 503 and "is damaged" in page.text and "mail is safe" not in page.text
    # Else a start beside it took it for another program, and put the copy back under it.
    assert client.get("/health").json()["app"] == "closedesk"
    with pytest.raises(sqlite3.DatabaseError):
        cli._open_database(look=True)
    assert doctor._database(desk).copy == copy


def test_a_run_that_meets_the_damage_leaves_the_note_too(desk, mail, store):  # noqa: F811
    damage_mail(desk)
    with pytest.raises(sqlite3.DatabaseError):
        with overnight.run_lock(desk):
            Store(desk.db_path).list_emails(limit=50)
    assert noted(desk)


def test_the_scheduled_run_says_the_database_is_damaged(desk, store, monkeypatch, capsys):  # noqa: F811
    exc = sqlite3.DatabaseError("database disk image is malformed")
    exc.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
    monkeypatch.setattr(overnight, "run_overnight", lambda *a, **k: (_ for _ in ()).throw(exc))
    assert cli.main(["overnight"]) == 1
    assert "database is damaged" in capsys.readouterr().out


# Empty, or not there -------------------------------------------------------------------------------------------


def empty(settings) -> None:
    settings.db_path.write_bytes(b"")
    without_sidefiles(settings)


def without_sidefiles(settings) -> None:
    for suffix in ("-wal", "-shm"):
        settings.db_path.with_name(settings.db_path.name + suffix).unlink(missing_ok=True)


def missing(settings) -> None:
    settings.db_path.unlink()
    without_sidefiles(settings)


@pytest.fixture
def opened(monkeypatch):
    """``run`` up to where it would read mail: the store it opened."""
    stores = []
    monkeypatch.setattr(cli, "_run", lambda settings, store, args: stores.append(store) or 0)
    return stores


@pytest.mark.parametrize("ruin", [empty, missing])
def test_a_yes_puts_the_copy_back_in_place_of_an_empty_or_missing_database(desk, mail, store, monkeypatch, capsys, opened, ruin):  # noqa: F811
    before = subjects(store)
    backups.daily(store, desk)
    ruin(desk)
    asked = person(monkeypatch, "y")
    assert cli.main(["run"]) == 0
    out = capsys.readouterr().out
    assert len(asked) == 1 and "starts with an empty board" in asked[0]
    assert "there is no mail in CloseDesk" in out and "is damaged" not in out and "damaged database" not in out
    assert subjects(opened[0]) == before


@pytest.mark.parametrize("ruin", [empty, missing])
def test_enter_starts_with_an_empty_board_and_isnt_asked_again(desk, mail, store, monkeypatch, opened, ruin):  # noqa: F811
    copy = backups.daily(store, desk)
    ruin(desk)
    asked = person(monkeypatch, "")
    assert cli.main(["run"]) == 0
    assert opened[0].counts()["emails"] == 0 and copy.is_file()
    assert cli.main(["run"]) == 0 and len(asked) == 1


@pytest.mark.parametrize("answer", ["yy", "ye", "ja", "what?"])
def test_a_slip_of_the_keys_begins_no_empty_board(desk, mail, store, monkeypatch, capsys, opened, answer):  # noqa: F811
    backups.daily(store, desk)
    missing(desk)
    person(monkeypatch, answer)
    assert cli.main(["run"]) == 1
    assert not opened and not desk.db_path.exists() and "Nothing was changed" in capsys.readouterr().out


@pytest.mark.parametrize("how", ["put_back", "start_over"])
def test_stopped_at_any_step_the_database_is_never_missing(desk, mail, store, monkeypatch, how):  # noqa: F811
    """The window closed or the power off between two steps: the next start must find a database, old or new, not
    none (which asks again, and there Enter begins an empty board)."""
    copy = backups.daily(store, desk)
    old = desk.db_path.read_bytes()
    seen = []

    def watched(real):
        def step(*args, **kwargs):
            seen.append(desk.db_path.is_file())
            done = real(*args, **kwargs)
            seen.append(desk.db_path.is_file())
            return done

        return step

    for owner, name in ((os, "replace"), (os, "link"), (Path, "rename"), (Path, "unlink")):
        monkeypatch.setattr(owner, name, watched(getattr(owner, name)))
    aside = backups.put_back(desk, copy) if how == "put_back" else backups.start_over(desk)
    assert seen and all(seen)
    assert aside.read_bytes() == old


def test_where_files_cant_have_two_names_the_old_database_is_copied_aside(desk, mail, store, monkeypatch):  # noqa: F811
    copy = backups.daily(store, desk)
    old = desk.db_path.read_bytes()

    def cant(*_):
        raise OSError("not supported")

    monkeypatch.setattr(os, "link", cant)
    assert backups.put_back(desk, copy).read_bytes() == old


@pytest.mark.parametrize("ruin", [empty, missing])
def test_without_an_answer_no_new_database_is_begun(desk, mail, store, capsys, opened, ruin):  # noqa: F811
    backups.daily(store, desk)
    ruin(desk)
    for command in (["run"], ["overnight"], ["doctor"]):
        assert cli.main(command) == 1
    assert not opened and "To do it yourself" in capsys.readouterr().out
    doctor.checks(port=False)
    with pytest.raises(backups.Gone):
        backups.opens(desk)


def test_the_window_hands_an_empty_database_to_the_launcher(window, desk, mail, store):  # noqa: F811
    backups.daily(store, desk)
    empty(desk)
    assert window.open() is None
    assert window.launched == 1 and "start with an empty board" in window.told[0]


def test_a_first_start_asks_nothing(desk, opened):  # noqa: F811
    missing(desk) if desk.db_path.exists() else None
    assert cli.main(["run"]) == 0 and opened


def test_a_copy_from_before_most_of_the_mail_was_gone_is_kept(desk, mail, store, day):  # noqa: F811
    for number in range(5):
        drop(desk, f"more{number}.eml", f"Before {number}")
    ingest_folder(store, desk)
    for _ in range(9):
        last = backups.daily(store, desk)
        day.on += timedelta(days=1)
    empty(desk)
    begun = Store(desk.db_path)
    drop(desk, "one.eml", "The first after")
    ingest_folder(begun, desk)
    for _ in range(12):
        backups.daily(begun, desk)
        day.on += timedelta(days=1)
    assert last.name in names(desk) and len(names(desk)) == backups.KEEP + 1
    assert last in backups.copies(desk)
    shutil.copyfile(last, desk.db_path)  # as much mail as before again: it goes like the others
    backups.daily(Store(desk.db_path), desk)
    assert last.name not in names(desk) and len(names(desk)) == backups.KEEP


def test_an_empty_copy_is_never_the_one_offered(desk, mail, store, day):  # noqa: F811
    good = backups.daily(store, desk)
    day.on += timedelta(days=1)
    hollow = backups.daily(store, desk)
    hollow.write_bytes(b"")
    assert backups.newest_good(desk) == good
    damage(desk.db_path)
    ruined = desk.db_path.read_bytes()
    with pytest.raises(sqlite3.DatabaseError):
        backups.put_back(desk, hollow)
    assert desk.db_path.read_bytes() == ruined


# What came in after the copy -----------------------------------------------------------------------------------


def test_a_dropped_message_keeps_its_files_when_the_days_folder_is_dropped_in_again(settings, store):
    drop(settings, "side.eml", "With a file beside it")
    (settings.inbox_attachments / "side").mkdir(parents=True)
    (settings.inbox_attachments / "side" / "INV-9.txt").write_text("Invoice INV-9, $75.00 due")
    (settings.inbox_incoming / "side.csv").write_text("a,b\n1,2\n")
    ingest_folder(store, settings)
    [folder] = [path for path in settings.inbox_processed.iterdir() if path.is_dir()]
    assert sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()) == ["side.eml", "side/INV-9.txt", "side/side.csv"]
    missing(settings)
    shutil.copytree(folder, settings.inbox_incoming / folder.name)
    back = Store(settings.db_path)
    ingest_folder(back, settings)
    [email] = back.list_emails(limit=10)
    assert sorted(att.filename for att in back.get_email(email.id).attachments) == ["INV-9.txt", "side.csv"]


def test_putting_back_says_where_everything_since_is():
    for place in ("inbox/processed/outlook", "inbox/processed, by day", "inbox/failed", "inbox/incoming"):
        assert place in backups.SINCE


# Files read again for a new version ----------------------------------------------------------------------------


def texts(store) -> dict[str, str]:
    return {row[0]: row[4] for row in store.attachment_files()}


def test_a_file_that_cant_be_read_now_keeps_its_text_and_is_tried_on_another_day(store, settings, mail, monkeypatch, as_of_now):
    before = texts(store)
    real = folder_mail.attachment_text
    monkeypatch.setattr(folder_mail, "attachment_text", lambda *a: "[extraction error: out of memory]")
    store.set_state(READER_KEY, "1")
    assert reread_attachments(store, settings, now=as_of_now) == 0
    assert texts(store) == before and store.get_state(READER_KEY) == READER_VERSION
    asked = []
    monkeypatch.setattr(folder_mail, "attachment_text", lambda *a: asked.append(a[0]) or real(*a))
    reread_attachments(store, settings, now=as_of_now)
    assert not asked, "not again the same day"
    reread_attachments(store, settings, now=as_of_now + timedelta(days=1))
    assert asked
    asked.clear()
    reread_attachments(store, settings, now=as_of_now + timedelta(days=2))
    assert not asked, "read, so done with"


def test_a_file_that_never_reads_is_given_up_on(store, settings, mail, monkeypatch, as_of_now):
    tried = []
    monkeypatch.setattr(folder_mail, "attachment_text", lambda *a: tried.append(a[0]) or "[extraction error: no]")
    store.set_state(READER_KEY, "1")
    for days in range(12):
        reread_attachments(store, settings, now=as_of_now + timedelta(days=days))
    assert tried and len(tried) == 5 * len(set(tried)) and not store.get_state(folder_mail.REREAD_LATER_KEY)


class Closed(BaseException):
    pass


@pytest.mark.parametrize("how", ["closed", "stopped"])
def test_reading_again_goes_on_from_where_it_was(store, settings, mail, as_of_now, how):
    store.set_state(READER_KEY, "1")
    everything = []
    seen: list[str] = []

    def closing_at_three(index, total, name):
        everything.append(total)
        if how == "closed" and index == 3:
            raise Closed
        seen.append(name)

    try:
        reread_attachments(store, settings, now=as_of_now, on_progress=closing_at_three, should_stop=lambda: how == "stopped" and len(seen) == 2)
    except Closed:
        pass
    assert len(seen) == 2 < everything[0] and store.get_state(READER_KEY) == "1"
    reread_attachments(store, settings, now=as_of_now, on_progress=lambda i, n, name: seen.append(name))
    assert len(seen) == everything[0], "each file once"
    assert store.get_state(READER_KEY) == READER_VERSION


def test_new_mail_is_on_the_board_before_old_files_are_read_again(store, settings, mail, as_of_now):
    store.set_state(READER_KEY, "1")
    drop(settings, "new.eml", "New this morning")
    (settings.inbox_attachments / "new").mkdir(parents=True, exist_ok=True)
    (settings.inbox_attachments / "new" / "new.csv").write_text("a,b\n1,2\n")
    there, names_read = [], []

    def progress(stage, index, total, name):
        if stage == "rereading":
            there.append("New this morning" in subjects(store))
            names_read.append(name)

    overnight.run_overnight(store, settings, now=as_of_now, sync_graph=False, sync_outlook=False, on_progress=progress)
    assert there and all(there) and "new.csv" not in names_read, "read once already, with this version"


def test_stop_is_offered_while_files_are_read_again(client, settings, store):
    from controller_inbox.web import ProcessJob

    job = ProcessJob()
    job.state, job.stage = "running", "rereading"
    assert job.snapshot()["can_stop"] and services.stop_processing(job) == "stopping-files"
    assert not job.snapshot()["can_stop"] and job.stopping


def test_a_list_kept_by_another_version_is_made_again(store, settings, mail, as_of_now):
    store.set_state(READER_KEY, "1")
    store.set_state(folder_mail.REREAD_LIST_KEY, json.dumps({"version": "0", "ids": ["gone"]}))
    seen = []
    reread_attachments(store, settings, now=as_of_now, on_progress=lambda i, n, name: seen.append(name))
    assert seen and "" not in seen
