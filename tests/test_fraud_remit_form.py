"""A vendor's "new remittance form" is filed like a remittance advice, and its account counts all the same."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 9, 22, 14, 0, tzinfo=timezone.utc)


def _mail(store, settings, msg_id, body, *, days=0, files=()):
    raw = RawMessage(
        id=msg_id, subject=f"Invoice {msg_id}", sender_name="Northwind AR", sender_email="ar@northwind-supply.example",
        received_at=NOW + timedelta(days=days), body_text=body, body_preview=body[:200], has_attachments=bool(files), source="folder",
        attachments=[RawAttachment(id=f"{msg_id}-{n}", filename=name, content_type="text/plain", size_bytes=len(data), content=data)
                     for n, (name, data) in enumerate(files)],
    )
    return process_message(raw, store, settings, now=NOW)


def _history(store, settings):
    for n in (1, 2, 3):
        _mail(store, settings, f"450{n}", f"Invoice 450{n} for $1,20{n}.00 is attached, due 10/30/2026.", days=n - 40)


@pytest.mark.parametrize("paper", [
    b"Remit to: account 4410029981 routing 021000021",
    b"Remit to: account 4410029981 routing 021000021. Please email remittance advice to ar@northwind-supply.example.",
])
def test_the_account_on_a_remittance_form_is_one_to_check(store, settings, paper):
    _history(store, settings)
    email = _mail(store, settings, "form", "Attached is our new remittance form. Please sign and return.",
                  files=[("remit_form.txt", paper)])
    assert "payment_caution" in email.flags
    assert store.fraud_check("form")["level"] == "caution"


@pytest.mark.parametrize("paper", [
    b"Remittance advice. We have paid invoice 77 to your account 4410029981, routing 021000021.",
    b"Payment advice: $4,200.00 was sent to account 4410029981 routing 021000021.",
])
def test_news_of_a_payment_made_is_left_alone(store, settings, paper):
    _history(store, settings)
    email = _mail(store, settings, "advice", "Our remittance advice is attached.", files=[("remittance.txt", paper)])
    assert "payment_caution" not in email.flags


@pytest.mark.parametrize("body", [
    "Kindly note the new account for your payment: 4410029981.",
    "Kindly note the new account for your payment: 4410029981, thank you.",
    "Before you pay, please take note of the updated account: 4410029981.",
    "Please send the funds to Harbor Trust instead, account 4410029981.",
    "Please use another bank account for this payment: 4410029981.",
])
def test_a_new_account_to_pay_with_no_bank_word_is_one_to_check(store, settings, body):
    _history(store, settings)
    email = _mail(store, settings, "new", body)
    assert "payment_caution" in email.flags


@pytest.mark.parametrize("body", [
    "We've set up your new account 4410029981. Payment is due in 30 days as before.",
    "Your new account number is 4410029981, please quote it when you pay.",
    "Thank you for your payment to the new account 4410029981.",
    "Your payment portal has a new account: 8812345. Pay online as before.",
    "We merged your two services. Your payments continue; the new account is 8812345.",
    "To send payment online, sign in with the new account number 8812345678 we set up for Quarrybend.",
    "Please note the new PO 4410029981 on your payment.",
    "Payment for job 4410029981 was received, thank you.",
    "Please pay invoice 4410029981 instead of the draft.",
    "Your electricity bill: account 4410029981, amount due $233.10, payable to City Power.",
    "Acct 4410029981: $4,200.00 payable to Northwind on receipt.",
    "All invoices are now payable to Northwind, please quote account 4410029981.",
    "Funds for account 4410029981 are payable to Northwind as before.",
    "The new account 12345678 (site 2) will be billed separately; deposit of $500.00 applies.",
    "Please quote the new account number 4410029981 with your payment.",
    "We've updated account 4410029981 with your payment.",
    "We have opened a new account 4410029981 for your Leeds site; payment terms are unchanged.",
    "Please send one payment instead of two for account 4410029981.",
])
def test_numbers_of_something_else_are_left_alone(store, settings, body):
    _history(store, settings)
    email = _mail(store, settings, "other", body)
    assert "payment_caution" not in email.flags


@pytest.mark.parametrize("body", [
    "Our account number is now 4410029981 with a new sort code 20-11-22.",
    "Our account number is now 4410029981, routing 021000021.",
])
def test_a_sort_code_still_counts_once_it_is_hidden(store, settings, body):
    _history(store, settings)
    email = _mail(store, settings, "coded", body)
    assert "do_not_process" in email.flags
