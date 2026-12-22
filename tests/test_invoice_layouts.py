"""An invoice's details printed beside its letterhead or its "Bill to" are read as "Due date: 10/14/2026", not as a table
whose columns are the company's name and "INVOICE"."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox.documents import pdf_text
from controller_inbox.extract import extract_fields
from pdffactory import Stroke, Text, build_pdf

ITEMS = [
    ("Item", "Description", "Qty", "Unit price", "Amount"),
    ("A-100", "Steel bracket, galvanized", "25", "18.40", "460.00"),
    ("A-220", "Hex bolts 3/8 in, box of 100", "12", "24.75", "297.00"),
    ("C-900", "Custom weldment per drawing 4471", "3", "1,175.00", "3,525.00"),
]
SUMS = [("Subtotal", "4,282.00"), ("Sales tax 8.5%", "363.97"), ("Total due", "4,645.97")]


def _items(top: float) -> list[Text | Stroke]:
    ends = ((54, False), (112, False), (370, True), (450, True), (540, True))
    drawn = [Text(x, top - 16 * r, cell, right=right, bold=r == 0) for r, row in enumerate(ITEMS) for (x, right), cell in zip(ends, row)]
    foot = top - 16 * len(ITEMS) - 10
    return drawn + [Text(x, foot - 16 * n, cell, right=True) for n, pair in enumerate(SUMS) for x, cell in zip((450, 540), pair)]


def _block(x: float, top: float, lines: list[str], *, pitch: float = 14, right: bool = False, bold_first: bool = False) -> list[Text]:
    return [Text(x, top - pitch * n, line, right=right, bold=bold_first and n == 0) for n, line in enumerate(lines) if line]


BILL_TO = ["Bill to:", "Northwind Traders Inc", "PO Box 118", "Spokane, WA 99201"]


def _bill_to_beside() -> bytes:
    """The company's name and INVOICE on one line; Bill to beside the details."""
    return build_pdf([[
        Text(54, 740, "Harbor Steel LLC", size=16, bold=True), Text(540, 740, "INVOICE", size=16, bold=True, right=True),
        Text(54, 722, "1200 Harbor Way, Suite 4"), Text(54, 710, "Tacoma, WA 98402"),
        *_block(54, 690, BILL_TO, bold_first=True),
        *_block(360, 690, ["Invoice number:", "Invoice date:", "Due date:", "PO number:"]),
        *_block(540, 690, ["INV-20417", "09/14/2026", "10/14/2026", "PO-88213"], right=True),
        *_items(600),
    ]])


def _letterhead_beside(shift: float = 0) -> bytes:
    """The company's address beside the details, on the same lines or a few points off them."""
    return build_pdf([[
        Text(54, 740, "Harbor Steel LLC", size=16, bold=True), Text(540, 740, "INVOICE", size=16, bold=True, right=True),
        *_block(54, 716, ["1200 Harbor Way, Suite 4", "Tacoma, WA 98402", "(253) 555-1212"]),
        *_block(380, 716 + shift, ["Invoice #:", "Invoice date:", "Due date:"]),
        *_block(540, 716 + shift, ["INV-20417", "09/14/2026", "10/14/2026"], right=True),
        *_block(54, 660, BILL_TO, bold_first=True),
        *_items(590),
    ]])


def _capitals_without_colons() -> bytes:
    """"DUE DATE" beside "BILL TO", as an accounting program prints them."""
    return build_pdf([[
        Text(54, 750, "Harbor Steel LLC", size=12, bold=True), *_block(54, 736, ["1200 Harbor Way, Suite 4", "Tacoma, WA 98402"], pitch=12),
        Text(54, 690, "INVOICE", size=18),
        *_block(54, 660, ["BILL TO", *BILL_TO[1:]]),
        *_block(470, 660, ["INVOICE #", "DATE", "DUE DATE", "TERMS"], right=True),
        *_block(480, 660, ["INV-20417", "09/14/2026", "10/14/2026", "Net 30"]),
        *_items(580),
    ]])


@pytest.mark.parametrize("bill", [_bill_to_beside(), _letterhead_beside(), _letterhead_beside(3), _capitals_without_colons()], ids=["bill to", "letterhead", "a little off", "capitals"])
def test_details_beside_an_address_are_read_by_their_names(bill):
    text = pdf_text(bill)
    lines = text.splitlines()
    assert any(line.lower() == "due date: 10/14/2026" for line in lines), text
    assert any(line.lower().startswith("invoice") and line.endswith(": INV-20417") for line in lines), text
    assert "Harbor Steel LLC:" not in text and "INVOICE:" not in text, "neither is a column"
    assert "Tacoma, WA 98402" in lines and "Spokane, WA 99201" in lines and "Northwind Traders Inc" in lines
    assert lines.index("1200 Harbor Way, Suite 4") < lines.index("Tacoma, WA 98402") < lines.index("Northwind Traders Inc")
    fields = extract_fields(text, as_of=date(2026, 9, 20))
    assert (fields.primary_invoice, fields.primary_due, fields.primary_amount) == ("INV-20417", "2026-10-14", 4645.97)
    assert "Item: C-900 | Description: Custom weldment per drawing 4471 | Qty: 3 | Unit price: 1,175.00 | Amount: 3,525.00" in lines


def test_a_table_with_the_same_names_in_every_row_stays_a_table():
    rows = [("Project", "Paper", "Number"), ("Depot roof", "PO", "88213"), ("Dock 4", "PO", "88214"), ("Yard fence", "PO", "88301"), ("Office", "PO", "88377")]
    text = pdf_text(build_pdf([[Text(x, 700 - 16 * r, cell, bold=r == 0) for r, row in enumerate(rows) for x, cell in zip((54, 250, 400), row)]]))
    assert "Project: Dock 4 | Paper: PO | Number: 88214" in text


def test_a_list_of_dates_beside_figures_stays_a_table():
    rows = [("Contract", "Due date", "Terms"), ("Lease 14", "10/14/2026", "Net 30"), ("Lease 15", "10/20/2026", "Net 45"), ("Lease 16", "11/02/2026", "Net 30")]
    text = pdf_text(build_pdf([[Text(x, 700 - 16 * r, cell, bold=r == 0) for r, row in enumerate(rows) for x, cell in zip((54, 250, 400), row)]]))
    assert "Contract: Lease 15 | Due date: 10/20/2026 | Terms: Net 45" in text


def test_details_on_their_own_dont_take_the_first_for_column_names():
    """Bold names beside their values, nothing on the left: "Invoice No." isn't the heading of "Date"."""
    facts = [("Invoice No.", "CP-3101"), ("Date", "09/02/2026"), ("Due Date", "10/02/2026")]
    drawn = [Text(54, 740, "Cascade Print & Mail", size=16, bold=True), Text(54, 722, "77 River Rd, Lewiston ID 83501")]
    drawn += [Text(x, 690 - 14 * n, cell, right=x > 500, bold=x < 500) for n, pair in enumerate(facts) for x, cell in zip((400, 540), pair)]
    text = pdf_text(build_pdf([[*drawn, *_items(600)]]))
    assert "Date | 09/02/2026" in text.splitlines() and "Due Date | 10/02/2026" in text.splitlines(), text
    assert "Invoice No.:" not in text
    fields = extract_fields(text, as_of=date(2026, 9, 20))
    assert (fields.primary_invoice, fields.primary_due) == ("CP-3101", "2026-10-02")
