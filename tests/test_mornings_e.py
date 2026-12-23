"""A charity treasurer's mail: British wordings, and what still shows after days away."""

from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message


@pytest.mark.parametrize("word", ["dispatched", "despatched"])
def test_a_dispatched_order_asks_nothing(store, settings, word):
    settings.ensure_data_dir()
    body = f"Your order of 2 x A4 paper has been {word}. Order total: £11.98. Paid with Visa ending 4421."
    raw = RawMessage(
        id=word, subject=f"Your order has been {word}", sender_name="Amazon", sender_email="order-update@amazon.co.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings)
    assert email.actions == [] and email.folder != "important"


@pytest.mark.parametrize("told", ["I spent £42.06 on craft supplies", "I bought milk for £4.20", "I paid £12 for stamps"])
def test_the_day_money_was_spent_is_no_deadline(store, settings, told):
    """A claim sent the day of the purchase was "Overdue 3 days" at the next look, its day spent read as a day to act by."""
    settings.ensure_data_dir()
    body = f"Hello Priya, {told} on 2 March 2027. Please can I have it back?"
    raw = RawMessage(
        id="claim", subject="Expenses", sender_name="Bethan Price", sender_email="bethan@yahoo.co.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings, now=datetime(2027, 3, 4, 8, tzinfo=timezone.utc))
    assert email.actions and [action.due_date for action in email.actions if action.due_date] == []


@pytest.mark.parametrize("body", [
    "Your confirmation statement for Riverbank Community Trust is due by 24 March 2027. File it online. The fee is £34.",
    "Your insurance premium is due by 24 March 2027.",
])
def test_a_notice_with_the_day_before_the_month_is_work(store, settings, body):
    """"Due by 24 March", as written in Britain, was filed for reference: only "March 24" and "24th" were days."""
    settings.ensure_data_dir()
    raw = RawMessage(
        id="due", subject="A reminder", sender_name="Companies House", sender_email="noreply@companieshouse.gov.uk",
        received_at=datetime(2027, 3, 9, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings, now=datetime(2027, 3, 11, 8, tzinfo=timezone.utc))
    assert email.folder == "important" and "2027-03-24" in {action.due_date for action in email.actions}
