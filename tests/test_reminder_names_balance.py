"""A reminder that gives a lower balance for an invoice on file (all mail made up)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from test_pay_word import _bill, _file, _mail, _page

from controller_inbox.web import create_app

VENDOR = ("Lakeside Supply", "ar@lakesidesupply.example")
SAYS = "They give $8,000.00 as the balance: check which holds"
BALANCE = "Friendly reminder, LS-4471 is due Monday. Net of credit CM-118 the balance is $8,000.00."


def _original(store, settings, body_extra=""):
    _bill(store, settings, "LS-4471", "8,420.50", sender=VENDOR, name="first", days=6, files=[_file("LS-4471", "8420.50")])


def _reminder(store, settings, *, subject="Invoice LS-4471", body=BALANCE, files=()):
    _mail(store, settings, "rem", subject, body, sender=VENDOR, days=1, files=files)


def _rows(store, settings):
    found = _page(store, settings)[0]
    return found, {bill["id"]: bill for group in found["groups"] for bill in group["bills"]}


def _entry_tasks(store, settings):
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})
    return [row for row in client.get("/api/tasks").json()["items"] if row["title"].startswith("Code and enter")]


@pytest.mark.parametrize("subject", ["Invoice LS-4471", "RE: Invoice LS-4471", "Reminder: LS-4471"])
@pytest.mark.parametrize("credit", [True, False])
def test_the_lower_balance_is_asked_about_not_added(store, settings, subject, credit):
    _original(store, settings)
    if credit:
        _mail(store, settings, "credit", "Credit memo CM-118", "Credit memo CM-118\nCredit amount: $420.50", sender=VENDOR, days=3)
    _reminder(store, settings, subject=subject, body=BALANCE if credit else "Friendly reminder, LS-4471 is due Monday. The balance is $8,000.00.")
    found, rows = _rows(store, settings)
    assert found["totals"] == ["$8,420.50"]
    assert rows["first"]["counted"]
    # With the credit memo named and no "Invoice" in the subject, the reminder is read as mail to look at, not as a bill.
    if not (credit and subject.startswith("Reminder")):
        assert SAYS in rows["first"]["note"]
    assert "rem" not in rows or (not rows["rem"]["counted"] and SAYS in rows["rem"]["note"])
    assert [row["email_id"] for row in _entry_tasks(store, settings) if not row.get("copy")] == ["first"]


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


def test_marking_the_invoice_done_leaves_no_balance_to_pay(store, settings):
    _original(store, settings)
    _reminder(store, settings)
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})
    assert client.post("/api/mail/first/done", json={"done": True}).status_code == 200
    assert _rows(store, settings)[0]["totals"] == []
    assert not [row for row in _entry_tasks(store, settings) if row["status"] == "open" and not row.get("copy")]
