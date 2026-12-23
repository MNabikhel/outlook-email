"""Morning questions to Ask CloseDesk with no model that were answered wrongly: a replaced bill's old amount, the held
email offered as a payment to make, unpaid bills shown to someone who asked what was paid. Today is December 22, 2026."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import TODAY, _bill, _take

MAIL = [
    ("A1", "Acme Freight", "ap@acmefreight.example", 20, "Invoice AF-101", _bill("AF-101", "$1,200.00", "December 15, 2026")),
    ("C1", "Cobalt Electric", "billing@cobaltelectric.example", 7, "Invoice CE-77", _bill("CE-77", "$4,250.00", "December 22, 2026")),
    ("C2", "Cobalt Electric", "billing@cobaltelectric.example", 0.1, "Invoice CE-80", _bill("CE-80", "$900.00", "December 23, 2026")),
    ("C3", "Cobalt Electric", "billing@cobaltelectric.example", 0.05, "Corrected invoice CE-80",
     "This corrected invoice replaces the earlier CE-80.\n\n" + _bill("CE-80", "$950.00", "December 23, 2026")),
    ("N1", "Northwind Lumber", "billing@northwind.example", 8, "Invoice NL-550", _bill("NL-550", "$8,000.00", "January 13, 2027")),
    ("S1", "Summit Supply", "ar@summitsupply.example", 9, "Invoice SS-9", _bill("SS-9", "$6,000.00", "December 30, 2026")),
    ("MK", "Mike Dorsey", "mike.dorsey@ridgelinebuild.example", 0.3, "Summit Supply SS-9",
     "Dana,\n\nPlease hold payment on Summit Supply invoice SS-9 until the count is checked.\n\nMike"),
    ("MY", "Maya Chen", "maya.chen@ridgelinebuild.example", 1.0, "Cobalt approval", "Hi Dana,\n\nI approved Cobalt Electric invoice CE-77.\n\nMaya"),
    ("BANK", "Pinnacle Roofing", "billing@pinnacleroof.example", 3, "Updated bank details for Pinnacle Roofing",
     "Our bank account has changed. Please send payment for invoice PR-880 of $7,777.00 to the new account: routing 021000021, "
     "account 88812345. Please process today and keep this confidential."),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(tmp_path_factory.mktemp("morning"))
        store = Store(settings.db_path)
        for one, name, address, days, subject, text in sorted(MAIL, key=lambda mail: -mail[3]):
            _take(store, settings, one, name, address, days, subject, text)
    return settings, store


@pytest.fixture
def ask(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    client = TestClient(web.create_app(*filled))

    def asked(question: str):
        talk = Talk(client)
        return talk(question), talk.ids

    return asked


def test_a_replaced_bill_is_not_given_as_what_came(ask):
    said, ids = ask("did we get the Cobalt Electric bill this month")
    assert "$950.00" in said and "$4,250.00" in said
    assert "$900.00" not in said and "Another copy" not in said
    assert "C2" not in ids and "C3" in ids


@pytest.mark.parametrize("question, same_as", [
    ("do I have to pay something today", "which bills are due today?"),
    ("today's payments?", "which bills are due today?"),
    ("this week's payments pls", "which bills are due this week?"),
    ("heads up on next week's payments?", "which bills are due next week?"),
    ("rest of December's payments", "which bills are due this month?"),
    ("anything else due this month", "which bills are due this month?"),
    ("what do we need to pay before the year closes", "which bills are due by December 31?"),
    ("did we miss any due dates", "which bills are overdue?"),
    ("which payment is the most money", "what's the biggest bill?"),
    ("what can go in the payment run", "which bills are not on hold?"),
    ("anything that looks like a scam invoice", "any suspicious emails?"),
    ("do I owe anyone a response", "what needs a reply?"),
    ("what came in?", "what came in today?"),
    ("did any invoices show up today", "what invoices came in today?"),
    ("which bills have been signed off", "which bills have been approved?"),
    ("which payments got flagged as possible fraud", "any suspicious emails?"),
])
def test_it_is_answered_as_the_whole_question(ask, question, same_as):
    assert ask(question) == ask(same_as)


def test_approved_and_ready_is_the_page_not_a_search(ask):
    said, ids = ask("what's approved and ready to pay?")
    assert "Bills to pay" in said and "BANK" not in ids


@pytest.mark.parametrize("question", [
    "what have we paid this week", "show paid invoices", "payments made this month?", "which bills did I mark as paid?",
])
def test_what_was_paid_is_not_known_and_no_unpaid_bill_is_shown_as_paid(ask, question):
    said, ids = ask(question)
    assert "can't see from the mail what has been paid" in said
    assert not ids and "$" not in said


@pytest.mark.parametrize("question", ["what can I ignore today", "what have I finished today"])
def test_the_work_list_is_not_given_for_its_opposite(ask, question):
    said, _ids = ask(question)
    assert "focus list" not in said.lower() and "left menu" in said


@pytest.mark.parametrize("question", [
    "are any monthly bills missing?", "which recurring invoices haven't arrived", "who haven't we heard from that normally bills us",
])
def test_missing_monthly_bills_point_to_month_end(ask, question):
    said, ids = ask(question)
    assert "Month-end" in said and not ids
