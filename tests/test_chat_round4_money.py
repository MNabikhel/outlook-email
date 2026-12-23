"""Money asked in a hurry: discounts and their last day, a vendor named after another's bills, "wat do we owe",
"total for those" and what is overdue."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import bills_asked, services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import TODAY, _bill, _take

MAIL = [
    ("A1", "Acme Freight", "ap@acmefreight.example", 20, "Invoice AF-101", _bill("AF-101", "$1,200.00", "December 15, 2026")),
    ("A2", "Acme Freight", "ap@acmefreight.example", 6, "Invoice AF-118", _bill("AF-118", "$3,400.00", "January 5, 2027")),
    ("N1", "Northwind Lumber", "billing@northwind.example", 8, "Invoice NL-550",
     _bill("NL-550", "$8,000.00", "January 13, 2027") + "A 2% discount of $160.00 applies if paid by December 24, 2026.\n"),
    ("N2", "Northwind Lumber", "billing@northwind.example", 5, "Invoice NL-561", _bill("NL-561", "$2,500.00", "December 24, 2026")),
    ("ST", "Northwind Lumber", "billing@northwind.example", 2, "Statement of account - November 2026",
     "Your statement of account as of November 30, 2026. Balance due: $13,000.00. Invoices NL-550 $8,000.00 and NL-540 $5,000.00."),
    ("BANK", "Pinnacle Roofing", "billing@pinnacleroof.example", 3, "Updated bank details for Pinnacle Roofing",
     "Our bank account has changed. Please send payment for invoice PR-880 of $7,777.00 to the new account: routing 021000021, "
     "account 88812345. A 5% discount applies if paid by December 23, 2026. Please process today and keep this confidential."),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    root = tmp_path_factory.mktemp("round4")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for one, name, address, days, subject, text in sorted(MAIL, key=lambda mail: -mail[3]):
            _take(store, settings, one, name, address, days, subject, text)
    return settings, store


@pytest.fixture
def talk(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(TestClient(web.create_app(*filled)))


@pytest.mark.parametrize("question", ["which discounts end soon", "discounts?", "any early pay discounts", "which northwind discounts are ending"])
def test_an_open_discount_is_said_with_its_last_day(talk, question):
    said = talk(question)
    assert "$160.00 off if paid by Thu Dec 24" in said and "NL-550" in said, said
    assert talk.ids == ["N1"] and "Pinnacle" not in said, said


def test_a_discount_on_a_quote_is_not_answered_from_bills(talk):
    assert "off if paid by" not in talk("what discount is on the quote?")


@pytest.mark.parametrize("question", ["wat do we owe", "wut do i owe acme"])
def test_a_slip_for_what_is_not_a_vendor(talk, question):
    said = talk(question)
    assert "You owe" in said and "no bill from" not in said, said


@pytest.mark.parametrize("question", ["did northwind send their invoice", "did northwind send thier invoice"])
def test_a_vendor_named_is_not_answered_with_anothers_mail(talk, question):
    talk("what do i owe acme")
    said = talk(question)
    assert "NL-561" in said and "AF-1" not in said, said


def test_their_still_means_the_last_answers_when_nobody_is_named(talk):
    talk("what do i owe acme")
    assert "AF-118" in talk("did they send their invoices")


@pytest.mark.parametrize("question", ["total for those", "how much for them?"])
def test_the_bills_of_the_last_answer_are_added_up_beside_a_statement(talk, question):
    talk("what do i owe northwind")
    said = talk(question)
    assert "They add up to $10,500.00" in said and "13,000" not in said, said


@pytest.mark.parametrize("question", ["what is overdue", "whats overdue", "wat is overdue"])
def test_what_is_overdue_says_what_the_bills_come_to(talk, question):
    said = talk(question)
    assert "Overdue bills in Bills to pay come to $1,200.00" in said, said


def test_a_discount_asked_by_invoice_number_is_that_ones(talk):
    said = talk("discount on NL-550?")
    assert "$160.00 off" in said and talk.ids == ["N1"], said


def test_a_discount_from_someone_with_no_bill_is_not_everyone_elses(talk):
    assert "off if paid by" not in talk("any discounts from Bayview?")


@pytest.mark.parametrize("question", ["what is overdue except acme", "overdue except acme"])
def test_the_vendor_left_out_of_what_is_overdue_is_not_the_one_answered(talk, question):
    said = talk(question)
    assert "AF-101" not in said, said


@pytest.mark.parametrize("question", ["what do we owe everyone but acme", "what do we owe everybody but acme"])
def test_everyone_but_a_vendor_leaves_that_one_out(talk, question):
    said = talk(question)
    assert "NL-561" in said and "AF-1" not in said, said


def test_the_vendor_left_out_of_what_is_due_is_not_the_one_answered(talk):
    said = talk("what is due this week except northwind")
    assert "NL-561" not in said, said
    said = talk("what is due this week except acme")
    assert "NL-561" in said, said


@pytest.mark.parametrize("question", ["whats on hold except acme", "what is on hold besides acme?", "bills on hold not from acme", "what do we owe exept acme"])
def test_a_vendor_left_out_of_holds_or_misspelled_is_left_out(question):
    rest, away, said = bills_asked._left_out(question)
    assert away == [["acme"]] and "acme" not in rest.lower(), (rest, away, said)


@pytest.mark.parametrize("question", ["what is on hold", "which bills are not on hold", "why is acme on hold", "is anything from acme on hold"])
def test_a_hold_question_that_leaves_no_one_out(question):
    assert bills_asked._left_out(question)[1] == []


@pytest.mark.parametrize("question", ["what bills do I have to pay?", "what bills do we need to pay?", "what do I need to pay?", "list my bills"])
def test_asking_what_there_is_to_pay_is_answered_from_bills_to_pay(talk, question):
    talk("show me the unpaid bills")
    page = sorted(talk.ids)
    said = talk(question)
    assert sorted(talk.ids) == page and "Bills to pay" in said, said


@pytest.mark.parametrize("question", ["what do we need to pay this week?", "what do i have to pay this week"])
def test_what_to_pay_this_week_is_the_bills_of_this_week(talk, question):
    talk("which bills are due this week?")
    page = sorted(talk.ids)
    said = talk(question)
    assert sorted(talk.ids) == page, said


@pytest.mark.parametrize("question", [
    "what do i need to pay acme?", "did we pay the bills", "what bills came in", "what do i need to pay today for acme",
    "list my bills over $5,000", "how do i pay the bills",
])
def test_a_question_that_says_more_keeps_its_own_answer(filled, question):
    settings, store = filled
    assert bills_asked.in_full(store, settings, question, TODAY) != "show me the unpaid bills"


@pytest.mark.parametrize("question", ["anything I have to pay?", "is there anything we need to pay?", "what's waiting for payment?", "what is waiting to be paid"])
def test_more_ways_of_asking_what_there_is_to_pay(talk, question):
    talk("show me the unpaid bills")
    page = sorted(talk.ids)
    said = talk(question)
    assert sorted(talk.ids) == page and "Bills to pay" in said, said


@pytest.mark.parametrize("question", ["anything i have to pay acme?", "anything i have to do?", "what's waiting for approval", "is anyone waiting for payment from us", "anything waiting"])
def test_waiting_and_anything_that_ask_something_else(filled, question):
    settings, store = filled
    assert bills_asked.in_full(store, settings, question, TODAY) != "show me the unpaid bills"
