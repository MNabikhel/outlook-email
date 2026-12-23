"""Year-end mail: a payment already sent and a client asking about your invoice are no bills, a filing with a day is a
task, and "pay in full, or in four instalments" is the full sum."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import part_payments
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)


def read(store, settings, body, subject="Note"):
    raw = RawMessage(
        id="m", subject=subject, sender_name="Ivo Marsh", sender_email="ivo@marshfield.example", received_at=NOW, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={},
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.mark.parametrize("body", [
    "Hi Dana, just to say I sent the $3,300 for invoice 1048 this morning. Sorry it was late, December got away from me.",
    "Hi Dana, we got invoice 1062 but it shows 14 consulting hours and our notes say 11. Could you check and send a corrected copy if we're right?",
])
def test_these_are_no_bills(store, settings, body):
    email = read(store, settings, body)
    assert not [task.title for task in email.actions if task.title.startswith("Code and enter")]
    assert email.category.value != "ap_invoice"


@pytest.mark.parametrize("body, due", [
    ("This is a reminder that the annual business personal property return for 2027 must be filed no later than April 15, 2027.", "2027-04-15"),
    ("This is a reminder that the annual business personal property return for tax year 2027 must be filed no later than April 15, 2027. "
     "Returns filed late are subject to a 10% penalty.", "2027-04-15"),
    ("This is a reminder that your annual report must be filed no later than January 15, 2027.", "2027-01-15"),
])
def test_a_filing_with_a_day_is_a_task(store, settings, body, due):
    assert due in [task.due_date for task in read(store, settings, body).actions]


def test_in_full_or_in_instalments_is_the_full_sum(store, settings):
    said = ("The annual premium is $4,912.00. You may pay in full, or in four instalments of $1,265.00. To keep cover in force, "
            "the full premium or first instalment must reach us by January 8.")
    assert part_payments.whole(said, date(2026, 12, 28)) is None
