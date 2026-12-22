"""Word, PowerPoint and rich text files, zips and mail in mail, and the figures in attached documents that are not money
owed. All names and figures are made up."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox.extract import extract_fields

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
