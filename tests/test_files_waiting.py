"""Mail dropped in the folder and not read yet: both Today pages say how many files wait, and nothing of what they are."""

from __future__ import annotations

import os
from email.message import EmailMessage

import pytest

from controller_inbox import folder_mail, services, unread_files
from helpers import PAGE

IDLE = {"state": "idle"}


def _drop(settings, name: str, *, subject: str = "Account 88812345") -> None:
    mail = EmailMessage()
    mail["From"], mail["To"], mail["Subject"], mail["Message-ID"] = "Rita Lowe <rita@keystoneframing.com>", "me@taz.com", subject, f"<{name}@keystoneframing.com>"
    mail.set_content("Please call me about the framing.")
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    path = settings.inbox_incoming / f"{name}.eml"
    path.write_bytes(bytes(mail))
    os.utime(path, (1_790_000_000, 1_790_000_000))  # copied in long ago


@pytest.fixture
def app(client):
    return lambda path: client.get(path, headers=PAGE)


def test_both_views_say_how_many_wait_and_not_what_they_are(app, settings):
    before = app("/api/state").json()
    assert before["files_waiting"] == 0 and app("/api/focus").json()["today"]["files_waiting"] == "" and "to be read" not in app("/").text
    for n in range(4):
        _drop(settings, f"secret-{n}")
    (settings.inbox_incoming / "secret-0.pdf").write_bytes(b"%PDF-1.4")  # beside its message: read with it
    state, focus, classic = app("/api/state"), app("/api/focus"), app("/").text
    assert state.json()["files_waiting"] == 4 and state.json()["version"] != before["version"]
    assert focus.json()["today"]["files_waiting"] == "4 files are waiting to be read."
    assert "4 files are waiting to be read." in classic
    for said in (state.text, focus.text, classic):
        assert "secret-" not in said and "88812345" not in said


def test_one_file_and_none_once_it_is_read(app, settings, loaded):
    _drop(settings, "one")
    assert app("/api/focus").json()["today"]["files_waiting"] == "1 file is waiting to be read."
    folder_mail.ingest_folder(loaded, settings)
    assert app("/api/state").json()["files_waiting"] == 0


def test_a_run_that_reads_them_is_not_told_as_waiting(settings, store):
    _drop(settings, "one")
    assert services.files_waiting(store, settings, {"state": "running"}) == 0
    assert services.files_waiting(store, settings, IDLE) == 1


def test_counting_opens_no_file(settings, store, monkeypatch):
    _drop(settings, "one")

    def refuse(*_args, **_kwargs):
        raise AssertionError("a file was opened")

    monkeypatch.setattr("pathlib.Path.open", refuse)
    monkeypatch.setattr("pathlib.Path.read_bytes", refuse)
    assert services.files_waiting(store, settings, IDLE) == 1


def test_files_dealt_with_that_could_not_be_moved_are_not_waiting(settings, store, monkeypatch):
    """Read, or named as unreadable, and still in the drop folder: the next run looks at them again, and nobody waits."""
    _drop(settings, "read")
    bad = settings.inbox_incoming / "bad.eml"
    bad.write_bytes(b"\x00\x01 no email")
    os.utime(bad, (1_790_000_000, 1_790_000_000))
    monkeypatch.setattr(folder_mail, "_move_all", lambda _to, paths: [None] * len(paths))
    folder_mail.ingest_folder(store, settings)
    assert len(list(settings.inbox_incoming.glob("*.eml"))) == 2
    assert services.files_waiting(store, settings, IDLE) == 0
    unread_files.ok(store, "9999")  # OK on Today: still no news
    assert services.files_waiting(store, settings, IDLE) == 0
    folder_mail.ingest_folder(store, settings, should_stop=lambda: True)  # a run stopped before it got to them
    assert services.files_waiting(store, settings, IDLE) == 0
    _drop(settings, "read", subject="Another email saved under that name")
    _drop(settings, "new")
    assert services.files_waiting(store, settings, IDLE) == 2


@pytest.mark.browser
def test_the_open_page_says_so_by_itself(site, page, settings):
    page.goto(f"{site}/app")
    page.locator("#reader .came-in").first.wait_for()
    assert page.locator("#reader .files-waiting").count() == 0
    _drop(settings, "one")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.locator("#reader .files-waiting", has_text="1 file is waiting to be read.").wait_for()
