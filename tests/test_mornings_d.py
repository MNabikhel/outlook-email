"""A property manager's mornings: one utility with an account for each building, and what came of it."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import bills_asked
from controller_inbox.monthly_bills import Mail, by_account, by_vendor, expected

from test_mail_kinds import drop  # noqa: F401
from test_monthly_bills import NOV, b

ADDRESS = {"rivertown water", "@rivertownexample"}


def water(day: str, account: str, amount: float) -> object:
    return b(day, amount, vendor="Rivertown Water", goes_by=set(ADDRESS), number="", key=f"{day}-{account}", id=f"{day}-{account}",
             said=f"{day}-{account}", paper=f"city of rivertown water\naccount number: rw-{account}\namount due")


def look(bills, today: str, sent=()):
    today = date.fromisoformat(today)
    days = [date.fromordinal(n) for n in range(date(2026, 1, 1).toordinal(), today.toordinal() + 1)]
    mail = Mail(days, [], [], list(bills), set(ADDRESS), sent=list(sent))
    return [found for vendor in by_vendor(bills) for one in by_account(vendor) if (found := expected(one, NOV, today, mail))]


BUILDINGS = (("100112", 412.0), ("100140", 388.0), ("100107", 263.0))
HISTORY = [water(f"2026-{month:02}-03", account, amount) for month in (8, 9, 10) for account, amount in BUILDINGS]


def test_the_one_account_whose_bill_did_not_come_is_missing():
    came = [water("2026-11-03", account, amount) for account, amount in BUILDINGS[:2]]
    (found,) = look([*HISTORY, *came], "2026-11-20")
    assert (found.state, found.vendor) == ("missing", "Rivertown Water, account ending 0107")
    assert [one.id for one in found.based_on] == ["2026-08-03-100107", "2026-09-03-100107", "2026-10-03-100107"]


def test_every_account_that_came_leaves_nothing():
    assert look([*HISTORY, *(water("2026-11-03", account, amount) for account, amount in BUILDINGS)], "2026-11-20") == []


def test_a_bank_account_that_changes_is_not_a_second_account():
    """One bill a month that names one account, then another: still one vendor, whose bill is here."""
    bills = [water("2026-08-03", "111111", 400), water("2026-09-03", "111111", 400), water("2026-10-03", "222222", 400), water("2026-11-03", "222222", 400)]
    assert look(bills, "2026-11-20") == []


def test_their_mail_about_another_account_casts_no_doubt_on_this_one():
    came = [water("2026-11-03", account, amount) for account, amount in BUILDINGS[:2]]
    sent = [{"id": one.id, "goes_by": set(ADDRESS), "day": one.day, "received_at": one.received_at, "subject": "Your water bill",
             "body": f"Account number: RW-{one.id[-6:]}. $412.00 is due on November 24."} for one in came]
    (found,) = look([*HISTORY, *came], "2026-11-20", sent)
    assert (found.state, found.why) == ("missing", "")


@pytest.mark.parametrize("question", [
    "Which bills are missing?", "Which bills have not arrived this month?", "What bills are we still waiting for?",
    "What hasn't come yet that usually does?", "Which invoices haven't come?", "Missing bills?",
    "which invoices are missing?",
])
def test_the_chat_takes_a_question_about_what_has_not_come_to_month_end(question):
    assert bills_asked.asks_what_did_not_come(question)


@pytest.mark.parametrize("question", ["Which bills are missing a due date?", "Which bills have come this month?", "What bills are due?", "What am I waiting on?"])
def test_other_questions_are_not_taken_for_it(question):
    assert not bills_asked.asks_what_did_not_come(question)


@pytest.mark.parametrize("body, asked", [
    ("Join us for the monthly business mixer. RSVP on our site if interested.", False),
    ("We are holding a spring landlord breakfast. Sign up online if you are interested.", False),
    ("Tell me if you are interested in the corner unit for your sister. I am holding it for you until Friday.", True),
])
def test_an_open_invitation_is_not_somebody_waiting_on_an_answer(drop, body, asked):  # noqa: F811
    email = drop("Monthly mixer invitation", body, sender="Riverside Chamber <events@riversidechamber.org>")
    assert bool(email.actions) is asked
