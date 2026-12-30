"""What is connected, in one line each (connections.py): the same in the side bar of both views and on top of Settings.
Something that was never set up, or is switched off, is no fault; what stopped working is, and says where to put it right."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import connections, first_setup, outlook_desktop, outlook_found, outlook_state, outlook_sync, web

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


class _DamagedCalendar:
    """An Outlook whose mail is read and whose calendar isn't, until it is ``mended``."""

    mended = False

    def folders(self):
        return [outlook_desktop.FolderInfo("Inbox", "s", "Inbox", 1, True, False)]

    def account(self):
        return "me@ourco.com"

    def scan(self, path, since):
        return []

    def calendar(self, *_window):
        if self.mended:
            return []
        raise outlook_desktop.OutlookError("Outlook's calendar couldn't be read just now (The folder is damaged).")


def test_a_calendar_that_cant_be_read_is_trouble_until_it_is(store, settings, ready):
    outlook_sync.connect(store, calendar=True)
    broken, now = _DamagedCalendar(), datetime.now(timezone.utc)
    outlook_sync.sync(store, settings, broken, now=now)
    lines = _lines(store, settings)
    assert lines["mail"]["state"] == "on"
    assert lines["calendar"]["state"] == "trouble" and "The folder is damaged" in lines["calendar"]["said"]
    assert "It hasn't been read yet." in lines["calendar"]["said"] and lines["calendar"]["action"] == {"id": "sync", "label": "Try again"}
    # Read once, long ago: when is said, not that all is well.
    store.set_state(outlook_sync.CALENDAR_LAST_KEY, "2026-01-20T15:00:00+00:00")
    outlook_sync.sync(store, settings, broken, now=now + timedelta(minutes=1))
    calendar = _lines(store, settings)["calendar"]
    assert calendar["state"] == "trouble" and "Your calendar was last read Jan 20" in calendar["said"]
    broken.mended = True
    outlook_sync.sync(store, settings, broken, now=now + timedelta(minutes=2))
    assert _lines(store, settings)["calendar"]["state"] == "on"


@pytest.mark.parametrize("stop", [outlook_sync.disconnect, lambda store: outlook_sync.set_calendar(store, False)])
def test_the_trouble_goes_with_the_calendar(store, settings, ready, stop):
    outlook_sync.connect(store, calendar=True)
    outlook_sync.sync(store, settings, _DamagedCalendar())
    stop(store)
    assert _lines(store, settings)["calendar"]["state"] == "off"
    outlook_sync.connect(store, calendar=True)
    assert _lines(store, settings)["calendar"]["state"] == "on"


def test_turned_off_while_it_was_read_it_is_no_trouble(store, settings, ready):
    class Outlook(_DamagedCalendar):
        def calendar(self, *window):
            outlook_sync.set_calendar(store, False)
            super().calendar(*window)

    outlook_sync.connect(store, calendar=True)
    outlook_sync.sync(store, settings, Outlook())
    assert outlook_sync.calendar_failure(store) == {}


def test_when_outlook_wasnt_read_at_all_neither_was_the_calendar(store, settings, ready):
    outlook_sync.connect(store, calendar=True)
    outlook_sync.note_failure(store, "Outlook is closed.")
    calendar = _lines(store, settings)["calendar"]
    assert calendar["state"] == "trouble" and "your calendar wasn't read either" in calendar["said"]


def test_microsoft_365_waits_for_a_sign_in(store, settings):
    settings.azure_client_id = "configured"
    mail = _lines(store, settings)["mail"]
    assert (mail["state"], mail["word"]) == ("off", "Not signed in") and "waits for you to sign in" in mail["said"]
    assert mail["action"] == {"id": "sign-in", "label": "Sign in to Microsoft 365"}
    assert 'href="#outlook">Sign in to Microsoft 365' in TestClient(web.create_app(settings, store)).get("/settings").text
    settings.token_cache_path.write_text("{}", encoding="utf-8")  # what a sign-in leaves
    assert _lines(store, settings)["mail"]["word"] == "Connected"


def test_microsoft_365_set_up_by_it_is_connected_once_mail_was_read(store, settings):
    settings.azure_client_id, settings.azure_client_secret = "configured", "secret"
    mail = _lines(store, settings)["mail"]
    assert (mail["state"], mail["word"], mail["action"]) == ("off", "Not read yet", None)
    store.set_state("last_sync_at", "2026-10-20T15:00:00+00:00")
    assert _lines(store, settings)["mail"]["word"] == "Connected"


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


def test_the_first_set_up_says_what_is_wrong_in_the_same_words(store, settings, ready):
    outlook_sync.connect(store, calendar=True)
    store.set_state(outlook_sync.CALENDAR_ERROR_KEY, '{"at": "2026-10-20T15:00:00+00:00", "error": "Outlook is asking for a password."}')
    client = TestClient(web.create_app(settings, store), headers={"X-CloseDesk": "1"})
    now = client.get("/api/setup").json()
    said = {line["id"]: line["said"] for line in now["standing"]}
    assert now["outlook"]["calendar"]["said"] == said["calendar"] and said["calendar"].startswith("Outlook is asking for a password.")
    store.set_state(outlook_sync.LAST_ERROR_KEY, '{"at": "2026-10-20T15:00:00+00:00", "error": "Outlook didn\'t answer."}')
    now = client.get("/api/setup").json()
    assert now["outlook"]["state"] == "failed" and now["outlook"]["said"] == now["standing"][0]["said"]
    assert now["standing"] == client.get("/api/state").json()["standing"]


def test_the_first_set_up_knows_of_microsoft_365(store, settings, ready):
    """It asked to connect classic Outlook, beside a side bar saying that Microsoft 365 waits for a sign-in."""
    settings.azure_client_id, settings.azure_client_secret = "configured", ""
    now = TestClient(web.create_app(settings, store), headers={"X-CloseDesk": "1"}).get("/api/setup").json()
    assert now["outlook"]["state"] == "microsoft_365" and now["outlook"]["action"] is None
    assert now["outlook"]["said"] == now["standing"][0]["said"] and "waits for you to sign in" in now["outlook"]["said"]


def test_the_first_set_up_says_a_model_runs_on_another_computer(settings, monkeypatch):
    model = SimpleNamespace(active=True, reachable=True, mode="auto", model="small-one", elsewhere="10.0.0.5")
    monkeypatch.setattr(first_setup, "check_model", lambda _settings: model)
    monkeypatch.setattr(type(settings), "llm_mode", property(lambda self: "auto"))
    now = first_setup.model_now(settings)
    assert now["state"] == "elsewhere" and "10.0.0.5, not on this computer" in now["said"] and now["model"] == "small-one"


def test_only_addresses_that_are_there_are_asked(store, settings):
    app = web.create_app(settings, store)
    client = TestClient(app)
    there = [part for part in ("model",) if client.get(f"/api/setup/{part}", headers={"X-CloseDesk": "1"}).status_code == 200]
    assert client.get("/api/state", headers={"X-CloseDesk": "1"}).json()["setup_parts"] == there


WINDOWS = {"windows": True, "classic": True, "new": False, "uses_new": False, "set_up": True, "blocked": ""}


@pytest.mark.parametrize(("found", "failure", "job", "state", "word"), [
    ({**WINDOWS, "running": True}, None, {}, "on", "Connected"),
    ({**WINDOWS, "running": False}, None, {}, "off", "Outlook is closed"),
    ({**WINDOWS, "running": True}, "offline", {}, "on", "Connected"),
    ({**WINDOWS, "running": True}, "blocked", {}, "trouble", "Needs a look"),
    ({**WINDOWS, "running": True}, "closed", {}, "on", "Connected"),  # it is open again: the next look brings the mail
    ({**WINDOWS, "classic": False, "new": True, "running": False}, "other", {}, "trouble", "Needs a look"),
])
def test_the_lines_say_of_outlook_what_its_own_state_says(store, settings, ready, monkeypatch, found, failure, job, state, word):
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(**found))
    outlook_sync.connect(store, calendar=True)
    store.set_state(outlook_sync.LAST_SYNC_KEY, "2026-01-20T15:00:00+00:00")
    store.set_state(outlook_sync.CALENDAR_LAST_KEY, "2026-01-20T15:00:00+00:00")
    if failure:
        outlook_sync.note_failure(store, "Outlook said something.", kind=failure)
    lines, now = _lines(store, settings), outlook_state.now(store, settings, job)
    assert (lines["mail"]["state"], lines["mail"]["word"], lines["mail"]["said"]) == (state, word, now["said"])
    assert (lines["mail"]["action"] or {}).get("label") == (now["action"] or {}).get("label")
    assert lines["calendar"]["state"] == state and lines["calendar"]["said"].endswith(now["calendar"]["said"])
    assert "Needs a look" not in {line["word"] for line in lines.values() if line["state"] != "trouble"}


def test_a_first_reading_says_how_far_it_is(store, settings, ready):
    outlook_sync.connect(store, calendar=False)
    assert _lines(store, settings)["mail"]["word"] == "Not read yet"
    job = {"state": "running", "stage": "outlook", "total": 40, "done": 1, "note": "Copying from Inbox"}
    mail = {line["id"]: line for line in connections.lines(store, settings, NO_MODEL, job)}["mail"]
    assert (mail["state"], mail["word"]) == ("busy", "Reading 0%") and "0 of 40" in mail["said"]


def test_the_coming_days_read_again_end_a_calendars_trouble(store, settings, ready):
    """The whole calendar is read once an hour, the coming days with every sync: read, the calendar isn't in trouble."""
    outlook_sync.connect(store, calendar=True)
    outlook, now = _DamagedCalendar(), datetime.now(timezone.utc)
    for minutes, mended, state in ((0, True, "on"), (5, False, "trouble"), (10, True, "on")):
        outlook.mended = mended
        outlook_sync.sync(store, settings, outlook, now=now + timedelta(minutes=minutes))
        assert _lines(store, settings)["calendar"]["state"] == state, minutes
