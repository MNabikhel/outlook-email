"""A day or a vendor's name that would be wrong, and a few things that were missed, each with its look-alike."""

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, invoices
from controller_inbox.extract import extract_fields
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

CAME = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
TODAY = CAME

FREIGHT = ("Ridgeway Haulage Co | FREIGHT BILL\nPro Number: RH-20417 | Ship Date: 04-Nov-26 | Terms: Due on receipt\n"
           "Description: Linehaul | Amount: $410.00\nPLEASE PAY | $410.00")


def test_due_on_receipt_with_only_a_shipping_day_is_not_due_the_day_it_came():
    day, how = invoices.terms_due(FREIGHT, CAME)
    assert day == date(2026, 11, 4)
    assert "check" in how.lower()


def test_due_on_receipt_beside_another_day_still_counts_from_arrival():
    text = FREIGHT + "\nStatement run 18-Dec-2026"
    assert invoices.terms_due(text, CAME) == (CAME, "Due on receipt")
    assert invoices.terms_due("Terms: Due on receipt\nTotal $10.00", CAME) == (CAME, "Due on receipt")


def demand(reference, head="RENT DEMAND"):
    return (f"Oakfield Lettings Ltd\n{head}\nReference: {reference}\nDate of issue: 20 October 2026\nDue date: 1 November 2026\n"
            "Total now due | £900.00")


def test_a_rent_demand_is_numbered_by_its_reference_for_the_month():
    assert extract_fields(demand("OL/3/1126"), as_of=CAME).invoice_numbers == ["OL/3/1126"]


def test_a_reference_that_stays_the_same_each_month_is_no_number():
    assert extract_fields(demand("TENANT-0042"), as_of=CAME).invoice_numbers == []
    assert extract_fields(demand("OL/3/1126", "REMINDER LETTER"), as_of=CAME).invoice_numbers == []


DEBIT = ("Fernhill Water\nInvoice No: FW-3301\nInvoice Date: 2026-11-02\nDirect Debit date: 2026-11-18\nSubtotal £50.00\nVAT £10.00\n"
         "Amount to be collected£60.00\nThe amount will be collected by Direct Debit on or after 18 November 2026.")


def test_an_amount_to_be_collected_by_direct_debit_is_its_total_and_day():
    fields = extract_fields(DEBIT, as_of=date(2026, 11, 3))
    assert fields.primary_amount == 60.0
    assert fields.primary_due == "2026-11-18"


def mail(store, settings, paper, *, sender, name, filename="invoice.txt", body="See attached."):
    files = [RawAttachment(id="a", filename=filename, content_type="text/plain", size_bytes=len(paper), content=paper.encode())]
    raw = RawMessage(id="w-1", subject="Bill", sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=1), body_text=body,
                     body_preview="", has_attachments=True, attachments=files, internet_message_id="<w-1>")
    process_message(raw, store, settings, now=NOW)
    (bill,) = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    return bill


def paper(vendor="Brookside Pest Control", to="Larkspur Joinery LLC"):
    return f"{vendor}\nPO Box 9, Dover, NH 03820\nBill To\n{to}\nINVOICE\nInvoice No: 5521\nTotal Due: $80.00\nDue date: 10/05/2026"


def test_a_persons_email_from_the_billed_company_shows_who_the_bill_is_from(settings, store):
    bill = mail(store, settings, paper(), sender="lee@larkspurjoinery.example", name="Lee Ortiz")
    assert bill["vendor"] == "Brookside Pest Control"
    assert bill["who"] == "from Lee Ortiz"


def test_a_stranger_whose_invoice_is_billed_to_another_keeps_their_own_name(settings, store):
    bill = mail(store, settings, paper(), sender="lee@elsewhere.example", name="Lee Ortiz")
    assert bill["vendor"] == "Lee Ortiz"


def test_a_desk_at_the_initials_of_the_printed_name_shows_the_company(settings, store):
    bill = mail(store, settings, paper("Jan de Vries Houtwerken B.V."), sender="facturen@jdv-houtwerken.example", name="JdV Facturen")
    assert bill["vendor"] == "Jan de Vries Houtwerken B.V"
    assert bill["who"] == "from JdV Facturen"


def test_a_desk_at_another_address_keeps_its_name(settings, store):
    bill = mail(store, settings, paper("Jan de Vries Houtwerken B.V."), sender="facturen@xyz-houtwerken.example", name="XYZ Facturen")
    assert bill["vendor"] == "XYZ Facturen"


def test_a_photo_from_a_personal_address_shows_the_printed_name_and_says_to_check(settings, store, monkeypatch):
    monkeypatch.setattr("controller_inbox.extract.extract_document", lambda *a: paper())
    bill = mail(store, settings, "x", sender="lee.ortiz@gmail.com", name="Lee Ortiz", filename="IMG_1.jpg")
    assert bill["vendor"] == "Brookside Pest Control"
    assert "check" in bill["note"].lower()


def test_a_document_from_a_personal_address_keeps_the_senders_name(settings, store):
    bill = mail(store, settings, paper(), sender="lee.ortiz@gmail.com", name="Lee Ortiz")
    assert bill["vendor"] == "Lee Ortiz"


def test_a_photo_whose_scan_lost_bill_to_still_knows_the_addressee(settings, store):
    scan = "Brookside Pest Control\nPOBoX9, Dover, NH 03820\nLarkspur JoineryLLC\nINVOICE\nInvoice No: 5521\nTotal Due: $80.00\nDue: Upon receipt"
    bill = mail(store, settings, scan, sender="lee@larkspurjoinery.example", name="Lee Ortiz")
    assert bill["vendor"] == "Brookside Pest Control"


def test_a_vendor_named_under_a_group_heading_keeps_the_senders_name(settings, store):
    theirs = "Brightway Group\nPO Box 9, Dover, NH 03820\nLarkspur Joinery LLC\nwww.larkspurjoinery.example\nINVOICE\nInvoice No: 5521\nTotal Due: $80.00"
    bill = mail(store, settings, theirs, sender="lee@larkspurjoinery.example", name="Lee Ortiz")
    assert bill["vendor"] != "Brightway Group"


def test_a_title_in_two_languages_beside_the_name_is_still_a_title():
    text = "Jan de Vries Houtwerken B.V. | FACTUUR / INVOICE\nHavenweg 4, 3089 JK Rotterdam\nTotaal te betalen 10,00"
    assert invoices.vendor_name(text, set()).startswith("Jan de Vries Houtwerken")


@pytest.mark.parametrize("greeting", ["Hi", "Hi,", "Hello,", "Hi Tina,", "Good morning,", "Dear Accounts,", "Hi all,"])
def test_a_greeting_is_never_read_as_the_vendor(greeting):
    body = f"{greeting}\n\nTwo invoices are due.\nInvoice 4101: $500.00 due January 8.\nInvoice 4102: $600.00 due January 15.\n\nThanks"
    assert invoices.vendor_name(body, set(), "ar@oakjoinery.example") == ""


@pytest.mark.parametrize("name", ["Hi Tech Electric", "Morning Star Farms", "Hello Print Co", "Dear & Sons Ltd"])
def test_a_company_that_sounds_like_a_greeting_is_still_a_name(name):
    assert invoices._name(name) == name


@pytest.mark.parametrize("greeting", ["Happy Friday,", "Dear Sir or Madam"])
def test_other_ways_a_letter_opens_are_not_the_vendor(greeting):
    assert invoices._name(greeting) == ""
