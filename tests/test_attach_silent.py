"""A total or a due day that the paper, or its email, gives two readings of is said in the bill's note; an ordinary
bill, whose figures and days go together, gets no note. All made up."""

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
TODAY = date(2026, 12, 22)

HEAD = "Brookside Pest Control\nPO Box 9, Dover, NH 03820\nBill To: Larkspur Joinery LLC\nINVOICE\nInvoice No: 5521\nInvoice Date: 12/01/2026\n"
DUE = HEAD + "Due date: 12/31/2026\n"


def bill(store, settings, paper, body="Please find attached invoice 5521. Thanks."):
    files = [RawAttachment(id="a", filename="invoice.txt", content_type="text/plain", size_bytes=len(paper), content=paper.encode())]
    raw = RawMessage(id="s-1", subject="Invoice", sender_name="Brookside Pest Control", sender_email="ar@brooksidepest.example",
                     received_at=NOW - timedelta(days=1), body_text=body, body_preview="", has_attachments=True, attachments=files, internet_message_id="<s-1>")
    process_message(raw, store, settings, now=NOW)
    (one,) = [one for group in bills.board(store, settings, TODAY)["groups"] for one in group["bills"]]
    return one


TWO_READINGS = {
    "a total and a summary box": (DUE + "Total Due: $1,250.00\nSummary\nAmount Due: $1,520.00", "two totals, 1,250.00 and 1,520.00"),
    "words and figures": (DUE + "Total Due: $1,250.00\nAmount in words: One thousand five hundred twenty dollars only", "sum in words is 1,520.00"),
    "a subtotal that does not reach the total": (DUE + "Subtotal: $700.00\nTotal Due: $900.00", "subtotal is 700.00"),
    "lines that do not add up": (DUE + "Description | Qty | Price | Amount\nSpraying | 1 | $400.00 | $400.00\nTraps | 1 | $300.00 | $300.00\nTotal Due: $900.00", "lines add up to 700.00"),
    "a revised total": (DUE + "Total Due: $1,250.00\nRevised total: $1,100.00", "changed total, 1,100.00"),
    "a late total whose day has gone": (HEAD + "Due date: 12/15/2026\nAmount Due: $1,250.00\nAmount Due After 12/15/2026: $1,300.00", "1,300.00 after Dec 15"),
    "two due days": (DUE + "Total Due: $1,250.00\nPayment due by 01/20/2027", "two due days"),
    "terms that give another day": (HEAD + "Terms: Net 30\nDue date: 01/15/2027\nTotal Due: $1,250.00", "Its terms (Net 30 from Dec 1)"),
    "a day that reads two ways": (HEAD.replace("12/01/2026", "2026-12-01") + "Due date: 05/01/2027\nTotal Due: $80.00", "could also be Jan 5, 2027"),
}


@pytest.mark.parametrize("paper, said", TWO_READINGS.values(), ids=TWO_READINGS)
def test_a_paper_with_two_readings_says_so(store, settings, paper, said):
    assert said in bill(store, settings, paper)["note"]


@pytest.mark.parametrize("body, said", [
    ("Please find attached invoice 5521 for $1,520.00.", "The email says 1,520.00"),
    ("Attached is invoice 5521. Please pay by January 20, 2027.", "The email says it is due Jan 20, 2027"),
])
def test_an_email_that_says_otherwise_than_its_file_is_said(store, settings, body, said):
    assert said in bill(store, settings, DUE + "Total Due: $1,250.00", body)["note"]


ORDINARY = {
    "tax": DUE + "Subtotal: $700.00\nSales Tax: $56.00\nTotal Due: $756.00",
    "tax as a rate": DUE + "Subtotal | $700.00\nVAT 20%\nTotal Due | $840.00",
    "lines, shipping and tax": DUE + "Description | Amount\nWidgets | $400.00\nGadgets | $300.00\nSubtotal | $700.00\nShipping | $25.00\nTax | $56.00\nTotal Due | $781.00",
    "lines that add up": DUE + "Description | Qty | Price | Amount\nSpraying | 2 | $200.00 | $400.00\nTraps | 1 | $300.00 | $300.00\nTotal Due: $700.00",
    "a discount": DUE + "Subtotal: $700.00\nDiscount: -$70.00\nTotal Due: $630.00",
    "a discount for paying early": DUE + "Total Due: $700.00\nTerms: 2% 10 Net 30\nAmount due if paid by 12/11/2026: $686.00",
    "a deposit": DUE + "Invoice Total: $1,000.00\nDeposit received: $400.00\nBalance Due: $600.00",
    "what is left after a payment of half": DUE + "Total due: $5,000.00\nAmount paid 2,500.00",
    "a balance brought forward": DUE + "Previous balance $270.00\nInvoice Total: $1,250.00\nAmount Due: $1,520.00",
    "instalments": HEAD + "Total Due: $1,200.00\nInstalment 1 due 12/31/2026: $400.00\nInstalment 2 due 01/31/2027: $400.00\nInstalment 3 due 02/28/2027: $400.00\nAmount Due: $400.00",
    "retainage": DUE + "Invoice Total: $1,000.00\nRetainage 10%: $100.00\nAmount Due: $900.00",
    "a late fee in words": DUE + "Total Due: $1,250.00\nA fee of five dollars applies after 30 days.",
    "a late total whose day is to come": DUE + "Amount Due: $1,250.00\nAmount Due After 12/31/2026: $1,300.00",
    "a sum in words that agrees": DUE + "Total Due: $1,250.50\nAmount in words: One thousand two hundred and fifty dollars and 50/100",
    "terms that agree": HEAD + "Terms: Net 30\nDue date: 12/31/2026\nTotal Due: $80.00",
    "terms moved off a holiday": HEAD + "Terms: Net 30\nDue date: 01/04/2027\nTotal Due: $80.00",
}


@pytest.mark.parametrize("paper", ORDINARY.values(), ids=ORDINARY)
def test_an_ordinary_bill_gets_no_note(store, settings, paper):
    assert bill(store, settings, paper)["note"] == ""


def test_an_email_that_agrees_or_speaks_of_another_invoice_gets_no_note(store, settings):
    body = "Attached invoice 5521 for $1,250.00, please pay by December 31, 2026. Your previous invoice 5500 for $300.00 was paid."
    assert bill(store, settings, DUE + "Total Due: $1,250.00", body)["note"] == ""
