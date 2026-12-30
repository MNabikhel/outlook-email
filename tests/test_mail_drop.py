"""Mail given to CloseDesk without a connection to Outlook: dropped on the page, in a zip, put into the folder while it
is open, and a calendar file."""

from __future__ import annotations

import errno
import io
import os
import threading
import time
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import drop_watch, folder_mail, mail_drop, mail_zip, unread_files, web
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import collect_batches, ingest_folder
from controller_inbox.overnight import run_lock
from test_zip_in_zip import zipped

PAGE = {"X-CloseDesk": "1"}


def email(number: int, body: str = "Please look at the schedule before Friday.") -> bytes:
    return (
        f"From: Priya Shah <priya@harbor.example>\r\nTo: ap@taz.example\r\nSubject: Schedule {number}\r\nMessage-ID: <drop-{number}@harbor.example>\r\n"
        f"Date: Tue, 22 Sep 2026 09:0{number % 10}:00 -0400\r\n\r\n{body}\r\n"
    ).encode()


def calendar(*starts: datetime) -> bytes:
    events = "".join(
        f"BEGIN:VEVENT\r\nUID:m{n}@taz.example\r\nSUMMARY:Close call {n}\r\nDTSTART:{start:%Y%m%dT%H%M%SZ}\r\nDTEND:{start + timedelta(hours=1):%Y%m%dT%H%M%SZ}\r\nEND:VEVENT\r\n"
        for n, start in enumerate(starts)
    )
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\n{events}END:VCALENDAR\r\n".encode()


@pytest.fixture
def app(settings, store):
    settings.ensure_data_dir()
    return web.create_app(settings, store)


@pytest.fixture
def client(app):
    return TestClient(app)


def drop(client, *files: tuple[str, bytes], headers=PAGE):
    return client.post("/api/mail/drop", files=[("files", file) for file in files], headers=headers)


def ended(app) -> dict:
    deadline = time.monotonic() + 30
    while app.state.job.snapshot()["state"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    return app.state.job.snapshot()


def subjects(store) -> list[str]:
    return sorted(row.subject for row in store.list_emails(limit=100))


def put(settings, name: str, data: bytes, *, age: float = 60):
    settings.ensure_data_dir()
    path = settings.inbox_incoming / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (time.time() - age,) * 2)
    return path


# --- On the page


def test_files_dropped_on_the_page_are_saved_and_read(app, client, store, settings):
    reply = drop(client, ("one.eml", email(1)), ("two.eml", email(2))).json()
    assert reply["ok"] and reply["added"] == 2 and reply["problems"] == []
    assert reply["message"] == "2 files added. CloseDesk is reading them now."
    assert reply["job"]["state"] in ("running", "done")
    assert ended(app)["result"]["ingested"] == 2
    assert subjects(store) == ["Schedule 1", "Schedule 2"]
    assert not [path for path in settings.inbox_incoming.rglob("*") if path.is_file()]


@pytest.mark.parametrize("headers", [
    {}, {**PAGE, "Origin": "https://evil.example"}, {**PAGE, "Sec-Fetch-Site": "cross-site"}, {**PAGE, "Host": "evil.example"},
])
def test_another_site_cannot_post_files(client, settings, headers):
    assert drop(client, ("one.eml", email(1)), headers=headers).status_code in (400, 403)
    assert not list(settings.inbox_incoming.glob("*.eml"))


@pytest.mark.parametrize("name", ["../../out.eml", "..\\..\\out.eml", "/etc/out.eml", "C:\\Windows\\out.eml", "a/b/out.eml", "...out.eml"])
def test_a_name_never_leads_out_of_the_drop_folder(settings, name):
    settings.ensure_data_dir()
    where, why = mail_drop.save(settings, name, io.BytesIO(email(1)), 10)
    assert where.parent == settings.inbox_incoming and where.name == "out.eml" and not why


def test_a_name_that_is_taken_gets_a_number_and_a_long_one_keeps_its_ending(settings):
    settings.ensure_data_dir()
    names = [mail_drop.save(settings, "Invoice.msg", io.BytesIO(data), 1)[0] for data in (b"1", b"2", b"3")]
    assert [path.name for path in names] == ["Invoice.msg", "Invoice (2).msg", "Invoice (3).msg"]
    assert [path.read_bytes() for path in names] == [b"1", b"2", b"3"]
    long = mail_drop.save(settings, "Größe " * 60 + ".msg", io.BytesIO(b"x"), 1)[0]
    assert long.suffix == ".msg" and long.exists()
    assert mail_drop.save(settings, "CON.eml", io.BytesIO(b"x"), 1)[0].name == "_CON.eml"


def test_a_file_that_is_still_being_written_is_never_read(settings):
    settings.ensure_data_dir()
    seen = []

    class Slow(io.BytesIO):
        def read(self, size=-1):
            seen.append(collect_batches(settings))
            return super().read(size)

    mail_drop.put(settings.inbox_incoming, "one.eml", Slow(email(1)))
    assert seen and not any(seen)
    assert len(collect_batches(settings)) == 1


@pytest.mark.parametrize("name, data, said", [
    ("mail.pst", b"x", "whole Outlook archive"), ("mail.url", b"x", "only a link"), ("empty.eml", b"", "it is empty"),
    ("~$plan.docx", b"x", "holds no mail"), ("Thumbs.db", b"x", "holds no mail"), ("one.eml.crdownload", b"x", "still being downloaded"),
])
def test_what_is_no_mail_is_refused_in_words_and_the_rest_goes_in(app, client, settings, name, data, said):
    reply = drop(client, (name, data), ("one.eml", email(1))).json()
    assert reply["added"] == 1 and len(reply["problems"]) == 1 and said in reply["problems"][0]
    ended(app)


def test_too_large_is_said(app, client, monkeypatch):
    monkeypatch.setattr(mail_drop, "MAX_ONE", 1_000_000)
    reply = drop(client, ("big.pdf", b"x" * 1_000_001)).json()
    assert not reply["ok"] and reply["message"] == "Nothing was added." and reply["problems"] == ["big.pdf wasn't added: it is over 1 MB."]
    monkeypatch.setattr(mail_drop, "MAX_ALL", 100)
    assert drop(client, ("a.eml", email(1))).status_code == 413
    assert app.state.job.snapshot()["state"] == "idle"


def test_too_many_is_said(client, settings, monkeypatch):
    monkeypatch.setattr(mail_drop, "MAX_FILES", 2)
    reply = drop(client, *[(f"{n}.eml", email(n)) for n in range(3)])
    assert reply.status_code == 413 and "too much at once" in reply.json()["detail"]
    assert not list(settings.inbox_incoming.glob("*.eml"))


def test_a_full_disk_is_said_and_leaves_no_half_file(client, settings, monkeypatch):
    def full(*_args):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(mail_drop.os, "replace", full)
    reply = drop(client, ("one.eml", email(1))).json()
    assert reply["added"] == 0 and "disk is full" in reply["problems"][0]
    assert not [path for path in settings.inbox_incoming.iterdir() if path.name != ".gitkeep"]


def test_files_dropped_while_a_job_runs_are_read_right_after_it(app, client, store):
    go = threading.Event()
    app.state.job.start(lambda progress: go.wait(20) and {"kind": "index"}, about={"kind": "index"})
    reply = drop(client, ("one.eml", email(1))).json()
    assert reply["ok"] and reply["message"] == "1 file added. CloseDesk reads it when it is done with what it is doing now."
    drop(client, ("two.eml", email(2)))
    assert subjects(store) == []
    go.set()
    deadline = time.monotonic() + 30
    while len(subjects(store)) < 2:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    ended(app)


def test_nothing_is_taken_in_once_closedesk_stops_to_update(app, client, settings):
    app.state.work.close()
    assert drop(client, ("one.eml", email(1))).status_code == 409
    assert not list(settings.inbox_incoming.glob("*.eml"))


# --- A zip of emails


def test_a_zip_of_emails_becomes_those_emails(store, settings):
    pdf = make_pdf([["Harbor Supply", "Invoice INV-77", "Total due $120.00"]])
    data = zipped(
        ("Inbox/Schedule.eml", email(1)), ("Inbox/Schedule/INV-77.pdf", pdf), ("Sent/Schedule.eml", email(2)), ("Sent/deep/er/three.eml", email(3)),
        ("__MACOSX/Inbox/._Schedule.eml", b"x"), ("Inbox/.DS_Store", b"x"),
    )
    put(settings, "September.zip", data)
    report: dict = {}
    ingest_folder(store, settings, report=report)
    assert report["read"] == 3 and report["failed"] == [] and report["left"] == ""
    assert subjects(store) == ["Schedule 1", "Schedule 2", "Schedule 3"]
    files = {row.subject: [att.filename for att in row.attachments] for row in store.list_emails(limit=9)}
    assert files == {"Schedule 1": ["INV-77.pdf"], "Schedule 2": [], "Schedule 3": []}
    assert [path.name for path in settings.inbox_incoming.iterdir() if path.name != ".gitkeep"] == []
    assert list(settings.inbox_processed.rglob("September.zip"))
    # The same zip again: every email is known, and nothing is read twice.
    put(settings, "September again.zip", data)
    ingest_folder(store, settings, report=report)
    assert report["read"] == 0 and report["already_read"] == 3 and len(subjects(store)) == 3


def test_a_zip_of_emails_dropped_on_the_page(app, client, store):
    assert drop(client, ("mail.zip", zipped(*[(f"{n}.eml", email(n)) for n in range(5)]))).json()["added"] == 1
    assert ended(app)["result"]["ingested"] == 5
    assert len(subjects(store)) == 5


def test_a_zip_of_documents_stays_one_file(store, settings):
    pdf = make_pdf([["Harbor Supply", "Invoice INV-77", "Total due $120.00"]])
    put(settings, "papers.zip", zipped(("a.pdf", pdf), ("b.txt", b"Notes"), ("c.txt", b"More"), ("cover.eml", email(1))))
    (record,) = ingest_folder(store, settings)
    assert record.subject == "papers" and "a.pdf" in [att.filename for att in record.attachments]


def test_a_zip_beside_its_message_is_still_its_attachment(store, settings):
    put(settings, "Schedule.eml", email(1))
    put(settings, "Schedule.zip", zipped(("two.eml", email(2))))
    ingest_folder(store, settings)
    assert subjects(store) == ["Schedule 1"]


def test_a_zip_of_zips_of_emails_is_taken_apart_three_deep(store, settings):
    inner = zipped(("one.eml", email(1)), ("two.eml", email(2)))
    put(settings, "all.zip", zipped(("jan.zip", inner), ("feb.zip", zipped(("deep.zip", zipped(("three.eml", email(3))))))))
    ingest_folder(store, settings)
    assert len(subjects(store)) == 3


def test_names_in_a_zip_never_lead_out_of_the_folder(store, settings, tmp_path):
    put(settings, "tricks.zip", zipped(("../../../evil.eml", email(1)), ("/abs.eml", email(2)), ("C:\\Windows\\win.eml", email(3)), ("..\\up.eml", email(4))))
    before = {path for path in tmp_path.rglob("*") if path.is_file() and path.suffix == ".eml"}
    ingest_folder(store, settings)
    assert len(subjects(store)) == 4 and not before
    assert all(path.is_relative_to(settings.inbox_processed) for path in tmp_path.rglob("*.eml"))


def test_what_stays_in_a_zip_is_named_on_today_and_the_zip_is_kept(store, settings, monkeypatch):
    monkeypatch.setattr(mail_zip, "MAX_FILES", 2)
    put(settings, "many.zip", zipped(*[(f"{n}.eml", email(n)) for n in range(3)], ("bomb.eml", b"0" * 5_000_000)))
    report: dict = {}
    ingest_folder(store, settings, report=report)
    assert len(subjects(store)) == 2 and report["failed"][0]["file"] == "many.zip"
    (item,) = unread_files.view(store, settings)["items"]
    assert "2.eml (past the first 2 files)" in item["text"] and "bomb.eml (unpacks to too much)" in item["text"]
    assert (settings.inbox_failed / "many.zip").exists()


def _with_password(data: bytes) -> bytes:
    """The zip with every file marked as encrypted, in its list and at the file."""
    out = bytearray(data)
    for mark, at in ((b"PK\x01\x02", 8), (b"PK\x03\x04", 6)):
        start = 0
        while (start := out.find(mark, start)) >= 0:
            out[start + at] |= 1
            start += 4
    return bytes(out)


@pytest.mark.parametrize("data", [_with_password(zipped(("one.eml", email(1)))), b"PK\x03\x04 cut short"])
def test_a_zip_that_cannot_be_opened_is_kept_as_one_file(store, settings, data):
    put(settings, "locked.zip", data)
    ingest_folder(store, settings)
    assert subjects(store) == ["locked"]


def test_a_damaged_email_in_a_zip_does_not_stop_the_others(store, settings):
    data = bytearray(zipped(("one.eml", email(1, "FINDME " * 9)), ("two.eml", email(2)), method=zipfile.ZIP_STORED))
    data[data.find(b"FINDME")] ^= 0xFF
    put(settings, "mail.zip", bytes(data))
    ingest_folder(store, settings)
    assert subjects(store) == ["Schedule 2"]
    assert "one.eml (damaged)" in unread_files.view(store, settings)["items"][0]["text"]


def test_names_written_by_a_mac_are_read_right(store, settings):
    data = zipped(("März.eml", b"Subject:\r\nFrom: a@b.example\r\n\r\nHello\r\n"), ("two.eml", email(2)))
    data = data.replace(b"\x00\x08\x08\x00", b"\x00\x00\x08\x00")  # without the mark that says the name is UTF-8
    put(settings, "mac.zip", data)
    ingest_folder(store, settings)
    assert subjects(store) == ["März", "Schedule 2"]


def test_a_zip_with_one_email_is_read_as_one_file(store, settings):
    put(settings, "one.zip", zipped(("one.eml", email(1))))
    (record,) = ingest_folder(store, settings)
    assert record.subject == "one" and [att.filename for att in record.attachments] == ["one.txt"]


def test_a_full_disk_leaves_the_zip_whole(store, settings, monkeypatch):
    path = put(settings, "mail.zip", zipped(("one.eml", email(1)), ("two.eml", email(2))))

    def full(*_args, **_more):
        raise OSError(errno.ENOSPC, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(mail_drop, "put", full)
        report: dict = {}
        ingest_folder(store, settings, report=report)
        assert path.exists() and "disk is full" in report["left"] and subjects(store) == []
        assert [one.name for one in settings.inbox_incoming.iterdir() if one.name != ".gitkeep"] == ["mail.zip"]
    ingest_folder(store, settings)
    assert len(subjects(store)) == 2


def test_held_mail_in_a_zip_stays_held(store, settings):
    scam = email(1, "Our bank details have changed. Please use the following account and do not use the previous account.")
    put(settings, "mail.zip", zipped(("scam.eml", scam), ("two.eml", email(2))))
    ingest_folder(store, settings)
    flags = {row.subject: row.flags for row in store.list_emails(limit=5)}
    assert "fraud_risk" in flags["Schedule 1"] and "fraud_risk" not in flags["Schedule 2"]


# --- The folder is watched


@pytest.fixture
def watch(app):
    return app.state.drop_watch


def test_a_file_put_into_the_folder_is_read_by_itself(app, watch, store, settings):
    assert not watch.look()
    put(settings, "one.eml", email(1))
    assert not watch.look(), "it may still be copied in"
    assert watch.look()
    now = ended(app)
    assert now["about"] == {"kind": "folder", "auto": True} and now["result"]["ingested"] == 1 and not now["result"]["quiet"]
    assert not watch.look() and not watch.look()


def test_a_file_that_still_grows_is_left_alone(watch, settings):
    put(settings, "one.eml", email(1)[:50])
    for size in (60, 70, 80):
        assert not watch.look()
        put(settings, "one.eml", email(1)[:size])
    assert not watch.look()


@pytest.mark.parametrize("names", [["one.eml.crdownload"], ["one.eml", "one.eml.part"], ["one.eml.download/one.eml"]])
def test_a_download_under_way_is_left_alone(watch, store, settings, names):
    for name in names:
        put(settings, name, email(1))
    assert not watch.look() and not watch.look()
    ingest_folder(store, settings)
    assert subjects(store) == [] and all((settings.inbox_incoming / name).exists() for name in names)


def test_no_second_run_beside_one(app, watch, settings):
    put(settings, "one.eml", email(1))
    watch.look()
    go = threading.Event()
    app.state.job.start(lambda progress: go.wait(20) and {})
    assert not watch.look()
    go.set()
    ended(app)
    with run_lock(settings) as locked:
        assert locked and watch.look()
        assert ended(app)["result"]["quiet"]
        assert not watch.look(), "the other run is given time"
    watch._not_until = 0
    assert watch.look()
    assert ended(app)["result"]["ingested"] == 1


def test_a_file_that_fails_is_tried_once_and_said_once(app, watch, store, settings, monkeypatch):
    from controller_inbox import folder_mail

    path = put(settings, "bad.msg", b"not a message")
    monkeypatch.setattr(folder_mail, "_quarantine", lambda *_args: None)  # it can't be moved out either
    watch.look()
    assert watch.look()
    assert ended(app)["result"]["quiet"]
    assert path.exists() and not any(watch.look() for _ in range(4))
    put(settings, "bad.msg", email(1), age=30)
    watch.look()
    assert watch.look(), "changed since: another try"
    ended(app)


def test_a_run_that_breaks_off_is_not_begun_again_and_again(app, watch, settings, monkeypatch):
    put(settings, "one.eml", email(1))

    def broken(*_args, **_more):
        raise RuntimeError("no")

    monkeypatch.setattr(drop_watch, "run_overnight", broken)
    watch.look()
    assert watch.look()
    assert ended(app)["state"] == "error"
    assert not any(watch.look() for _ in range(4))


def test_nothing_is_watched_in_a_test_unless_started(settings, store):
    def watching() -> set:  # another file's test may have run the whole program here, which goes on watching
        return {thread for thread in threading.enumerate() if thread.name == "drop-folder"}

    before = watching()
    app = web.create_app(settings, store)
    assert not app.state.drop_watch._started and watching() <= before


# --- A calendar file


def test_a_calendar_file_says_how_many_meetings_it_brought(app, client, store):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    drop(client, ("calendar.ics", calendar(*[now + timedelta(days=n) for n in range(1, 13)])))
    said = ended(app)["result"]["calendar_note"]
    assert said == "12 meetings from calendar.ics are on your calendar."
    assert said in client.get("/").text


def test_a_calendar_with_nothing_in_the_window_says_so(store, settings):
    put(settings, "old.ics", calendar(datetime(2019, 5, 1, 9, tzinfo=timezone.utc)))
    report: dict = {}
    ingest_folder(store, settings, report=report, now=datetime(2026, 9, 23, tzinfo=timezone.utc))
    assert report["calendar"] == (
        "old.ics has no meeting from June 25, 2026 to March 22, 2027, so your calendar shows nothing new for those days.")


def test_the_same_calendar_again_is_not_said_to_bring_nothing(store, settings):
    data = calendar(datetime.now(timezone.utc) + timedelta(days=1))
    for name in ("a.ics", "b.ics"):
        put(settings, name, data)
        report: dict = {}
        ingest_folder(store, settings, report=report)
        assert report["calendar"] == f"1 meeting from {name} is on your calendar."
    assert len(store.list_emails(limit=5)) == 1


def test_a_zip_that_couldnt_be_moved_away_doesnt_wait_to_be_read(store, settings, monkeypatch):
    settings.ensure_data_dir()
    (settings.inbox_incoming / "mail.zip").write_bytes(zipped(("one.eml", email(1)), ("two.eml", email(2))))
    archive = folder_mail._archive
    monkeypatch.setattr(folder_mail, "_archive", lambda settings, paths: None if paths[0].suffix == ".zip" else archive(settings, paths))
    ingest_folder(store, settings)
    assert (settings.inbox_incoming / "mail.zip").exists() and store.real_mail_count() == 2
    assert folder_mail.waiting_files(store, settings) == 0, "its emails were read"
