"""Bills read for the right sum, receipts and hour sheets left off the list, and a scanned bill's own name at its top."""

from datetime import date

import pytest

from controller_inbox import extract, invoices, mail_words
from controller_inbox.classify import classify_document
from controller_inbox.models import DocumentType


@pytest.mark.parametrize("line", [
    "PREPAID & ADD - PLEASE PAY | USD 412.60",
    "COLLECT - PLEASE REMIT | $412.60",
])
def test_the_sum_in_the_box_after_please_pay_is_what_is_owed(line):
    text = f"Charge | $900.00\nDiscount | -$487.40\n{line}"
    assert extract._owed(text, [], date(2026, 10, 1))[0] == 412.60


def test_a_side_charge_to_remit_is_still_not_the_bills_total():
    text = "For rush delivery - please remit $40.00\nTotal $412.60"
    assert extract._owed(text, [], date(2026, 10, 1))[0] == 412.60


@pytest.mark.parametrize("line", [
    "Automatically collected from card ending 2043. Balance:$o.00",
    "Automatically collectedfrom card ending 2043.",
    "This amount was charged to Visa ending 2043",
    "Charged to card ending 2043",
])
def test_a_receipt_taken_from_a_card_is_paid_already(line):
    assert mail_words.paid_already("", f"Tax Invoice PM-88\nTotal in USD $74.20\n{line}")


@pytest.mark.parametrize("line", [
    "Will be automatically collected from card ending 2043 on January 4.",
    "Unless cancelled, it is charged to card ending 2043 each month.",
    "Collected from your card ending 2043 once you approve, unless you object.",
    "Please pay by check, or have it collected from card ending 2043.",
])
def test_a_charge_still_to_come_is_not_paid(line):
    assert not mail_words.paid_already("", f"Invoice PM-88\nTotal in USD $74.20\n{line}")


@pytest.mark.parametrize("top", ["Ferro Lock&Key INVOICE No.812", "Ferro Lock & Key INVOICE # 812"])
def test_the_company_printed_beside_invoice_and_its_number_is_the_vendor(top):
    text = f"{top}\nDate: 10/02/2026\nTo: Bluefin Traders\nRekey $90.00\nTOTAL $90.00"
    assert invoices.vendor_name(text, set()).startswith("Ferro Lock")


def _kind(text):
    return classify_document(subject="Please approve hours", body="Approve and return.", sender="Ann <hours@peakstaff.example>", filename="hours.pdf", extracted_text=text).document_type


def test_an_hour_sheet_billed_later_on_an_invoice_of_its_own_is_no_bill():
    text = "Peak Staffing | HOURS SUMMARY\nJ. Doe | 40.0\nHours will be billed on a separate invoice after approval."
    assert _kind(text) != DocumentType.AP_INVOICE


def test_a_bill_that_bills_something_else_later_stays():
    text = "INVOICE PS-31\nTotal due $880.00\nDue on receipt\nMileage will be billed on a separate invoice."
    assert _kind(text) == DocumentType.AP_INVOICE
