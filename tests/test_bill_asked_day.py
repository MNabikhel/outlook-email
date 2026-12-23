"""A bill that prints no day takes the day it is asked for by, not the day something else comes, happens or closes."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox import bills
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
    "Invoice attached. The statement will follow by Friday.",
    "Invoice attached. The van is due for collection on Friday.",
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


@pytest.mark.parametrize("zone", ["Europe/London", "Pacific/Kiritimati"])
def test_the_day_asked_for_stays_after_moving_the_time_zone_east(settings, store, zone):
    """Sent late on Friday in New York, it arrived on Saturday further east: the day its task has is still the bill's."""
    home = settings.model_copy(update={"timezone": "America/New_York"})
    raw = RawMessage(
        id="m", subject="Invoice 4417", sender_name="Bea", sender_email="bea@supplier.example",
        received_at=datetime(2026, 12, 19, 2, 30, tzinfo=timezone.utc),  # Fri Dec 18, 9:30pm in New York
        body_text="Hi Dana,\n\nInvoice 4417 for $480.00 is attached. Please get this paid today.\n\nBea",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={},
    )
    process_message(raw, store, home, now=NOW)

    def due():
        return [bill["due"] for group in bills.board(store, away, NOW.date())["groups"] for bill in group["bills"]]

    away = home
    assert due() == ["2026-12-18"]
    away = settings.model_copy(update={"timezone": zone})
    assert due() == ["2026-12-18"]
