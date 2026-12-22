"""Totals and answers from a file's tables: the right column, the statement's own totals, one total for each vendor and
each currency, and a plain word when rows are hidden or a figure can't be told."""

from __future__ import annotations

import csv
import datetime as dt
import io

import pytest
from openpyxl import Workbook

from controller_inbox import agent, documents, table_lookup, table_query


def _sheet(rows, *, formats=None, hidden=(), title="Sheet") -> str:
    book = Workbook()
    sheet = book.active
    sheet.title = title
    for row in rows:
        sheet.append(list(row))
    for ref, number_format in (formats or {}).items():
        sheet[ref].number_format = number_format
    for number in hidden:
        sheet.row_dimensions[number].hidden = True
    out = io.BytesIO()
    book.save(out)
    return documents.extract_document(f"{title}.xlsx", "", out.getvalue())


def _csv(rows) -> str:
    out = io.StringIO()
    csv.writer(out).writerows([["" if cell is None else cell for cell in row] for row in rows])
    return documents.extract_document("bank.csv", "text/csv", out.getvalue().encode())


def _points(text: str, question: str) -> dict[str, str]:
    found = table_lookup.answer(text, question)
    return dict(found.points) if found else {}


# A running balance ---------------------------------------------------------------------------------


def _statement() -> str:
    rows, balance = [("Date", "Type", "Reference", "Amount", "Balance")], 0
    lines = [("Invoice", "INV-1", 1000), ("Invoice", "INV-2", 2500), ("Payment", "CK 88", -1000), ("Invoice", "INV-3", 700)]
    for day, (kind, reference, amount) in enumerate(lines, start=1):
        balance += amount
        rows.append((dt.date(2026, 9, day), kind, reference, amount, balance))
    return _sheet(rows, title="Statement")


BANK = [
    ("Date", "Description", "Debit", "Credit", "Balance"),
    ("09/01/2026", "Deposit Northwind", None, "5000.00", "15000.00"),
    ("09/02/2026", "ACH Acme", "1200.00", None, "13800.00"),
    ("09/03/2026", "Deposit Contoso", None, "775.25", "14575.25"),
    ("09/04/2026", "Check 101", "300.00", None, "14275.25"),
]


def test_the_invoices_on_a_statement_are_added_up_not_its_running_balance():
    assert _points(_statement(), "What is the total of the invoices?") == {"Total of Amount": "4,200"}


def test_one_payment_on_a_statement_gives_its_amount():
    assert list(_points(_statement(), "What is the total of the payments?").values()) == ["-1,000"]


@pytest.mark.parametrize("rows", [BANK, [BANK[0], *BANK[:0:-1]]], ids=["oldest first", "newest first"])
def test_the_deposits_in_a_bank_export_are_its_credits(rows):
    text = _csv(rows)
    assert _points(text, "What is the total of deposits?") == {"Total of Credit": "5,775.25"}
    # Asked for by name, a running balance isn't added up either: the latest one is given, and said to be that.
    said = table_lookup.lookup(text, "What is the total balance?")
    assert "is a running balance, so its rows are not added up" in said and "14275.25" in said and "57," not in said
    assert "not averaged" in table_lookup.lookup(text, "What is the average balance?")


def test_an_open_balance_on_each_invoice_is_still_added_up():
    # "Balance" is what is left of each invoice here, not a running balance.
    text = _sheet([("Vendor", "Amount", "Paid", "Balance"), ("Acme", 1000, 400, 600), ("Bolt", 500, 0, 500), ("Cara", 900, 100, 800)])
    assert _points(text, "What is the total balance?") == {"Total of Balance": "1,900"}
    assert _points(text, "Which vendor has the largest balance?") == {"Largest Balance: Cara": "800"}


# The totals a statement prints -----------------------------------------------------------------------

PROFIT_AND_LOSS = [
    (None, "Jul 2026", "Aug 2026", "Sep 2026", "Total"),
    ("Sales", 900, 1000, 1100, 3000),
    ("Services", 500, 500, 500, 1500),
    ("Total Income", 1400, 1500, 1600, 4500),
    ("Cost of goods sold", 400, 400, 400, 1200),
    ("Gross Profit", 1000, 1100, 1200, 3300),
    ("Rent", 500, 500, 500, 1500),
    ("Payroll", 200, 300, 300, 800),
    ("Total Expenses", 700, 800, 800, 2300),
    ("Net Operating Income", 300, 300, 400, 1000),
    ("Net Income", 300, 300, 400, 1000),
]
BALANCE_SHEET = [
    (None, "Sep 30, 2026", "Dec 31, 2025"),
    ("Cash", 500, 400), ("Accounts receivable", 300, 350), ("Total current assets", 800, 750),
    ("Equipment", 1000, 1000), ("Accumulated depreciation", -200, -150), ("Total fixed assets", 800, 850),
    ("Total assets", 1600, 1600),
    ("Accounts payable", 400, 300), ("Accrued liabilities", 100, 150), ("Total liabilities", 500, 450),
    ("Common stock", 100, 100), ("Retained earnings", 1000, 1050), ("Total equity", 1100, 1150),
    ("Total liabilities and equity", 1600, 1600),
]


@pytest.mark.parametrize("read", [_sheet, _csv], ids=["xlsx", "csv"])
def test_a_profit_and_loss_gives_its_own_total_income(read):
    text = read(PROFIT_AND_LOSS)
    assert {value.replace(",", "") for value in _points(text, "What was the total income?").values()} == {"4500"}
    assert {value.replace(",", "") for value in _points(text, "What was total income in August 2026?").values()} == {"1500"}
    assert {value.replace(",", "") for value in _points(text, "What were total expenses?").values()} == {"2300"}


def test_the_lines_of_a_profit_and_loss_are_not_added_together():
    # Gross profit and net income are worked out from the lines above them.
    said = table_lookup.lookup(_sheet(PROFIT_AND_LOSS), "What is the total?")
    assert "Total of" not in said and "Net Income: 1,000" in said


@pytest.mark.parametrize("question, current, prior", [
    ("What are total liabilities?", "500", "450"),
    ("What are total assets?", "1,600", "1,600"),
    ("What is total equity?", "1,100", "1,150"),
    ("What is total liabilities and equity?", "1,600", "1,600"),
    ("What are total current assets?", "800", "750"),
])
def test_a_balance_sheet_gives_the_total_it_is_asked_for(question, current, prior):
    text = _sheet(BALANCE_SHEET)
    assert list(_points(text, question).values()) == [current, prior]
    assert list(_points(text, question.rstrip("?") + " at Sep 30, 2026?").values()) == [current]


def test_a_printed_total_that_does_not_add_up_is_said_to_not():
    rows = [("Line", "Aug 2026", "Sep 2026"), ("Assets", None, None), ("Rent payable", 100, 100), ("Loan", 50, 50), ("Total liabilities", 175, 150), ("Stock", 5, 5)]
    said = table_lookup.lookup(_sheet(rows), "What are total liabilities in Aug 2026?")
    assert "175" in said and "the rows above add to 150" in said


def test_a_total_line_is_not_added_to_the_lines_above_it():
    # The page is read twice: the second reading names its column of names "Line", the first leaves it bare.
    text = """[page 1]
[table]
Sep 2026 | Sep 2025
Group: Revenue
Revenue | Product sales | Sep 2026: 812,400 | Sep 2025: 774,120
Revenue | Service income | Sep 2026: 96,300 | Sep 2025: 88,410
Revenue | Total revenue | Sep 2026: 908,700 | Sep 2025: 862,530

[table]
Line | Sep 2026 | Sep 2025
Group: Personnel
Personnel | Line: Salaries | Sep 2026: 301,250 | Sep 2025: 288,700
Personnel | Line: Benefits | Sep 2026: 62,480 | Sep 2025: 59,130
Personnel | Line: Total personnel | Sep 2026: 363,730 | Sep 2025: 347,830
Facilities | Line: Rent | Sep 2026: 48,000 | Sep 2025: 46,500
Facilities | Line: Utilities | Sep 2026: 9,120 | Sep 2025: 8,870
Facilities | Line: Total facilities | Sep 2026: 57,120 | Sep 2025: 55,370
"""
    for question in ("What is total personnel for Sep 2026?", "How much is personnel in Sep 2026?"):
        assert set(_points(text, question).values()) == {"363,730"}, question


# Owed to each vendor ------------------------------------------------------------------------------------


def _open_payables(per_vendor=(("Acme Supply", 9), ("Bolt Co", 3), ("Cara Ltd", 2))) -> str:
    rows, number = [("Vendor", "Invoice", "Due date", "Amount")], 0
    for vendor, count in per_vendor:
        for _ in range(count):
            number += 1
            rows.append((vendor, f"INV-{number}", dt.date(2026, 10, number), 100 * number + 0.5))
    rows.append(("Total", None, None, sum(row[3] for row in rows[1:])))
    return _sheet(rows, title="Open AP")


@pytest.mark.parametrize("question", ["Which vendor do we owe the most?", "Who do we owe the most?", "Who is our largest vendor by amount?"])
def test_the_vendor_owed_the_most_is_the_one_whose_invoices_add_up_to_most(question):
    found = table_lookup.answer(_open_payables(), question)
    assert found is not None and found.exact
    assert found.points == [("Largest total Amount: Acme Supply", "4,504.5")]
    assert agent.missing_points("Acme Supply is owed the most, 4,504.50.", found) == []
    assert "Bolt Co: 3,301.5" in "\n".join(found.lines)


def test_the_largest_invoice_is_still_one_invoice():
    for question in ("What is the largest invoice?", "Which vendor sent the largest invoice?"):
        found = table_lookup.answer(_open_payables(), question)
        assert found.points == [("Largest Amount: INV-14", "1,400.5")], question


def test_the_vendor_with_the_most_invoices_is_counted():
    assert "Acme Supply — 9" in table_lookup.lookup(_open_payables(), "Which vendor has the most invoices?")
    assert "Cara Ltd — 2" in table_lookup.lookup(_open_payables(), "Which vendor has the fewest invoices?")


def test_vendors_owed_over_a_limit_are_by_what_their_invoices_add_up_to():
    # No single invoice of Acme's is over 3,000.
    assert _points(_open_payables(), "Which vendors do we owe over $3,000?") == {"Acme Supply": "4,504.5", "Bolt Co": "3,301.5"}


@pytest.mark.parametrize("question", ["How much do we owe Acme Supply?", "What do we owe Acme?"])
def test_how_much_we_owe_a_vendor_is_added_up_over_its_invoices(question):
    found = table_lookup.answer(_open_payables(), question)
    assert found.points == [("Total of Amount for Acme Supply", "4,504.5")]
    said = "\n".join(found.lines)
    assert "over 9 rows" in said and "INV-1: 100.5" in said and "INV-9: 900.5" in said


def test_a_long_list_of_a_vendors_invoices_has_their_amounts():
    said = table_lookup.lookup(_open_payables(), "List the Acme invoices")
    assert "INV-7" in said and "700.5" in said


def test_how_much_we_owe_two_vendors_is_a_total_for_each():
    said = table_lookup.lookup(_open_payables(), "How much do we owe Acme Supply and Bolt Co?")
    assert "Acme Supply (9 rows): Amount 4,504.5" in said and "Bolt Co (3 rows): Amount 3,301.5" in said


# More than one currency -----------------------------------------------------------------------------------

_FORMATS = {"C2": '[$€-407]#,##0.00', "C3": '[$£-809]#,##0.00', "C4": '"$"#,##0.00', "C5": '[$€-407]#,##0.00'}
_IN_CURRENCIES = [("Vendor", "Invoice", "Amount"), ("Hans", "H-1", 1234.5), ("Lee", "L-1", 990), ("Joe", "J-1", 1500), ("Hans", "H-2", 100)]
_WITH_A_COLUMN = [("Vendor", "Currency", "Amount"), ("Hans", "EUR", 1234.5), ("Lee", "GBP", 990), ("Joe", "USD", 1500), ("Hans", "EUR", 100)]


@pytest.mark.parametrize("text", [_sheet(_IN_CURRENCIES, formats=_FORMATS), _sheet(_WITH_A_COLUMN)], ids=["signs", "a Currency column"])
def test_amounts_in_different_currencies_are_never_added_together(text):
    points = _points(text, "What is the total amount?")
    assert {value.strip("€£$") for value in points.values()} == {"1,334.50", "990.00", "1,500.00"} or set(points.values()) == {"1,334.5", "990", "1,500"}
    assert "3,824" not in table_lookup.lookup(text, "What is the total amount?")
    most = table_lookup.answer(text, "Which vendor do we owe the most?")
    assert not most.exact and len(most.points) == 3


def test_a_column_already_in_one_currency_is_added_up():
    text = _sheet([("Vendor", "Currency", "Amount", "Amount (USD)"), ("Hans", "EUR", 100, 108), ("Lee", "GBP", 100, 127), ("Joe", "USD", 100, 100)])
    assert _points(text, "What is the total amount in USD?")["Total of Amount (USD)"] == "335"


def test_a_query_never_adds_up_different_currencies():
    tables = table_query.Tables([("fx.xlsx", _sheet(_IN_CURRENCIES, formats=_FORMATS))], "What is the total amount?")
    assert "more than one currency" in tables.schema()
    with pytest.raises(ValueError, match="more than one currency"):
        tables.run("SELECT SUM(amount) FROM t1")
    rows = tables.run("SELECT currency, SUM(amount) FROM t1 GROUP BY currency ORDER BY currency")[1]
    assert sorted(rows) == sorted([("$", 1500.0), ("£", 990.0), ("€", 1334.5)])


# Rows folded away -------------------------------------------------------------------------------------------


def test_detail_folded_away_under_its_total_is_counted_and_said():
    # An outline closed on its totals: the total is right only with the hidden lines.
    rows = [("Vendor", "Amount"), ("Acme", 100), ("Bolt", 250), ("Cara", 75), ("Total", 425), (None, None)]
    text = _sheet([("Vendor", "Invoice", "Amount"), *[(vendor, "x", amount) for vendor, amount in rows[1:4]], ("Total", None, 425)], hidden=(2, 3))
    said = table_lookup.lookup(text, "What is the total amount?")
    assert "425" in said and "with 2 rows hidden in the sheet" in said


def test_the_total_of_the_invoices_on_a_statement_is_of_its_invoice_lines():
    # Its lines say what each is; the column headed "Invoice #" doesn't make every one of them an invoice.
    rows = [("Date", "Invoice #", "Description", "Amount"), ("8/12", "K-1", "Invoice", 640), ("8/20", "4471", "Payment", -1204.55),
            ("9/1", "K-2", "Invoice", 2118.4), ("9/22", "C-93", "Credit memo", -100)]
    text = _sheet(rows)
    assert "2,758.4" in table_lookup.lookup(text, "What is the total of the invoices?")
    assert "2 rows" in table_lookup.lookup(text, "How many invoices are there?")


def test_a_word_the_table_does_not_have_is_said_beside_its_total():
    # The sheet has no payroll: its whole total is not "the total payroll".
    text = _sheet([("Vendor", "Current", "Over 30", "Total"), ("Acme", 100, 50, 150), ("Bolt", 200, 0, 200), ("Cara", 10, 5, 15)])
    said = table_lookup.lookup(text, "What is the total payroll?")
    assert '365' not in said or 'nothing in the table is named "payroll"' in said
    assert "nothing in the table is named" not in table_lookup.lookup(text, "What is the total owed?")
