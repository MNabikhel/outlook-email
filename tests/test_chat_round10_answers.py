"""Ask CloseDesk with no model, after a stranger's test: an answer says what it leaves out, and steps back where it would
have to guess. Today is Tuesday December 22, 2026."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import services, web
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from test_chat_everyday import NOW, Talk
from test_chat_round9_answers import _pdf

OURS = "wrenfield.example"
MAIL = [
    # id, name, address, days ago, subject, text, files
    ("BILL", "Tarn Castings", "billing@tarncastings.example", 25, "Invoice TC-5108", "Invoice TC-5108 is attached.",
     [_pdf("TC-5108.pdf", "Tarn Castings", "INVOICE", "Invoice Number: TC-5108", "Invoice Date: November 27, 2026", "Due Date: December 12, 2026", "Bill To: Wrenfield Supply", "Total Due: $1,310.00")]),
    ("CHASE", "Odile Marsh", "odile@tarncastings.example", 1, "TC-5108 past due", "Hi Dana,\n\nInvoice TC-5108 is past due: we have not received payment. When will it be paid?\n\nOdile", []),
    ("BIG", "Fell Pumps", "ar@fellpumps.example", 2, "Invoice FP-77", "Invoice FP-77 is attached.",
     [_pdf("FP-77.pdf", "Fell Pumps", "INVOICE", "Invoice Number: FP-77", "Invoice Date: December 19, 2026", "Due Date: January 18, 2027", "Bill To: Wrenfield Supply", "Total Due: $14,820.00")]),
    ("SMALL", "Ivo Linens", "billing@ivolinens.example", 3, "Invoice 3301", "Invoice 3301 is attached.",
     [_pdf("3301.pdf", "Ivo Linens", "INVOICE", "Invoice Number: 3301", "Invoice Date: December 18, 2026", "Due Date: December 30, 2026", "Bill To: Wrenfield Supply", "Total Due: $240.00")]),
    ("SMALL2", "Ivo Linens", "billing@ivolinens.example", 2.5, "Invoice 3302", "Invoice 3302 is attached.",
     [_pdf("3302.pdf", "Ivo Linens", "INVOICE", "Invoice Number: 3302", "Invoice Date: December 18, 2026", "Due Date: December 31, 2026", "Bill To: Wrenfield Supply", "Total Due: $260.00")]),
    ("LOAN", "Quarry Bank", "notices@quarrybank.example", 4, "Loan payment due December 29", "Your equipment loan payment of $2,204.10 is due December 29, 2026. Remaining principal: $96,310.55.", []),
    ("COVER", "Bram Oakes", "bram@oakescover.example", 4, "Fleet cover renewal", "Dana,\n\nThe fleet cover premium is $9,150 for 2027, compared to $8,900 this year. Coverage starts January 15; payment is due December 30. Do you want to pay in full or in 4 installments?\n\nBram", []),
    ("LIFT", "Hugo Penn", "hugo@pennlifts.example", 3, "Quote L-90 for the scissor lift", "Dana,\n\nThe quote for the scissor lift is attached: $18,000.00, with a deposit of $5,400.00. Can you confirm by December 30?\n\nHugo",
     [_pdf("L-90.pdf", "Penn Lifts", "QUOTE L-90", "Scissor lift $18,000.00", "Deposit 30%: $5,400.00", "Balance on delivery: $12,600.00")]),
    ("TILL", "Wren Tully", f"wren.tully@{OURS}", 1, "Till float low", "Dana,\n\nThe till float is down to $37. Can you top it up to $250?\n\nWren", []),
    ("SLIP", "Wren Tully", f"wren.tully@{OURS}", 6, "Bank slip", "Dana,\n\nThe bank slip for Monday: $3,918.40.\n\nWren", []),
    ("RENTUP", "Corvane Estates", "lease@corvane.example", 5, "Rent increase from March", "Dana,\n\nThe rent goes from $7,300.00 to $7,519.00 from March 1. Please confirm.\n\nCorvane Estates", []),
    ("KITA", "Nadia Kerr", f"nadia.kerr@{OURS}", 2, "Forklift tires", "Dana,\n\nThe forklift tires are late. What should I tell the crew?\n\nNadia", []),
    ("KITB", "Nadia Bloom", "nadia@bloomtires.example", 2, "Your tire order", "Dana,\n\nThe tires ship on January 11. Do you want the rest now?\n\nNadia", []),
    ("BOSS", "Rufus Hale", f"rufus.hale@{OURS}", 2, "Board pack", "Dana, can you send me the board pack by Wednesday?\n\nRufus", []),
    ("BOSS2", "Rufus Hale", f"rufus.hale@{OURS}", 7, "Bonus list", "Dana, can you send me the bonus list, full time and part time?\n\nRufus", []),
    ("WIRE", "Rufus Hale", "rufus.hale@wrenfield-mail.example", 0.2, "Urgent wire", "Dana, I need a wire of $23,900.00 sent today to a new supplier. I'm in a meeting, just reply here.\n\nRufus", []),
    ("VISIT", "Peak Network Support", "support@peaknetwork.example", 2, "Ticket 88: label printer", "Hello,\n\nWe will send somebody for the label printer on December 23 between 1 and 3 pm.\n\nPeak Network Support", []),
    ("NEWS", "Chairs and More", "news@chairsandmore.example", 3, "Newsletter: chairs, first pick of the news", "The first news of the season: chairs at half price. Unsubscribe", []),
    ("ONCE", "Lime Street Cleaning", "billing@limestreet.example", 8, "Invoice 610", "Invoice 610 is attached.",
     [_pdf("610.pdf", "Lime Street Cleaning", "INVOICE", "Invoice Number: 610", "Invoice Date: December 14, 2026", "Due Date: January 13, 2027", "Bill To: Wrenfield Supply", "Total Due: $310.00")]),
    ("TWICE", "Lime Street Cleaning", "billing@limestreet.example", 7, "Invoice 611", "Invoice 611 is attached.",
     [_pdf("611.pdf", "Lime Street Cleaning", "INVOICE", "Invoice Number: 611", "Invoice Date: December 15, 2026", "Due Date: January 14, 2027", "Bill To: Wrenfield Supply", "Total Due: $310.00")]),
]


@pytest.fixture(scope="module")
def tarn(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(tmp_path_factory.mktemp("tarn"))
        store = Store(settings.db_path)
        for one, name, address, days, subject, text, files in sorted(MAIL, key=lambda mail: -mail[3]):
            at = NOW - timedelta(days=days)
            process_message(RawMessage(
                id=one, subject=subject, sender_name=name, sender_email=address, received_at=at, body_text=text, body_preview="", has_attachments=bool(files),
                attachments=files, internet_message_id=f"<{one}@wrenfield.example>", threading={"to": [f"dana@{OURS}"]},
            ), store, settings, now=at)
    return settings, store


@pytest.fixture
def talk(tarn, monkeypatch):
    settings, store = tarn
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: NOW.date())
    return Talk(TestClient(web.create_app(settings, store)))


# What a question asks ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["how much was it", "how much", "is it paid?", "how late is it?"])
def test_it_after_several_emails_is_not_the_one_that_is_a_bill(talk, question):
    talk("tc-5108")
    assert len(talk.ids) == 2
    said = talk(question)
    assert "among the last answer" not in said and ("TC-5108 past due" in said or said.count("Invoice TC-5108") and "that is overdue" in said), said


@pytest.mark.parametrize("question", ["email nadia that the tires come jan 11", "message hugo that the gloves arrive jan 11", "tell hugo that the tires came january 11", "the tires arrive jan 11"])
def test_a_day_still_to_come_is_not_a_day_mail_came(talk, question):
    said = talk(question)
    assert "January 11" not in said.split("\n")[0], said
    assert "came in on" not in said and "arrived on" not in said


@pytest.mark.parametrize("question", ["what came in on december 20", "which emails arrived december 20", "did anything come december 20"])
def test_mail_of_a_day_is_still_listed(talk, question):
    assert "December 20" in talk(question).split("\n")[0]


def test_what_one_costs_is_not_all_that_is_owed(talk):
    assert "You owe" not in talk("how much is a lime street cleaning")
    assert "$620.00" in talk("how much do we owe lime street")


# What an answer leaves out, it says ----------------------------------------------------------------------------------------------

def test_a_larger_bill_that_came_this_month_is_said(talk):
    said = talk("biggest invoice this month")
    assert "Fell Pumps" in said and "FP-77 for $14,820.00 came this month and is larger" in said
    assert "came this month and is larger" not in talk("biggest bill due next month")


def test_a_sum_says_what_is_not_in_it(talk):
    said = talk("what invoices are due next week")
    assert "They add up to $500.00." in said and "couldn't be read" in said.split("They add up to")[1], said
    assert "with an amount" in said and "not in Bills to pay: ask *what is due next week?*" in said, said


def test_one_name_at_two_addresses_is_told_apart_in_a_count(talk):
    said = talk("how many emails did rufus send me this month")
    assert f"2 from rufus.hale@{OURS}" in said and "1 from rufus.hale@wrenfield-mail.example" in said
    assert next(line for line in said.split("\n") if "Urgent wire" in line).count("payment caution: call first") == 1
    assert "one place" not in talk("how many emails did tarn castings send this month")


@pytest.mark.parametrize("question", ["wat did rufus ask me to do", "rufus wire"])
def test_a_payment_caution_is_on_the_emails_own_line(talk, question):
    line = next(line for line in talk(question).split("\n") if "Urgent wire" in line)
    assert "payment caution: call first" in line


def test_the_open_email_is_named_when_others_match(talk):
    said = talk("what time are they comming", "VISIT")
    assert "Ticket 88: label printer" in said, said


@pytest.mark.parametrize("question", ["any news from the irs", "anything from the irs"])
def test_a_short_name_nobody_has_finds_nothing(talk, question):
    said = talk(question)
    assert "Chairs" not in said and "These emails match" not in said, said
