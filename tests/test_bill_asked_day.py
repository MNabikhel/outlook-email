"""A bill that prints no day takes the day it is asked for by, not the day something else comes, happens or closes."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)


def bill_days(store, settings, line):
    raw = RawMessage(
        id="m", subject="Invoice 4417", sender_name="Bea", sender_email="bea@supplier.example", received_at=NOW,
        body_text=f"Hi Dana,\n\nInvoice 4417 for $480.00 is for the December work. {line}\n\nBea",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={},
    )
    return [task.due_date for task in process_message(raw, store, settings, now=NOW).actions if task.source == "invoice"]


@pytest.mark.parametrize("line", [
    "Gallery link coming tomorrow, invoice attached.",
    "Invoice attached, the goods ship tomorrow.",
    "Invoice attached. Our office closes on Friday.",
    "Invoice attached, photos to follow on Friday.",
    "The party is on Friday, invoice attached.",
    "Invoice attached. The install happens on Thursday.",
    "Invoice attached. Our year end is 31 December.",
    "Invoice attached. Your tickets will be emailed tomorrow.",
    "Invoice attached. The show closes on 8 January.",
    "Invoice attached. The boiler service is booked for Friday.",
])
def test_another_things_day_is_no_day_to_pay_by(store, settings, line):
    assert bill_days(store, settings, line) == [None]


@pytest.mark.parametrize("line", [
    "Please pay by Friday.",
    "Please pay this today.",
    "Invoice attached, by Friday please.",
    "Can you get this paid tomorrow?",
    "Invoice attached. We need it by Friday.",
    "We close on Friday so please pay before then, by Thursday.",
    "Could this go on Thursday's payment run?",
    "Please clear the balance by Friday.",
])
def test_the_day_asked_for_the_money_is_kept(store, settings, line):
    assert bill_days(store, settings, line)[0]


@pytest.mark.parametrize("line", [
    "Your team will keep access until January 4. After that, projects become view-only until the invoice is paid.",
    "The Visa ending 6620 was declined. We'll try again on January 4. Update your payment method before then.",
    "You can pay when somebody picks it up, we close at 5:30 and I need the bay so Monday would be good",
])
def test_the_day_something_stops_or_is_tried_again_is_the_day_to_pay_by(store, settings, line):
    assert bill_days(store, settings, line) == ["2027-01-04"]
