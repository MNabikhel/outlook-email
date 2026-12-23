"""Sums and days written in words are read, a past day is not a coming one, and an outsider's ask about money that
CloseDesk can't place still gets a line to look at."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox import extract
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=timezone.utc)


def read(store, settings, body, subject="Note", sender="marta@brightmop.example"):
    raw = RawMessage(
        id="m", subject=subject, sender_name="Marta", sender_email=sender, received_at=NOW, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={},
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.mark.parametrize("said, figures", [
    ("eleven hundred and forty dollars", "$1,140"),
    ("six hundred and seventy-five dollars", "$675"),
    ("three hundred and eighteen dollars and fifty cents", "$318.50"),
    ("two thousand five hundred pounds", "£2,500"),
    ("by the eighth of January", "by 8 January"),
    ("by the twenty-first of March", "by 21 March"),
])
def test_words_are_read_as_figures(said, figures):
    assert extract.in_figures(said) == figures


@pytest.mark.parametrize("said", ["a few dollars", "one of the hundred things", "the first of many", "thousands of dollars", "I owe you one"])
def test_other_words_stay(said):
    assert extract.in_figures(said) == said


@pytest.mark.parametrize("body, amount, due", [
    ("Morning Dana! We did all the December visits, including the extra deep clean on the 19th. The total for the month comes to "
     "eleven hundred and forty dollars. If you could get that over to us by the eighth of January that would be lovely.\n\nMarta", "$1,140.00", "2027-01-08"),
    ("Hi Dana, we never did get the money for the calendars - it was six hundred and seventy-five dollars, billed back in November. "
     "Would you mind sorting it before we shut the books on the 30th? Cheers, Del", "$675.00", None),
    ("Q1 collection is billed in advance. The charge for January through March is three hundred and eighteen dollars and fifty cents. "
     "Kindly have it with us before the first collection on Monday the 11th of January.", "$318.50", "2027-01-11"),
])
def test_a_bill_in_words_is_seen(store, settings, body, amount, due):
    tasks = read(store, settings, body).actions
    assert any(amount in task.title and task.due_date == due for task in tasks), [(t.title, t.due_date) for t in tasks]


def test_a_day_gone_by_is_not_a_coming_one(store, settings):
    tasks = read(store, settings, "Hi Dana, we did the extra deep clean on the 19th. Could you send me the PO number for it?\n\nMarta").actions
    assert tasks and not [t.due_date for t in tasks if t.due_date == "2027-01-19"]


@pytest.mark.parametrize("body", [
    "Dana, the lads finished the fence on Tuesday. I quoted two thousand six hundred dollars and you paid me eight hundred up front so it's the rest I'm after.",
    "Hello, the difference on your account is $84.10. Could you square it when you get a moment?",
    "Morning, dropped a load of logs round the back. Ninety five. Cash or transfer either's fine, by new year if you can.",
    "hiya, did the windows fri. 60 quid same as usual. cheers jo",
    "Six chairs are finished, four hundred and twenty. Please make sure someone lets me in. Payment on delivery.",
    "Shoot fee 350, less the 100 deposit = 310 to pay. My usual 30 days from 15 December.",
    "Tab for the coffee cart in December comes to 87.50. You can square it with me on the 8th.",
])
def test_an_ask_about_money_is_never_nothing(store, settings, body):
    assert read(store, settings, body).actions


@pytest.mark.parametrize("body", [
    "Thank you for your payment of $84.10. No action is needed.",
    "Our January offer: any chair for $84.10. Order today and pay nothing until spring!",
    "Your order of $84.10 has shipped. Please send any feedback to our team.",
])
def test_news_that_names_a_sum_adds_no_line(store, settings, body):
    assert not [t for t in read(store, settings, body).actions if "it names" in t.title]


def test_a_bill_that_pays_itself_adds_no_line(store, settings):
    got = read(store, settings, "Your September bill for account ending 4471 is ready to view.\n\nAmount: 6,318.44\n\nYou pay by Direct Debit, so you don't need to do "
               "anything. We'll take the payment from your bank account on or just after 2 January 2027.\n\nPlease don't reply to this email.", subject="Your electricity bill is ready")
    assert not got.actions, [task.title for task in got.actions]


def test_a_sum_with_a_comma_is_named_whole(store, settings):
    got = read(store, settings, "Hi Dana, still waiting on the 6,318.44 for the marquee. Could you send it over this week?")
    assert not any("318.44" in task.title and "6,318.44" not in task.title for task in got.actions), [task.title for task in got.actions]
