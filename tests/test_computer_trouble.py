"""A full disk, a database another program holds, a clock that was ahead: nothing of the user's is lost or thrown out
over it, the rest of CloseDesk goes on, and what is wrong is said in words."""

import errno
import json
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import cli, doctor, folder_mail, outlook_sync, overnight, pipeline, services, store as store_module, trouble
from controller_inbox.store import Store
from controller_inbox.web import create_app

PAGE = {"X-CloseDesk": "1"}
FULL = sqlite3.OperationalError("database or disk is full")
NO_SPACE = OSError(errno.ENOSPC, "No space left on device")
LOCKED = sqlite3.OperationalError("database is locked")


def drop(settings, count: int) -> list[str]:
    settings.ensure_data_dir()
    names = [f"m{n}.eml" for n in range(count)]
    for n, name in enumerate(names):
        (settings.inbox_incoming / name).write_text(
            f"Subject: Budget {n}\nFrom: Dana <dana@corp.example>\nDate: Tue, 22 Sep 2026 09:0{n}:00 -0400\nMessage-ID: <m{n}@corp.example>\n\nNotes {n}.\n")
    return names


@pytest.mark.parametrize("wrong, said", [(FULL, trouble.FULL), (NO_SPACE, trouble.FULL), (LOCKED, trouble.BUSY)], ids=["database full", "disk full", "busy"])
def test_good_emails_stay_in_the_drop_folder_and_are_read_next_time(store, settings, monkeypatch, wrong, said):
    names = drop(settings, 4)
    real, tries = folder_mail.process_message, []

    def process(raw, *args, **kwargs):
        tries.append(raw.subject)
        if len(tries) > 1:
            raise wrong
        return real(raw, *args, **kwargs)

    monkeypatch.setattr(folder_mail, "process_message", process)
    report: dict = {}
    assert len(folder_mail.ingest_folder(store, settings, report=report)) == 1
    assert sorted(path.name for path in settings.inbox_incoming.glob("*.eml")) == names[1:]
    assert not report["failed"] and not list(settings.inbox_failed.glob("*"))
    assert report["left"] == f"3 files weren't read and stay in the drop folder. {said} They are read on the next run."
    assert len(tries) == 2, "the others would fail the same way"
    monkeypatch.setattr(folder_mail, "process_message", real)
    assert len(folder_mail.ingest_folder(store, settings)) == 3 and store.counts()["emails"] == 4


def test_an_error_of_the_file_still_sets_it_aside(store, settings, monkeypatch):
    drop(settings, 2)
    monkeypatch.setattr(folder_mail, "process_message", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("no such column: x")))
    report: dict = {}
    folder_mail.ingest_folder(store, settings, report=report)
    assert len(report["failed"]) == 2 and not report["left"]


def test_a_message_of_microsoft_365_isnt_given_up_on_over_a_full_disk(store, settings, monkeypatch, as_of_now):
    from controller_inbox.demo import DemoMailbox

    monkeypatch.setattr(pipeline, "process_message", lambda *a, **k: (_ for _ in ()).throw(FULL))
    with pytest.raises(sqlite3.OperationalError):
        pipeline.ingest_mailbox(DemoMailbox(now=as_of_now), store, settings, now=as_of_now)
    assert not store.get_state(pipeline.SYNC_CURSOR), "it is read from the same place next time"


@pytest.mark.parametrize("wrong, said", [(FULL, trouble.FULL), (NO_SPACE, trouble.FULL), (LOCKED, trouble.BUSY)], ids=["database full", "disk full", "busy"])
def test_the_pages_say_what_is_wrong(client, monkeypatch, wrong, said):
    def refuse(self):
        raise wrong

    monkeypatch.setattr(Store, "counts", refuse)
    api = client.get("/api/state", headers=PAGE)
    assert api.status_code == 503 and api.json()["detail"] == said
    for path in ("/", "/inbox"):
        page = client.get(path, headers={"accept": "text/html"})
        assert page.status_code == 503 and "<h1>" in page.text
        assert said.replace("'", "&#39;") in page.text and f'href="{path}">Try again' in page.text
    health = client.get("/health").json()
    if wrong is not NO_SPACE:
        assert health["app"] == "closedesk", "a second CloseDesk started now still sees that this one is open"


def test_another_error_is_still_an_error(client, monkeypatch):
    def refuse(self):
        raise sqlite3.OperationalError("no such table: emails")

    monkeypatch.setattr(Store, "counts", refuse)
    with pytest.raises(sqlite3.OperationalError):
        client.get("/api/state", headers=PAGE)


def test_a_disk_error_with_no_room_left_is_a_full_disk(tmp_path, monkeypatch):
    wrong = sqlite3.OperationalError("unable to open database file")
    monkeypatch.setattr(trouble.shutil, "disk_usage", lambda folder: SimpleNamespace(free=0))
    assert trouble.said(wrong, tmp_path) == trouble.FULL
    monkeypatch.setattr(trouble.shutil, "disk_usage", lambda folder: SimpleNamespace(free=10**10))
    assert trouble.said(wrong, tmp_path) == trouble.NOT_ANSWERING
    assert trouble.said(ValueError("database is locked")) == ""


def test_the_self_check_says_the_disk_is_full_not_to_move_the_folder(settings, monkeypatch):
    monkeypatch.setattr(doctor.Path, "write_text", lambda *a, **k: (_ for _ in ()).throw(NO_SPACE))
    check = doctor._folders(settings)
    assert check.state == doctor.PROBLEM and "disk is full" in check.text
    assert "Free some space" in check.todo and "Move" not in check.todo


def test_a_click_while_the_database_is_held_doesnt_hold_up_the_other_pages(settings, loaded, monkeypatch):
    monkeypatch.setattr(store_module, "BUSY_TIMEOUT_SECONDS", 3)
    email_id = loaded.list_emails(limit=1)[0].id
    replies = {}
    with TestClient(create_app(settings, loaded)) as client:
        client.get("/health")
        other = sqlite3.connect(settings.db_path, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")
        try:
            click = threading.Thread(target=lambda: replies.update(done=client.post(f"/api/mail/{email_id}/done", json={"done": True}, headers=PAGE)))
            click.start()
            time.sleep(0.3)
            assert client.get("/static/app.css").status_code == 200
            assert click.is_alive(), "answered while the click still waits"
            click.join(30)
        finally:
            other.execute("ROLLBACK")
            other.close()
    assert replies["done"].status_code == 503 and replies["done"].json()["detail"] == trouble.BUSY


def test_a_sync_stamped_in_the_future_doesnt_stop_the_automatic_ones(store):
    now = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    store.set_state(outlook_sync.AUTO_KEY, "1")
    ahead = (now + timedelta(days=365)).isoformat()
    store.set_state(outlook_sync.LAST_SYNC_KEY, ahead)
    store.set_state(outlook_sync.CALENDAR_LAST_KEY, ahead)
    assert outlook_sync.due(store, now) and outlook_sync.calendar_due(store, now)


def test_microsoft_365_is_asked_for_recent_mail_after_the_clock_was_ahead(store, settings):
    now = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    store.set_state("last_sync_at", (now + timedelta(days=365)).isoformat())
    assert overnight.graph_since(store, settings, now) == now - timedelta(hours=settings.lookback_hours)
    store.set_state("last_sync_at", (now - timedelta(hours=1)).isoformat())
    assert overnight.graph_since(store, settings, now) == now - timedelta(hours=1)


def test_the_sample_never_replaces_mail_that_came_in_since_it_was_asked_for(store, settings, monkeypatch):
    """Another run stores the first real mail between the page's look and the clearing."""
    from controller_inbox import web

    real = cli.load_sample

    def meanwhile(*args, **kwargs):
        drop(settings, 3)
        assert len(folder_mail.ingest_folder(store, settings)) == 3
        return real(*args, **kwargs)

    monkeypatch.setattr(web, "load_sample", meanwhile)
    with TestClient(create_app(settings, store)) as client:
        reply = client.post("/api/settings/sample", json={}, headers=PAGE)
    assert reply.status_code == 409, json.dumps(reply.json())
    assert store.real_mail_count() == 3


def test_a_press_that_came_to_nothing_is_said_to_be_so(client, monkeypatch):
    monkeypatch.setattr(services, "set_task_status", lambda *a, **k: (_ for _ in ()).throw(LOCKED))
    page = client.post("/actions/any/complete", headers={"accept": "text/html", "origin": "http://testserver"})
    assert page.status_code == 503 and "may not have been saved" in page.text
    monkeypatch.setattr(Store, "counts", lambda self: (_ for _ in ()).throw(LOCKED))
    read = client.get("/inbox", headers={"accept": "text/html"})
    assert read.status_code == 503 and "may not have been saved" not in read.text


def test_a_file_where_a_folder_belongs_is_said_in_words(settings):
    """A file named like CloseDesk's inbox folder: the run said "[Errno 20] Not a directory"."""
    from controller_inbox import web

    settings.inbox_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(settings.inbox_dir, ignore_errors=True)
    settings.inbox_dir.write_text("not a folder", encoding="utf-8")
    job = web.ProcessJob()
    job._run(lambda progress: settings.inbox_incoming.mkdir(parents=True, exist_ok=True))
    assert job.state == "error" and "Errno" not in job.error, job.error
    assert str(settings.inbox_dir) in job.error and "there is a file by that name" in job.error


def test_a_file_that_is_only_already_there_isnt_taken_for_that(tmp_path):
    (tmp_path / "a.eml").write_text("x", encoding="utf-8")
    assert trouble.folder_blocked(FileExistsError(errno.EEXIST, "File exists", str(tmp_path / "a.eml"))) == ""
    assert trouble.folder_blocked(ValueError("x")) == ""
