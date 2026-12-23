"""The figures and counts of an answer against those of the pages: how many bills are open, and a bill payable in parts.
Today is Tuesday December 22, 2026."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import bills, services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import TODAY, _bill, _take

MAIL = [
    ("A1", "Acme Freight", "ap@acmefreight.example", 20, "Invoice AF-101", _bill("AF-101", "$1,200.00", "December 15, 2026")),
    ("A2", "Acme Freight", "ap@acmefreight.example", 6, "Invoice AF-118", _bill("AF-118", "$3,400.00", "January 5, 2027")),
    ("PART", "Delta Signs", "ar@deltasigns.example", 5, "Invoice DS-40",
     "Invoice number: DS-40\nTotal: $10,000.00\nDeposit of $5,000.00 due December 28, 2026\nBalance of $5,000.00 due January 28, 2027\n"),
    ("L1", "Lakeside Tooling", "billing@lakeside.example", 7, "Invoice LT-5512", _bill("LT-5512", "$2,310.00", "December 23, 2026")),
    ("L2", "Lakeside Tooling", "billing@lakeside.example", 3, "FW: Invoice LT-5512", _bill("LT-5512", "$2,310.00", "December 23, 2026")),
    ("H1", "Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", _bill("HS-7731", "$12,640.00", "December 28, 2026")),
    ("HOLD", "Mike Reyes", "mike.reyes@ridgelinebuild.example", 1.2, "Harbor Steel HS-7731",
     "Dana,\n\nPlease hold payment on Harbor Steel invoice HS-7731 until they replace the damaged beams.\n\nMike"),
    ("R1", "Acme Freight", "ap@acmefreight.example", 1, "Invoice AF-101 revised",
     "This is a corrected invoice and replaces the earlier one.\n" + _bill("AF-101", "$1,500.00", "December 15, 2026")),
    ("CM", "Acme Freight", "ap@acmefreight.example", 2, "Credit memo CM-9",
     "Credit memo number: CM-9\nThis credit applies to invoice AF-118.\nCredit amount: $400.00\n"),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    root = tmp_path_factory.mktemp("figures")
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


def _owed(filled, vendor: str = "") -> int:
    board = bills.board(filled[1], filled[0], TODAY)
    return sum(bills.is_owed(row) and vendor in row["vendor"] for group in board["groups"] for row in group["bills"])


@pytest.mark.parametrize("question", [
    "how many bills do we have to pay?", "how many bills are open?", "how many unpaid bills?", "how many bills do we owe?",
    "how many open invoices are there?", "how many invoices are unpaid?", "how many bills do we still need to pay",
])
def test_how_many_bills_are_open_is_the_pages_count(talk, filled, question):
    said = talk(question)
    assert f"on {_owed(filled)} bills, as Bills to pay has it" in said and "labelled" not in said, said


@pytest.mark.parametrize("question", ["how many Acme bills are open?", "how many bills do we owe Acme?", "how many open bills from Acme?", "how many bills are open from Acme?"])
def test_how_many_of_one_vendors_bills_are_open(talk, filled, question):
    said = talk(question)
    assert f"on {_owed(filled, 'Acme')} bills" in said and "$4,900.00" in said and "Delta" not in said, said


@pytest.mark.parametrize("question", [
    "how many bills did we get?", "how many invoices do we have?", "how many bills did we pay?", "how many bills are on hold?",
    "how many bills from Nobody Inc are open?", "how many emails are open?",
    "how many bills are open from last year?",
])
def test_other_counts_are_not_the_open_bills(talk, question):
    assert "in all, on" not in talk(question)


@pytest.mark.parametrize("question", ["how much is DS-40?", "when is DS-40 due?", "what is the total for DS-40?", "what's left on DS-40?"])
def test_a_bill_payable_in_parts_says_every_part(talk, question):
    said = talk(question)
    assert "payable in parts: $5,000.00 due Mon Dec 28, $5,000.00 due Thu Jan 28" in said, said


def test_a_bill_in_one_part_says_nothing_of_parts(talk):
    assert "in parts" not in talk("how much is AF-118?")
    assert "in parts" not in talk("how much is LT-5512?")


def _line(said: str, subject: str) -> str:
    return next(line for line in said.splitlines() if line.startswith(f"- **{subject}**"))


def test_a_bill_the_page_no_longer_adds_up_is_not_given_as_it_was(talk):
    said = talk("how much is AF-101?")
    assert "Replaced by the corrected one" in _line(said, "Invoice AF-101"), said
    assert "Replaced" not in _line(said, "Invoice AF-101 revised"), said


def test_another_copy_is_said_to_be_one(talk):
    said = talk("how much is LT-5512?")
    assert "Another copy, counted once" in _line(said, "FW: Invoice LT-5512"), said
    assert "Another copy" not in _line(said, "Invoice LT-5512"), said


def test_a_credit_on_a_bill_is_said_on_its_line(talk):
    assert "$3,000.00 would be left" in _line(talk("when is AF-118 due?"), "Invoice AF-118")


def test_a_bill_marked_done_is_said_to_be(filled, tmp_path, monkeypatch):
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    settings = _test_settings(tmp_path)
    store = Store(settings.db_path)
    for one, name, address, days, subject, text in MAIL[:2]:
        _take(store, settings, one, name, address, days, subject, text)
    talk = Talk(TestClient(web.create_app(settings, store)))
    assert "marked done" not in talk("how much is AF-101?")
    services.mark_done(store, "A1", True)
    talk.chat = ""
    assert "marked done: no longer on Bills to pay" in _line(talk("do we still owe AF-101?"), "Invoice AF-101")
    assert "marked done" not in talk("how much is AF-118?")
