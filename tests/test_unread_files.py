"""A dropped file that can't be read is named on Today, with what to do, until OK."""

import json

import pytest
from fastapi.testclient import TestClient

from controller_inbox import folder_mail, services, unread_files, web
from controller_inbox.web import create_app


@pytest.fixture
def client(store, settings):
    return TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})


def drop(store, settings, *names, content=b"this is not an Outlook file"):
    settings.ensure_data_dir()
    for name in names:
        (settings.inbox_incoming / name).write_bytes(content)
    report = {}
    folder_mail.ingest_folder(store, settings, report=report)
    return report


def panel(store, settings):
    return next((row for row in services.not_read(store, settings) if row.get("files_to")), None)


def test_it_is_named_on_today_until_ok(store, settings, client):
    drop(store, settings, "RE Budget.msg")
    row = client.get("/api/state").json()["not_read"][0]
    assert row["title"] == "A file couldn't be read" and str(settings.inbox_failed) in row["text"]
    assert row["items"] == [{"title": "RE Budget.msg", "text": "Open it in Outlook, save it again and drop in the new copy. If it doesn't open there either, ask for it to be sent again."}]
    page = client.get("/").text
    assert "RE Budget.msg" in page and "Open the folder" in page
    drop(store, settings)  # another run keeps it
    assert panel(store, settings)
    # One that came after the page was drawn isn't dismissed with it.
    drop(store, settings, "Later.msg")
    client.post("/api/files-not-read/ok", json={"to": row["files_to"]})
    assert [item["title"] for item in panel(store, settings)["items"]] == ["Later.msg"]
    today = TestClient(create_app(settings, store)).get("/").text
    assert 'title="The files stay in their folder.">Take off Today</button>' in today and ">OK</button>" not in today
    client.post("/files-not-read/ok", data={"to": panel(store, settings)["files_to"]})
    assert panel(store, settings) is None
    assert (settings.inbox_failed / "RE Budget.msg").exists(), "OK removes nothing"


def test_one_taken_out_of_the_folder_has_been_dealt_with(store, settings):
    drop(store, settings, "a.msg", "b.msg")
    (settings.inbox_failed / "a.msg").unlink()
    assert [item["title"] for item in panel(store, settings)["items"]] == ["b.msg"]


@pytest.mark.parametrize("name", ["old mail.pst", "me.OST", "Archive.olm"])
def test_an_outlook_archive_is_no_email(store, settings, name):
    report = drop(store, settings, name)
    assert store.counts()["emails"] == 0 and [row["file"] for row in report["failed"]] == [name]
    assert panel(store, settings)["items"][0]["text"].startswith("This is a whole Outlook archive. CloseDesk reads single emails")
    assert (settings.inbox_failed / name).exists() and "save it again" not in (settings.inbox_failed / f"{name}.why.txt").read_text(encoding="utf-8")


def test_a_damaged_note_shows_nothing(store, settings):
    for bad in ("{", "3", json.dumps([{"file": "x"}, 4])):
        store.set_state(unread_files.STATE_KEY, bad)
        assert unread_files.view(store, settings) is None


def test_open_the_folder(store, settings, client, monkeypatch):
    opened = []
    monkeypatch.setattr(web, "open_file", opened.append)
    assert client.post("/files-not-read/open").json()["ok"] and opened == [settings.inbox_failed]
    assert TestClient(create_app(settings, store)).post("/files-not-read/open").status_code == 403


def test_the_drop_folder_opens_from_where_it_is_named(store, settings, client, monkeypatch):
    opened = []
    monkeypatch.setattr(web, "open_file", opened.append)
    said = client.post("/drop-folder/open").json()
    assert said["ok"] and "Process new mail" in said["message"] and opened == [settings.inbox_incoming] and settings.inbox_incoming.is_dir()
    assert TestClient(create_app(settings, store)).post("/drop-folder/open").status_code == 403
    for page in ("/", "/settings"):
        assert 'data-action="open-drop-folder"' in client.get(page).text


def test_an_empty_drop_folder_was_read_too(store, settings):
    settings.ensure_data_dir()
    folder_mail.ingest_folder(store, settings)
    assert store.get_state("last_folder_ingest")


def test_a_drop_folder_that_cant_be_made_is_named_instead_of_a_fault(settings, client, monkeypatch):
    settings.inbox_dir = settings.data_dir / "a file"
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.inbox_dir.write_text("in the way")
    said = client.post("/drop-folder/open").json()
    assert said == {"ok": False, "message": f"The folder didn't open. It is {settings.inbox_incoming}."}
