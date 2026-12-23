"""A reminder that gives a lower balance for an invoice on file (all mail made up)."""

from __future__ import annotations

from dataclasses import is_dataclass, replace

import pytest
from fastapi.testclient import TestClient
from test_pay_word import _bill, _file, _mail, _page

from controller_inbox.web import create_app

VENDOR = ("Lakeside Supply", "ar@lakesidesupply.example")
SAYS = "They give $8,000.00 as the balance: check which holds"
BALANCE = "Friendly reminder, LS-4471 is due Monday. Net of credit CM-118 the balance is $8,000.00."


def _billed_to(client):
    paper = _file("LS-4471", "8420.50")
    return replace(paper, content=paper.content + f"Bill to: {client}\n".encode()) if is_dataclass(paper) else paper.model_copy(update={"content": paper.content + f"Bill to: {client}\n".encode()})


def _original(store, settings, body_extra=""):
    _bill(store, settings, "LS-4471", "8,420.50", sender=VENDOR, name="first", days=6, files=[_file("LS-4471", "8420.50")])


def _reminder(store, settings, *, subject="Invoice LS-4471", body=BALANCE, files=()):
    _mail(store, settings, "rem", subject, body, sender=VENDOR, days=1, files=files)


def _rows(store, settings):
    found = _page(store, settings)[0]
    return found, {bill["id"]: bill for group in found["groups"] for bill in group["bills"]}


@pytest.mark.parametrize("subject", ["Invoice LS-4471", "RE: Invoice LS-4471", "Reminder: LS-4471"])
@pytest.mark.parametrize("credit", [True, False])
def test_the_lower_balance_is_asked_about_and_both_count(store, settings, subject, credit):
    _original(store, settings)
    if credit:
        _mail(store, settings, "credit", "Credit memo CM-118", "Credit memo CM-118\nCredit amount: $420.50", sender=VENDOR, days=3)
    _reminder(store, settings, subject=subject, body=BALANCE if credit else "Friendly reminder, LS-4471 is due Monday. The balance is $8,000.00.")
    found, rows = _rows(store, settings)
    # A sum too many is seen; a new charge taken for a balance and left out isn't.
    assert found["totals"] == ["$16,420.50" if "rem" in rows else "$8,420.50"]
    assert rows["first"]["counted"]
    # With the credit memo named and no "Invoice" in the subject, the reminder is read as mail to look at, not as a bill.
    if not (credit and subject.startswith("Reminder")):
        assert SAYS in rows["first"]["note"]
    assert "rem" not in rows or (rows["rem"]["counted"] and SAYS in rows["rem"]["note"])


def test_different_bills_counts_both(store, settings):
    _original(store, settings)
    _reminder(store, settings)
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})
    assert client.post("/api/mail/rem/copy", json={"answer": "different"}).status_code == 200
    assert _rows(store, settings)[0]["totals"] == ["$16,420.50"]


def test_a_higher_sum_is_as_before(store, settings):
    _original(store, settings)
    _reminder(store, settings, body="Friendly reminder, LS-4471 is due Monday. The balance is $9,000.00.")
    assert _rows(store, settings)[0]["totals"] == ["$17,420.50"]


def test_another_clients_reminder_is_its_own_bill(store, settings):
    _mail(store, settings, "first", "Invoice LS-4471", "Invoice number: LS-4471\nBill to: Harbor Rental\nAmount due: $8,420.50\nDue date: December 23, 2026", sender=VENDOR, days=6)
    _reminder(store, settings, body="Friendly reminder.\nBill to: Cobalt Builders\nLS-4471 balance: $8,000.00")
    assert _rows(store, settings)[0]["totals"] == ["$16,420.50"]


def test_marking_the_invoice_done_asks_about_the_balance(store, settings):
    _original(store, settings)
    _reminder(store, settings)
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})
    assert client.post("/api/mail/first/done", json={"done": True}).status_code == 200
    found, rows = _rows(store, settings)
    assert found["totals"] == ["$8,000.00"] and "check it isn't paid" in rows["rem"]["note"]


@pytest.mark.parametrize("words", [
    "A handling charge of $600.00 was added to invoice LS-4471. The balance on the handling charge is $600.00, please pay.", "Sales tax was left off invoice LS-4471. The tax balance is $600.00, due December 30.",
    "Invoice LS-4471, change order 2. The balance of $600.00 is due.",
    "Invoice LS-4471 for this month is $600.00, due December 30.\n--\nPay your balance online at pay.lakeside.example", "December charges for invoice LS-4471: $600.00, due December 30. Balance forward: $0.00.",
    "Phase 2 of invoice LS-4471 is complete. Amount due now $600.00. Contract balance after this: $5,000.00.", "Reminder that the second installment of invoice LS-4471, $600.00, is due December 30.",
    "An additional freight charge of $600.00 is due on invoice LS-4471, on top of the balance already billed.", "Please pay $600.00 for invoice LS-4471 by December 30. Questions about your account balance? Call us.",
    "Reminder for Maple Court LLC: balance on invoice LS-4471 is $600.00.",
])
def test_a_new_charge_that_speaks_of_a_balance_is_owed_too(store, settings, words):
    _mail(store, settings, "first", "Invoice LS-4471", "See attached.", sender=VENDOR, days=6, files=[_billed_to("Harbor Rental LLC")])
    _reminder(store, settings, body=words)
    assert _rows(store, settings)[0]["totals"] == ["$9,020.50"]


def test_two_reminders_of_one_balance_say_it_once_on_the_invoice(store, settings):
    _original(store, settings)
    for name, days in (("one", 3), ("two", 1)):
        _mail(store, settings, name, "Checking in", "Friendly reminder, LS-4471 is due Monday. The balance is $8,000.00.", sender=VENDOR, days=days)
    assert _rows(store, settings)[1]["first"]["note"].count(SAYS) == 1


def test_a_bill_with_a_note_of_its_own_leaves_the_other_its_note(store, settings):
    _bill(store, settings, "LS-4471", "8,420.50", sender=VENDOR, name="first", days=6, files=[_file("LS-4471", "8420.50")])
    _mail(store, settings, "second", "Invoice LS-4471", "Invoice number: LS-4471\nAmount due: $8,000.00\nDue date: December 23, 2026", sender=VENDOR, days=1)
    _found, rows = _rows(store, settings)
    assert "with a different amount" in rows["second"]["note"], rows["first"]["note"]
