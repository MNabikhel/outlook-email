"""What a held or cautioned email says about itself: its summary, its task and its reason name what it is held for (gift
cards, a sender you reported, your own "This is fraud"), and only a bank change speaks of changed payment instructions."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import services
from controller_inbox.digest import build_digest
from controller_inbox.fraud import attachments_locked, set_domain_trust
from controller_inbox.models import DocumentType
from controller_inbox.reading import VERIFY_TITLE, _warns, overlay_reading
from test_fraud import NOW, _mail

GIFT = "Pat, can you buy 5 Apple gift cards of $200 each for the staff and send me the codes?"
TRUCK = "The truck comes at 9 on Friday. Please leave the gate open."


def _says(email) -> str:
    return "\n".join([email.summary, *email.importance_reasons, *(f"{task.title}\n{task.detail}" for task in email.actions)])


def _reported_sender(store, settings):
    _mail(store, settings, "r1", subject="Invoice BF-1201", sender="ap@boreal.example", body="Invoice BF-1201 for $812.40 is attached.", minutes=60)
    services.fraud_verdict(store, settings, "r1", "fraud:sender", now=NOW)


def test_a_gift_card_request_says_so(store, settings):
    email = _mail(store, settings, "g1", subject="Quick one", sender="dana.whitfield.ceo@gmail.com", name="Dana Whitfield", body=GIFT)
    assert attachments_locked(email) and "gift_card_request" in email.flags
    assert "gift cards" in email.summary.lower() and "code" in email.summary.lower()
    assert len(email.actions) == 1 and "gift cards" in email.actions[0].title.lower() and email.actions[0].source == "fraud_rule"
    assert "payment instruction" not in _says(email).lower() and "payment-instruction" not in _says(email).lower()
    assert "vendor master" not in _says(email)


def test_later_mail_from_a_sender_you_reported_says_you_did(store, settings):
    _reported_sender(store, settings)
    email = _mail(store, settings, "r2", subject="Delivery schedule for January", sender="ap@boreal.example", body=TRUCK)
    assert attachments_locked(email), "it stays held"
    assert email.summary.startswith("You reported this sender as fraud")
    assert len(email.actions) == 1 and "you reported this sender as fraud" in email.actions[0].title.lower()
    assert any("You reported this sender as fraud" in reason for reason in email.importance_reasons)
    assert "payment instruction" not in _says(email).lower() and "payment-instruction" not in _says(email).lower()


def test_a_reported_domain_says_so_too(store, settings):
    set_domain_trust(store, settings, "boreal.example", verdict="fraud", now=NOW)
    email = _mail(store, settings, "r3", subject="Hello", sender="sam@boreal.example", body=TRUCK)
    assert attachments_locked(email) and email.summary.startswith("You reported this sender as fraud")


def test_an_email_you_marked_as_fraud_says_you_did(store, settings):
    _mail(store, settings, "m1", subject="Invoice OF-7731", sender="greta@olsenfreight.com", body="Invoice OF-7731 for $27,615.30 is attached.")
    services.fraud_verdict(store, settings, "m1", "fraud", now=NOW)
    email = store.get_email("m1")
    assert attachments_locked(email) and email.summary.startswith("You marked this email as fraud")
    assert [task.source for task in email.actions] == ["fraud_rule"] and "you marked this email as fraud" in email.actions[0].title.lower()


def test_a_bank_change_keeps_its_words(store, settings):
    email = _mail(store, settings, "b1", subject="Payment update", sender="ar@newvendor.example", body="Our bank details have changed.")
    assert email.summary == "Payment instructions may have changed. Confirm by phone before any payment."
    assert [task.title for task in email.actions] == [VERIFY_TITLE]
    assert not {"gift_card_request", "reported_sender"} & set(email.flags)


def test_the_words_follow_the_verdict(store, settings):
    """Taken off the reported list, or marked Not fraud: nothing of "you reported this sender" stays."""
    _reported_sender(store, settings)
    _mail(store, settings, "r2", subject="Delivery schedule for January", sender="ap@boreal.example", body=TRUCK)
    services.fraud_verdict(store, settings, "r2", "safe", now=NOW)
    email = store.get_email("r2")
    assert not attachments_locked(email) and "reported" not in _says(email) and "reported_sender" not in email.flags
    assert all(task.source != "fraud_rule" for task in email.actions)


def test_a_model_reading_of_one_keeps_its_own_words(store, settings):
    email = _mail(store, settings, "g1", subject="Quick one", sender="dana.whitfield.ceo@gmail.com", name="Dana Whitfield", body=GIFT)
    task = email.actions[0].title
    assert _warns(email.summary)
    read = overlay_reading(email, {"category": "other", "summary": "Dana asks for a quick favor.",
                                   "actions": [{"title": "Buy five gift cards", "due": None, "priority": "high"}]}, now=NOW)
    assert "gift cards" in read.summary.lower() and "payment-instruction" not in read.summary
    assert [item.title for item in read.actions] == [task]


def test_today_says_why_it_is_held(store, settings):
    _mail(store, settings, "g1", subject="Quick one", sender="dana.whitfield.ceo@gmail.com", name="Dana Whitfield", body=GIFT)
    got = build_digest(store, as_of=date(2026, 9, 22), generated_at=NOW, tz=settings.tz, save=False, finance=True)
    row = next(row for row in got["focus"] if row["email_id"] == "g1")
    assert "gift cards" in row["title"].lower() and "gift cards" in row["summary"].lower()
    assert "payment-instruction" not in row["why"]
    assert "payment-change" not in got["headline"] and "1 email held as possible payment fraud" in got["headline"]


# --- Finding 8: no payment to approve of "an amount" --------------------------------------------------------------

def test_a_cautioned_bank_change_with_no_amount_has_the_call_and_no_payment(store, settings):
    set_domain_trust(store, settings, "olsenfreight.com", now=NOW)
    email = _mail(store, settings, "c1", subject="New details", sender="greta@olsenfreight.com", body="Our bank details have changed. The letter follows.")
    assert "bank_change_caution" in email.flags
    assert [task.title for task in email.actions] == ["Confirm the bank-detail change by phone before paying"]


@pytest.mark.parametrize("amount,title", [("", "Approve or reject the outgoing payment"), (" of $61,200.00", "Approve or reject outgoing payment $61,200.00")])
def test_a_payment_request_names_its_amount_or_none(store, settings, amount, title):
    set_domain_trust(store, settings, "taz.com", now=NOW)
    email = _mail(store, settings, "w1", subject="Wire transfer request", sender="dana@taz.com", body=f"Please approve the outgoing wire transfer{amount} for the closing.")
    assert email.category == DocumentType.WIRE_ACH_REQUEST, email.category
    assert title in [task.title for task in email.actions]


# --- Finding 5: Not fraud also clears a hold you taught -----------------------------------------------------------

# What was taught holds the sender's mail with something to pay; what else they write isn't held for it.
TO_PAY = "Please approve the attached invoice NL-881 for $1,845.00, due October 1, 2026."


def _taught(store, settings):
    _mail(store, settings, "t1", subject="Invoice NL-880", sender="rates@northlane.example", body="Invoice NL-880 for $640.00 is attached.", minutes=90)
    services.correct_category(store, settings, "t1", "payment_instruction_change", "it was about new bank details")
    return _mail(store, settings, "t2", subject="January rates", sender="rates@northlane.example",
                 body=f"Hi Pat, here are the January lane rates, no change from December. {TO_PAY}")


def test_not_fraud_clears_mail_held_for_a_category_you_taught(store, settings):
    email = _taught(store, settings)
    assert attachments_locked(email)
    services.fraud_verdict(store, settings, "t2", "safe", now=NOW)
    email = store.get_email("t2")
    assert email.category != DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert not {"fraud_risk", "do_not_process"} & set(email.flags) and email.importance_score < 100
    assert all(task.source != "fraud_rule" for task in email.actions)
    assert "Payment instructions" not in email.summary
    assert store.counts()["fraud_alerts"] == 1, "the one you corrected is still held"
    again = _mail(store, settings, "t3", subject="February rates", sender="rates@northlane.example", body=f"Hi Pat, here are the February lane rates. {TO_PAY.replace('881', '882')}")
    assert attachments_locked(again), "what you taught stands for the sender's other mail with something to pay"
    rates = _mail(store, settings, "t5", subject="March rates", sender="rates@northlane.example", body="Hi Pat, here are the March lane rates.")
    assert not attachments_locked(rates), "nothing to pay in it"


def test_not_fraud_clears_the_email_you_corrected_yourself(store, settings):
    _taught(store, settings)
    services.fraud_verdict(store, settings, "t1", "safe", now=NOW)
    email = store.get_email("t1")
    assert email.category == DocumentType.AP_INVOICE and "fraud_risk" not in email.flags
    assert any(task.source == "invoice" for task in email.actions)


def test_a_new_bank_change_after_that_is_held_again(store, settings):
    _taught(store, settings)
    services.fraud_verdict(store, settings, "t2", "safe", now=NOW)
    email = _mail(store, settings, "t4", subject="Payment", sender="rates@northlane.example", body="Our bank details have changed, please pay the new account.")
    assert attachments_locked(email)
