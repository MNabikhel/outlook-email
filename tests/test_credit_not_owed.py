"""A total written as a credit is listed and never added to what is owed; an invoice that only mentions credit is."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, invoices
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 14)


@pytest.fixture
def listed(store, settings):
    settings.mailbox = "dana.reed@horizongoods.example"
    settings.timezone = "America/New_York"

    def add(number, *lines):
        files = [RawAttachment(id="a", filename="doc.pdf", content_type="application/pdf", size_bytes=9, content=make_pdf([["Acme Supply", f"INVOICE {number}", *lines]]))]
        raw = RawMessage(id=number, subject=f"Invoice {number}", sender_name="Acme Supply", sender_email="ar@acmesupply.example", received_at=datetime(2026, 12, 10, 15, tzinfo=timezone.utc),
                         body_text="Please see attached.", body_preview="", has_attachments=True, attachments=files, internet_message_id=f"<{number}@x>", conversation_id=f"c-{number}",
                         threading={"to": [settings.mailbox]})
        process_message(raw, store, settings, now=datetime(2026, 12, 10, 20, tzinfo=timezone.utc))
        found = bills.board(store, settings, TODAY)
        return found, next(bill for group in found["groups"] for bill in group["bills"] if bill["id"] == number)

    return add


@pytest.mark.parametrize("lines", [
    ["Total credit: $450.00 CR"],
    ["Total credit $450.00"],
    ["Amount due: -$450.00"],
    ["Total $450.00 CR"],
    ["Total (450.00)"],
    ["Balance due $-450.00"],
    ["CREDIT MEMO", "CM-3", "Total $450.00"],
    ["Invoice reference 78", "CREDIT NOTE", "Total $450.00"],
])
def test_a_total_written_as_a_credit_is_listed_and_not_added_up(listed, lines):
    found, bill = listed("AC-107", *lines)
    assert not bill["counted"] and bills.IS_CREDIT in bill["note"]
    assert found["totals"] == []
    assert found["uncounted_said"].startswith("a credit, ")


@pytest.mark.parametrize("lines,owed", [
    (["Credit terms: Net 30", "Credit card accepted", "Total due $900.00"], "$900.00"),
    (["Subtotal $1,350.00", "Less credit memo CM-1 -$450.00", "Amount due $900.00"], "$900.00"),
    # The credit taken off is as much as what is left to pay.
    (["Subtotal $900.00", "Less credit memo CM-1 -$450.00", "Amount due $450.00"], "$450.00"),
    (["Total $900.00", "Total credits -$450.00", "Balance due $450.00"], "$450.00"),
    (["Total credit limit $450.00", "Total - $450.00"], "$450.00"),
    (["Credit memo CM-1", "Amount due $450.00"], "$450.00"),
    (["We will send a credit memo next week.", "Total $450.00"], "$450.00"),
])
def test_an_invoice_that_only_mentions_credit_is_to_pay(listed, lines, owed):
    found, bill = listed("AC-114", *lines)
    assert bill["counted"] and bills.IS_CREDIT not in bill["note"]
    assert found["totals"] == [owed]


def test_the_words_alone():
    assert invoices.reads_as_credit_total("Total | (1,234.50)", 1234.5)
    assert not invoices.reads_as_credit_total("Total 1,234.50 - thank you", 1234.5)
    assert not invoices.reads_as_credit_total("Total $1,234.50\nTotal credit $1,234.50", 1234.5)
    assert not invoices.reads_as_credit_total("", 10.0)
    assert invoices.reads_as_credit_total("Total $450.00-", 450.0)
    assert not invoices.reads_as_credit_total("Amount due $450.00 -----", 450.0)
    assert not invoices.reads_as_credit_total("Total due $450.00 - (net of tax)", 450.0)


def test_a_credit_has_a_task_to_check_it_and_no_day_to_pay_by(listed, store):
    found, bill = listed("AC-108", "Amount due: -$450.00", "Due date: December 1, 2026")
    assert bill["group"] == "undated" and bill["due"] == ""
    email = store.get_email("AC-108")
    (task,) = email.actions
    assert task.title.startswith("Check credit AC-108") and task.due_date is None
    assert email.due_day == ""


@pytest.mark.parametrize("lines", [
    ["Amount due: $900.00", "Total 50.00 CR"],
    ["Amount due: $900.00", "Freight $50.00", "Total 50.00 CR"],
])
def test_a_column_of_credits_under_the_amount_due_doesnt_take_the_amount_away(listed, lines):
    found, bill = listed("AC-120", *lines)
    assert bill["counted"] and found["totals"] == ["$900.00"]


@pytest.mark.parametrize("lines", [
    ["Total $450.00", "Credit due $450.00"],
    ["Total $450.00", "Credit due: $100.00"],
])
def test_a_bare_credit_due_stays_listed_with_a_note(listed, store, lines):
    found, bill = listed("AC-121", *lines)
    assert bill["counted"] and found["totals"] == ["$450.00"]
    assert 'It also says "Credit due' in bill["note"]
    (task,) = store.get_email("AC-121").actions
    assert 'It also says "Credit due' in task.detail


@pytest.mark.parametrize("lines", [
    ["Total $450.00", "Credit due date: January 5, 2027"],
    ["Total $450.00", "Credit due $0.00"],
])
def test_other_words_of_credit_and_due_add_no_note(listed, lines):
    found, bill = listed("AC-122", *lines)
    assert bill["counted"] and "Credit due" not in bill["note"]
