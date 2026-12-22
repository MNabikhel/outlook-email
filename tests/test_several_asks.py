"""An email that asks for several things gets a task for each, and one that only sounds like it asks gets none."""

from __future__ import annotations

import time

import pytest

from controller_inbox import mail_words
from controller_inbox.models import DocumentType
from test_plain_bills import US, drop, eml, rows

LEA = "Lea Ortiz <lea@quarrybend.example>"


@pytest.fixture
def us(settings):
    settings.mailbox = US
    return settings


def tasks(store, settings, subject, body, **kw):
    [email] = drop(store, settings, eml(subject, body, **kw))
    return [(task.title, task.due_date) for task in email.actions]


@pytest.mark.parametrize(
    "body, wanted",
    [
        ("Hi Pat, can you send me the September rent roll and post the elevator accrual by Friday? Lea", ["rent roll", "elevator accrual"]),
        ("Pat, can you:\n(a) set up the new deduction and (b) tell me who signs the form?\n\nLea", ["deduction", "who signs"]),
        ("What's left:\n[ ] Pat - send the forecast to the bank\n[ ] Owen - price the steel\n\nLea", ["forecast"]),
        ("Pat, can you move the temp power to the electrical job? Also please send Owen the lien log.", ["temp power", "lien log"]),
    ],
)
def test_each_thing_asked_for_is_a_task(store, us, body, wanted):
    made = tasks(store, us, "This week", body, sender=LEA)
    assert len(made) == len(wanted), made
    for words in wanted:
        assert sum(words in title for title, _day in made) == 1, made


@pytest.mark.parametrize("sentence", ["Can you revise the invoice and resend it?", "Please review the draft and let me know what you think.", "Can you get to it today?", "Please correct these records and upload them again."])
def test_one_job_in_two_verbs_stays_one(sentence):
    assert mail_words.asks_apart(sentence) == [sentence]


@pytest.mark.parametrize(
    "body",
    [
        "Pay it no mind, that was our system. The fee is off.",
        "Book it! We won 5-4. What a night.",
        "Here's the pie recipe.\n\nPreheat the oven to 375. Add the sugar to the apples. Cover it with foil and bake for 40 minutes. Remove the foil and let it cool.",
        "Accrual entry\nStatus: Not started\nDue: 30 Sep\nOwner: Lena",
    ],
)
def test_what_only_sounds_like_an_instruction_is_no_task(store, us, body):
    assert [title for title, _day in tasks(store, us, "Note", body, sender=LEA) if not title.startswith("Read ")] == []


def test_the_readers_own_line_not_begun_is_still_a_task(store, us):
    [(_title, day)] = tasks(store, us, "Close tracker", "Accrual entry\nStatus: Not started\nDue: 30 Sep\nOwner: Pat", sender=LEA)
    assert day == "2026-09-30"


@pytest.mark.parametrize("body", ["Final bill is $4,300, half now and half by the end of January.", "The fence is up. Final bill is $4,300.00, 50% now and the balance by October 30."])
def test_a_bill_paid_in_two_halves_is_a_bill(store, us, body):
    drop(store, us, eml("Fence", body))
    assert [bill["amount"] for bill in rows(store, us)] == [4300.0]


STATEMENT = "STATEMENT OF ACCOUNT\nVarga Aggregate\nStatement period 08/01/2026 - 08/31/2026\nOpening balance   2,310.00\nPayments          2,310.00-\nInvoices          1,905.40\nClosing balance   1,905.40"


def test_a_vendors_statement_with_a_closing_balance_is_not_the_banks(store, us):
    [theirs, banks] = drop(
        store, us, eml("Statement of account", "Attached is your statement of account. Please remit the closing balance by October 9.", files=[("Statement.pdf", STATEMENT)]),
        eml("Account statement", "Your account statement is attached.", files=[("Statement.pdf", "ACCOUNT STATEMENT\nBusiness Checking\nStatement period 08/01/2026 - 08/31/2026\nBeginning balance 2,310.00\nEnding balance 1,905.40")]),
    )
    assert theirs.category == DocumentType.VENDOR_STATEMENT and [task.due_date for task in theirs.actions] == ["2026-10-09"]
    assert banks.category == DocumentType.BANK_STATEMENT


@pytest.mark.parametrize("piece", ["please (a) x (b) y; ", "can you send it and post it and ", "Lea: a - b ", "1"])
def test_long_text_takes_no_time(piece):
    text = piece * (200_000 // len(piece))
    start = time.perf_counter()
    mail_words.asked_list(text)
    mail_words.wants_work(text)
    mail_words.asks_apart(text)
    mail_words.told_to_do(text)
    assert time.perf_counter() - start < 4
