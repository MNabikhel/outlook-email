"""How the connection to Outlook stands (outlook_state.py) and /api/setup/outlook: what is said before the yes, while
mail is read, and when something is in the way; what counts as a yes; that asking opens nothing. Outlook is a
stand-in here, and so is what is found on the computer."""

from __future__ import annotations

import json
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import outlook_desktop, outlook_found, outlook_state, outlook_sync, web
from controller_inbox.outlook_found import Found
from helpers import PAGE
from test_outlook_sync import FakeOutlook

HERE = {"windows": True, "classic": True, "new": False, "uses_new": False, "running": True, "set_up": True, "blocked": ""}
IDLE = {"state": "idle", "stage": "", "done": 0, "total": 0, "about": None}
KEYS = {"state", "said", "action", "percent", "mail", "calendar", "mailboxes"}


@pytest.fixture
def computer(monkeypatch):
    """A Windows computer with classic Outlook, until a test says otherwise; opening Outlook fails the test unless it
    sets ``computer["outlook"]``."""
    here = {**HERE, "outlook": None, "opened": 0}

    @contextmanager
    def connect(**_options):
        here["opened"] += 1
        assert here["outlook"] is not None, "Outlook was opened"
        yield here["outlook"]

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", connect)
    monkeypatch.setattr(outlook_found, "look", lambda: Found(**{key: here[key] for key in HERE}))
    return here


def state(store, settings, job=IDLE):
    answer = outlook_state.now(store, settings, job)
    assert set(answer) == KEYS and answer["state"] in outlook_state.STATES and answer["said"].endswith((".", ")"))
    return answer


def done(client):
    for _ in range(400):
        if client.app.state.job.snapshot()["state"] != "running":
            return client.app.state.job.snapshot()
        time.sleep(0.05)
    raise AssertionError("still running")


@pytest.mark.parametrize("here, expected", [
    ({"windows": False, "classic": False}, "needs_yes"),  # the reader works: a stand-in for Windows, as the tests are
    ({"classic": False}, "no_outlook"),
    ({"classic": False, "new": True}, "new_outlook_only"),
    ({"new": True, "uses_new": True}, "needs_yes"),
    ({"set_up": False}, "failed"),
    ({"set_up": None}, "needs_yes"),
    ({"running": False}, "needs_yes"),
    ({"blocked": "IT stops programs from copying mail."}, "blocked"),
    ({}, "needs_yes"),
])
def test_before_the_yes_it_says_what_is_on_the_computer_and_opens_nothing(store, settings, computer, here, expected):
    computer.update(here)
    client = TestClient(web.create_app(settings, store))
    for reply in (client.get("/api/setup/outlook", headers=PAGE), client.post("/api/setup/outlook", headers=PAGE, json={"do": "again"})):
        answer = reply.json()
        assert reply.status_code == 200 and answer["state"] == expected, answer
        assert answer["mail"] == {"on": False, "read": 0} and answer["mailboxes"] == [] and not answer["calendar"]["on"]
    assert computer["opened"] == 0 and not outlook_sync.config(store)["consent"]
    assert (answer["action"] or {}).get("id") == {"needs_yes": "connect", "failed": "again"}.get(expected, "drop")


def test_not_windows_is_said_even_with_an_old_yes_from_another_computer(store, settings, monkeypatch):
    monkeypatch.setattr(outlook_desktop, "available", lambda: "Reading Outlook directly works on Windows.")
    monkeypatch.setattr(outlook_found, "look", lambda: Found(**{**HERE, "windows": False, "classic": False}))
    assert state(store, settings)["state"] == "not_windows"
    outlook_sync.connect(store, calendar=False)
    assert state(store, settings)["state"] == "not_windows"


def test_one_yes_reads_the_mail_and_the_calendar_only_with_its_own(store, settings, computer):
    computer["outlook"] = outlook = FakeOutlook()
    outlook.add("e1", "Invoice INV-7741 from Northwind", minutes=(datetime(2026, 10, 20, 15, tzinfo=timezone.utc) - datetime.now(timezone.utc)).total_seconds() / 60 + 1)
    outlook.calendar = lambda *_window: (_ for _ in ()).throw(AssertionError("the calendar was read without its yes"))
    client = TestClient(web.create_app(settings, store))
    answer = client.post("/api/setup/outlook", headers=PAGE, json={"do": "connect"})
    assert answer.status_code == 200 and answer.json()["mail"]["on"] and not answer.json()["calendar"]["on"]
    assert done(client)["state"] == "done"
    answer = client.get("/api/setup/outlook", headers=PAGE).json()
    assert answer["state"] == "connected" and answer["mail"]["read"] == 1 and answer["mailboxes"] == ["maya@taz.com"]


@pytest.mark.parametrize("calendar", ["false", "true", 1, None, "yes"])
def test_only_a_plain_true_is_the_calendars_yes(store, settings, computer, calendar):
    computer["running"] = False
    computer["outlook"] = FakeOutlook()
    client = TestClient(web.create_app(settings, store))
    client.post("/api/setup/outlook", headers=PAGE, json={"do": "connect", "calendar": calendar})
    assert outlook_sync.config(store)["consent"] and not outlook_sync.config(store)["calendar"]
    done(client)


def test_nothing_but_connect_pressed_on_this_page_is_a_yes(store, settings, computer):
    client = TestClient(web.create_app(settings, store))
    for body in ({}, {"do": ""}, {"do": True}, {"do": "Connect"}, {"do": ["connect"]}, {"calendar": True}):
        assert client.post("/api/setup/outlook", headers=PAGE, json=body).status_code == 400
    assert client.post("/api/setup/outlook", headers=PAGE, json={"do": "calendar_on"}).status_code == 409
    assert client.post("/api/setup/outlook", headers={"X-CloseDesk": "1", "Origin": "https://evil.example"}, json={"do": "connect"}).status_code == 403
    assert client.post("/api/setup/outlook", json={"do": "connect"}).status_code == 403, "without the page's own mark"
    assert client.get("/api/setup/outlook?do=connect", headers=PAGE).json()["state"] == "needs_yes"
    assert not outlook_sync.config(store)["consent"] and computer["opened"] == 0


@pytest.mark.parametrize("here", [{"classic": False}, {"classic": False, "new": True}, {"set_up": False}])
def test_a_yes_isnt_kept_for_an_outlook_that_isnt_there(store, settings, computer, here):
    computer.update(here)
    client = TestClient(web.create_app(settings, store))
    assert client.post("/api/setup/outlook", headers=PAGE, json={"do": "connect", "calendar": True}).status_code == 409
    assert client.post("/api/settings/outlook/connect", headers=PAGE, json={"agreed": True}).status_code == 409
    assert not outlook_sync.config(store)["consent"]


def test_connect_pressed_twice_keeps_the_calendars_yes(store, settings, computer):
    computer["outlook"] = outlook = FakeOutlook()
    outlook.calendar = lambda *_window: []
    client = TestClient(web.create_app(settings, store))
    client.post("/api/setup/outlook", headers=PAGE, json={"do": "connect", "calendar": True})
    agreed = outlook_sync.config(store)["consented_at"]
    client.post("/api/setup/outlook", headers=PAGE, json={"do": "connect"})
    done(client)
    cfg = outlook_sync.config(store)
    assert cfg["calendar"] and cfg["consented_at"] == agreed
    assert client.post("/api/setup/outlook", headers=PAGE, json={"do": "calendar_off"}).json()["calendar"]["on"] is False


def test_the_first_reading_says_how_far_it_is(store, settings, computer, monkeypatch):
    outlook_sync.connect(store, calendar=True)
    running = {**IDLE, "state": "running", "stage": "outlook", "about": {"kind": "outlook"}}
    answer = state(store, settings, running)
    assert answer["state"] == "reading" and answer["percent"] is None
    monkeypatch.setattr(store, "outlook_items", lambda: dict.fromkeys(range(50)))
    answer = state(store, settings, {**running, "done": 51, "total": 200})
    assert answer["state"] == "reading" and answer["percent"] == 25 and "50 of 200" in answer["said"]
    # Cut off and begun again, it counts on from there; and it is never whole before the last one is in.
    assert state(store, settings, {**running, "done": 1, "total": 150})["percent"] == 25
    monkeypatch.setattr(store, "outlook_items", lambda: dict.fromkeys(range(199)))
    assert state(store, settings, {**running, "done": 200, "total": 200})["percent"] == 99
    # Another run first (mail dropped in, the model): said, with nothing to press.
    answer = state(store, settings, {**IDLE, "state": "running", "stage": "model", "about": {"kind": "mail"}})
    assert answer["state"] == "reading" and answer["percent"] is None and answer["action"] is None
    # Once it was read whole, a later sync leaves it connected.
    store.set_state(outlook_sync.LAST_SYNC_KEY, datetime.now(timezone.utc).isoformat())
    assert state(store, settings, {**running, "done": 1, "total": 2})["state"] == "connected"


def test_outlook_closed_says_since_when_and_what_to_do(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    last = datetime.now(timezone.utc) - timedelta(days=2)
    store.set_state(outlook_sync.LAST_SYNC_KEY, last.isoformat())
    computer["running"] = False
    answer = state(store, settings)
    assert answer["state"] == "closed" and "Outlook was last read" in answer["said"] and answer["action"]["id"] == "again"
    # Open again: said at once, before the next sync.
    outlook_sync.note_failure(store, "Outlook isn't open.")
    failed = json.loads(store.get_state(outlook_sync.LAST_ERROR_KEY))
    store.set_state(outlook_sync.LAST_ERROR_KEY, json.dumps({**failed, "kind": "closed"}))
    computer["running"] = True
    assert state(store, settings)["state"] == "connected"


@pytest.mark.parametrize("kind, expected", [("busy", "failed"), ("other", "failed"), ("blocked", "blocked")])
def test_trouble_is_said_with_since_when(store, settings, computer, kind, expected):
    outlook_sync.connect(store, calendar=False)
    began = datetime.now(timezone.utc) - timedelta(hours=5)
    store.set_state(outlook_sync.LAST_ERROR_KEY, json.dumps({"at": datetime.now(timezone.utc).isoformat(), "since": began.isoformat(), "error": "Outlook is asking for a password. Type it in Outlook.", "kind": kind}))
    answer = state(store, settings)
    assert answer["state"] == expected and "password" in answer["said"] and " Since " in answer["said"] and answer["action"]["id"] == "again"


def test_outlook_that_was_just_read_is_here_whatever_the_look_says(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    store.set_state(outlook_sync.LAST_SYNC_KEY, datetime.now(timezone.utc).isoformat())
    computer.update({"classic": False, "blocked": "Blocked.", "set_up": False})
    assert state(store, settings)["state"] == "connected"
    outlook_sync.note_failure(store, "Outlook couldn't be read this time.")
    assert state(store, settings)["state"] == "no_outlook", "taken off since: said as that"


def test_a_rule_found_on_the_computer_isnt_blamed_once_outlook_was_read(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    store.set_state(outlook_sync.LAST_SYNC_KEY, datetime.now(timezone.utc).isoformat())
    outlook_sync.note_failure(store, "Outlook isn't open.")
    computer.update({"blocked": "Blocked.", "running": False})
    assert state(store, settings)["state"] == "closed"


def test_after_disconnecting_no_name_from_outlook_is_given_out(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    outlook_sync.remember_folders(store, FakeOutlook())
    outlook_sync.disconnect(store)
    client = TestClient(web.create_app(settings, store))
    shown = client.get("/api/settings", headers=PAGE).text + client.get("/api/setup/outlook", headers=PAGE).text
    assert "maya@taz.com" not in shown and "Inbox/Vendors" not in shown


def test_a_number_no_clock_has_is_refused_in_words(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    client = TestClient(web.create_app(settings, store))
    reply = client.post("/api/settings/outlook", headers={**PAGE, "Content-Type": "application/json"}, content='{"interval": 1e999}')
    assert reply.status_code == 400


def test_outlook_offline_is_connected_and_says_that_nothing_new_comes(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    store.set_state(outlook_sync.LAST_SYNC_KEY, datetime.now(timezone.utc).isoformat())
    outlook_sync.note_failure(store, outlook_desktop.WORK_OFFLINE, kind="offline")
    answer = state(store, settings)
    assert answer["state"] == "connected" and "offline" in answer["said"]


def test_outlook_that_stops_answering_isnt_said_to_be_read_for_ever(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    outlook_sync.note_stuck(store)
    running = {**IDLE, "state": "running", "stage": "outlook", "about": {"kind": "outlook"}, "done": 3, "total": 9, "note": "Copying from Inbox"}
    assert state(store, settings, {**running, "step_seconds": 400})["state"] == "failed"
    assert state(store, settings, {**running, "step_seconds": 2})["state"] == "reading", "it answers again, and reads on"


def test_the_ordering_after_the_first_reading_is_said(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    job = {**IDLE, "state": "running", "stage": "outlook", "about": {"kind": "outlook"}, "done": 9, "total": 9, "note": outlook_sync.IN_ORDER}
    answer = state(store, settings, job)
    assert answer["state"] == "reading" and answer["percent"] == 100 and "in order" in answer["said"]


def test_an_inbox_outlook_doesnt_show_isnt_a_sync_that_worked(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    report = outlook_sync.sync(store, settings, FakeOutlook(folders=()))
    assert "didn't show your Inbox" in report["note"] and not store.get_state(outlook_sync.LAST_SYNC_KEY)
    assert state(store, settings)["state"] == "failed"


def test_disconnecting_while_the_folders_are_listed_keeps_no_name(store, settings, computer):
    outlook_sync.connect(store, calendar=False)
    outlook = FakeOutlook()
    outlook.account = lambda: outlook_sync.disconnect(store) or "maya@taz.com"
    assert outlook_sync.sync(store, settings, outlook)["new"] == 0
    assert not store.get_state(outlook_sync.ACCOUNT_KEY) and not outlook_sync.folder_list(store)


def test_another_mailboxs_calendar_is_read_only_once_it_is_picked(computer, store, settings):
    """Settings lists the calendars of the other mailboxes Outlook has open while the person's own is read, none of
    them ticked; ticking one is its own yes, and only for a mailbox that is there."""
    with TestClient(web.create_app(settings), headers=PAGE) as client:
        ask = lambda **said: client.post("/api/settings/outlook/calendar", json=said)  # noqa: E731
        shown = lambda: client.get("/api/settings").json()["outlook"]["shared"]  # noqa: E731
        assert ask(of="AP Team", on=True).status_code == 409, "not before the yes to Outlook"
        outlook_sync.connect(store, calendar=False)
        rows = [{"path": "Inbox", "depth": 0, "inbox": True, "trash": False, "mailbox": ""},
                {"path": "AP Team/Inbox", "depth": 1, "inbox": False, "trash": False, "mailbox": "AP Team"},
                {"path": "Payroll/Inbox", "depth": 1, "inbox": False, "trash": False, "mailbox": "Payroll"}]
        store.set_state(outlook_sync.FOLDER_LIST_KEY, json.dumps(rows))
        assert shown() == [] and ask(of="AP Team", on=True).status_code == 409, "not while the person's own isn't read"
        outlook_sync.set_calendar(store, True)
        assert shown() == [{"name": "AP Team", "on": False, "error": ""}, {"name": "Payroll", "on": False, "error": ""}]
        assert ask(of="Somebody else", on=True).status_code == 400 and outlook_sync.shared_calendars(store) == []
        assert "AP Team" in ask(of="AP Team", on=True).json()["message"]
        assert ask(of="Payroll", on=True).status_code == 200 and ask(of="AP Team", on=False).status_code == 200
        assert outlook_sync.shared_calendars(store) == ["Payroll"] and [row["on"] for row in shown()] == [False, True]
        store.set_state(outlook_sync.FOLDER_LIST_KEY, "")
        assert shown() == [{"name": "Payroll", "on": True, "error": ""}], "one no longer open can still be unticked"
        assert ask(of="Payroll", on=False).status_code == 200 and shown() == []
