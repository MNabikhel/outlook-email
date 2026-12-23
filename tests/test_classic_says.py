"""The classic pages say which tasks are overdue, say what each button did, and give the same way back as the workspace."""

from __future__ import annotations

import html
import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from controller_inbox import services, web
from helpers import PAGE
from test_bills import TODAY, _bill
from test_pay_word import TODAY as ASKED_ON
from test_pay_word import _bill as pay_word_bill
from test_pay_word import _mail


@pytest.fixture
def client(settings, loaded):
    with TestClient(web.create_app(settings, loaded), headers=PAGE, follow_redirects=False) as client:
        yield client


@pytest.fixture
def bills_client(settings, store, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: TODAY)
    with TestClient(web.create_app(settings, store), headers=PAGE, follow_redirects=False) as client:
        yield client


def _text(client, path):
    return html.unescape(client.get(path).text)


def _after(client, reply):
    assert reply.status_code == 303, reply.text
    return _text(client, reply.headers["location"])


def _notices(page):
    """What the page says happened, also what only a browser without scripts shows."""
    return " ".join(re.findall(r'<p class="notice"[^>]*>(.*?)</p>', page, re.S))


def _press(client, page, button):
    """Send the form of ``page`` that has this button, with its hidden fields."""
    for action, inner in re.findall(r'<form method="post" action="([^"]*)"[^>]*>(.*?)</form>', page, re.S):
        if re.search(rf"<button[^>]*>\s*{button}", inner):
            data = dict(re.findall(r'<input type="hidden" name="([^"]*)" value="([^"]*)"', inner))
            data.update(re.findall(r'<button[^>]*name="([^"]*)" value="([^"]*)"[^>]*>\s*' + button, inner))
            return client.post(action, data=data)
    raise AssertionError(f"no {button!r} button on the page")


# Which tasks are overdue -----------------------------------------------------------------------------------------


def test_the_task_list_and_the_email_say_which_open_tasks_are_overdue(client, loaded, monkeypatch):
    late = date.today() + timedelta(days=400)
    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: late)
    action, email = next((a, e) for a, e in loaded.list_actions(status="open") if a.due_date and not a.own_day)
    due = date.fromisoformat(action.due_date)
    day = f"{due:%a} {due:%b} {due.day}, {due.year}"
    row = re.search(rf'<tr[^>]*id="task-{action.id}">.*?</tr>', _text(client, "/actions"), re.S).group(0)
    assert f"Overdue · {day}" in row
    assert f"overdue · {day}" in _text(client, f"/inbox/{email.id}")
    assert f"overdue · {day}" in _text(client, f"/inbox/{email.id}/preview")
    client.post(f"/actions/{action.id}/complete")
    row = re.search(rf'<tr[^>]*id="task-{action.id}">.*?</tr>', _text(client, "/actions?status=done"), re.S).group(0)
    assert "verdue" not in row and day in row


# Each button says what it did ------------------------------------------------------------------------------------


def test_rebuilding_the_digest_says_so(client):
    assert "Today's digest is written again." in _notices(_after(client, client.post("/digest/rebuild")))


def test_loading_the_sample_and_taking_unread_files_off_today_say_so(client):
    assert "The sample mailbox is loaded." in _notices(_after(client, client.post("/demo/reload")))
    assert "Taken off Today." in _notices(_after(client, client.post("/files-not-read/ok", data={"to": "x"})))


def test_reopening_a_task_and_undoing_done_say_so(client, loaded):
    action, _email = loaded.list_actions(status="open")[0]
    client.post(f"/actions/{action.id}/complete")
    assert "Task is open again." in _notices(_after(client, client.post(f"/actions/{action.id}/reopen")))
    client.post("/inbox/demo-pbc/done")
    assert "Marked not done" in _notices(_after(client, client.post("/inbox/demo-pbc/done?undo=1&next=/inbox")))


# The way back ----------------------------------------------------------------------------------------------------


def test_needs_me_can_be_taken_back(client, loaded):
    page = _after(client, client.post("/inbox/demo-pbc/needs-me?next=/"))
    assert "It is on Today until you mark it done." in _notices(page)
    said = _after(client, _press(client, page, "Undo"))
    assert "Put back" in _notices(said) and ">Undo</button>" not in said
    assert "Needs me: " in said


def test_the_old_bills_marked_done_together_can_be_put_back(bills_client, store, settings):
    old = [_bill(store, settings, f"O-{n}00", f"Amount due: $1{n}.00\nDue date: July {n}, 2026", days=80) for n in (1, 2)]
    page = _after(bills_client, bills_client.post("/bills/old/done"))
    assert all(store.is_done(email.id) for email in old)
    assert "Undo (2 marked done)" in page
    assert "Undo (2 marked done)" in _text(bills_client, "/bills"), "also after a reload"
    page = _after(bills_client, _press(bills_client, page, "Undo \\(2 marked done\\)"))
    assert not any(store.is_done(email.id) for email in old)
    assert "Put back" in _notices(page) and "Mark all 2 done" in page and "marked done)" not in page


def _asked(store, settings, monkeypatch):
    """Two bills and a colleague's word to hold the vendor's payment, not saying which."""
    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: ASKED_ON)
    lakeside = ("Lakeside Tooling", "billing@lakeside.example")
    for number in ("55120", "55140"):
        pay_word_bill(store, settings, number, sender=lakeside)
    _mail(store, settings, "stop", "Lakeside", "Please hold off paying Lakeside for now.")


def _asks(client):
    return client.get("/api/bills").json()["asks"]


@pytest.mark.parametrize("button", ["Put on hold", "Not one of these bills", "Both of these"])
def test_what_is_answered_on_bills_to_pay_can_be_taken_back(bills_client, store, settings, monkeypatch, button):
    _asked(store, settings, monkeypatch)
    (ask,) = _asks(bills_client)
    data = {
        "Put on hold": {"note": ask["id"], "state": "hold", "pick": f"{ask['bills'][0]['id']} {ask['bills'][0]['key']}"},
        "Not one of these bills": {"id": ask["id"], "state": "not"},
        "Both of these": {"note": ask["id"], "bill": "all", "state": "hold"},
    }[button]
    held = bills_client.get("/api/bills").json()["on_hold"]["count"]
    page = _after(bills_client, bills_client.post("/bills/pay", data=data))
    assert not _asks(bills_client)
    page = _after(bills_client, _press(bills_client, page, "Undo"))
    assert "Undone." in _notices(page)
    assert bills_client.get("/api/bills").json()["on_hold"]["count"] == held and _asks(bills_client)


def test_the_workspace_can_take_back_a_hold_on_each_bill_asked_about(bills_client, store, settings, monkeypatch):
    _asked(store, settings, monkeypatch)
    (ask,) = _asks(bills_client)
    bills_client.post("/api/bills/pay", json={"id": ask["id"], "bill": "all", "note": ask["id"], "state": "hold"})
    said = bills_client.post("/api/bills/pay", json={"id": ask["id"], "bill": "all", "state": "undo"}).json()
    assert said["message"] == "Undone." and bills_client.get("/api/bills").json()["on_hold"]["count"] == 0


def test_an_undo_of_filed_mail_already_put_back_says_so(client):
    assert "Nothing was put back" in _notices(_after(client, client.post("/today/filed/done", data={"undo": "1"})))
