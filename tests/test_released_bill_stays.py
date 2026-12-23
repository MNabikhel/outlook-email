"""A bill you said is not fraud stays on Bills to pay when another email in the same words is held later: it can't be
passing on what hadn't come yet. One that came after the held email still can."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox import bills, services
from controller_inbox.fraud import attachments_locked, carries_held_mail
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)
WORDS = (
    "Hi Dana,\n\nPlease note that our bank details have changed. Kindly update your records and send this and all future payments "
    "to the new account from now on.\n\nInvoice {number}\nTotal due: ${amount}\nDue: January 29, 2027\nRouting 021000021, account 99887766{last}\n\n{vendor}"
)


def come(store, settings, key, vendor, domain, number, amount, last, when):
    raw = RawMessage(
        id=key, subject=f"Invoice {number}", sender_name=vendor, sender_email=f"ar@{domain}", received_at=when,
        body_text=WORDS.format(number=number, amount=amount, vendor=vendor, last=last), body_preview="", has_attachments=False,
        attachments=[], internet_message_id=f"<{key}@{domain}>", threading={},
    )
    return process_message(raw, store, settings, now=when)


def listed(store, settings):
    board = bills.board(store, settings, (NOW + timedelta(days=1)).date())
    return {bill["invoice"]: bill["amount"] for group in board["groups"] for bill in group["bills"]}


@pytest.fixture
def desk(settings):
    return settings.model_copy(update={"mailbox": "dana@alderquay.example"})


@pytest.fixture
def released(store, desk):
    first = come(store, desk, "a", "Riverbend Landscaping", "riverbend.example", "RL-9006", "1,240.00", "1", NOW)
    assert attachments_locked(store.get_email(first.id))
    services.fraud_verdict(store, desk, first.id, "safe", asked=True)
    assert listed(store, desk) == {"RL-9006": 1240.0}
    return first


@pytest.mark.parametrize("hours", [3, 0, -48])
def test_a_released_bill_stays_while_the_same_words_are_held_from_somebody_else(store, desk, released, hours):
    second = come(store, desk, "b", "Tallow Street Print", "tallowprint.example", "TS-311", "880.00", "2", NOW + timedelta(hours=hours))
    assert attachments_locked(store.get_email(second.id))
    assert listed(store, desk) == {"RL-9006": 1240.0}


@pytest.mark.parametrize("sender", ["raj@alderquay.example", "kim@outsidebooks.example"])
def test_one_that_quotes_the_held_mail_still_carries_it_after_not_fraud(store, desk, released, sender):
    second = come(store, desk, "b", "Tallow Street Print", "tallowprint.example", "TS-311", "880.00", "2", NOW + timedelta(hours=3))
    words = store.get_email(second.id).body_text
    raw = RawMessage(
        id="c", subject="FW: Invoice TS-311", sender_name="Raj Patel", sender_email=sender, received_at=NOW + timedelta(hours=5),
        body_text=f"See below.\n\nFrom: Tallow Street Print <ar@tallowprint.example>\nSent: Monday, January 4, 2027 12:00 PM\nTo: Raj\nSubject: Invoice TS-311\n\n{words}",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<c@x>", threading={},
    )
    passed_on = process_message(raw, store, desk, now=NOW + timedelta(hours=5))
    services.fraud_verdict(store, desk, passed_on.id, "safe", asked=True)
    assert carries_held_mail(store, store.get_email(passed_on.id))
    assert "TS-311" not in listed(store, desk)
