"""A bill that has come twice says so on its task, on Today, in Tasks and in the open email, with the other one to look
at. Nothing is closed by itself: the copy could be a corrected bill, or a trick."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from controller_inbox import bills, services
from controller_inbox.models import ActionStatus, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE

NOW = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
HARBOR = ("Harbor Steel", "ar@harborsteel.example")
MIKE = ("Mike Reyes", "mike.reyes@horizongoods.example")
INVOICE = "Invoice number: TR-1001\nAmount due: $100.00\nDue date: December 3, 2026"
FORWARD = f"Please pay.\n\n---------- Forwarded message ---------\nFrom: Harbor Steel <ar@harborsteel.example>\nSubject: Invoice TR-1001\n\n{INVOICE}"
ONE_BILL = "Another copy of the bill from Harbor Steel: counted once"
DONE_ONE = "Another copy of one you marked done: not added up"


def mail(store, settings, name, body, *, sender=HARBOR, days=5.0, subject="Invoice TR-1001"):
    settings.mailbox = "dana.reed@horizongoods.example"
    raw = RawMessage(
        id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW - timedelta(days=days), body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{name}@x>", threading={"to": ["dana.reed@horizongoods.example"]},
    )
    return process_message(raw, store, settings, now=NOW)


def twice(store, settings):
    mail(store, settings, "first", INVOICE)
    mail(store, settings, "copy", FORWARD, sender=MIKE, days=4, subject="Fwd: Invoice TR-1001")


def said(client):
    """What each page says of another copy, by email: Tasks, Today and the open email."""
    tasks = {row["email_id"]: row.get("copy") for row in client.get("/api/tasks").json()["items"]}
    today = {row["email_id"]: row.get("copy") for row in client.get("/api/focus").json()["focus"]}
    opened = {name: task.get("copy") for name in tasks for task in client.get(f"/api/mail/{name}").json()["tasks"]}
    return tasks, today, opened


def test_while_neither_is_done_the_copy_says_whose_copy_it_is(store, settings):
    twice(store, settings)
    client = TestClient(create_app(settings, store), headers=PAGE)
    for found in said(client):
        assert found["copy"] == {"words": ONE_BILL, "id": "first"}
        assert not found["first"]
    for page in ("/", "/actions", "/inbox/copy"):
        text = client.get(page).text
        assert ONE_BILL in text and 'href="/inbox/first"' in text, page
    assert ONE_BILL not in client.get("/inbox/first").text


def test_after_one_is_done_the_copy_says_so_and_stays_open(store, settings):
    twice(store, settings)
    services.mark_done(store, "first", True)
    client = TestClient(create_app(settings, store), headers=PAGE)
    for found in said(client):
        assert found["copy"] == {"words": DONE_ONE, "id": "first"}
    assert not store.is_done("copy")
    assert [task.status for task in store.get_email("copy").actions] == [ActionStatus.OPEN]
    for page in ("/", "/actions", "/inbox/copy"):
        assert DONE_ONE in client.get(page).text, page


def test_a_copy_that_comes_after_one_was_marked_done_says_to_check(store, settings):
    mail(store, settings, "first", INVOICE)
    services.mark_done(store, "first", True)
    store_done = datetime.now(timezone.utc) + timedelta(days=1)
    mail(store, settings, "copy", INVOICE + "\n\nSecond notice.", days=(NOW - store_done).total_seconds() / 86400)
    client = TestClient(create_app(settings, store), headers=PAGE)
    (row,) = [row for row in client.get("/api/tasks").json()["items"] if row["title"].startswith("Code and enter")]
    assert row["copy"] == {"words": "You marked an email with this invoice number done: check it isn't paid already", "id": "first"}


def test_bills_that_only_look_alike_say_nothing(store, settings):
    mail(store, settings, "first", INVOICE)
    mail(store, settings, "number", INVOICE.replace("TR-1001", "TR-1002"), subject="Invoice TR-1002", days=4)
    mail(store, settings, "amount", INVOICE.replace("$100.00", "$140.00"), days=3)
    mail(store, settings, "sender", INVOICE, sender=("Summit Concrete", "ar@summitconcrete.example"), days=2)
    client = TestClient(create_app(settings, store), headers=PAGE)
    for done in (False, True):
        if done:  # asking again before it was ever done: undoing what isn't so is refused
            services.mark_done(store, "first", done)
        rows = client.get("/api/tasks").json()["items"]
        assert {row["email_id"] for row in rows} >= {"number", "amount", "sender"}
        assert not [row["copy"] for row in rows if row.get("copy")]


def test_a_copy_of_a_copy_of_a_done_bill_says_it_is_done(store, settings):
    twice(store, settings)
    mail(store, settings, "third", FORWARD, sender=MIKE, days=3, subject="Fwd: Invoice TR-1001")
    services.mark_done(store, "first", True)
    client = TestClient(create_app(settings, store), headers=PAGE)
    rows = {row["email_id"]: row["copy"] for row in client.get("/api/tasks").json()["items"]}
    assert rows == {name: {"words": DONE_ONE, "id": "first"} for name in ("copy", "third")}


def test_nothing_of_a_held_email_is_said_on_another_ones_task(store, settings):
    crook = ("Pat Crook", "ar@harb0rsteel.example")
    held = mail(store, settings, "held", INVOICE + "\n\nOur bank details have changed. Wire it to account 55512345, routing 021000021, today.", sender=crook)
    assert "held" == held.id and store.get_email("held").attachments == []
    assert "held" in store.undecided_ids()
    mail(store, settings, "real", INVOICE, days=4)
    client = TestClient(create_app(settings, store), headers=PAGE)
    for done in (False, True):
        if done:  # asking again before it was ever done: undoing what isn't so is refused
            services.mark_done(store, "held", done)
        rows = client.get("/api/tasks").json()["items"]
        assert [row for row in rows if row["email_id"] == "real"]
        assert not [row for row in rows if row.get("copy")]


def test_a_copy_of_a_replaced_bill_is_not_said_to_be_counted(store, settings):
    twice(store, settings)
    mail(store, settings, "fixed", "CORRECTED INVOICE\n" + INVOICE.replace("$100.00", "$80.00"), days=2, subject="Corrected invoice TR-1001")
    found = {bill["id"]: bill for group in bills.board(store, settings, NOW.date())["groups"] for bill in group["bills"]}
    assert found["first"]["note"].startswith("Replaced by the corrected one")
    assert found["copy"]["note"] == found["first"]["note"] and not found["copy"]["counted"]
    client = TestClient(create_app(settings, store), headers=PAGE)
    for words in said(client):
        assert words["copy"] == {"words": "Another copy of a bill that a corrected invoice replaced: not added up", "id": "first"}


def test_a_second_copy_of_one_marked_done_is_not_said_to_be_counted(store, settings):
    twice(store, settings)
    mail(store, settings, "third", INVOICE, days=3, subject="Invoice TR-1001 again")
    services.mark_done(store, "first", True)
    found = {bill["id"]: bill for group in bills.board(store, settings, NOW.date())["groups"] for bill in group["bills"]}
    assert found["copy"]["note"] == found["third"]["note"] == DONE_ONE
