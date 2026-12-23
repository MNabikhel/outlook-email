"""Premium notices with instalments, instalment schedules and tax notices: what is to be paid, and by which day.
All names and figures are made up."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox.classify import classify_document
from controller_inbox.extract import extract_fields
from controller_inbox.invoices import terms_due
from controller_inbox.models import DocumentType

SENT = date(2026, 9, 15)

PREMIUM = """[page 1]
ALDER MUTUAL | PREMIUM NOTICE
Policy BOP-100200   Term 04/01/2026 - 04/01/2027
Annual premium | $4,800.00
Paid to date | $2,000.00
Policy balance | $2,800.00
Instalment | Due date | Amount
6 of 12 | 10/01/2026 | $400.00
7 of 12 | 11/01/2026 | $400.00
AMOUNT NOW DUE $405.00
Due 10/01/2026. You may instead pay the full policy balance."""

SCHEDULE = """Cedar Comp Group - Instalment Invoice
Schedule | Due | Amount
Schedule: Deposit (paid) | Due: Apr 1 2026 | Amount: $900.00
Schedule: Instalment 2 (paid) | Due: Jul 1 2026 | Amount: $900.00
Schedule: Instalment 3 | Due: Oct 1 2026 | Amount: $900.00
Schedule: Instalment 4 | Due: Jan 1 2027 | Amount: $900.00

Please remit $900.00 by October 1, 2026."""

TAX = """Revenue Office NOTICE OF ASSESSMENT
Notice number: XT-2026-0004411    Date of notice: September 4, 2026
Tax reported | $1,000.00
Payments received | $800.00
TOTAL AMOUNT TO PAY | $212.50
Pay within 30 days of the date of this notice."""


def kind(text):
    return classify_document(filename="paper.pdf", extracted_text=text, sender="x@alder.example").document_type


def test_a_premium_notice_is_a_bill_for_what_is_now_due():
    assert kind(PREMIUM) == DocumentType.AP_INVOICE
    fields = extract_fields(PREMIUM, as_of=SENT)
    assert fields.payable == 405.0
    assert fields.primary_due == "2026-10-01"


@pytest.mark.parametrize("text", [
    "ALDER MUTUAL | PREMIUM SUMMARY\nPolicy BOP-100200\nAnnual premium | $4,800.00\nPolicy balance | $2,400.00",
    "ALDER MUTUAL | PREMIUM NOTICE\nPolicy BOP-100200\nAMOUNT NOW DUE $0.00",
    "ALDER MUTUAL | PREMIUM NOTICE\nTHIS IS NOT A BILL\nAmount due $405.00",
    "CERTIFICATE OF LIABILITY INSURANCE\nINSURED: Bluestone Electric\nEACH OCCURRENCE | $1,000,000",
])
def test_papers_about_a_policy_that_ask_for_nothing_are_no_bill(text):
    assert kind(text) != DocumentType.AP_INVOICE


def test_the_day_asked_for_comes_before_the_days_of_paid_rows():
    fields = extract_fields(SCHEDULE, as_of=SENT)
    assert fields.payable == 900.0
    assert fields.primary_due == "2026-10-01"


def test_a_paid_rows_day_is_never_the_day_to_pay_by():
    fields = extract_fields(SCHEDULE.rsplit("\n", 1)[0], as_of=SENT)
    assert fields.primary_due == "2026-10-01"


def test_a_tax_notice_gives_its_total_number_and_day():
    fields = extract_fields(TAX, as_of=SENT)
    assert fields.payable == 212.5
    assert fields.invoice_numbers == ["XT-2026-0004411"]
    assert terms_due(TAX, SENT)[0] == date(2026, 10, 4)


def test_days_counted_from_a_notice_with_no_date_give_no_day():
    assert terms_due("NOTICE\nAmount due $50.00\nPay within 30 days of the date of this notice.", SENT)[0] is None


def test_a_tax_notice_with_nothing_to_pay():
    fields = extract_fields("NOTICE OF ADJUSTMENT\nTOTAL AMOUNT TO PAY | $0.00\nNothing is due.", as_of=SENT)
    assert fields.payable is None
