""""Bills over $10,000", "invoices between $1,000 and $5,000", "bills over $5,000 due by Friday": the chat lists the mail
whose amount fits, bills from Bills to pay's own rows with what they add up to. The sample's today is Tuesday September
22, 2026."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import asked, assistant, documents, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)
TODAY = "2026-09-22"
NORTHWIND, HARBOR, WIRE, IRS, HELD = "demo-inv-10482", "demo-missing-att", "demo-wire-legit", "demo-tax", "demo-bec-wire"


def _events(store, settings, question, email_id=None):
    focus = services.digest_now(store, settings, date.fromisoformat(TODAY))["focus"]
    return list(assistant.answer_stream(store, settings, question, email_id=email_id, focus=focus, today=TODAY))


def _said(events):
    return "".join(e.get("text", "") for e in events if e["type"] == "delta")


def _listed(events):
    cards = {card["n"]: card["id"] for card in next(e for e in events if e["type"] == "sources")["sources"]}
    return [cards[int(n)] for n in re.findall(r"\[(\d+)\]", _said(events))]


def _bill(store, settings, number, amount, due="", *, vendor="Harbor Packaging", days=1):
    body = f"Invoice number: {number}\n" + (f"Total: {amount}\n" if amount else "") + (f"Due date: {due}\n" if due else "")
    raw = RawMessage(
        id=f"m-{number}-{days}", subject=f"Invoice {number}", sender_name=vendor, sender_email=f"ap@{vendor.split()[0].lower()}.example",
        received_at=NOW - timedelta(days=days), body_text=body, body_preview="", has_attachments=False, internet_message_id=f"<{number}-{days}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.mark.parametrize("question, fit", [
    ("any bills over $10,000?", {NORTHWIND}),
    ("show me invoices above $10,000", {NORTHWIND}),
    ("bills under $2,000", {HARBOR}),
    ("which bills are over $5,000?", {NORTHWIND, WIRE}),
    ("invoices over 5,000", {NORTHWIND, WIRE}),
    ("bills between $1,500 and $2,500", {HARBOR}),
    ("bills of at least $12,850", {NORTHWIND}),
    ("bills $1,980 or less", {HARBOR}),
    ("what invoices are over 5k?", {NORTHWIND, WIRE}),
])
def test_only_the_bills_whose_amount_fits_are_listed(loaded, settings, question, fit):
    events = _events(loaded, settings, question)
    assert set(_listed(events)) == fit, (question, _said(events))
    assert "$3,410.00" not in _said(events) and "password" not in _said(events).lower()


def test_the_limit_itself_is_not_over_it(loaded, settings):
    assert "No bill is over $12,850" in _said(_events(loaded, settings, "bills over $12,850"))
    assert NORTHWIND in _listed(_events(loaded, settings, "bills over $12,849.99"))


def test_a_bill_is_counted_once_and_the_invoice_outside_bills_to_pay_is_told_apart(loaded, settings):
    said = _said(_events(loaded, settings, "invoices over 5,000"))
    assert said.count("INV-10482") == 1, said
    before, after = said.split("not in Bills to pay")
    assert "$12,850.00" in before and "INV-3310" in after and "$8,400.00" in after, said


@pytest.fixture
def bills_in(store, settings):
    _bill(store, settings, "A-100", "$7,500.00", "September 24, 2026", vendor="Acme Steel")
    _bill(store, settings, "B-200", "$6,250.50", "September 25, 2026", vendor="Bolt Supply")
    _bill(store, settings, "C-300", "$900.00", "September 24, 2026", vendor="Clip Office")
    _bill(store, settings, "D-400", "$20,000.00", "October 9, 2026", vendor="Dune Freight")
    _bill(store, settings, "E-500", "€9,800.00", "September 23, 2026", vendor="Euro Tools")
    _bill(store, settings, "F-600", "", "September 25, 2026", vendor="Fern Legal")
    _bill(store, settings, "G-700", "$5,500.00", "September 16, 2026", vendor="Gate Rental", days=9)
    return store


@pytest.mark.parametrize("question", [
    "bills over $5,000 due by Friday", "Which invoices over $5,000 are due by Friday?", "what bills do we have to pay by Friday that are over $5,000?",
])
def test_bills_over_an_amount_due_by_a_day_with_their_total(bills_in, settings, question):
    said = _said(_events(bills_in, settings, question))
    assert "These 2 bills are over $5,000 and due by Friday September 25" in said, said
    assert "A-100" in said and "B-200" in said and "$13,750.50" in said, said
    assert "C-300" not in said and "D-400" not in said and "G-700" not in said, said
    assert "Not compared" in said and "E-500" in said and "€9,800.00" in said and "Fern Legal" in said, "said, not left out in silence"
    assert "1 more is already overdue" in said, said


def test_the_total_is_bills_to_pays_and_copies_count_once(bills_in, settings):
    _bill(bills_in, settings, "A-100", "$7,500.00", "September 24, 2026", vendor="Acme Steel Billing", days=0)
    said = _said(_events(bills_in, settings, "what bills are due by Friday?"))
    assert "A-100" in said and "counted once" in said, said
    assert "$14,650.50" in said and "€9,800.00" in said, said


def test_a_figure_with_no_currency_is_compared_in_the_bills_own(bills_in, settings):
    said = _said(_events(bills_in, settings, "bills over 9,000"))
    assert "D-400" in said and "E-500" in said and "$20,000.00 and €9,800.00" in said, said


def test_other_mail_over_an_amount_leaves_the_held_email_out_and_says_so(loaded, settings):
    events = _events(loaded, settings, "any emails over $40,000?")
    said = _said(events)
    assert _listed(events) == ["demo-chase-stmt"] and "$201,440.90" in said, said
    assert "1 email held as possible payment fraud" in said and "48,500" not in said and "Apex" not in said, said


def test_a_vendor_and_an_amount(loaded, settings):
    assert _listed(_events(loaded, settings, "Northwind invoices over $10,000"))[0] == NORTHWIND
    none = _said(_events(loaded, settings, "Harbor invoices over $10,000"))
    assert "None of the emails that match is over $10,000" in none, none
    assert _listed(_events(loaded, settings, "expenses over $500")) == ["demo-expense"]


def test_the_model_is_given_the_bills_that_fit_and_their_total(bills_in, settings, monkeypatch):
    seen = {}

    class Told(Exception):
        pass

    def workspace(*_args, **kwargs):
        seen.update(kwargs)
        raise Told

    monkeypatch.setattr(assistant, "llm_active", lambda settings: True)
    monkeypatch.setattr(assistant.agent, "Workspace", workspace)
    with pytest.raises(Told):
        _events(bills_in, settings, "bills over $5,000 due by Friday")
    assert "A-100" in seen["past"] and "B-200" in seen["past"] and "$13,750.50" in seen["past"] and "C-300" not in seen["past"]


def test_a_figure_with_a_comma_is_one_word():
    assert documents.terms("invoices over 5,000") == ["invoice", "over", "5,000"]
    assert documents.terms("the $12,850.00 bill, 40 boxes") == ["the", "12,850.00", "bill", "40", "boxe"]
    assert documents.terms("1,2 and 3") == ["1", "2", "and", "3"]


@pytest.mark.parametrize("question", [
    "invoices more than 30 days old", "over 100 emails", "what changed by more than 10%?", "emails from 2025", "invoice 12850", "PO 1001-1002", "",
])
def test_no_amount_is_read_where_none_is_asked(question):
    assert asked.amount(question) is None, question


@pytest.mark.parametrize("question", ["which accounts are over $5,000 on the workbook?", "which line items are over $5,000?"])
def test_a_limit_on_a_files_own_rows_picks_no_mail(question):
    assert assistant.amount_window(question) is None


def test_a_limit_asked_of_the_open_email_stays_on_it(loaded, settings):
    events = _events(loaded, settings, "is this over $5,000?", email_id=HARBOR)
    assert [card["id"] for card in events[0]["sources"]] == [HARBOR]
    assert set(_listed(_events(loaded, settings, "bills over $10,000", email_id=HARBOR))) == {NORTHWIND}
