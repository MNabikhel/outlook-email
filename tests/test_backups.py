"""Copies of the database (backups.py): one a day by itself, a zip on request, and a damaged database put back."""

from __future__ import annotations

import io
import os
import socket
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import app_window, backups, cli, doctor, outlook_sync
from controller_inbox.overnight import outlook_run, run_lock, run_overnight
from controller_inbox.store import Store
from controller_inbox.web import create_app
from helpers import PAGE

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)

DAY = datetime(2026, 9, 22, 8, 30)


@pytest.fixture
def day(monkeypatch, settings):
    """The day the copies are made on: ``day.on = ...`` for another one."""
    clock = SimpleNamespace(on=DAY.replace(tzinfo=settings.tz))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.on.astimezone(tz) if tz else clock.on.replace(tzinfo=None)

    monkeypatch.setattr(backups, "datetime", Clock)
    return clock


def names(settings) -> list[str]:
    folder = backups.folder(settings)
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


def subjects(database: Path) -> set[str]:
    with closing(sqlite3.connect(database)) as conn:
        return {row[0] for row in conn.execute("SELECT subject FROM emails")}


def damage(database: Path) -> None:
    """Nothing SQLite can open."""
    database.write_bytes(b"this is not a database at all" * 500)


def damage_in_part(database: Path) -> None:
    """The page the conversations are on: SQLite opens it, and most of CloseDesk would work."""
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        page = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'chat_files'").fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
    with open(database, "r+b") as handle:
        handle.seek((page - 1) * size)
        handle.write(b"\xff" * size)


# One a day, by itself -----------------------------------------------------------------------------------------


def test_one_copy_a_day_is_made_and_the_newest_seven_are_kept(mail, store, settings, day):
    made = backups.daily(store, settings)
    assert made.name == "closedesk-2026-09-22.db" and made.parent == settings.data_dir / "backups"
    assert subjects(made) == set(mail)
    assert backups.daily(store, settings) is None, "today's is there"
    for later in range(1, 10):
        day.on = DAY.replace(tzinfo=settings.tz) + timedelta(days=later)
        assert backups.daily(store, settings)
    assert names(settings) == [f"closedesk-2026-{said}.db" for said in ("09-25", "09-26", "09-27", "09-28", "09-29", "09-30", "10-01")]


def test_only_copies_closedesk_made_are_ever_removed(mail, store, settings, day):
    folder = backups.folder(settings)
    folder.mkdir()
    theirs = [
        "closedesk-2020-01-01.db.bak", "closedesk-2020-01-01 (1).db", "my closedesk-2020-01-01.db", "closedesk-2020-13-45.db",
        "closedesk.db", "Closedesk-2020-01-01.DB.old", "closedesk-backup-mine.zip", "notes.txt", "closedesk-old.db.part",
    ]
    for name in theirs:
        (folder / name).write_bytes(b"theirs")
        os.utime(folder / name, (0, 0))
    (folder / "closedesk-2019-01-01.db").mkdir()  # a folder is never one of them
    for before in range(1, 9):
        (folder / f"closedesk-2020-01-0{before}.db").write_bytes(b"an old copy")
    assert backups.daily(store, settings)
    left = names(settings)
    assert set(theirs) <= set(left) and "closedesk-2019-01-01.db" in left
    assert set(left) - set(theirs) - {"closedesk-2019-01-01.db"} == {
        "closedesk-2026-09-22.db", *(f"closedesk-2020-01-0{n}.db" for n in range(3, 9))}


def test_copies_from_when_the_clock_was_ahead_go_first_and_arent_the_newest(mail, store, settings, day):
    now = day.on
    for n in range(8):
        day.on = now + timedelta(days=365 + n)
        assert backups.daily(store, settings)
    for n in range(4):
        day.on = now + timedelta(days=n)
        assert backups.daily(store, settings)
    right = [f"closedesk-2026-09-{n}.db" for n in (25, 24, 23, 22)]
    assert [path.name for path in backups.copies(settings)][:4] == right
    assert backups.newest_good(settings).name == right[0]
    assert len(names(settings)) == 7


def test_copies_from_when_the_clock_was_wrong_dont_push_out_todays(mail, store, settings, day):
    backups.folder(settings).mkdir()
    for n in range(1, 9):
        (backups.folder(settings) / f"closedesk-2030-01-0{n}.db").write_bytes(b"made with the wrong date")
    made = backups.daily(store, settings)
    assert made.is_file() and len(names(settings)) == 7


def test_a_copy_made_while_closedesk_writes_is_one_moment_of_the_database(mail, store, settings):
    """Two values always written together are never found apart in a copy."""
    stop = threading.Event()

    def write():
        n = 0
        while not stop.is_set():
            n += 1
            with store.connect() as conn:
                conn.execute("INSERT OR REPLACE INTO sync_state (key, value) VALUES ('left', ?)", (str(n),))
                conn.execute("INSERT OR REPLACE INTO sync_state (key, value) VALUES ('right', ?)", (str(n),))

    writer = threading.Thread(target=write)
    writer.start()
    try:
        for n in range(8):
            copy = backups._copy(settings, settings.data_dir / "backups" / f"try-{n}.db")
            with closing(sqlite3.connect(copy)) as conn:
                found = dict(conn.execute("SELECT key, value FROM sync_state WHERE key IN ('left', 'right')").fetchall())
            assert found.get("left") == found.get("right")
            assert names(settings) == [f"try-{i}.db" for i in range(n + 1)], "a copy is one file, with nothing beside it"
    finally:
        stop.set()
        writer.join(30)


def test_a_full_disk_or_a_failed_copy_keeps_the_older_ones_and_stops_nothing(mail, store, settings, day, monkeypatch):
    assert backups.daily(store, settings)
    before = names(settings)
    day.on += timedelta(days=1)
    monkeypatch.setattr(backups.shutil, "disk_usage", lambda path: SimpleNamespace(total=10**12, used=10**12, free=1024 * 1024))
    assert backups.daily(store, settings) is None and names(settings) == before
    assert "the disk is almost full" in backups.describe(store, settings)["problem"]
    monkeypatch.undo()

    # A folder that can't be written, found out in the middle of the copy.
    backups._failed_at.clear()
    monkeypatch.setattr(backups, "datetime", SimpleNamespace(now=lambda tz=None: day.on, fromtimestamp=datetime.fromtimestamp))

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backups.os, "replace", full)
    assert backups.daily(store, settings) is None and names(settings) == before, "and nothing half-made is left"
    assert "No space left on device" in backups.describe(store, settings)["problem"]
    monkeypatch.undo()

    # Not tried again at every sync of the day; once an hour went by, it is.
    monkeypatch.setattr(backups, "datetime", SimpleNamespace(now=lambda tz=None: day.on, fromtimestamp=datetime.fromtimestamp))
    assert backups.daily(store, settings) is None and names(settings) == before
    backups._failed_at.update({key: at - backups.TRY_AGAIN_AFTER for key, at in backups._failed_at.items()})
    assert backups.daily(store, settings) and len(names(settings)) == 2
    assert backups.describe(store, settings)["problem"] == ""


def test_a_board_with_none_of_your_mail_makes_no_copy(loaded, settings):
    """Seven days with the sample, or an empty board, would push out every copy that holds your mail."""
    assert backups.daily(loaded, settings) is None and names(settings) == []
    loaded.clear_mail()
    assert backups.daily(loaded, settings) is None and names(settings) == []


def test_a_damaged_database_is_never_copied_over_a_good_copy(mail, store, settings, day):
    for later in range(7):
        day.on = DAY.replace(tzinfo=settings.tz) + timedelta(days=later)
        assert backups.daily(store, settings)
    before = names(settings)
    damage_in_part(settings.db_path)
    day.on += timedelta(days=1)
    assert backups.daily(store, settings) is None
    assert names(settings) == sorted([*before, "database-damaged.txt"])
    assert "damaged" in backups.describe(store, settings)["problem"]
    with pytest.raises(RuntimeError, match="damaged"):
        backups.make_zip(store, settings)
    assert names(settings) == sorted([*before, "database-damaged.txt"])


def test_what_a_copy_left_when_the_computer_went_off_is_removed(mail, store, settings, day):
    folder = backups.folder(settings)
    folder.mkdir()
    for name in ("closedesk-2026-09-21.db.0a1b2c3d.part", "closedesk-backup-2026-09-21-080000.zip", "closedesk-backup-2026-09-21-080000.zip.0a1b2c3d.part"):
        (folder / name).write_bytes(b"x")
        os.utime(folder / name, (time.time() - 7200,) * 2)
    (folder / "closedesk-2026-09-22.db.ffffffff.part").write_bytes(b"another CloseDesk is making it now")
    assert backups.daily(store, settings)
    assert names(settings) == ["closedesk-2026-09-22.db", "closedesk-2026-09-22.db.ffffffff.part"]


def test_the_days_first_run_makes_the_copy(mail, store, settings):
    from datetime import timezone

    run_overnight(store, settings, sync_outlook=False)
    assert len(names(settings)) == 1
    backups.copies(settings)[0].unlink()
    outlook_run(store, settings, now=datetime.now(timezone.utc), auto=True)  # CloseDesk left open from the day before
    assert len(names(settings)) == 1
    backups.copies(settings)[0].unlink()
    cli.watch_tick(settings, store, force_digest=False)
    assert len(names(settings)) == 1


def test_replacing_your_mail_with_the_sample_says_where_copies_of_it_are(desk, store, capsys):
    backups.daily(store, desk)
    assert cli.main(["demo", "--force"]) == 0
    assert f"still in {backups.folder(desk)}" in capsys.readouterr().out and backups.copies(desk)


# Back up now ---------------------------------------------------------------------------------------------------


def test_back_up_now_downloads_one_zip_and_leaves_nothing_behind(mail, store, settings, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("CONTROLLER_INBOX_USER_NAME=Dana\n", encoding="utf-8")
    settings.cost_codes_dir = tmp_path / "AP cost codes"
    settings.cost_codes_dir.mkdir(exist_ok=True)
    (settings.cost_codes_dir / "Codes 2026.xlsx").write_bytes(b"codes")
    client = TestClient(create_app(settings, store))
    reply = client.post("/api/backup", headers=PAGE, json={})
    assert reply.status_code == 200 and "Keep it where you would keep your mail" in reply.json()["message"]
    sent = client.get(reply.json()["download"])
    assert sent.status_code == 200 and sent.headers["content-type"] == "application/zip"
    assert 'filename="closedesk-backup-' in sent.headers["content-disposition"]
    assert names(settings) == [], "it is in Downloads now"

    with zipfile.ZipFile(io.BytesIO(sent.content)) as bundle:
        # (CloseDesk makes "AP cost codes.xlsx" itself, to be filled in.)
        assert sorted(bundle.namelist()) == [
            ".env", "AP cost codes/AP cost codes.xlsx", "AP cost codes/Codes 2026.xlsx", "How to put this back.txt", "data/closedesk.db"]
        bundle.extractall(tmp_path / "unpacked")
        said = bundle.read("How to put this back.txt").decode("utf-8")
    assert "Close CloseDesk" in said and "move closedesk.db out of it" in said
    copy = tmp_path / "unpacked" / "data" / "closedesk.db"
    assert subjects(copy) == set(mail)
    # Mail held as possible payment fraud is held in the copy as well.
    assert store.held_ids() == Store(copy).held_ids() == [mail["Updated remittance details"].id]

    # The classic page's link makes one by itself, and so does an address whose zip is gone or isn't a zip of ours.
    for address in ("/backup.zip", reply.json()["download"], "/backup.zip?file=../closedesk.db", "/backup.zip?file=closedesk-2026-09-22.db"):
        again = client.get(address)
        assert again.status_code == 200 and "data/closedesk.db" in zipfile.ZipFile(io.BytesIO(again.content)).namelist()
    assert names(settings) == []


def test_a_backup_that_cant_be_made_says_why(mail, store, settings, monkeypatch):
    client = TestClient(create_app(settings, store))
    monkeypatch.setattr(backups.shutil, "disk_usage", lambda path: SimpleNamespace(total=10**12, used=10**12, free=1024 * 1024))
    reply = client.post("/api/backup", headers=PAGE, json={})
    assert reply.status_code == 507 and "the disk is almost full" in reply.json()["detail"]
    assert client.get("/backup.zip").status_code == 507
    assert "the disk is almost full" in client.get("/settings").text
    assert "the disk is almost full" in client.get("/api/settings", headers=PAGE).json()["backups"]["problem"]


def test_another_website_cant_have_a_backup_made(mail, store, settings):
    client = TestClient(create_app(settings, store))
    assert client.post("/api/backup", json={}).status_code == 403
    assert client.get("/backup.zip", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert names(settings) == []


def test_settings_says_when_the_last_copy_was_made_and_where(mail, store, settings):
    client = TestClient(create_app(settings, store))
    state = client.get("/api/settings", headers=PAGE).json()["backups"]
    assert state["last"] == "" and state["keep"] == 7 and state["folder"] == str((settings.data_dir / "backups").resolve())
    assert "none yet" in client.get("/settings").text
    backups.daily(store, settings)
    state = client.get("/api/settings", headers=PAGE).json()["backups"]
    page = client.get("/settings").text
    assert state["last"] and state["last"] in page and state["folder"] in page and 'href="/backup.zip" download' in page
    assert "Mail held as possible payment fraud stays held in a copy" in page


def test_the_button_in_settings_downloads_the_zip_or_says_why_not(mail, store, settings, browser, monkeypatch):
    from liveserver import serving

    backups.daily(store, settings)
    with serving(create_app(settings, store)) as base:
        page = browser.new_page()
        try:
            page.goto(f"{base}/app/settings#set-backups")
            section = page.locator("#set-backups")
            section.wait_for()
            assert backups.describe(store, settings)["last"] in section.inner_text()
            with page.expect_download() as download:
                section.get_by_role("button", name="Back up now").click()
            with zipfile.ZipFile(download.value.path()) as bundle:
                assert "data/closedesk.db" in bundle.namelist()
            page.wait_for_selector('#set-backups [data-status="backups"].ok')

            page.goto(f"{base}/settings")
            with page.expect_download() as download:
                page.locator("#backups").get_by_role("link", name="Back up now").click()
            assert download.value.suggested_filename.startswith("closedesk-backup-")

            monkeypatch.setattr(backups.shutil, "disk_usage", lambda path: SimpleNamespace(total=10**12, used=10**12, free=1024 * 1024))
            page.goto(f"{base}/app/settings#set-backups")
            section.get_by_role("button", name="Back up now").click()
            page.wait_for_selector('#set-backups [data-status="backups"].error')
            assert section.inner_text().count("the disk is almost full") == 1
            page.reload()
            section.wait_for()
            assert section.inner_text().count("the disk is almost full") == 1, "and it stays there until a copy works"
        finally:
            page.close()


# A damaged database -------------------------------------------------------------------------------------------


@pytest.fixture
def desk(tmp_path, monkeypatch, mail, store, settings):
    """CloseDesk's own folder, with the test's mail in it, as the launcher starts it: the settings are read afresh."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    monkeypatch.chdir(tmp_path)
    for name, value in (("DATA_DIR", settings.data_dir), ("INBOX_DIR", settings.inbox_dir), ("PORT", port), ("LLM_BASE_URL", "http://127.0.0.1:9/v1"), ("TIMEZONE", "America/New_York")):
        monkeypatch.setenv(f"CONTROLLER_INBOX_{name}", str(value))
    return settings


def person(monkeypatch, *answers: str) -> list[str]:
    """Someone at the launcher's window, who types these."""
    asked: list[str] = []
    waiting = list(answers)

    def typed(question: str = "") -> str:
        asked.append(question)
        if not waiting:
            raise EOFError
        return waiting.pop(0)

    monkeypatch.setattr(doctor, "_someone_there", lambda: True)
    monkeypatch.setattr("builtins.input", typed)
    monkeypatch.setattr(backups.ask, "__kwdefaults__", {"answer": typed})
    monkeypatch.setattr(backups.ask_start_over, "__kwdefaults__", {"answer": typed, "gone": False})
    return asked


@pytest.mark.parametrize("ruin", [damage, damage_in_part])
def test_a_damaged_database_is_put_back_on_a_yes_and_kept_aside(desk, mail, store, monkeypatch, capsys, ruin):
    copy = backups.daily(store, desk)
    store.set_state("since", "that copy")
    ruin(desk.db_path)
    if ruin is damage_in_part:  # found by the next day's copy; a start doesn't look through the whole database each time
        backups._leave_note(desk)
    ruined = desk.db_path.read_bytes()
    served: list = []
    monkeypatch.setattr(cli, "_serve", lambda settings, store, *_a, **_k: served.append(store.real_mail_count()) or 0)
    asked = person(monkeypatch, "y")
    assert cli.main(["run"]) == 0
    assert len(asked) == 1 and "Put the copy back?" in asked[0]
    said = capsys.readouterr().out
    assert f"The newest copy in order is {copy.name}" in said and "CloseDesk opens now." in said
    assert served == [len(mail)] and subjects(desk.db_path) == set(mail)
    aside = [path for path in desk.data_dir.glob("closedesk-damaged-*.db")]
    assert len(aside) == 1 and str(aside[0].resolve()) in said
    if ruin is damage:
        assert aside[0].read_bytes() == ruined
    else:  # Windows may have written what this start noted before it looked; the damaged page is there as it was
        kept = aside[0].read_bytes()
        assert b"\xff" * 4096 in kept and kept != copy.read_bytes()
    assert copy.is_file(), "the copy itself stays"
    assert not (backups.folder(desk) / "database-damaged.txt").exists()
    assert "Database: in order" in doctor._database(desk).text


@pytest.mark.parametrize("answer", ["", "n", "no", "maybe"])
def test_anything_but_a_yes_changes_nothing(desk, store, monkeypatch, capsys, answer):
    backups.daily(store, desk)
    damage(desk.db_path)
    ruined = desk.db_path.read_bytes()
    person(monkeypatch, answer)
    assert cli.main(["run"]) == 1
    assert desk.db_path.read_bytes() == ruined and not list(desk.data_dir.glob("closedesk-damaged-*"))
    said = capsys.readouterr().out
    assert "Nothing was changed." in said and "To do it yourself: close CloseDesk, move closedesk.db out of" in said


def test_without_anyone_to_answer_nothing_is_asked_or_changed(desk, store, monkeypatch, capsys):
    backups.daily(store, desk)
    damage(desk.db_path)
    ruined = desk.db_path.read_bytes()
    monkeypatch.setattr(backups, "ask", lambda *_: pytest.fail("asked with nobody there"))
    assert cli.main(["run"]) == 1  # pytest's input and output are no window
    assert cli.main(["overnight"]) == 1
    assert desk.db_path.read_bytes() == ruined and "closedesk-" in capsys.readouterr().out


def test_the_newest_copy_that_is_in_order_is_the_one_offered(desk, store, day):
    good = backups.daily(store, desk)
    day.on += timedelta(days=1)
    damage(backups.daily(store, desk))
    damage(desk.db_path)
    found = doctor._database(desk)
    assert found.copy == good and good.name in found.todo and "Tue Sep 22, 2026" in found.todo
    damage(good)
    found = doctor._database(desk)
    assert found.copy is None and "there is no copy of it" in found.text and "empty board" in found.todo


def test_a_database_in_use_isnt_called_damaged(desk, store, monkeypatch):
    backups.daily(store, desk)

    def busy(path):
        exc = sqlite3.OperationalError("database is locked")
        exc.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise exc

    monkeypatch.setattr(backups, "check", busy)
    found = doctor._database(desk)
    assert found.state == doctor.PROBLEM and found.copy is None and "damaged" not in found.text + found.todo
    assert not (backups.folder(desk) / "database-damaged.txt").exists()


def test_sqlites_own_files_go_aside_with_the_damaged_database(desk, store):
    """Left beside the copy, they would be read into it."""
    copy = backups.daily(store, desk)
    damage(desk.db_path)
    for suffix in ("-wal", "-shm"):
        Path(f"{desk.db_path}{suffix}").write_bytes(suffix.encode())
    aside = backups.put_back(desk, copy)
    assert [Path(f"{aside}{suffix}").read_bytes() for suffix in ("-wal", "-shm")] == [b"-wal", b"-shm"]
    assert not Path(f"{desk.db_path}-wal").exists() and not Path(f"{desk.db_path}-shm").exists()


def database_files(settings) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in settings.data_dir.glob("closedesk*") if path.suffix != ".lock"}


def test_a_copy_that_cant_be_put_back_leaves_everything_as_it_was(desk, store, monkeypatch, capsys):
    copy = backups.daily(store, desk)
    damage(desk.db_path)
    Path(f"{desk.db_path}-wal").write_bytes(b"wal")
    before = database_files(desk)
    replace = os.replace

    def refuse(source, target):  # Windows: another program has the file open
        if Path(target) == desk.db_path and str(source).endswith(".part"):
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return replace(source, target)

    monkeypatch.setattr(backups.os, "replace", refuse)
    assert backups.ask(desk, copy, answer=lambda _: "yes") is False
    assert database_files(desk) == before
    assert "nothing was changed" in capsys.readouterr().out
    monkeypatch.undo()
    with run_lock(desk):
        assert backups.ask(desk, copy, answer=lambda _: "y") is False
    assert database_files(desk) == before


def test_a_copy_isnt_put_back_under_a_closedesk_that_is_open(desk, store, monkeypatch, capsys):
    backups.daily(store, desk)
    damage(desk.db_path)
    asked = person(monkeypatch, "y")
    monkeypatch.setattr(doctor, "listening", lambda host, port: True)
    monkeypatch.setattr(doctor, "closedesk_on", lambda host, port: "mine")
    assert doctor.main() == 1
    assert asked == [] and "CloseDesk is open: close it first" in capsys.readouterr().out


def test_mail_from_outlook_comes_back_after_a_copy_is_put_back(desk, store):
    """What was synced after the copy was made is read from Outlook again; nothing is there twice."""
    from datetime import timezone

    from test_outlook_sync import NOW, FakeOutlook

    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    outlook = FakeOutlook()
    outlook.add("one", "Invoice 101", minutes=30)
    outlook_sync.sync(store, desk, outlook, now=NOW)
    copy = backups.daily(store, desk)
    outlook.add("two", "Invoice 102", minutes=10)
    outlook_sync.sync(store, desk, outlook, now=NOW + timedelta(minutes=5))
    everything = sorted(email.subject for email in store.list_emails(limit=100))
    assert "Invoice 102" in everything
    damage(desk.db_path)
    backups.put_back(desk, copy)
    back = Store(desk.db_path)
    assert "Invoice 102" not in {email.subject for email in back.list_emails(limit=100)}
    outlook_sync.sync(back, desk, outlook, now=(NOW + timedelta(minutes=10)).astimezone(timezone.utc))
    assert sorted(email.subject for email in back.list_emails(limit=100)) == everything


def _connected_copy(store, desk) -> Path:
    from test_calendar_outlook import NOW, Outlook, meeting

    outlook_sync.connect(store, calendar=True)
    outlook_sync.set_shared_calendars(store, ["AP Team"])
    outlook_sync.sync_calendar(store, Outlook(meeting("Dentist", "09-24 14:00"), **{"AP Team": [meeting("Payment run", "09-25 14:00")]}), now=NOW)
    return backups.daily(store, desk)


def _meetings(store) -> list[str]:
    with store.connect() as conn:
        return sorted(row[0] for row in conn.execute("SELECT subject FROM meetings"))


@pytest.mark.parametrize("by", ["CloseDesk", "hand"])
def test_a_copy_put_back_doesnt_undo_a_disconnect(desk, store, by):
    """The copy has the yes of the day it was made in it. What was said since is kept beside the database."""
    copy = _connected_copy(store, desk)
    outlook_sync.disconnect(store)
    damage(desk.db_path)
    if by == "CloseDesk":
        backups.put_back(desk, copy)
    else:
        for path in desk.data_dir.glob("closedesk.db*"):
            path.unlink()
        desk.db_path.write_bytes(copy.read_bytes())
        create_app(desk)
    back = Store(desk.db_path)
    assert not outlook_sync.config(back)["consent"] and not outlook_sync.automatic(back)
    assert not outlook_sync.calendar_on(back) and outlook_sync.shared_calendars(back) == [] and _meetings(back) == []
    outlook_sync.connect(back, calendar=True)  # a new yes counts, also after the next start
    outlook_sync.keep_to_no(back)
    assert outlook_sync.automatic(back) and outlook_sync.calendar_on(back)


def test_a_copy_put_back_keeps_a_calendar_off_that_was_turned_off_since(desk, store):
    copy = _connected_copy(store, desk)
    outlook_sync.set_shared_calendars(store, [])
    damage(desk.db_path)
    backups.put_back(desk, copy)
    back = Store(desk.db_path)
    assert outlook_sync.calendar_on(back) and outlook_sync.shared_calendars(back) == [] and _meetings(back) == ["Dentist"]
    outlook_sync.set_calendar(back, False)
    damage(desk.db_path)
    backups.put_back(desk, copy)
    back = Store(desk.db_path)
    assert outlook_sync.automatic(back) and not outlook_sync.calendar_on(back) and _meetings(back) == []


def test_a_copy_put_back_with_nothing_said_since_goes_on_reading_outlook(desk, store):
    copy = _connected_copy(store, desk)
    damage(desk.db_path)
    backups.put_back(desk, copy)
    back = Store(desk.db_path)
    assert outlook_sync.automatic(back) and outlook_sync.shared_calendars(back) == ["AP Team"] and len(_meetings(back)) == 2


# The CloseDesk window has nowhere to ask, so it opens the launcher -------------------------------------------------


@pytest.fixture
def window(monkeypatch, desk):
    said = SimpleNamespace(told=[], launched=0)
    monkeypatch.setattr(app_window, "tell", said.told.append)
    monkeypatch.setattr(app_window, "open_launcher", lambda: setattr(said, "launched", said.launched + 1))
    monkeypatch.setattr(app_window, "load_settings", lambda: desk)
    monkeypatch.setattr(cli, "_port_to_use", lambda host, port: (port, False))
    said.open = lambda: app_window.prepare(SimpleNamespace(host=None, port=None), SimpleNamespace())
    return said


def test_the_window_hands_a_damaged_database_to_the_launcher(window, desk, store):
    assert window.open() is not None and window.told == []
    backups.daily(store, desk)
    damage(desk.db_path)
    assert window.open() is None
    assert window.launched == 1 and "asks whether to put that copy back" in window.told[0]


def test_the_window_says_what_to_do_when_there_is_no_copy(window, desk):
    damage(desk.db_path)
    assert window.open() is None
    assert window.launched == 0 and "there is no copy of it" in window.told[0]


def test_the_window_opens_a_database_damaged_only_in_part_when_there_is_no_copy(window, desk):
    damage_in_part(desk.db_path)
    backups._leave_note(desk)
    assert window.open() is not None and window.told == []


def test_a_side_file_sqlite_tidies_away_meanwhile_doesnt_stop_the_copy(settings, store, tmp_path, monkeypatch):
    """SQLite deletes the "-wal" file beside the database when the last page using it closes: between seeing it and
    measuring it, it can be gone. The copy was then not made, and "Sort again" stopped for want of it."""
    wal = backups._side(settings.db_path, "-wal")
    wal.touch()
    measured = Path.stat

    def stat(path, **kwargs):
        if path == wal and measured(path, **kwargs):
            wal.unlink()  # there when it is looked for, gone right after
            return os.stat_result([0o100644, *[0] * 9])
        return measured(path, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    monkeypatch.setattr(Path, "exists", lambda path, **kwargs: os.path.exists(path) and (path != wal or bool(path.stat())))
    made = backups._copy(settings, tmp_path / "copy.db")
    assert made.is_file()
