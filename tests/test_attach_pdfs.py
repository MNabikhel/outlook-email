"""PDF invoices as companies send them, read into Bills to pay with the right vendor, amount and day."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills
from controller_inbox.folder_mail import ingest_folder
from msgfactory import write_msg
from pdffactory import Text, build_pdf

NOW = datetime(2026, 12, 21, 14, tzinfo=timezone.utc)
ITEMS = [("Item", "Description", "Qty", "Unit price", "Amount"), ("A-100", "Steel bracket", "25", "18.40", "460.00"), ("A-220", "Hex bolts", "12", "24.75", "297.00")]
ENDS = ((54, False), (112, False), (370, True), (450, True), (540, True))


def _invoice(sums: list[tuple[str, str]], foot: list[str] = (), more: list[list[Text]] = ()) -> bytes:
    page = [Text(54, 740, "Harbor Steel LLC", size=16, bold=True), Text(540, 740, "INVOICE", size=16, bold=True, right=True), Text(54, 722, "1200 Harbor Way, Suite 4")]
    for n, (name, value) in enumerate([("Invoice number:", "INV-20417"), ("Invoice date:", "12/14/2026"), ("Due date:", "01/13/2027")]):
        page += [Text(360, 690 - 14 * n, name), Text(540, 690 - 14 * n, value, right=True)]
    page += [Text(x, 600 - 16 * r, cell, right=right, bold=r == 0) for r, row in enumerate(ITEMS) for (x, right), cell in zip(ENDS, row)]
    page += [Text(x, 520 - 16 * n, cell, right=True) for n, pair in enumerate(sums) for x, cell in zip((450, 540), pair)]
    page += [Text(54, 200 - 14 * n, line) for n, line in enumerate(foot)]
    return build_pdf([page, *more])


def _bills(store, settings, pdf: bytes) -> list[tuple]:
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "a.msg", "Invoice", "Please see the attached invoice.", sender_name="Accounts", sender_email="ap@harborsteel.com",
              sent=NOW, message_id="<a@h>", attachments=[("invoice.pdf", pdf, "application/pdf")])
    ingest_folder(store, settings, now=NOW)
    board = bills.board(store, settings, date(2026, 12, 21))
    return [(one["invoice"], one["amount"], one["due"]) for group in board["groups"] for one in group["bills"]]


@pytest.mark.parametrize("foot", [
    ["Please detach and return with your payment", "REMITTANCE ADVICE", "Invoice: INV-20417", "Amount due: $856.35", "Amount enclosed: $________"],
    ["REMITTANCE ADVICE - please return this portion with your payment", "Invoice: INV-20417", "Amount due: $856.35"],
])
def test_a_bill_with_a_slip_to_send_back_is_still_a_bill_to_pay(store, settings, foot):
    assert _bills(store, settings, _invoice([("Total due", "856.35")], foot)) == [("INV-20417", 856.35, "2027-01-13")]


@pytest.mark.parametrize("sums", [[("Total due", "757.00 CR")], [("Total", "757.00 CR")], [("Amount due", "$757.00 CR")]])
def test_a_total_marked_cr_is_not_money_to_pay(store, settings, sums):
    assert [amount for _number, amount, _due in _bills(store, settings, _invoice(sums))] in ([], [None])


def test_a_credit_taken_off_before_the_total_leaves_the_total_to_pay(store, settings):
    sums = [("Subtotal", "757.00"), ("Previous credit", "57.00 CR"), ("Total due", "700.00")]
    assert _bills(store, settings, _invoice(sums)) == [("INV-20417", 700.0, "2027-01-13")]


@pytest.mark.parametrize("sums", [
    [("Previous balance", "57.00 CR"), ("Total due", "700.00")],
    [("Total", "57.00 CR"), ("Amount due", "700.00")],
])
def test_an_earlier_credit_does_not_hide_what_is_due(store, settings, sums):
    assert _bills(store, settings, _invoice(sums)) == [("INV-20417", 700.0, "2027-01-13")]


def _page(lines: list[str], top: float = 740) -> list[Text]:
    return [Text(54, top - 16 * n, line) for n, line in enumerate(lines)]


def test_a_statement_behind_the_invoice_does_not_give_its_balance_as_the_total(store, settings):
    statement = _page(["STATEMENT OF ACCOUNT", "Invoice INV-20000  11/01/2026  300.00", "Invoice INV-20417  12/14/2026  856.35", "Balance due: 1,156.35"])
    assert _bills(store, settings, _invoice([("Total due", "856.35")], more=[statement])) == [("INV-20417", 856.35, "2027-01-13")]


@pytest.mark.parametrize("paid", ["Deposit received 12/01/2026", "Amount paid", "Down payment"])
def test_the_balance_under_a_deposit_is_what_is_left_to_pay(store, settings, paid):
    sums = [("Total", "5,000.00"), (paid, "3,000.00"), ("Balance", "2,000.00")]
    assert _bills(store, settings, _invoice(sums)) == [("INV-20417", 2000.0, "2027-01-13")]
