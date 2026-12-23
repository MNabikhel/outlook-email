"""The day a bill prints as its own, under the names utility bills, notices and tax bills give it."""

from datetime import date

import pytest

from controller_inbox.invoices import invoice_date

CAME = date(2026, 12, 8)

GAS = "PINE VALLEY GAS\nCustomer 55-1029 Statement date 11/28/2026\nMeter read (therms) | 410\nCurrent charges | $301.10\nTOTAL DUE BY 12/19/2026 | $301.10"
GLUED = "TOWNOFELMFORD WATERBILL\nAccount 7-2291 Billingdate 11/27/2026\nWater 30 CCF $120.00\nDUEDATE 12/18/2026"
PREMIUM = "BIRCH MUTUAL | PREMIUM NOTICE\nPolicy BM-1\nNotice date: 11/09/2026 Insured: Alder Co.\nDue 12/01/2026 $900.00"
ASSESSED = "Department of Revenue | NOTICE OF ASSESSMENT\nNotice number: 77 | Date of notice: November 20, 2026\nTOTAL $88.00"
TAXES = "ELM COUNTYTREASURER REALESTATETAXBILL\nTaxyear 2026 Mailed 12/02/2026 Parcel R7\nDue date: February 10, 2027"


@pytest.mark.parametrize(
    ("text", "day"),
    [(GAS, date(2026, 11, 28)), (GLUED, date(2026, 11, 27)), (PREMIUM, date(2026, 11, 9)), (ASSESSED, date(2026, 11, 20)), (TAXES, date(2026, 12, 2))],
)
def test_the_papers_own_date_is_read(text, day):
    assert invoice_date(text, CAME) == day


@pytest.mark.parametrize(
    "text",
    [
        # A statement of account, or one that lists invoices, is not a bill's own date.
        "STATEMENT OF ACCOUNT\nStatement date 11/28/2026\nCurrent charges $40.00",
        "Alder Freight\nStatement date 11/28/2026\nInvoice 4410 $40.00\nService period 11/01/2026 - 11/30/2026",
        "Alder Freight\nStatement date 11/28/2026\nAmount $40.00",
        GAS.replace("Statement date", "Previous statement date"),
        # A reminder about an invoice has a day of its own.
        "PAST DUE NOTICE\nNotice date: 11/20/2026\nInvoice 4410 was for $40.00",
        "PREMIUM NOTICE reminder\nNotice date: 11/20/2026\n$40.00",
        # Not a tax bill: a check or a parcel went in the mail.
        "Alder Co.\nCheck mailed 12/02/2026\n$40.00",
        "ELM COUNTY TAX BILL\nPayment mailed 12/02/2026",
        "Due date 12/19/2026\nShip date 11/28/2026\nService period 11/01/2026 - 11/30/2026\nMeter 5",
        "WATERBILL\nBillingperiod 11/01/2026 - 11/30/2026\nDuedate 12/18/2026",
    ],
)
def test_another_day_is_not_taken(text):
    assert invoice_date(text, CAME) is None


def test_an_invoice_date_beats_the_statement_date():
    assert invoice_date(GAS + "\nBill date 11/25/2026", CAME) == date(2026, 11, 25)
