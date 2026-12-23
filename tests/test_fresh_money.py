"""Money already sent or received is no bill, the sum asked to be paid is the one taken, and terms and "within ten days
of today" give their own day."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import extract, invoices, plain_bills
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 14)


def read(store, settings, subject, body):
    raw = RawMessage(
        id="m", subject=subject, sender_name="Ivo Marsh", sender_email="ivo@marshfield.example", received_at=NOW, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={},
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.mark.parametrize("subject, body", [
    ("Re: statement", "Hi Dana, got the statement, thank you. I've sent $640 today which clears invoices 221 and 224. Have a lovely week.\n\nIvo"),
    ("Remittance please", "Good day. We received $1,800 on the 9th with no reference. Could you tell us which invoices it covers?\n\nIvo"),
])
def test_money_already_moved_is_no_bill(store, settings, subject, body):
    email = read(store, settings, subject, body)
    assert not [task.title for task in email.actions if task.title.startswith("Code and enter")], [task.title for task in email.actions]
    assert email.category.value != "ap_invoice"
    assert bool(email.actions) == ("?" in body), [task.title for task in email.actions]


def test_the_sum_asked_to_be_sent_is_the_one():
    said = "Your retainer balance has fallen to $420. Under our agreement it is to be restored to $2,500, so please remit $2,080 within 14 days of today."
    assert plain_bills.amount_owed(said) == 2080.0
    assert plain_bills.amount_owed("We received $300 but $200 is still owed, please pay $200 by Friday.") == 200.0


def test_terms_count_from_the_invoice_date_said_in_words():
    said = "Invoice for November cleaning is attached, $620. Our usual terms, net 30 from invoice date of 4 December."
    assert invoices.terms_due(said, TODAY)[0] == date(2027, 1, 3)


def test_within_ten_days_of_today():
    assert extract.within_days("We'd appreciate payment within ten days of today.", as_of=TODAY) == "2026-12-24"


def test_within_ten_days_of_today_on_the_task(store, settings):
    email = read(store, settings, "Invoice SP-207", "Dana,\n\nSP-207, $1,340, work done 8 December. We'd appreciate payment within ten days of today.\n\nIvo")
    assert [task.due_date for task in email.actions] == ["2026-12-24"]


@pytest.mark.parametrize("then, due", [("Need it by the 29th.", "2026-12-29"), ("", "2026-12-31"), ("Bea needs it by the 29th.", "2026-12-31")])
def test_the_sooner_day_said_just_after(store, settings, then, due):
    email = read(store, settings, "Invoice for January", f"Morning. I want this in before year end, can you send me an invoice for the January consulting? {then}\n\nIvo")
    assert due in [task.due_date for task in email.actions], [(task.title, task.due_date) for task in email.actions]


@pytest.mark.parametrize("said, owed", [
    ("Amount due: $4,000.00 by January 8. If paying after January 8, please remit $4,200.00.", 4000.0),
    ("Amount due: $4,000.00. Please remit $4,200.00 if paying after January 8.", 4000.0),
    ("Balance due $1,200.00 for December, due January 8. Please remit $35.00 for the returned check fee separately.", 1200.0),
    ("Balance due $5,000.00. Please remit $1,000.00 now and the rest by January 30.", 5000.0),
    ("$5,000.00 is due January 8, please remit $1,000.00 now, and the rest on the 30th.", 5000.0),
    ("Balance due $5,000.00. Please remit $5,000.00 by January 8.", 5000.0),
    # Two sums that could each be meant: neither is picked.
    ("Balance due $1,200.00. Please remit $900.00.", None),
])
def test_a_sum_asked_beside_what_is_owed_is_not_it(said, owed):
    assert plain_bills.amount_owed(said) == owed


@pytest.mark.parametrize(("said", "owed"), [
    ("Total for the job $3,200. Please remit $1,200 for the remainder.", 1200.0),
    ("Invoice total: $2,000.00. Because of the credit on your account, please remit $1,850.00 instead.", 1850.0),
    ("Total: $1,000.00. Please remit $1,100.00, the old total plus the rush charge.", 1100.0),
    ("Total: $980.00\nPlease remit $1,029.00 (includes 5% late penalty).", 1029.0),
    ("Total $2,000.00. Please remit $1,500.00 within 10 days after you get this.", 1500.0),
    ("Total: $1,000.00. You paid $400.00. Please remit $600.00 by Friday, and tell me if you have any questions.", 600.0),
    ("Total: $1,000.00. You paid $400.00. If you haven't already, please remit $600.00.", 600.0),
    ("Total: $1,000.00. You paid $400.00. Please remit $600.00 to avoid a late fee.", 600.0),
    ("Balance due $200.00 plus a $10.00 late fee. Please remit $210.00.", 210.0),
    # A deposit that only says what the sum beside it is stays as it was read before.
    ("Total: $2,000.00. Please remit $500.00 deposit.", 2000.0),
    ("Total: $200.00. Please pay $25 late fee.", 200.0),
])
def test_an_honest_sum_to_remit_is_still_what_is_owed(said, owed):
    assert plain_bills.amount_owed(said) == owed
