"""A bill file stamped as paid is no bill to pay, and one with a deposit taken off asks only for what is left."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, services, today
from controller_inbox.folder_mail import ingest_folder
from msgfactory import write_msg
from pdffactory import Text, build_pdf

NOW = datetime(2026, 12, 21, 14, tzinfo=timezone.utc)
AS_OF = date(2026, 12, 21)
HEAD = ["Harbor Steel LLC", "INVOICE", "Invoice number: INV-20417", "Invoice date: 12/14/2026", "Due date: 12/28/2026", "Steel brackets 5,000.00"]


def _read(store, settings, foot: list[str], body: str = "Please see the attached invoice.") -> list[tuple]:
    """What Bills to pay counts for an invoice whose PDF ends in ``foot``."""
    settings.ensure_data_dir()
    pdf = build_pdf([[Text(54, 740 - 18 * n, line) for n, line in enumerate([*HEAD, *foot])]])
    write_msg(settings.inbox_incoming / "a.msg", "Invoice INV-20417", body, sender_name="Accounts", sender_email="ap@harborsteel.com",
              sent=NOW, message_id="<a@h>", attachments=[("invoice.pdf", pdf, "application/pdf")])
    ingest_folder(store, settings, now=NOW)
    board = bills.board(store, settings, AS_OF)
    return [(one["invoice"], one["amount"]) for group in board["groups"] for one in group["bills"] if one["counted"]]


@pytest.mark.parametrize("foot", [
    ["Total due: $5,000.00", "PAID IN FULL"],
    ["Total due: $5,000.00", "*** PAID IN FULL ***"],
    ["Total: $5,000.00", "PAID IN FULL - 12/15/2026"],
    ["Total due: $5,000.00", "PAID IN FULL - Thank you!"],
    ["Total due: $5,000.00", "Paid by VISA ending 4411"],
    ["Total due: $5,000.00", "Paid by check #1042 on 12/15/2026"],
    ["Total due: $5,000.00", "Paid by ACH"],
    ["Balance due: $5,000.00", "PAID BY CREDIT CARD"],
    ["Amount due: $5,000.00", "Paid by Mastercard $5,000.00"],
])
def test_a_bill_stamped_paid_is_not_to_pay(store, settings, foot):
    assert _read(store, settings, foot) == []
    said = today.board(store, settings, AS_OF, services.digest_now(store, settings, AS_OF, whole=True))
    assert said["total"] == 0 and said["line"] == "Nothing needs you today."


@pytest.mark.parametrize("foot", [
    ["Total due: $5,000.00", "Deposit paid by VISA"],
    ["Total due: $5,000.00", "Deposit PAID IN FULL"],
    ["Total due: $5,000.00", "To be paid in full by 12/28/2026"],
    ["Total due: $5,000.00", "This invoice must be paid in full."],
    ["Total due: $5,000.00", "If paid in full by Jan 5 take 2%"],
    ["Total due: $5,000.00", "Paid by: ______________"],
    ["Total due: $5,000.00", "This invoice may be paid by VISA, check or ACH."],
    ["Total due: $5,000.00", "Paid by check:"],
    ["Total due: $5,000.00", "PAID IN FULL?"],
    ["Total due: $5,000.00", "NOT PAID IN FULL"],
    ["Total due: $5,000.00", "Has this been paid in full?"],
    ["Total: $6,000.00", "Deposit 1,000.00", "Paid by check", "Balance due: $5,000.00"],
    ["Total due: $5,000.00", "Paid by check 1,000.00"],
    ["Total due: $5,000.00", "Paid by check [ ]"],
    ["Total due: $5,000.00", "[ ] Paid in full"],
    ["Total due: $5,000.00", "How you are paying:", "Paid by check"],
])
def test_words_about_paying_leave_the_bill_to_pay(store, settings, foot):
    assert _read(store, settings, foot) == [("INV-20417", 5000.0)]


@pytest.mark.parametrize("foot", [
    ["Total 5,000.00", "Less: deposit paid -2,500.00"],
    ["Total: $5,000.00", "Less deposit (2,500.00)"],
    ["Total due: $5,000.00", "Amount paid 2,500.00"],
    ["Invoice total: $5,000.00", "Down payment received: $2,500.00"],
    ["Total $5,000.00", "Less deposit $2,500.00"],
    ["Total $5,000.00", "Deposit received 12/01/2026 -$2,000.00", "Payment received (500.00)"],
])
def test_what_is_left_after_a_deposit_is_what_is_to_pay(store, settings, foot):
    assert _read(store, settings, foot) == [("INV-20417", 2500.0)]


@pytest.mark.parametrize("foot, amount", [
    (["Total $5,000.00", "Deposit required $2,500.00"], 5000.0),
    (["Total $5,000.00", "Less deposit due now 2,500.00"], 5000.0),
    (["Total $5,000.00", "Amount paid $0.00"], 5000.0),
    (["Total $5,000.00", "Amount paid: ______"], 5000.0),
    (["Total $5,000.00", "Less deposit (2,500.00)", "Balance due: $2,400.00"], 2400.0),
    (["Subtotal 7,500.00", "Less deposit (2,500.00)", "Total due $5,000.00"], 5000.0),
    (["Total $7,500.00", "Less deposit (2,500.00)", "Balance $5,000.00"], 5000.0),
])
def test_look_alikes_of_a_deposit_change_nothing(store, settings, foot, amount):
    assert _read(store, settings, foot) == [("INV-20417", amount)]


def test_a_deposit_that_covers_the_total_leaves_nothing_to_pay(store, settings):
    assert _read(store, settings, ["Total $5,000.00", "Amount paid $5,000.00"]) == []
