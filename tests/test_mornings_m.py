"""Found by living ten days with the app: what an accountant saw, and should have."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, on_hold, web
from controller_inbox.extract import asked_by
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import possible_duplicate, process_message
from controller_inbox.the_day import days_said
from test_chat_everyday import Talk

NOW = datetime(2027, 3, 10, 13, 0, tzinfo=timezone.utc)
TODAY = NOW.date()


def _mail(store, settings, key, sender, subject, body, *, days=0):
    raw = RawMessage(
        id=key, subject=subject, sender_name=sender.partition("@")[0].title(), sender_email=sender, received_at=NOW - timedelta(days=days),
        body_text=body, body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{key}@x>",
    )
    return process_message(raw, store, settings, now=NOW - timedelta(days=days))


def _listed(store, settings):
    return {bill["id"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}


SHUTOFF = ("Our records show account 5521-8830-3 (7 Cedar Court) has a past due balance of $337.09. "
           "Service will be disconnected on March 10, 2027 unless payment of $337.09 is received before then.")
RECEIPT = "We received your payment of $337.09 for account 5521-8830-3. Thank you. Your account is current and the disconnection has been cancelled."


def test_a_bill_its_sender_says_was_received_says_so(store, settings):
    bill = _mail(store, settings, "shutoff", "notices@northlineelectric.com", "SHUTOFF NOTICE - 7 Cedar Court", SHUTOFF, days=7)
    _mail(store, settings, "receipt", "ebill@northlineelectric.com", "Payment received - thank you", RECEIPT, days=1)
    listed = _listed(store, settings)[bill.id]
    assert "They wrote on Mar 9 that they received $337.09" in listed["note"], listed["note"]
    assert listed["counted"]  # it stays to be checked: nothing is closed on an email
    on_hold.refresh(store, settings, TODAY)
    assert all(task.title.startswith("May be paid, check first") for task in on_hold.titled(store, bill.actions))


@pytest.mark.parametrize("sender, body", [
    ("billing@northline-electric-pay.com", RECEIPT),  # a stranger's word
    ("ebill@northlineelectric.com", RECEIPT.replace("5521-8830-3", "7790-1111-2")),  # another account
    ("ebill@northlineelectric.com", RECEIPT.replace("$337.09", "$120.00")),  # another sum
    ("ebill@northlineelectric.com", "If we received your payment of $337.09 for account 5521-8830-3, disregard the notice."),
    ("ebill@northlineelectric.com", "We have not received your payment of $337.09 for account 5521-8830-3."),
])
def test_anything_less_says_nothing_on_the_bill(store, settings, sender, body):
    bill = _mail(store, settings, "shutoff", "notices@northlineelectric.com", "SHUTOFF NOTICE - 7 Cedar Court", SHUTOFF, days=7)
    _mail(store, settings, "receipt", sender, "About your account", body, days=1)
    assert "received $" not in _listed(store, settings)[bill.id]["note"]


def _delta_bill(store, settings):
    lines = ["Delta Concrete Supply", "INVOICE", "Invoice number: DS-4471", "Invoice date: 03/01/2027", "Due date: 03/31/2027", "Total due $8,412.37"]
    raw = RawMessage(
        id="bill", subject="Invoice DS-4471", sender_name="Delta Supply", sender_email="ar@deltasupply.com", received_at=NOW - timedelta(days=7),
        body_text="Please find attached invoice DS-4471.", body_preview="", has_attachments=True,
        attachments=[RawAttachment("bill-a", "DS-4471.pdf", "application/pdf", 900, make_pdf([lines]))], internet_message_id="<bill@x>",
    )
    return process_message(raw, store, settings, now=NOW - timedelta(days=7))


REMINDER = "This is a reminder that invoice DS-4471 for $8,412.37 is due 3/31/2027."


def test_a_reminder_of_a_bill_already_listed_is_no_second_task(store, settings):
    bill = _delta_bill(store, settings)
    reminder = _mail(store, settings, "reminder", "ar@deltasupply.com", "Payment reminder DS-4471", REMINDER)
    assert "duplicate_invoice" not in reminder.flags and reminder.actions == []
    assert [task.source for task in store.get_email(bill.id).actions] == ["invoice"]
    assert not _listed(store, settings)[reminder.id]["counted"]
    for email in (bill, reminder):  # as when either is filed again
        assert not possible_duplicate(store, store.get_email(email.id), fraud="")


@pytest.mark.parametrize("sender, body", [
    ("ar@delta-supply-billing.com", REMINDER),  # another company
    ("ar@deltasupply.com", REMINDER.replace("8,412.37", "9,100.00")),  # another sum
    ("ar@deltasupply.com", "Reminder: please pay invoice DS-4471 for $8,412.37 by March 12, 2027."),  # sooner
    ("ar@deltasupply.com", "Invoice DS-4471 for $8,412.37 is due 3/31/2027."),  # no reminder: sent twice
])
def test_anything_else_is_still_looked_at(store, settings, sender, body):
    _delta_bill(store, settings)
    again = _mail(store, settings, "reminder", sender, "Invoice DS-4471", body)
    assert again.actions


def test_a_reminder_of_a_bill_marked_done_is_looked_at(store, settings):
    bill = _delta_bill(store, settings)
    store.set_done(bill.id, True)
    assert _mail(store, settings, "reminder", "ar@deltasupply.com", "Payment reminder DS-4471", REMINDER).actions


@pytest.mark.parametrize("body", [
    "We have paid £5,000.00 to your account today. No action is needed.",
    "We paid $5,000.00 into your account this morning. No action is required.",
])
def test_money_told_of_with_nothing_to_do_is_no_task(store, settings, body):
    told = _mail(store, settings, "grant", "grants@riversidefdn.org", "Payment of your grant", body)
    assert [task.title for task in told.actions] == [], told.flags


def test_a_payment_of_an_invoice_is_still_applied(store, settings):
    body = "We have paid $5,000.00 to your account today for invoice 1042. No action is needed."
    paid = _mail(store, settings, "paid", "ap@riversidefdn.org", "Payment sent", body)
    assert [task.source for task in paid.actions] == ["cash_app"], paid.flags


@pytest.mark.parametrize("said, day", [
    ("Send me the total by Thursday noon.", date(2027, 3, 4)),
    ("Send me the total by noon on Thursday.", date(2027, 3, 4)),
    ("Send me the total by Thursday 2pm.", date(2027, 3, 4)),
    ("Send me the total by EOD Thursday.", date(2027, 3, 4)),
    ("Send me the total by next Thursday noon.", date(2027, 3, 11)),
    ("Send me the total by Friday noon.", date(2027, 3, 5)),
])
def test_an_hour_on_the_day_it_is_means_that_day(said, day):
    assert asked_by(said, as_of=date(2027, 3, 4)) == day.isoformat()
    assert [one.day for one in days_said(said, as_of=date(2027, 3, 4))] == [day.isoformat()]


def test_approvals_waiting_leaves_out_the_done_and_the_taken_back(store, settings):
    ask = _mail(store, settings, "a", "gil@cobaltmech.com", "Change order 4 for approval", "Dana, please approve change order #4 for $14,250.00.", days=3)
    done = _mail(store, settings, "b", "ken@bluecrest.com", "Approval needed: overtime", "Dana, can you approve the overtime for Saturday?", days=3)
    _mail(store, settings, "c", "rita@acme.com", "Approval needed: new ladder", "Dana, please approve the purchase of a new ladder.", days=2)
    _mail(store, settings, "d", "rita@acme.com", "RE: Approval needed: new ladder", "Dana, please cancel my request, we no longer need it.", days=1)
    store.set_done(done.id, True)
    talk = Talk(TestClient(web.create_app(settings, store)))
    said = talk("what approvals are waiting on me?")
    assert talk.ids == [ask.id], said
