"""Totals and days read from made-up bills: what is left to pay, a total under net, tax and gross, a renewal's day."""

from datetime import date

import pytest

from controller_inbox.extract import extract_fields

TODAY = date(2026, 12, 22)


@pytest.mark.parametrize(
    "text, owed",
    [
        ("INVOICE 5\nTotal | 900.00\nHeld for you | 200.00\nBalance payable by you | 700.00", 700.0),
        ("INVOICE 5\nBalance to pay | 75.00\nTotal | 90.00", 75.0),
        ("INVOICE 5\nInvoice total | 80.00\nCredit applied | -10.00\nNow payable | 70.00", 70.0),
        ("INVOICE 7\nNet | VAT | Gross\nTotal | Net: 100.00 | VAT: 20.00 | Gross: 120.00", 120.0),
        ("RENT DEMAND\nItem: Total due | Net £: 2,000.00 | VAT £: 400.00 | Gross £: 2,400.00", 2400.0),
        # Look-alikes: a balance left after money paid still wins, and figures that don't add up are no gross.
        ("INVOICE 7\nTotal | Net: 100.00 | VAT: 20.00 | Gross: 120.00\nAmount due: 50.00", 50.0),
        ("INVOICE 7\nTotal | Net: 100.00 | VAT: 20.00 | Gross: 500.00", None),
    ],
)
def test_the_sum_left_to_pay(text, owed):
    assert extract_fields(text, as_of=TODAY).payable == owed
