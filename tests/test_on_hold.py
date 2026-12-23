"""A bill on hold says so where its task and its line are, and the task to hold it goes when the hold is over (on_hold.py)."""

from __future__ import annotations

import re

import pytest
from test_pay_word import CONCRETE, MARCUS, NOW, TODAY, _bill, _file, _mail

from controller_inbox import assistant, bills, fraud, on_hold, services, statements
from controller_inbox.cli import export_actions_csv
from controller_inbox.models import DocumentType
from helpers import PAGE

NUMBER = "TCC-20418"


def _tasks(store, settings, status="open"):
    on_hold.refresh(store, settings, TODAY)
    return {task.title: task.detail for task, _email in store.list_actions(status=status)}


def _hold_task(store, settings):
    return [title for title in _tasks(store, settings) if title.startswith("Hold")]


def _asks(store, settings, **more):
    return _mail(store, settings, "stop", f"RE: Invoice {NUMBER}", f"Please hold {NUMBER} until we have their waiver.", sender=MARCUS, days=2, **more)


def test_the_task_of_a_bill_on_hold_says_so(store, settings):
    _bill(store, settings)
    services.mark_paying(store, settings, f"bill-{NUMBER}", "", "hold", TODAY, reason="waiver missing")
    (title, detail), = _tasks(store, settings).items()
    assert title == f"On hold: Code and enter invoice {NUMBER} ($6,315.00)" and detail.startswith("On hold: you, Dec 21: waiver missing")
    assert store.get_email(f"bill-{NUMBER}").actions[0].title.startswith("Code and enter")  # the stored one stays: it is known by its title
    row, = services.digest_now(store, settings, TODAY)["focus"]
    assert row["title"] == title and "waiver missing" in row["summary"]
    assert title in export_actions_csv(store)
    services.mark_paying(store, settings, f"bill-{NUMBER}", "", "lifted", TODAY)
    assert list(_tasks(store, settings)) == [f"Code and enter invoice {NUMBER} ($6,315.00)"]


def test_only_the_task_of_the_invoice_on_hold(store, settings):
    _mail(store, settings, "two", "FW: Bright Signal", "Two for you.", sender=("Bright Signal", "ar@brightsignal.example"), files=[_file("90233", "1,200.00"), _file("90234", "300.00")], days=2)
    _mail(store, settings, "stop", "RE: Bright Signal", "Hold 90233, pay 90234.", answers="two")
    titles = [title for title in _tasks(store, settings) if "enter" in title]
    assert len(titles) == 2 and [title for title in titles if title.startswith("On hold: ")] == [title for title in titles if "90233" in title]


@pytest.mark.parametrize("way", ["ok", "lifted", "done", "said lifted"])
def test_the_task_to_hold_goes_with_the_hold(store, settings, way):
    _bill(store, settings)
    _asks(store, settings)
    assert _hold_task(store, settings) == [f"Hold invoice {NUMBER}: Marcus Webb asked"]
    if way == "ok":
        _mail(store, settings, "ok", f"RE: Invoice {NUMBER}", f"OK to pay {NUMBER}.", sender=MARCUS, answers=f"bill-{NUMBER}")
    elif way == "said lifted":
        _mail(store, settings, "ok", f"RE: Invoice {NUMBER}", "The hold is lifted.", answers=f"bill-{NUMBER}")
    elif way == "lifted":
        services.mark_paying(store, settings, f"bill-{NUMBER}", "", "lifted", TODAY)
    else:
        services.mark_done(store, f"bill-{NUMBER}", True)
    assert _hold_task(store, settings) == []
    if way == "lifted":
        services.mark_paying(store, settings, f"bill-{NUMBER}", "email", "undo", TODAY)
        assert _hold_task(store, settings)
    if way == "done":
        services.mark_done(store, f"bill-{NUMBER}", False)
        assert _hold_task(store, settings)


def test_the_task_to_hold_stays_while_it_isnt_known_to_be_over(store, settings):
    _bill(store, settings)
    _asks(store, settings)
    _mail(store, settings, "ok", f"RE: Invoice {NUMBER}", f"OK to pay {NUMBER}.", answers=f"bill-{NUMBER}")  # Mike's, not Marcus's
    assert _hold_task(store, settings)
    _mail(store, settings, "other", "Checks", "Please hold the Bayou check.", sender=MARCUS)  # a bill that isn't here
    services.mark_done(store, f"bill-{NUMBER}", True)
    assert [title for title in _hold_task(store, settings) if NUMBER not in title]


def test_a_bill_done_before_anyone_asked_to_hold_it_closes_nothing(store, settings):
    _bill(store, settings)
    services.mark_done(store, f"bill-{NUMBER}", True)
    with store.connect() as conn:
        conn.execute("UPDATE emails SET done_at = '2026-12-17T10:00:00+00:00'")
    _asks(store, settings)
    assert _hold_task(store, settings)


def test_what_you_ticked_yourself_stays_ticked(store, settings):
    _bill(store, settings)
    _asks(store, settings)
    task = next(task for task, _email in store.list_actions() if task.title.startswith("Hold"))
    store.set_action_status(task.id, "done")
    assert _hold_task(store, settings) == []
    services.mark_paying(store, settings, f"bill-{NUMBER}", "", "lifted", TODAY)
    services.mark_paying(store, settings, f"bill-{NUMBER}", "email", "undo", TODAY)
    assert _hold_task(store, settings) == []


def test_a_hold_taken_from_mail_held_since_is_said_nowhere(store, settings):
    _bill(store, settings)
    _asks(store, settings)
    assert any(title.startswith("On hold") for title in _tasks(store, settings))
    fraud.record_fraud_verdict(store, settings, "stop", verdict="fraud", scope="email", note="", now=NOW)
    assert not any(title.startswith("On hold") or "waiver" in detail for title, detail in _tasks(store, settings).items() if "enter" in title)


def test_the_statement_check_says_on_hold(store, settings):
    file = _file(NUMBER, "6,315.00")
    _mail(store, settings, f"bill-{NUMBER}", f"Invoice {NUMBER}", "Attached.", sender=CONCRETE, files=[file], days=5)
    services.mark_paying(store, settings, f"bill-{NUMBER}", "", "hold", TODAY, reason="waiver missing")
    email = _mail(store, settings, "st", "Statement of account", f"STATEMENT OF ACCOUNT\nInvoice Date Amount\n{NUMBER} 12/16/2026 $6,315.00\nTotal due $6,315.00", sender=CONCRETE)
    assert email.category == DocumentType.VENDOR_STATEMENT
    row, = statements.check(store, settings, email, TODAY)["rows"]
    assert row["text"].startswith("Here, same amount") and "On hold: you, Dec 21: waiver missing" in row["text"]


def test_both_views_say_it(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    client = TestClient(create_app(settings, store))
    _bill(store, settings)
    services.mark_paying(store, settings, f"bill-{NUMBER}", "", "hold", TODAY, reason="waiver missing")
    title = f"On hold: Code and enter invoice {NUMBER}"
    for path in ("/actions", "/", f"/inbox/bill-{NUMBER}", f"/inbox/bill-{NUMBER}/preview", "/api/tasks", f"/api/mail/bill-{NUMBER}"):
        page = client.get(path, headers=PAGE).text
        assert title in page, path
    assert re.search(r'<a data-full class="pay-link" href="/inbox/[^"]+#paying"[^>]*>', client.get("/bills").text)


def test_nothing_is_worked_out_again_while_nothing_changed(store, settings, monkeypatch):
    _bill(store, settings)
    _asks(store, settings)
    for _ in range(3):
        on_hold.refresh(store, settings, TODAY)
    monkeypatch.setattr(bills, "board", lambda *a, **k: pytest.fail("worked out again"))
    on_hold.refresh(store, settings, TODAY)
    assert store.get_state(on_hold.STATE_KEY)


def test_an_email_that_oks_some_and_holds_another_gets_a_task_that_goes_with_the_hold(store, settings):
    for number in ("GS-101", "GS-102", "GS-103"):
        _bill(store, settings, number)
    _mail(store, settings, "mixed", "Gulf Supply", "Dana,\n\nOK to pay GS-101 and GS-103. Please hold GS-102, we were short two boxes.\n\nTom", sender=("Tom Alvarez", "tom@ridgeline.example"))
    assert _hold_task(store, settings) == ["Hold invoice GS-102: Tom Alvarez asked"]
    assert not [title for title in _tasks(store, settings) if "please hold" in title.lower()]
    services.mark_paying(store, settings, "bill-GS-102", "", "lifted", TODAY)
    assert _hold_task(store, settings) == []


def test_the_task_of_another_copy_of_a_bill_says_so(store, settings):
    # A bill with no number and its reminder: Bills to pay counts it once, and each got a task to enter it.
    _mail(store, settings, "rent", "Invoice RC-4471", "Invoice number: RC-4471\nAmount due: $8,450.00\nDue date: December 25, 2026", sender=CONCRETE, days=5.0)
    _mail(store, settings, "again", "Re: rent", "Hi, a reminder that rent RC-4471, $8,450.00, is due Friday. We are closed that day, so please send it by Thursday.", sender=CONCRETE, days=1.0)
    titles = sorted(_tasks(store, settings))
    assert len(titles) == 2 and titles[0].startswith("Another copy: Code and enter ") and titles[1].startswith("Code and enter "), titles
    # Also once the first is paid and marked done: what is left is no second bill to enter.
    services.mark_done(store, "rent", True)
    (left,) = _tasks(store, settings)
    assert left.startswith("Another copy: "), left
    (said,) = bills.copies(store, settings, TODAY, [action for action, _email in store.list_actions()]).values()
    assert said == {"words": bills.COPY_OF_DONE, "id": "rent"}


def test_ask_closedesk_lists_a_bill_on_hold_as_on_hold(store, settings):
    _bill(store, settings)
    services.mark_paying(store, settings, f"bill-{NUMBER}", "", "hold", TODAY, reason="waiver missing")
    events = list(assistant.answer_stream(store, settings, "What is due by December 31?", today=TODAY.isoformat()))
    said = "".join(event["text"] for event in events if event["type"] == "delta")
    assert f"On hold: Code and enter invoice {NUMBER}" in said, said
    assert store.get_email(f"bill-{NUMBER}").actions[0].title.startswith("Code and enter")


def test_what_is_owed_by_a_day_says_which_bills_have_no_due_date(store, settings):
    _bill(store, settings)
    _bill(store, settings, "TCC-20500", "40,500.00", due="")
    events = list(assistant.answer_stream(store, settings, "What do we owe by December 31?", today=TODAY.isoformat()))
    said = "".join(event["text"] for event in events if event["type"] == "delta")
    assert "1 bill has no due date and isn't counted: ask *which bills have no due date?* to see it. It comes to $40,500.00." in said, said


def test_next_months_rent_is_still_a_bill_when_its_reminder_names_last_months(store, settings):
    _mail(store, settings, "may", "Invoice RC-4471", "Invoice number: RC-4471\nAmount due: $8,450.00\nDue date: December 1, 2026", sender=CONCRETE, days=30.0)
    _mail(store, settings, "june", "Rent reminder", "Hi, a reminder that January rent of $8,450.00 is due January 1, 2027. We have not yet received payment for RC-4471 either.", sender=CONCRETE, days=1.0)
    assert not [title for title in _tasks(store, settings) if title.startswith("Another copy")]
