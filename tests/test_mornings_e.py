"""A charity treasurer's mail: British wordings, and what still shows after days away."""

from datetime import date, datetime, timezone

import pytest

from controller_inbox import later
from controller_inbox.digest import build_digest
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


def test_what_came_back_after_its_day_says_it_is_overdue(store, settings):
    """A grant offer put away past its last day read only "Back today" at the next look, as if nothing had gone by."""
    settings.ensure_data_dir()
    body = "Dear Priya, please sign the attached offer letter and return it by 19 March 2027, or the offer lapses."
    raw = RawMessage(
        id="offer", subject="Grant offer", sender_name="Riverside Foundation", sender_email="grants@riversidefdn.org.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    process_message(raw, store, settings, now=datetime(2027, 3, 4, 8, tzinfo=timezone.utc))
    later.put_away(store, "offer", "2027-03-29", date(2027, 3, 4))
    payload = build_digest(store, as_of=date(2027, 3, 29), generated_at=datetime(2027, 3, 29, 8, tzinfo=timezone.utc), tz=settings.tz, save=False)
    assert [row["label"] for row in payload["focus"]] == ["Back today · 10 days overdue"]
