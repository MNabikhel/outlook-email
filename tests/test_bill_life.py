"""The same made-up bills followed through their life, the sum worked out by hand after each step."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from controller_inbox import bills, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
ACME = ("Acme Gravel", "billing@acmegravel.example")


def _mail(store, settings, one, days, subject, text, who=ACME):
    at = NOW - timedelta(days=days)
    return process_message(RawMessage(
        id=one, subject=subject, sender_name=who[0], sender_email=who[1], received_at=at, body_text=text, body_preview="",
        has_attachments=False, internet_message_id=f"<{one}@life.example>",
    ), store, settings, now=at)


def _invoice(amount, more=""):
    return f"Invoice number: AG-100\n{more}Amount due: {amount}\nDue date: December 28, 2026\n"


def _sum(store, settings):
    """What Bills to pay says is owed, and that its spreadsheet adds up to the same."""
    found = bills.board(store, settings, TODAY)
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for row in csv.DictReader(io.StringIO(bills.as_csv(found))):
        if row["in_total"] == "yes":
            sums[row["currency"]] += Decimal(row["amount"])
    assert [f"${sums['USD']:,.2f}"] == (found["totals"] or ["$0.00"])
    return sums["USD"]


@pytest.fixture
def part_paid(store, settings):
    _mail(store, settings, "A1", 6, "Invoice AG-100", _invoice("$900.05"))
    _mail(store, settings, "A2", 2, "Partial payment received - AG-100",
          "We received your partial payment of $400.00 on invoice AG-100. The remaining balance due is $500.05 by December 28, 2026.")
    return store, settings


def test_after_a_part_payment_only_what_is_left_is_owed(part_paid):
    assert _sum(*part_paid) == Decimal("500.05")
    rows = {bill["id"]: bill for group in bills.board(*part_paid, TODAY)["groups"] for bill in group["bills"]}
    assert rows["A1"]["counted"] is False and rows["A1"]["note"].startswith("Part paid: what is left is on the one of Dec 20")
    assert rows["A2"]["counted"] is True


def test_the_balance_marked_done_leaves_nothing_owed_and_undone_brings_it_back(part_paid):
    store, settings = part_paid
    services.mark_bill(store, settings, "A2", "", "done", TODAY)
    assert _sum(store, settings) == 0
    services.mark_bill(store, settings, "A2", "", "", TODAY)
    assert _sum(store, settings) == Decimal("500.05")


def test_a_reminder_of_the_whole_amount_after_a_part_payment_adds_nothing(part_paid):
    store, settings = part_paid
    _mail(store, settings, "A3", 1, "Reminder: Invoice AG-100", "This is a reminder that invoice AG-100 for $900.05 is due December 28, 2026.")
    assert _sum(store, settings) == Decimal("500.05")


@pytest.mark.parametrize("later", [
    # Nothing says any of it was paid.
    "Amount due: $500.05 on invoice AG-100.",
    # The figures don't make up the earlier amount.
    "We received your payment of $100.00. Invoice AG-100 amount due: $500.05.",
    # Asked for, not received.
    "Please send a payment of $400.00 now. Invoice AG-100 amount due: $500.05 after that.",
    "If we have received your $400.00, invoice AG-100 amount due: $500.05.",
])
def test_two_amounts_both_count_when_nothing_shows_a_part_was_paid(store, settings, later):
    _mail(store, settings, "A1", 6, "Invoice AG-100", _invoice("$900.05"))
    _mail(store, settings, "A2", 2, "Invoice AG-100", "Invoice number: AG-100\nDue date: December 28, 2026\n" + later)
    assert _sum(store, settings) == Decimal("1400.10")


def test_another_senders_part_payment_takes_nothing_off(store, settings):
    _mail(store, settings, "A1", 6, "Invoice AG-100", _invoice("$900.05"))
    _mail(store, settings, "A2", 2, "Partial payment received - AG-100",
          "We received your partial payment of $400.00 on invoice AG-100. The remaining balance due is $500.05.",
          who=("Acme Gravel", "billing@acme-gravel-pay.example"))
    assert _sum(store, settings) >= Decimal("900.05")
