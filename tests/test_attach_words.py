"""Word, PowerPoint and rich text files, zips and mail in mail, and the figures in attached documents that are not money
owed. All names and figures are made up."""

from __future__ import annotations

import os
import time
from datetime import date, datetime, timezone

import pytest

from controller_inbox.extract import extract_fields
from controller_inbox.folder_mail import ingest_folder
from msgfactory import write_msg

SENT = date(2026, 9, 15)

CERTIFICATE = """CERTIFICATE OF LIABILITY INSURANCE   DATE (MM/DD/YYYY) 09/15/2026
PRODUCER: Harbor Insurance Agency
INSURED: Bluestone Electric LLC
COMMERCIAL GENERAL LIABILITY | POLICY NUMBER: GL-4478812
EACH OCCURRENCE | $1,000,000
GENERAL AGGREGATE | $2,000,000
DISEASE - POLICY LIMIT | $500,000
CERTIFICATE HOLDER: Taz Construction"""


@pytest.mark.parametrize("text", [
    CERTIFICATE,
    "CERTIFICATE OF INSURANCE\nCoverage | Policy | Limit\nGeneral Liability | GL-1 | $1,000,000\nUmbrella | UM-1 | $5,000,000",
    "ACORD CERTIFICATE OF LIABILITY INSURANCE\nDAMAGE TO RENTED PREMISES (Ea occurrence) | $100,000\nMED EXP (Any one person) | $5,000",
    "DAMAGE TO RENTED PREMISES (Ea occurrence) $100,000\nCOMBINED SINGLE LIMIT (Ea accident) $1,000,000",
    "Please note our cover is $1,000,000 each occurrence.",
    "Credit Application\nRequested credit limit: $50,000",
])
def test_cover_and_limits_are_no_amount(text):
    fields = extract_fields(text, as_of=SENT)
    assert fields.amounts == []
    assert fields.primary_amount is None


def test_an_insurers_bill_still_shows_its_premium():
    text = ("Harbor Insurance Agency\nINVOICE\nInvoice No: HI-2231\nEach occurrence limit $1,000,000\n"
            "General aggregate | $2,000,000\nDeductible: $2,500\nPremium due: $4,200.00\nDue date: 10/15/2026")
    fields = extract_fields(text, as_of=SENT)
    assert (fields.amounts, fields.primary_amount, fields.due_dates) == ([4200.0], 4200.0, ["2026-10-15"])


@pytest.mark.parametrize("text, amount", [
    ("Please send your certificate of insurance with the invoice.\nTotal: $5,000.00", 5000.0),
    ("Certificate of insurance\nInvoice 88\nCertificate fee $75.00", 75.0),
    ("Invoice 12\nDeductible recovery for claim 7 | $2,500.00\nTotal | $2,500.00", 2500.0),
    ("Your credit line payment is $450.00, due 10/01/2026.", 450.0),
    ("Policy limit increase endorsement: $350.00", 350.0),
    ("Thank you for your tax deductible gift of $100.00", 100.0),
    ("Invoice 4\nCredit limit increase fee: $25.00\nTotal $25.00", 25.0),
])
def test_bills_that_name_cover_keep_their_sum(text, amount):
    assert extract_fields(text, as_of=SENT).primary_amount == amount


W9 = b"Form W-9\nRequest for Taxpayer Identification Number and Certification\nName: Northwind Electrical Supply"
BILL = b"Northwind Electrical Supply\nINVOICE\nInvoice No: NW-7001\nInvoice Date: 09/01/2026\nTerms: Net 30\nTotal Due: $1,500.00"


@pytest.mark.parametrize("files, kind", [
    ([("inv.txt", BILL), ("w9.txt", W9)], "ap_invoice"),
    ([("w9.txt", W9)], "tax_document"),
    ([("inv.txt", BILL), ("notice.txt", b"Internal Revenue Service\nForm 1099-NEC\nTax year 2025")], "tax_document"),
])
def test_a_w9_sent_with_a_bill_leaves_it_a_bill(store, settings, files, kind):
    write_msg(settings.inbox_incoming / "bill.msg", "Invoice NW-7001", "Attached.", sender_name="Northwind",
              sender_email="ar@northwind.com", attachments=[(name, data, "text/plain") for name, data in files])
    old = time.time() - 60
    os.utime(settings.inbox_incoming / "bill.msg", (old, old))
    [record] = ingest_folder(store, settings, now=datetime(2026, 9, 28, 16, tzinfo=timezone.utc))
    assert record.category.value == kind
