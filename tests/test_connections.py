"""What is connected, in one line each (connections.py): the same in the side bar of both views and on top of Settings.
Something that was never set up, or is switched off, is no fault; what stopped working is, and says where to put it right."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import connections, outlook_desktop, outlook_sync, web

NO_MODEL = SimpleNamespace(active=False, mode="auto", model="", elsewhere="")


@pytest.fixture
def ready(monkeypatch):
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")


def _lines(store, settings, model=NO_MODEL):
    return {line["id"]: line for line in connections.lines(store, settings, model)}


def test_nothing_set_up_is_no_fault(store, settings, ready):
    lines = _lines(store, settings)
    assert list(lines) == ["mail", "calendar", "model"]
    assert {line["state"] for line in lines.values()} == {"off"}
    assert lines["mail"]["action"] == {"id": "connect", "label": "Connect to Outlook"}


def test_a_computer_without_outlook_isnt_told_to_connect_it(store, settings, monkeypatch):
    monkeypatch.setattr(outlook_desktop, "available", lambda: "Reading Outlook needs Windows.")
    lines = _lines(store, settings)
    assert (lines["mail"]["state"], lines["mail"]["word"]) == ("on", "Drop folder")
    assert lines["calendar"]["state"] == "off" and lines["calendar"]["action"] is None


def test_mail_connected_and_the_calendar_not_are_two_things(store, settings, ready):
    outlook_sync.connect(store, calendar=False)
    lines = _lines(store, settings)
    assert (lines["mail"]["state"], lines["calendar"]["state"]) == ("on", "off")
    outlook_sync.connect(store, calendar=True)
    assert _lines(store, settings)["calendar"]["state"] == "on"


def test_a_sync_that_didnt_work_says_why_and_offers_another(store, settings, ready):
    outlook_sync.connect(store, calendar=True)
    outlook_sync.note_failure(store, "Outlook is asking for a password.")
    mail = _lines(store, settings)["mail"]
    assert mail["state"] == "trouble" and "Outlook is asking for a password." in mail["said"]
    assert mail["action"] == {"id": "sync", "label": "Try again"}


def test_a_model_on_another_computer_is_said(store, settings):
    model = _lines(store, settings, SimpleNamespace(active=True, mode="auto", model="small-one", elsewhere="10.0.0.5"))["model"]
    assert model["state"] == "on" and "10.0.0.5" in model["said"] and "not on this computer" in model["said"]


def test_both_views_say_the_same(store, settings, ready):
    outlook_sync.connect(store, calendar=False)
    client = TestClient(web.create_app(settings, store))
    said = {line["said"] for line in client.get("/api/state", headers={"X-CloseDesk": "1"}).json()["standing"]}
    for page in ("/", "/settings", "/bills"):
        html = client.get(page).text.replace("&#39;", "'")
        assert all(words in html for words in said), page


def test_only_addresses_that_are_there_are_asked(store, settings):
    app = web.create_app(settings, store)
    client = TestClient(app)
    there = [part for part in ("model", "outlook") if client.get(f"/api/setup/{part}", headers={"X-CloseDesk": "1"}).status_code == 200]
    assert client.get("/api/state", headers={"X-CloseDesk": "1"}).json()["setup"] == there
