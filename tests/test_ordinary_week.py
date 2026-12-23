"""Everyday emails of one week that were read wrongly: a receipt, a late bill, a thank-you, a W-9 list, a client's payment."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox import bills, digest, mail_words
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.who_owes import sends_you_money

NOW = datetime(2026, 10, 28, 15, 0, tzinfo=timezone.utc)


def mail(store, settings, n, subject, body, sender="ar@sunbelt.example", ago=0):
    raw = RawMessage(
        id=n, subject=subject, sender_name="Sunbelt", sender_email=sender, received_at=NOW - timedelta(days=ago), body_text=body, body_preview="", has_attachments=False, attachments=[],
        internet_message_id=f"<{n}@x>", threading={"to": ["dana@ridgeline.example"]},
    )
    return process_message(raw, store, settings.model_copy(update={"mailbox": "dana@ridgeline.example"}), now=NOW)


def listed(store, settings):
    return [bill for group in bills.board(store, settings, NOW.date())["groups"] for bill in group["bills"]]


@pytest.mark.parametrize("words, owed", [
    ("Order total $74.99, paid by card ending 1009.", False), ("Total $74.99. Paid with your Visa ending in 1009.", False),
    ("Total due $74.99. It can be paid by card or check.", True),
])
def test_a_receipt_paid_by_card_is_not_owed(store, settings, words, owed):
    mail(store, settings, "a", "Your invoice", f"Thank you for your order.\n{words}")
    assert any(bills.is_owed(bill) for bill in listed(store, settings)) is owed


@pytest.mark.parametrize("words", ["is past due since October 15", "has been overdue since October 15", "has been past due since 10/15/2026"])
def test_late_since_a_day_is_due_that_day(store, settings, words):
    mail(store, settings, "a", "Invoice SB-1001", f"Invoice SB-1001 for $2,100.00 {words}. Please send payment.")
    assert [bill["due"] for bill in listed(store, settings)] == ["2026-10-15"]


@pytest.mark.parametrize("words", ["Thank you, we received $285.00 for CP-309.", "We received your check for $285.00 for CP-309.", "Your payment of $285.00 for CP-309 has been received."])
def test_a_vendors_thank_you_is_noted_on_the_bill(store, settings, words):
    mail(store, settings, "a", "Invoice CP-309", "Invoice number: CP-309\nAmount due: $285.00\nDue on receipt", ago=3)
    mail(store, settings, "b", "Paid - thank you", words)
    assert "received $285.00" in str([bill for bill in listed(store, settings) if bill["id"] == "a"])


@pytest.mark.parametrize("words, yours", [
    ("Please send me the list of vendors needing a W-9.", False), ("Can you send me the W-9 for Acme Electric?", False), ("Please send me the W-9s you have collected from our subcontractors.", False),
    ("Please send us your W-9 for vendor setup.", True), ("We need a W-9 before we can pay you.", True), ("Please send your current W-9 to our vendor team.", True), ("Please complete the attached W-9 for our records.", True),
])
def test_somebody_elses_w9_is_not_yours_to_send(words, yours):
    assert mail_words.wants_a_w9("Hello", words) is yours


@pytest.mark.parametrize("words, comes", [
    ("We released payment of $42,500.00 for pay application 4 today.", True), ("We released payment to Acme today.", False), ("Have you released payment for pay application 4?", False),
    ("We have not released payment yet.", False),
])
def test_a_client_that_released_payment_waits_for_nothing(words, comes):
    assert sends_you_money("", words) is comes


def test_a_bill_back_today_is_not_coming_up_too():
    row = {"email_id": "m", "due_date": "2026-11-01", "due_label": "Sun Nov 1", "title": "Pay it"}
    assert digest.coming_up({"focus": [{"kind": "back", "email_id": "m", "due": "2026-11-01"}], "due_this_week": [row]}) == []
