"""The note about a second total or due day must not cry wolf: another invoice the email mentions, or another
thing that is due, is no second reading of this bill. All made up."""

import pytest
from test_attach_silent import DUE, bill

from controller_inbox import second_reading

PAPER = DUE + "Total Due: $1,250.00"


@pytest.mark.parametrize("body", [
    "Invoice 5521 is attached. Invoice 1188 for $75.00 is also still open.",
    "Invoice 5521 is attached. We still show invoice #1188 in the amount of $75.00.",
    "Invoice 5521 is attached. Total balance due: $4,410.00 on all open invoices.",
])
def test_a_sum_for_another_invoice_in_the_email_is_no_second_total(store, settings, body):
    assert not bill(store, settings, PAPER, body)["note"]


@pytest.mark.parametrize("line", [
    "Returns are due by 12/08/2026",
    "Damage claims are due by 12/08/2026",
    "Next payment due date: 01/31/2027",
    "Your next bill will be due by 02/01/2027",
    "Autopay: payment due by 01/03/2027 is drafted for you",
])
def test_another_thing_that_is_due_is_no_second_due_day(store, settings, line):
    assert not bill(store, settings, f"{PAPER}\n{line}")["note"]


def test_this_invoice_named_with_another_sum_is_still_said(store, settings):
    note = bill(store, settings, PAPER, "Invoice 5521 for $1,520.00 is attached.")["note"]
    assert "The email says 1,520.00" in note


# How a table comes out of a PDF or Word file, and out of a workbook.
ROWS = DUE + "Description | Qty | Price | Amount\nDescription: Spraying | Qty: 1 | Price: $400.00 | Amount: $400.00\nDescription: Traps | Qty: 1 | Price: $300.00 | Amount: $300.00\n"
TOTAL = "Description: Total Due | Qty: not listed | Price: not listed | Amount: "
SHEET = DUE + "A8: Description | B8: Amount\nA9 (Description): Spraying | B9 (Amount): $700.00\n"


@pytest.mark.parametrize("paper, said", [
    (ROWS + TOTAL + "$900.00", "lines add up to 700.00"),
    (ROWS + "Description: Subtotal | Qty: not listed | Price: not listed | Amount: $700.00\n" + TOTAL + "$911.00", "subtotal is 700.00"),
    (ROWS + TOTAL + "$700.00\n" + TOTAL.replace("Total Due", "Amount Due") + "$970.00", "two totals, 700.00 and 970.00"),
    (SHEET + "A10 (Description): Total Due | B10 (Amount): $700.00\nA11 (Description): Amount Due | B11 (Amount): $970.00", "two totals, 700.00 and 970.00"),
], ids=["lines", "subtotal", "two totals", "workbook"])
def test_a_table_read_from_a_file_is_checked_too(store, settings, paper, said):
    assert said in bill(store, settings, paper)["note"]


@pytest.mark.parametrize("paper", [
    ROWS + TOTAL + "$700.00",
    ROWS + "Description: Sales Tax | Qty: not listed | Price: not listed | Amount: $56.00\n" + TOTAL + "$756.00",
    SHEET + "A10 (Description): Total Due | B10 (Amount): $700.00",
], ids=["lines", "tax row", "workbook"])
def test_an_ordinary_table_gets_no_note(store, settings, paper):
    assert not bill(store, settings, paper)["note"]


LINES = DUE + "Description | Amount\nSpraying | $400.00\nTraps | $300.00\n"


@pytest.mark.parametrize("paper", [
    LINES + "Net | $700.00\nVAT 20% | $140.00\nTotal Due | $840.00",
    LINES + "Gross amount | $700.00\nLess retention 5% | -$35.00\nTotal Due | $665.00",
    LINES + "Invoice Total | $700.00\nPrevious balance | $80.00\nTotal Amount Due | $780.00",
    LINES + "Food and drink subtotal | $700.00\nService charge | $126.00\nTax | $56.00\nTotal Due | $882.00",
    LINES + "Page subtotal | $700.00\n[page 2]\nDescription | Amount\nBait | $50.00\nGel | $25.00\nPage subtotal | $75.00\nTotal Due | $775.00",
], ids=["net row", "gross row", "invoice total row", "named subtotal", "two pages"])
def test_a_row_that_sums_the_lines_is_not_one_of_them(store, settings, paper):
    assert not bill(store, settings, paper)["note"]


def test_a_table_read_twice_on_one_page_is_added_once():
    lines = "Description | Amount\nWater | $61.32\nSewer | $48.90\nStormwater | $11.25\nTotal amount due | $121.47\n"
    text = "[page 1]\n" + lines + "\n" + lines
    assert second_reading._item_rows(text)[0] == [6132, 4890, 1125]
    assert second_reading._item_rows("[page 1]\n" + lines + "[page 2]\n" + lines)[0] == [6132, 4890, 1125] * 2


def test_a_total_written_among_the_lines_is_not_added_to_them():
    rows = "Description | Amount\nWater | $61.32\nSewer | $48.90\nStormwater | $11.25\nBill date: not listed | Total amount due | $121.47\n"
    assert second_reading._item_rows(rows)[0] == [6132, 4890, 1125]
