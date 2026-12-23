"""Totals and days read from made-up bills: what is left to pay, a total under net, tax and gross, a renewal's day."""

from datetime import date

import pytest

from controller_inbox.classify import classify_document
from controller_inbox.extract import extract_fields
from controller_inbox.models import DocumentType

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


@pytest.mark.parametrize(
    "text, total",
    [
        ("A1: INVOICE | B1: 44\nD19: TOTAL £ | E19: 640.5", 640.5),
        ("A1: INVOICE | B1: 44\nD19 (Rate): TOTAL (GBP) | E19 (Amount): 1,020", 1020.0),
    ],
)
def test_a_sheets_total_with_its_currency_in_the_label(text, total):
    assert total in extract_fields(text, as_of=TODAY).amounts


@pytest.mark.parametrize(
    "text",
    ["Invoice ref: QX-4410\nTotal due: £10.00", "A3: Invoice ref | B3: QX-4410\nA4: Total due | B4: 10.00"],
)
def test_an_invoice_ref_is_the_invoices_number(text):
    assert extract_fields(text, as_of=TODAY).invoice_numbers == ["QX-4410"]


def test_invoice_reference_in_a_sentence_names_no_number():
    assert extract_fields("Please quote the invoice reference when you pay.", as_of=TODAY).invoice_numbers == []


def _sheet_kind(text):
    return classify_document(filename="march.xlsx", body="This month's charge is attached.", sender="a@printco.example", extracted_text=text, received_at="2026-12-22").document_type


def test_a_workbook_laid_out_as_one_invoice_is_a_bill():
    text = "A1: Printco Ltd\nA2: Copy charge invoice\nA3: Invoice ref | B3: PC-5521\nA4: Due date | B4: 2027-01-06\nF9: Net | G9: 50.00\nF11: Invoice total | G11: 60.00"
    assert _sheet_kind(text) == DocumentType.AP_INVOICE


def test_a_workbook_listing_invoices_is_no_bill():
    text = "A1: Invoice log\nA2: Invoice number | B2: Vendor | C2: Total due\nA3: 5521 | B3: Printco | C3: 60.00\nA4: 5522 | B4: Gas Co | C4: 10.00"
    assert _sheet_kind(text) != DocumentType.AP_INVOICE


def _mail_kind(body):
    return classify_document(subject="Your application", body=body, sender="no-reply@registry.example", received_at="2026-12-22").document_type


def test_a_fee_something_waits_for_with_its_day_is_a_bill():
    body = "Your change of address will not be recorded until the fee of £35.00 has been paid. Please pay by 4 January 2027."
    assert _mail_kind(body) == DocumentType.AP_INVOICE


@pytest.mark.parametrize(
    "body",
    [
        "Your change of address was recorded. The fee of £35.00 has been paid, thank you.",
        "Orders will not be sent until the fee of £35.00 has been paid. Ask us if you would like one.",
    ],
)
def test_a_fee_with_nothing_asked_by_a_day_is_no_bill(body):
    assert _mail_kind(body) != DocumentType.AP_INVOICE


@pytest.mark.parametrize(
    "said, day",
    [
        ("The amount will be collected on 4 January 2027.", "2027-01-04"),
        ("Total to pay £90.00\nPlease pay by: n/a - DD on 28 Dec 2026", "2026-12-28"),
        ("The following sums fall due on the March quarter day, 25 March 2027.", "2027-03-25"),
        ("Direct Debit will be collected on | QX-1: 01/02/2027", "2027-02-01"),
    ],
)
def test_a_bills_day_said_as_when_it_is_taken(said, day):
    assert extract_fields(f"INVOICE 812\nAmount due: £90.00\n{said}", as_of=TODAY).due_dates == [day]


@pytest.mark.parametrize(
    "said",
    ["Your parcel will be collected on 4 January 2027.", "We took your last DD on 28 Nov 2026.", "The payment was collected on 1 December 2026."],
)
def test_other_days_are_not_a_bills_day(said):
    assert extract_fields(f"INVOICE 812\nAmount due: £90.00\n{said}", as_of=TODAY).due_dates == []
