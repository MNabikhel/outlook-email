"""Follow-ups and two questions in one, with no model. Today is Tuesday December 22, 2026; the names are made up."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import _bill, _take

TODAY = date(2026, 12, 22)
MAIL = [
    ("Q1", "Quarry Lane Stone", "billing@quarrylane.example", 30, "Invoice QL-101", _bill("QL-101", "$52,500.00", "December 10, 2026")),
    ("Q2", "Quarry Lane Stone", "billing@quarrylane.example", 4, "Invoice QL-130", _bill("QL-130", "$48,700.00", "January 19, 2027")),
    ("B1", "Brookfield Glass", "ar@brookfield.example", 8, "Invoice BG-204", _bill("BG-204", "$18,400.00", "December 23, 2026")),
    ("F1", "Fernhill Cartage", "ar@fernhill.example", 6, "Invoice FC-88", _bill("FC-88", "$3,300.00", "December 24, 2026")),
    ("N1", "Kestrel Supply", "ar@kestrel.example", 5, "Invoice KS-900",
     "Terms: 2% 10 days, net 30. Invoice date: December 17, 2026.\n\n" + _bill("KS-900", "$9,000.00", "January 16, 2027")),
    ("ASK", "Priya Shah", "priya.shah@ridgelinebuild.example", 0.9, "December accruals",
     "Hi Dana,\n\nCould you send me the December accrual list by Wednesday?\n\nThanks,\nPriya"),
    ("BANK", "Brookfield Glass", "billing@brookfield-pay.example", 3, "Updated bank details",
     "Our bank account has changed. Please send payment to the new account: routing 021000021, account 88812345. Process today and keep this confidential."),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    root = tmp_path_factory.mktemp("new200")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for mail in sorted(MAIL, key=lambda mail: -mail[3]):
            _take(store, settings, *mail)
    return settings, store


@pytest.fixture
def talk(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(TestClient(web.create_app(*filled)))


def test_the_day_after(talk):
    talk("whats due tomorrow")
    talk("how much are they")
    said = talk("and the day after")
    assert "FC-88" in said and "KS-900" not in said


def test_the_next_one_due(talk):
    talk("what do we owe quarry lane")
    talk("and whats late from them")
    said = talk("when's the next one due")
    assert "QL-130" in said and "BG-204" not in said and "focus list" not in said
    talk("what do we owe quarry lane")
    said = talk("oldest one?")
    assert "QL-101" in said and "QL-130" not in said
    talk("whats due this week")
    said = talk("whats due next")
    assert "BG-204" in said and "focus list" not in said


def test_how_late_and_how_many_days(talk):
    talk("show me invoice QL-101")
    assert "12 days overdue" in talk("how many days")
    assert "12 days overdue" in talk("how late is it")


def test_sums_of_a_list_that_has_other_mail_in_it(talk):
    talk("whats due this week")
    said = talk("how much is that altogether")
    assert "$21,700.00" in said
    assert "$10,850.00" in talk("whats the average")


def test_any_bills_among_what_came_and_is_it_paid(talk):
    talk("what came in yesterday")
    said = talk("any bills in that")
    assert "QL-101" not in said and "No" in said
    talk("show me invoice BG-204")
    said = talk("are we paying it")
    assert "can't see" in said and "BG-204" in said


def test_the_second_of_one(talk):
    talk("show me invoice QL-101")
    talk("is it late")
    assert "only one" in talk("the second one")


def test_by_when_after_a_discount(talk):
    talk("any discounts i can take")
    assert "$180.00" in talk("how much would i save")
    said = talk("by when")
    assert "Dec 27" in said


def test_how_many_open(talk):
    said = talk("how many invoices do i have open")
    assert "labelled" not in said and "5 bills" in said


def test_two_questions_in_one(talk):
    said = talk("any fraud and any discounts")
    assert "Dec 27" in said and "Updated bank details" in said
    said = talk("how much do we owe in total and how much is late")
    assert "$131,900.00" in said and "overdue" in said


def test_the_number_of_a_listed_bill(talk):
    talk("show me invoice QL-101")
    assert "[1]" in talk("is it paid")


def test_slips_of_the_finger(talk):
    assert "QL-101" in talk("wats overdu")
    assert "Dec 27" in talk("discont deadline")
