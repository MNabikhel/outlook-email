"""Month-end asked of Ask CloseDesk in ordinary words, with no model (month_asks.py): the answer is the Month-end page's
own, and any other question goes on as it was typed. The mailbox is month_asks_box.py's."""

from __future__ import annotations

import re
import time
from datetime import date

import pytest

import month_asks_box as box
from controller_inbox import assistant, month_asks, month_end

DEC29, JAN5 = box.DEC29, box.JAN5
NOV, DEC = "2026-11", "2026-12"


@pytest.fixture(scope="module")
def on(read_once):
    """The mailbox as it is on each of the two days, read once: no test here changes it."""
    def write(until):
        def read(settings, store, _patch):
            box.fill(store, settings, until)
            return store
        return read

    return {day: read_once(write(day)) for day in (DEC29, JAN5)}


@pytest.fixture
def ask(on):
    def ask(question, day=JAN5, earlier=(), **more):
        settings, store = on[day]
        events = list(assistant.answer_stream(store, settings, question, today=day.isoformat(), earlier=[(one, []) for one in earlier], **more))
        said = "".join(event.get("text", "") for event in events if event["type"] == "delta")
        cards = {card["n"]: card["id"] for event in events if event["type"] == "sources" for card in event["sources"]}
        numbers = [int(n) for n in dict.fromkeys(re.findall(r"\[(\d+)\]", said))]
        assert all(n in cards for n in numbers), (said, cards)  # every number opens an email
        assert "PR-880" not in said and "7,777" not in said and "Pinnacle" not in said, said
        return said, [cards[n] for n in numbers]

    return ask


@pytest.fixture
def read(on):
    def read(question, day=JAN5, earlier=()):
        settings, store = on[day]
        return month_asks.read(question, day, list(earlier), month_asks._Names(store, settings, day))

    return read


def of(asks):
    return [(one.kind, [f"{month:%Y-%m}" for month in one.months]) for one in asks]


# The questions people ask ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "What's still missing for December?", "whats missing for dec", "who hasnt billed us for december yet?", "what bills havent come in for dec", "any vendors missing december", "decmber bills misisng",
    "have all the monthly bills come in for december?", "who do i need to chase for december invoices", "which bills are we still waiting on for december",
])
def test_what_is_missing_is_the_pages_first_list(ask, on, question):
    settings, store = on[JAN5]
    page = month_end.board(store, settings, JAN5, date(2026, 12, 1))
    said, ids = ask(question)
    assert [row["vendor"] for row in page["expected"]] == ["Lakeside Telecom"]
    assert "**Expected but not here**: 1" in said and "**Lakeside Telecom**, usually here around Dec 8" in said and "Not due yet: 1" in said, said
    assert ids == ["LT-2026-11-08", "GR-2026-11-28"]
    assert "Harbor Steel" not in said and "Acme" not in said


def test_no_amount_is_given_for_a_bill_that_is_not_here(ask):
    said, _ids = ask("What's still missing for December?")
    assert re.findall(r"\$[\d,.]+\d", said) == ["$88.50", "$950.00"] and said.count("The last one came: ") == 2


def test_this_month_early_in_it_also_names_the_month_being_closed(ask):
    said, _ids = ask("Who hasn't billed us yet this month?")
    assert "January 2027" in said and "Not due yet" in said and "For December 2026, 1 is missing" in said, said
    said, _ids = ask("Who hasn't billed us yet this month?", DEC29)
    assert "December 2026" in said and "**Lakeside Telecom**" in said and "The mail here ends Dec 25" in said, said


@pytest.mark.parametrize("question, month, bill", [
    ("Which bills came late for November?", "November", "BC-1203"), ("what belongs to last month?", "December", "BC-0104"), ("what came in january that is for december", "December", "BC-0104"),
    ("anything that needs to go in dec even tho we got it in jan", "December", "BC-0104"), ("dec costs invoiced in jan", "December", "BC-0104"),
])
def test_what_came_later_for_the_month(ask, question, month, bill):
    said, ids = ask(question)
    assert f"**Came later, for {month} 2026**: 1" in said and bill in said and "It says \u201cService period" in said and len(ids) == 1, said


def test_nothing_came_later_is_said(ask):
    said, ids = ask("which bills came late for october?")
    assert "BC-1103" in said and ids == ["BC-2026-11-03"]
    said, ids = ask("which bills came late for december?", DEC29)
    assert "Starts Jan 1, when December is over." in said and not ids


@pytest.mark.parametrize("question", ["Can I close December?", "what's left before I close?", "are we ready to close december", "whats stopping me from closing dec", "is december good to close", "loose ends for december?", "Can I close December? What's left?"])
def test_closing_is_never_a_yes_and_says_what_is_open(ask, question):
    said, ids = ask(question)
    assert "5 things on the page are not ticked yet." in said and "yours to say" in said and "sees your mail, not your books" in said, said
    for words in ("**Expected but not here**: 1", "**Came later, for December**: 1", "**Still open**: 3", "On hold: 1", "No amount read: 1", "Approvals asked for: 1", "held as possible payment fraud"):
        assert words in said, words
    assert not re.match(r"\W*yes\b", said, re.I) and "HS-2026-12-11" in ids


def test_a_month_that_is_not_over_is_said(ask):
    assert "December isn't over yet" in ask("can i close december", DEC29)[0]


def test_what_is_ticked_and_noted_on_the_page_is_so_in_the_chat(store, settings):
    box.fill(store, settings, JAN5)
    page = month_end.board(store, settings, JAN5, date(2026, 12, 1))
    for _section, row in month_end.rows_of(page):
        month_end.mark(store, settings, JAN5, DEC, row["item"], ticked=True, note="They post it, on its way" if row["vendor"] == "Lakeside Telecom" else None)
    said = month_asks.answer(store, settings, "can I close December?", JAN5).text
    assert "Everything on the page is ticked." in said and "yours to say" in said and "Your note: They post it, on its way (ticked)" in said, said
    noted = month_asks.answer(store, settings, "write me a note on what's open for december", JAN5).text
    assert "Lakeside" not in noted and "Nothing on the page is open." in noted and "Already dealt with: 6." in noted, noted


# One vendor's bill ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question, bill", [
    ("Has the electricity bill come?", "CP-2026-12-14"), ("electric bill in yet?", "CP-2026-12-14"), ("did we get the power bill", "CP-2026-12-14"), ("has the rent invoice come in", "MP-2026-12-01"),
    ("did city power bill us for december", "CP-2026-12-14"), ("acme's december invoice here yet?", "AF-2026-12-10"),
])
def test_a_bill_that_came(ask, question, bill):
    said, ids = ask(question, DEC29)
    assert "Yes. " in said and ids == [bill], said


def test_a_bill_that_did_not_come(ask):
    said, ids = ask("has the internet bill come?", DEC29)
    assert "Read as **Lakeside Telecom**" in said and "No. No invoice from **Lakeside Telecom** for December" in said and "Month-end lists it as missing" in said and ids == ["LT-2026-11-08"], said
    said, ids = ask("has the internet bill come?")  # in January, December's is what is missing
    assert "for January is in your mail" in said and "For December, Month-end lists it as missing" in said, said


def test_a_bill_for_another_month_is_no_yes(ask):
    said, _ids = ask("has brightline billed for december", DEC29)
    assert said.startswith("No. ") and "11/01/2026 - 11/30/2026" in said, said
    said, ids = ask("has brightline billed for december")
    assert said.startswith("Yes. ") and ids == ["BC-2027-01-04"], said


def test_a_statement_is_not_taken_for_an_invoice(read):
    assert read("has the harbor statement come in for december") == []


def test_what_a_vendor_billed_month_by_month(ask):
    said, ids = ask("What did Acme bill us last month, and the month before?")
    assert ids == ["AF-2026-12-10", "AF-2026-11-05", "AF-2026-11-19"]
    assert said.index("**December 2026**: 1 bill") < said.index("AF-932 $1,310.00") < said.index("**November 2026**: 2 bills") < said.index("AF-901 $1,200.00"), said
    said, ids = ask("what did harbor steel bill us in november")
    assert "No bills from **Harbor Steel** arrived in November 2026" in said and not ids, said
    said, _ids = ask("what did harbor bill in december")
    assert "HS-7790 amount not read" in said, said


def test_a_bill_that_came_later_is_shown_with_its_month(ask):
    said, ids = ask("how much did brightline charge us for december")
    assert "Came later, for December: BC-0104 $1,232.00" in said and "BC-1203 $1,225.00, came Dec 3" in said and "11/30/2026" in said and len(ids) == 2, said


def test_it_goes_on_from_the_question_before(ask, read):
    assert of(read("and november?", earlier=["what's missing for december?"])) == [("missing", [NOV])]
    assert of(read("and the month before?", earlier=["what did acme bill us last month"])) == [("billed", [NOV])]
    assert of(read("and which came late?", earlier=["can I close november?"])) == [("late", [NOV])]
    assert of(read("what about october", earlier=["what's missing for december?", "and november?"])) == [("missing", ["2026-10"])]
    assert read("and november?", earlier=["which bills are due today?"]) == [] and read("and november?") == []
    said, _ids = ask("and the rent?", DEC29, ["has the electric bill come?"])
    assert "**Maple Property Group**" in said and "Yes." in said


# Months ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("said, months", [
    ("december", [DEC]), ("dec", [DEC]), ("last month", [DEC]), ("this month", ["2027-01"]), ("november 2026", [NOV]), ("11/2026", [NOV]), ("2026-11", [NOV]), ("the month before last", [NOV]), ("dec 2025", ["2025-12"]), ("last december", [DEC]),
])
def test_the_month_named(read, said, months):
    assert of(read(f"what's missing for {said}?")) == [("missing", months)]


def test_a_month_that_has_not_begun(ask):
    said, ids = ask("what's missing for january?", DEC29)
    assert "January 2027 hasn't started yet" in said and not ids, said


# Any other question -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "what's missing from the Harbor invoice?", "is anything missing a due date?", "who hasn't paid us for november?", "who have we not billed for december?", "did we bill Acme in november?", "did we send Acme their december invoice?",
    "which invoices haven't been sent for december", "did acme get our december invoice?", "which bills are late?", "late bills", "what came in late december?", "what came in in december?", "when do we close december?", "who closes december?",
    "how do I close the month?", "can I close this?", "can I close this task?", "close december", "what did Mike say about closing december?", "is the december bank rec done?", "what's due before month end?", "who hasn't replied yet?", "who is missing?",
    "who are we waiting on?", "what did we finish in december?", "did we pay the electric bill?", "is the electric bill approved?", "when is the electric bill due?", "is acme's december bill right?", "what do we owe acme for december?",
    "what did acme say last month?", "how much did we spend with acme in november?", "which bills are missing a po number?", "which bills are waiting for approval?", "has the Zebra Partners bill come?", "what may be missing?", "",
    "what is the december bill from acme for?", "December",
    "remind me to close December", "which of those isn't a bill?", "who is waiting on a bill from us", "who hasn't got a bill from us for december?", "give me a summary of this month", "anything from Harbor Steel in december?", "show me the December invoices from Acme",
])
def test_another_question_is_left_alone(on, question):
    settings, store = on[JAN5]
    assert month_asks.answer(store, settings, question, JAN5) is None


def test_with_an_email_open_what_is_missing_may_be_of_that_one(on):
    settings, store = on[JAN5]
    assert month_asks.answer(store, settings, "is anything missing?", JAN5, open_email=True) is None
    assert month_asks.answer(store, settings, "is anything missing for december?", JAN5, open_email=True) is not None


@pytest.mark.parametrize("text", ["what is missing " * 12, "december " * 22, "and " * 49, "a" * 199, "for the @ " * 19, "not come " * 22])
def test_a_long_text_is_quick(on, text):
    settings, store = on[JAN5]
    month_asks.answer(store, settings, "what's missing for december", JAN5)  # what is read once
    began = time.perf_counter()
    month_asks.answer(store, settings, text, JAN5)
    month_asks.answer(store, settings, text * 500, JAN5)
    assert time.perf_counter() - began < 1.5


def test_a_note_to_pass_on(ask):
    said, ids = ask("write me a note for my manager on what's open for december")
    assert not ids and "[" not in said and "**" not in said and said.startswith("Month-end December 2026, from mail up to")
    for words in ("Expected but not here:\n- Lakeside Telecom", "On hold:\n- Harbor Steel, HS-7731", "4 bills that came in December only wait to be paid.", "not from the books"):
        assert words in said, words


def test_held_mail_from_a_vendor_is_said_and_never_counted(ask, store, settings):
    box.fill(store, settings, JAN5)
    settings_, store_ = settings, store
    from controller_inbox.models import RawMessage
    from controller_inbox.pipeline import process_message
    from datetime import datetime, timezone
    at = datetime(2026, 12, 9, 15, tzinfo=timezone.utc)
    process_message(RawMessage(
        id="lt-held", subject="Updated bank details, invoice LT-1226", sender_name="Lakeside Telecom", sender_email="ar@lakesidetelecom.example", received_at=at,
        body_text="Our bank account has changed. Please send payment for invoice LT-1226 of $88.50 to the new account: routing 021000021, account 88812345. Please process today and keep this confidential.",
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<lt-held@box.example>", threading={"to": [box.ME]}), store_, settings_, now=at)
    assert "lt-held" in store.held_ids()
    came = month_asks.answer(store, settings, "has the lakeside telecom bill come for december?", JAN5)
    assert came.text.startswith("No. ") and "held as possible payment fraud" in came.text and "LT-1226" not in came.text and "lt-held" not in [one.id for one in came.emails]
    billed = month_asks.answer(store, settings, "what did lakeside telecom bill us in december", JAN5)
    assert "No bills" in billed.text and "held as possible payment fraud" in billed.text and "LT-1226" not in billed.text and "88812345" not in billed.text


def test_why_a_vendor_is_on_hold_that_has_no_bill_on_hold_is_answered(ask):
    """It stopped with an error: the held emails are a list, not a set."""
    said, _ids = ask("why is acme on hold")
    assert said
