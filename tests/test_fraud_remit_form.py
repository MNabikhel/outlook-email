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


def test_the_account_on_a_remittance_form_is_one_to_check(store, settings):
    _history(store, settings)
    email = _mail(store, settings, "form", "Attached is our new remittance form. Please sign and return.",
                  files=[("remit_form.txt", b"Remit to: account 4410029981 routing 021000021")])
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
