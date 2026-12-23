"""Is there anything to pay, and how much: many endings of an invoice, each as a PDF and in the email's own words, through
the whole pipeline. What is checked is whether it is listed, what goes into the total, and whether it has a task to pay."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 14)


def run(store, settings, how, lines):
    settings.mailbox = "dana.reed@horizongoods.example"
    settings.timezone = "America/New_York"
    number = "AC-4417"
    head = ["Acme Supply", f"INVOICE {number}", "Due: January 4, 2027", *lines]
    files = [RawAttachment(id="a", filename="doc.pdf", content_type="application/pdf", size_bytes=9, content=make_pdf([head]))] if how == "pdf" else []
    body = "Please see attached." if files else "Hi Dana,\n\n" + "\n".join(head[1:]) + "\n\nThank you,\nAcme Supply"
    raw = RawMessage(id=number, subject=f"Invoice {number}", sender_name="Acme Supply", sender_email="ar@acmesupply.example",
                     received_at=datetime(2026, 12, 10, 15, tzinfo=timezone.utc), body_text=body, body_preview="", has_attachments=bool(files),
                     attachments=files, internet_message_id="<a@x>", conversation_id="c", threading={"to": [settings.mailbox]})
    process_message(raw, store, settings, now=datetime(2026, 12, 10, 20, tzinfo=timezone.utc))
    board = bills.board(store, settings, TODAY)
    found = [bill for group in board["groups"] for bill in group["bills"]]
    total = board["totals"]
    tasks = [item.title for item, _email in store.list_actions() if item.title.startswith(("Pay", "Code and enter", "Approve"))]
    return found, total, tasks, board


T = "Total: $1,200.00"
# What the paper ends with, and what comes of it: "pay 1200" is listed, added up and has a task; "settled" is not owed.
TO_PAY = {
    "plain total": [T],
    "amount due": ["Amount due: $1,200.00"],
    "credit balance zero": [T, "Credit balance: $0.00"],
    "late fee zero": ["Invoice total: $1,200.00", "Late fee amount due: $0.00"],
    "late fees zero": [T, "Late fees balance due: $0.00"],
    "retainage zero": [T, "Retainage balance due: $0.00"],
    "retention zero": [T, "Retention amount due: $0.00"],
    "previous balance zero": [T, "Previous balance due: $0.00"],
    "previous first": ["Previous balance due: $0.00", "Invoice total $1,200.00", "Amount due $1,200.00"],
    "tax due zero": ["Amount due: $1,200.00", "Tax amount due: $0.00"],
    "sales tax due zero": ["Amount due: $1,200.00", "Sales tax amount due: $0.00"],
    "interest zero": ["Amount due: $1,200.00", "Interest amount due: $0.00"],
    "finance charge zero": ["Amount due: $1,200.00", "Finance charge balance due: $0.00"],
    "deposit zero": ["Amount due: $1,200.00", "Deposit amount due: $0.00"],
    "past due zero": ["Past due amount due: $0.00", "Amount due: $1,200.00"],
    "discount zero": [T, "Discount total due: $0.00"],
    "credits zero": [T, "Credits balance: $0.00", "Balance due: $1,200.00"],
}
SETTLED = {
    "balance due zero": [T, "Balance due: $0.00"],
    "amount due zero": [T, "Amount due: $0.00"],
    "your amount due": [T, "Your amount due: $0.00"],
    "current amount due": [T, "Current amount due 0.00"],
    "total balance due": [T, "Total balance due: $0.00"],
    "new balance": [T, "New balance due: $0.00"],
    "account balance": [T, "Your account balance is $0.00"],
    "paid then zero": ["Amount due: $1,200.00", "Amount paid: $1,200.00", "Balance due: $0.00"],
}


@pytest.mark.parametrize("how", ["pdf", "body"])
@pytest.mark.parametrize("name", list(TO_PAY))
def test_to_pay(store, settings, how, name):
    found, total, tasks, board = run(store, settings, how, TO_PAY[name])
    assert [(bill["counted"], bill["amount"]) for bill in found] == [(True, 1200.0)], (found and found[0]["note"], tasks)
    assert "says nothing is due" not in found[0]["note"]
    assert tasks


@pytest.mark.parametrize("how", ["pdf", "body"])
@pytest.mark.parametrize("name", list(SETTLED))
def test_settled(store, settings, how, name):
    found, total, tasks, board = run(store, settings, how, SETTLED[name])
    assert not any(bill["counted"] for bill in found) and not board["totals"], (found, tasks)
    assert not [title for title in tasks if title.startswith("Pay")], tasks
