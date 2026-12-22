"""What CloseDesk has under way when it is to stop (under_way.py): Update now waits for it and says what it is, closing
the window asks with the same words, and nothing is cut off without a word."""

from __future__ import annotations

import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from controller_inbox import app_window, backups, chats, under_way, updates, version, web
from helpers import PAGE
from liveserver import serving

SAME = {"origin": "http://testserver"}


@pytest.fixture
def app(settings, store, tmp_path, monkeypatch):
    """CloseDesk as a download started by its launcher, which Update now can stop."""
    folder = tmp_path / "CloseDesk folder"
    folder.mkdir()
    (folder / ".git_archival.txt").write_text(f"commit: {'a' * 40}\ndate: 2026-11-13\n", encoding="utf-8")
    monkeypatch.setattr(version, "ROOT", folder)
    monkeypatch.setenv(updates.LAUNCHER_ENV, "1")
    app = web.create_app(settings, store)
    app.state.stops = []
    app.state.stop_server = lambda: app.state.stops.append(1)
    return app


class Held:
    """Stands in for something slow: says when it began, and goes on until let go."""

    def __init__(self, gives) -> None:
        self.gives, self.began, self.let_go = gives, threading.Event(), threading.Event()

    def __call__(self, *_args, **_options):
        self.began.set()
        self.let_go.wait(20)
        return self.gives() if callable(self.gives) else self.gives


def _slow_backup(monkeypatch, tmp_path):
    made = tmp_path / "closedesk-backup-2026-11-16-080000.zip"
    made.write_bytes(b"zip")
    held = Held((made, "Made."))
    monkeypatch.setattr(backups, "make_zip", held)
    return held


def _slow_answer(monkeypatch, tmp_path):
    held = Held(None)

    def stream(*_args, **_options):
        held()
        yield {"type": "delta", "text": "All of it."}
        yield {"type": "done"}

    monkeypatch.setattr(web, "answer_stream", stream)
    return held


def _slow_file(monkeypatch, tmp_path):
    held = Held({"filename": "scan.pdf", "replaced": False})
    monkeypatch.setattr(chats, "add_file", held)
    return held


def _backup(client, store):
    return client.post("/api/backup", headers=PAGE)


def _classic_backup(client, store):
    return client.get("/backup.zip", headers=SAME)


def _answer(client, store):
    return client.post("/chat", headers=PAGE, json={"message": "What is due?"})


def _file(client, store):
    chat = client.post("/chats", headers=PAGE).json()["id"]
    return client.post(f"/chats/{chat}/files", headers=PAGE, files={"files": ("scan.pdf", b"%PDF", "application/pdf")})


@pytest.mark.parametrize(
    "slow, ask, doing",
    [
        (_slow_backup, _backup, "making a backup"),
        (_slow_backup, _classic_backup, "making a backup"),
        (_slow_answer, _answer, "writing an answer"),
        (_slow_file, _file, "adding a file to a conversation"),
    ],
)
def test_update_now_waits_and_closing_the_window_asks_in_the_same_words(app, store, monkeypatch, tmp_path, slow, ask, doing):
    # Update now said "Your mail and settings are kept" and cut these off seconds later; closing the window didn't ask.
    held = slow(monkeypatch, tmp_path)
    still = f"CloseDesk is still {doing}."
    replies: list = []
    with serving(app) as base:
        client = TestClient(app)
        thread = threading.Thread(target=lambda: replies.append(ask(client, store)))
        thread.start()
        assert held.began.wait(10)
        other = TestClient(app)
        waits = f"{still} It can update once that is done."
        refused = other.post("/api/update", headers=PAGE)
        assert refused.status_code == 409 and refused.json()["detail"] == waits
        classic = other.post("/settings/update", headers=SAME)
        assert classic.status_code == 409 and waits in classic.text
        view = other.get("/api/update/question", headers=PAGE).json()
        assert view["busy"] is True and view["busy_message"] == waits and waits.endswith(view["busy_end"])
        assert app_window._working(base + "/").startswith(f"{still} Close it anyway? ")
        assert app.state.stops == [] and other.get("/process/status").json()["state"] != "running", "not a mail run"

        held.let_go.set()
        thread.join(20)
        assert replies[0].status_code == 200
        assert app_window._working(base + "/") == "", "done: closing asks nothing"
        assert other.post("/api/update", headers=PAGE).status_code == 200 and app.state.stops == [1]


def test_a_reply_being_written_holds_update_now_back_too(app, loaded, monkeypatch):
    held = Held({"text": "Hello"})
    monkeypatch.setattr(web, "draft_reply", held)
    client = TestClient(app)
    thread = threading.Thread(target=lambda: client.post(f"/inbox/{loaded.list_emails(limit=1)[0].id}/draft", headers=PAGE, json={}))
    thread.start()
    assert held.began.wait(10)
    refused = TestClient(app).post("/api/update", headers=PAGE)
    held.let_go.set()
    thread.join(20)
    assert refused.status_code == 409 and refused.json()["detail"].startswith("CloseDesk is still writing a reply.")
    assert app.state.work.kinds() == []


def test_nothing_that_would_be_cut_off_begins_once_closedesk_stops_to_update(app, monkeypatch, tmp_path):
    held = _slow_backup(monkeypatch, tmp_path)
    client = TestClient(app)
    assert client.post("/api/update", headers=PAGE).status_code == 200
    for reply in (_backup(client, None), _answer(client, None), _file(client, None)):
        assert reply.status_code == 409 and reply.json()["detail"] == under_way.STOPPING
    assert not held.began.is_set()


def test_an_update_the_mail_holds_back_leaves_the_rest_usable(app, monkeypatch, tmp_path):
    release = threading.Event()
    app.state.job.start(lambda progress: release.wait(20))
    try:
        assert updates.stop_to_update(app.state, "idle") == updates.BUSY, "a run that began after the page looked"
        assert app.state.work.begin("backup")
        app.state.work.end("backup")
    finally:
        release.set()


def test_a_request_that_fails_holds_nothing_back(app, monkeypatch):
    def fails(*_args):
        raise RuntimeError("No room.")

    monkeypatch.setattr(backups, "make_zip", fails)
    client = TestClient(app)
    assert _backup(client, None).status_code == 507 and _classic_backup(client, None).status_code == 507
    assert app.state.work.kinds() == []


@pytest.mark.parametrize(
    "about, stage, says, never",
    [
        ({"kind": "vision"}, "vision", "ask for the rest again", "picked up"),
        (None, "vision", "the next Process new mail goes on with the rest", "picked up"),
        ({"kind": "sort"}, "sorting", "go on with the rest in Settings", "picked up"),
        ({"kind": "startup", "auto": True}, "reading", "picked up the next time CloseDesk opens", "ask"),
    ],
)
def test_closing_promises_only_what_opening_again_does(app, about, stage, says, never):
    # Closed while the vision model read a scan, "what it hasn't finished is picked up the next time CloseDesk opens":
    # opening reads no scans, so 2 pages of 6 stayed 2 of 6.
    release = threading.Event()

    def run(progress):
        progress(stage, 1, 6, "")
        release.wait(20)

    app.state.job.start(run, about=about)
    try:
        while app.state.job.snapshot()["stage"] != stage:
            time.sleep(0.01)
        closing = TestClient(app).get("/process/status").json()["closing"]
        assert "Close it anyway?" in closing and says in closing and never not in closing
    finally:
        release.set()


def test_several_things_at_once_are_all_named():
    asked = under_way.close_question(["mail", "backup"])
    assert asked.startswith("CloseDesk is still processing mail and making a backup. Close it anyway? ")
    assert "Making a backup: it isn't there yet" in asked
    assert under_way.update_waits(["mail", "backup", "answer"]).startswith(
        "CloseDesk is still processing mail, making a backup and writing an answer."
    )


def test_what_a_backup_cut_off_left_is_gone_with_the_next_opening(settings, store):
    # Half a gigabyte stayed until some later copy was made. One being written now (the scheduled run's) stays.
    folder = backups.folder(settings)
    folder.mkdir(parents=True, exist_ok=True)
    left, now = folder / "closedesk-backup-2026-11-16-080000.zip.0123abcd.part", folder / "closedesk-2026-11-16.db.0123abcd.part"
    for path in (left, now):
        path.write_bytes(b"half")
    os.utime(left, (time.time() - 7200,) * 2)
    backups.daily(store, settings)  # no mail: no copy is made
    assert not left.exists() and now.exists()
