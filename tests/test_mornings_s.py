"""A tax office's threatened penalty is not a bill to code and enter."""

from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2027, 3, 8, 13, 0, tzinfo=timezone.utc)
TAX = ("Ohio Department of Taxation", "noreply@tax.ohio.example")


def _read(store, settings, subject, body, sender=("Acme Supply", "billing@acme.example")):
    raw = RawMessage(
        id=subject, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{len(body)}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.mark.parametrize("subject, body, day", [
    ("Notice: withholding return overdue", "Our records show the Q4 withholding reconciliation (IT 941) has not been received. "
     "You have 10 days from the date of this notice to file or a penalty of $500.00 will be assessed.", "2027-03-18"),
    ("Request for information", "Please respond within 30 days of the date of this notice. "
     "Failure to respond may result in a penalty of $500.00.", "2027-04-07"),
])
def test_a_threatened_penalty_is_not_a_bill(store, settings, subject, body, day):
    email = _read(store, settings, subject, body, TAX)
    assert email.category.value != "ap_invoice"
    assert [task.source for task in email.actions if task.source == "invoice"] == []
    assert day in [task.due_date for task in email.actions]


@pytest.mark.parametrize("body", [
    "A penalty of $500.00 has been assessed. Balance due $500.00. Pay by March 31, 2027.",
    "Amount due: $1,250.00. Please pay by March 31, 2027 with the payment voucher or a penalty of $500.00 will be assessed.",
    "You owe $2,310.55 for tax year 2025. Pay the amount due by April 1, 2027 to avoid additional penalties.",
])
def test_a_tax_bill_stays_a_bill(store, settings, body):
    email = _read(store, settings, "Tax bill", body, TAX)
    assert [task.source for task in email.actions] == ["invoice"]



@pytest.mark.parametrize("body", [
    "Your balance of $1,250.00 is overdue and a further penalty will be assessed.",
    "If the $1,250.00 for tax year 2025 is not received by March 31, 2027, a penalty will be assessed.",
    "Your property tax of $4,300.00 is due March 31, 2027, after which a penalty may apply.",
])
def test_a_tax_sum_that_is_not_the_penalty_stays_a_bill(store, settings, body):
    email = _read(store, settings, "Tax notice", body, TAX)
    assert "invoice" in [task.source for task in email.actions]
