"""An email that asks for several things gets a task for each, and one that only sounds like it asks gets none."""

from __future__ import annotations

import pytest

from controller_inbox import for_whom, mail_words
from controller_inbox.models import DocumentType
from helpers import in_time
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


@pytest.mark.parametrize("sentence", ["Can you revise the invoice and resend it?", "Please review the draft and let me know what you think.", "Can you get to it today?", "Can you find the packing slip and send the vendor a copy?", "Book it to 6400 and send me the total.", "Can you make sure the crane is paid and give me a shout?", "Can you pull the August tickets and make a list of what's missing?", "Please correct these records and upload them again."])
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


@pytest.mark.parametrize(
    "mailbox, owner", [("preed@quarrybend.example", "Pat Reed"), ("patr@quarrybend.example", "Pat Reed"), (US, "AP"), (US, "Accounting team")]
)
def test_a_task_that_may_be_the_readers_is_kept(store, settings, mailbox, owner):
    settings.mailbox = mailbox
    [email] = drop(store, settings, eml("Close tracker", f"Accrual entry\nStatus: Not started\nDue: 30 Sep\nOwner: {owner}", sender=LEA, to=mailbox))
    assert [task.due_date for task in email.actions] == ["2026-09-30"]


@pytest.mark.parametrize(
    "body",
    [
        "Who's off next week:\n\nOwen - out Monday to Wednesday\nPat - out Friday\nLena - here all week",
        "Owen: turkey club, no mayo\nPat: chicken salad wrap\nLena: veggie burger with fries",
        "Owen: finished the steel takeoff\nPat: closed August and posted accruals\nLena: working on the bond",
        "Lunch leftovers. What's left:\n- two turkey subs\n- a tray of cookies in the fridge\n- chips and salsa",
        "What's left\n- paint the east stair\n- hang doors on level 2\n- final clean on level 1",
        "From you we heard this:\n- the pump works fine\n- the gate still sticks",
    ],
)
def test_a_list_of_who_and_what_that_asks_nothing_gives_no_task(store, us, body):
    assert tasks(store, us, "This week", body, sender=LEA) == []


def test_one_things_day_is_not_the_others(store, us):
    made = dict(tasks(store, us, "This week", "Need you to (1) approve the timesheets, (2) send me the WIP by Thursday, and (3) call Harlan.\n\nLea", sender=LEA))
    assert sorted(made.values(), key=str) == ["2026-09-24", None, None], made


def test_a_choice_of_two_is_one_question(store, us):
    assert len(tasks(store, us, "Tile", "Can you pick (a) the blue tile or (b) the gray tile?", sender=LEA)) == 1


def test_a_food_bill_is_no_recipe(store, us):
    assert len(tasks(store, us, "Sysco", "Send the butter and sugar invoice to Owen. Code it to 6400.", sender=LEA)) == 2


@pytest.mark.parametrize(
    "words, title",
    [
        ("Ready for us to start phase two?", "Reply"),
        ("Need us Wednesday or Friday?", "Reply"),
        ("Can we get the crane on Friday?", "Reply"),
        ("Please send payment or call me about the change order and send a corrected PO.", "corrected PO"),
        ("We need a signed copy of the delivery ticket back.", "signed copy"),
    ],
)
def test_what_a_bill_asks_besides_is_kept_and_has_no_bills_day(store, us, words, title):
    made = tasks(store, us, "Invoice 501", f"Invoice 501 for $900.00 is due 10/15. {words}")
    assert any(title in one for one, _day in made), made
    if "signed" in words:
        assert [day for one, day in made if title in one] == [None]


@pytest.mark.parametrize("words", ["Can it go out by Friday?", "Would you be able to send it by Wednesday?", "Please send payment or tell me when we can expect it."])
def test_what_asks_only_for_the_money_is_the_bills_own_task(store, us, words):
    assert len(tasks(store, us, "Invoice 501", f"Invoice 501 for $900.00 is due 10/15. {words}")) == 1


@pytest.mark.parametrize("body", ["Get 50% now on all tools! Spend $300 and save. Offer ends Friday.", "Take 20% now off your order of $500 or more."])
def test_an_offer_with_a_percent_now_is_no_bill(store, us, body):
    drop(store, us, eml("Sale", body))
    assert rows(store, us) == []


STATEMENT = "STATEMENT OF ACCOUNT\nVarga Aggregate\nStatement period 08/01/2026 - 08/31/2026\nOpening balance   2,310.00\nPayments          2,310.00-\nInvoices          1,905.40\nClosing balance   1,905.40"


def test_a_vendors_statement_with_a_closing_balance_is_not_the_banks(store, us):
    [theirs, banks] = drop(
        store, us, eml("Statement of account", "Attached is your statement of account. Please remit the closing balance by October 9.", files=[("Statement.pdf", STATEMENT)]),
        eml("Account statement", "Your account statement is attached.", files=[("Statement.pdf", "ACCOUNT STATEMENT\nBusiness Checking\nStatement period 08/01/2026 - 08/31/2026\nBeginning balance 2,310.00\nEnding balance 1,905.40")]),
    )
    assert theirs.category == DocumentType.VENDOR_STATEMENT and [task.due_date for task in theirs.actions] == ["2026-10-09"]
    assert banks.category == DocumentType.BANK_STATEMENT


def test_a_card_statement_that_asks_to_be_paid_is_no_vendors(store, us):
    [email] = drop(store, us, eml("Your credit card statement of account", "Statement of account for card ending 4471\nPrevious balance $1,310.00\nClosing balance $905.40\nPlease pay by October 12.", sender="Cards <cards@harborstatebank.example>"))
    assert email.category != DocumentType.VENDOR_STATEMENT and [task.due_date for task in email.actions] == ["2026-10-12"]


@pytest.mark.parametrize("piece", ["please (a) x (b) y; ", "can you send it and post it and ", "Lea: a - b ", "Lea: due by ", "or ", "1"])
def test_long_text_takes_no_time(piece):
    def read(length):
        text = piece * (length // len(piece))
        mail_words.asked_list(text)
        mail_words.wants_work(text)
        mail_words.asks_apart(text)
        mail_words.told_to_do(text)
        mail_words.only_about_the_bill(f"Please send payment {text}")
        for_whom.given_to(text, ["lea@quarrybend.example"])

    in_time(read, 200_000, 4)


def test_the_last_thing_in_a_sentence_loses_its_full_stop(store, us):
    """"(1) ..., (2) ..., and (3) AP aging." ends the sentence, not the task's title; "Acme Inc." keeps its own."""
    titles = [title for title, _ in tasks(store, us, "PBC list", "Hi Pat, please provide by September 25, 2026: (1) August bank recs, (2) inventory rollforward, and (3) AP aging. Lea")]
    assert any(title.endswith("AP aging") for title in titles) and any(title.endswith("August bank recs") for title in titles)
    assert mail_words.item_title("the W-9 for Acme Inc.", "Lea") == "Lea needs: the W-9 for Acme Inc."
