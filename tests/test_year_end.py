"""Days, bills and totals around the turn of the year, and the invoice figures that go with a close."""

from __future__ import annotations

import io
from datetime import date

import pytest

from controller_inbox.asked import due
from controller_inbox.documents import extract_document
from controller_inbox.extract import asked_by, extract_fields

JAN = date(2027, 1, 4)
DEC = date(2026, 12, 28)


@pytest.mark.parametrize(
    "line",
    [
        "Reminder: invoice 7712 for $900.00 was due on the 31st of December. Please pay.",
        "Invoice 7712 for $900.00 is due by the end of December.",
        "Invoice 7712 for $900.00 was due end of December.",
    ],
)
def test_december_read_in_january_is_the_december_just_gone(line):
    assert extract_fields(line, as_of=JAN).due_dates == ["2026-12-31"]


def test_a_month_to_come_is_still_next_year_when_written_in_december():
    line = "Invoice 7712 for $900.00 is due by the end of January."
    assert extract_fields(line, as_of=DEC).due_dates == ["2027-01-31"]


@pytest.mark.parametrize("when", ["EOD on the 31st", "COB on the 31st", "EOD on Dec 31", "EOD Thursday", "EOD 12/31"])
def test_the_end_of_a_day_that_is_named_is_that_day_not_today(when):
    assert asked_by(f"Please send the accrual schedule {when}.", as_of=DEC) == "2026-12-31"


@pytest.mark.parametrize("line", ["Please send the accrual schedule EOD.", "Can you send it COB today?"])
def test_the_end_of_day_alone_is_still_today(line):
    assert asked_by(line, as_of=DEC) == DEC.isoformat()


@pytest.mark.parametrize(
    "question",
    [
        "what was due at year end?",
        "what was due by year end?",
        "what was due at month end?",
        "what was due at quarter end?",
        "what's due in Q4?",
        "what bills are due in Q4?",
    ],
)
def test_asked_in_january_the_period_just_closed_is_the_one_meant(question):
    found = due(question, JAN)
    assert found is not None
    assert found.spans[-1][1] == date(2026, 12, 31)


def test_a_quarter_long_gone_is_still_next_years():
    assert due("what's due in Q1?", date(2026, 12, 1)).spans[-1][1] == date(2027, 3, 31)


def _workbook(rows) -> str:
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    data = io.BytesIO()
    book.save(data)
    return extract_document("invoice.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", data.getvalue())


@pytest.mark.parametrize(
    ("headings", "totals", "gross"),
    [
        (["Description", "Net", "VAT", "Gross"], ["Total", 1500, 300, 1800], 1800.0),
        (["Description", "Amount", "Tax", "Total"], ["Total", 1500, 120, 1620], 1620.0),
    ],
)
def test_a_worksheet_with_tax_is_entered_at_the_gross(headings, totals, gross):
    text = _workbook([["Invoice 82"], headings, ["Consulting", *totals[1:]], totals, ["Due date", "1/15/2027"]])
    assert extract_fields(text, as_of=DEC).payable == gross


@pytest.mark.parametrize(
    ("subject", "file", "number"),
    [
        ("Invoice INV-2026/046", "Invoice Number: INV-2026/046", "INV-2026/046"),
        ("Invoice RE-2026/045", "Invoice Number: RE-2026/045", "RE-2026/045"),
        ("Invoice 12345/A", "Invoice 12345/A", "12345/A"),
    ],
)
def test_a_number_with_a_slash_is_read_whole(subject, file, number):
    assert extract_fields(f"{subject}\n\n{file}\nAmount due: $800.00", as_of=DEC).invoice_numbers == [number]


def test_two_numbers_written_together_stay_two():
    numbers = extract_fields("Invoices 10482/10483 are attached.", as_of=DEC).invoice_numbers
    assert numbers == ["10482", "10483"]
