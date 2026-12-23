"""The invoice's own date as a PDF's header table and a scan's read text give it."""

from datetime import date

import pytest

from controller_inbox.invoices import invoice_date, terms_due

CAME = date(2026, 12, 22)
TABLE = "Cardinal Freight: Bill To | Invoice # | INVOICE: 88213\nCardinal Freight: Larch LLC | Date | INVOICE: {}\nCardinal Freight: Columbus | Due Date | INVOICE: 11/27/2026\n"


@pytest.mark.parametrize("text, day", [
    (TABLE.format("11/12/2026"), date(2026, 11, 12)),
    ("Castellan: Bill To | STATEMENT: Invoice No. | STATEMENT (2): 2026-311\nCastellan: Larch | STATEMENT: Date | STATEMENT (2): December 02, 2026", date(2026, 12, 2)),
    ("Teutonia: Bill To | RECHNUNG: Date | RECHNUNG (2): 18.11.2026", date(2026, 11, 18)),
    ("Hollis Auto Repair INVOICE\nBillTo Invoice# 34921.\nHarbor&FinchLLC Date 11/17/2026\n1200 Larkspur Due Date 12/17/2026", date(2026, 11, 17)),
])
def test_the_date_is_read(text, day):
    assert invoice_date(text, CAME) == day


@pytest.mark.parametrize("text", [
    "Bill To | Due Date | INVOICE: 11/27/2026",
    "Bill To | Ship Date | INVOICE: 11/27/2026",
    "Larch LLC Due Date 11/17/2026",
    "Larch LLC Ship Date 11/17/2026",
    "Work finished, see Date 11/17/2026 and after",
    "Policy Effective Date 11/17/2026",
    "Larch Date 11/17/2026\nBirch Date 11/19/2026",
])
def test_another_day_is_not_the_invoices(text):
    assert invoice_date(text, CAME) is None


def test_terms_count_from_the_date_in_the_table():
    text = "Castellan: Larch | STATEMENT: Date | STATEMENT (2): December 02, 2026\nPayment is due within 30 days."
    assert terms_due(text, CAME)[0] == date(2027, 1, 1)
