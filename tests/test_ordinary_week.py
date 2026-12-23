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
    ("Order total $74.99, paid by card ending 1009.", True),  # listed, as something else may be what the card paid
    ("Total $74.99, please send a check. The setup was paid with card ending 1009.", True),
    ("Total due $74.99. It can be paid by card or check.", True),
])
def test_words_about_a_card_take_no_bill_off_the_list(store, settings, words, owed):
    mail(store, settings, "a", "Your invoice", f"Thank you for your order.\n{words}")
    assert any(bills.is_owed(bill) for bill in listed(store, settings)) is owed


@pytest.mark.parametrize("words", ["is past due since October 15", "has been overdue since October 15", "has been past due since 10/15/2026"])
def test_late_since_a_day_is_due_that_day(store, settings, words):
    mail(store, settings, "a", "Invoice SB-1001", f"Invoice SB-1001 for $2,100.00 {words}. Please send payment.")
    assert [bill["due"] for bill in listed(store, settings)] == ["2026-10-15"]
    mail(store, settings, "b", "Invoice SB-1002", f"Invoice number: SB-1002\nAmount due: $900.00\nInvoice SB-1002 {words}.")
    assert [bill["due"] for bill in listed(store, settings)] == ["2026-10-15"] * 2


@pytest.mark.parametrize("words", ["Thank you, we received $285.00 for CP-309.", "We received your check for $285.00 for CP-309.", "Your payment of $285.00 for CP-309 has been received."])
def test_a_vendors_thank_you_is_noted_on_the_bill(store, settings, words):
    mail(store, settings, "a", "Invoice CP-309", "Invoice number: CP-309\nAmount due: $285.00\nDue on receipt", ago=3)
    mail(store, settings, "b", "Paid - thank you", words)
    assert "received $285.00" in str([bill for bill in listed(store, settings) if bill["id"] == "a"])


@pytest.mark.parametrize("words, yours", [
    ("Please send me the list of vendors needing a W-9.", False), ("Which vendors still need to send us a W-9?", False), ("Please flag anyone with no W-9 on file.", False), ("Please send me the W-9s you have collected from our subcontractors.", False),
    ("Please send us your W-9 for vendor setup.", True), ("We need a W-9 before we can pay you.", True), ("Please send your current W-9 to our vendor team.", True), ("Please complete the attached W-9 for our records.", True),
    ("Vendors must send a W-9 before we can set them up.", True), ("We need a W-9 for vendor setup.", True), ("We require a W-9 from each supplier.", True), ("Our vendor team needs a W-9.", True),
    ("As a new vendor, please complete a W-9.", True), ("To add you to our vendor list, please send a W-9.", True), ("Please send a W-9 for Ridgeline Partners.", True), ("Please complete the W-9 for our vendor file.", True),
    ("We need the W-9 from Ridgeline by Friday.", True), ("Please forward the W-9 for TIN verification.", True),
    ("Here is the list of items we need: W-9, COI, lien waiver.", True), ("All vendors without a W-9 on file must send one by December 31 or payments will be held.", True),
    ("Any vendor missing a W-9 will not be paid until we receive it.", True), ("The vendor portal shows you missing a W-9.", True), ("We are updating the names of payees and need a W-9.", True),
])
def test_somebody_elses_w9_is_not_yours_to_send(words, yours):
    assert mail_words.wants_a_w9("Hello", words) is yours


@pytest.mark.parametrize("words, comes", [
    ("We released payment of $42,500.00 for pay application 4 today.", True), ("We released payment to Acme today.", False), ("Have you released payment for pay application 4?", False),
    ("We have not released payment yet.", False),
])
def test_a_client_that_released_payment_waits_for_nothing(words, comes):
    assert sends_you_money("", words) is comes


@pytest.mark.parametrize("words", [
    "Invoice SB-1001 for $2,100.00 could not be paid with your Visa ending 1009 - the card was declined. Please update your card or send a check.",
    "Invoice number: SB-1001\nTotal: $2,100.00\nThis invoice has not been paid with your card ending 1009.", "Invoice number: SB-1001\nTotal: $2,100.00\nWe were unable to collect: this invoice was not paid by card ending 1009.",
    "Invoice number: SB-1001\nTotal: $2,100.00\nAutopay failed. It was to be paid with your card ending 1009, which has expired.",
    "Invoice number: SB-1001\nTotal: $2,100.00\nWould you like this paid with your card ending 1009? Reply to authorize.",
    "Invoice number: SB-1001\nTotal: $2,100.00\nOrders paid with American Express ending in 1005 earn no discount.",
    "Invoice number: SB-1001\nTotal: $2,100.00\nThis was paid with your card ending 1009. The payment was then declined by the bank.",
    "Invoice number: SB-1001\nTotal: $2,100.00\nYour last invoice was paid with your card ending 1009.",
])
def test_a_bill_no_card_has_paid_stays_owed(store, settings, words):
    mail(store, settings, "a", "Invoice SB-1001", words)
    assert [bill["amount"] for bill in listed(store, settings) if bill["counted"]] == [2100.0]


@pytest.mark.parametrize("words, due", [
    ("Terms: Net 30\nNote: SB-0901 is past due since September 2.", "2026-11-27"), ("Note: SB-0901 is past due since September 2.", ""), ("Invoice SB-0901 is past due since September 2.", ""),
    ("Your other invoices have been overdue since August 3. Invoice SB-1001 is due November 6.", "2026-11-06"), ("Your account has been past due since October 1. This invoice is due November 6.", "2026-11-06"),
    ("Past due since October 1: $0.00", ""), ("Nothing has been past due since October 1. Please pay by November 6.", "2026-11-06"),
])
def test_late_since_a_day_said_of_something_else_is_not_this_bills_day(store, settings, words, due):
    mail(store, settings, "a", "Invoice SB-1001", f"Invoice number: SB-1001\nAmount due: $2,100.00\n{words}")
    assert [(bill["due"] or "", bill["counted"]) for bill in listed(store, settings)] == [(due, True)]


@pytest.mark.parametrize("words", ["We received your check for $285.00 for CP-309, but it bounced.", "We received your check for $285.00 for CP-309. It was returned unpaid.", "We received $285.00 for CP-308. CP-309 for $285.00 is still unpaid."])
def test_money_that_did_not_stay_is_not_noted_as_received(store, settings, words):
    mail(store, settings, "a", "Invoice CP-309", "Invoice number: CP-309\nAmount due: $285.00\nDue on receipt", ago=3)
    mail(store, settings, "b", "Your check", words)
    assert "received $285.00" not in str([bill for bill in listed(store, settings) if bill["id"] == "a"])


def test_a_bill_back_today_is_not_coming_up_too():
    row = {"email_id": "m", "due_date": "2026-11-01", "due_label": "Sun Nov 1", "title": "Pay it"}
    assert digest.coming_up({"focus": [{"kind": "back", "email_id": "m", "due": "2026-11-01"}], "due_this_week": [row]}) == []
