"""Honest bills that were given a note about two readings, and need none. All made up."""

import pytest
from test_attach_silent import DUE, HEAD, NOW, TODAY, bill

from controller_inbox import bills
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

LINES = "Subtotal: $700.00\n"
HONEST = {
    "a discount said after the day": DUE + "Total Due: $900.00\nPay by 12/28/2026 and take a 2% discount",
    "a saving said after the day": DUE + "Total Due: $900.00\nPay by 12/28/2026 and save $18.00",
    "an early payment discount": DUE + "Total Due: $900.00\nPay by 12/28/2026 to receive a 2% early payment discount.",
    "a late fee after a day": DUE + "Total Due: $900.00\nPayments received after December 15, 2026 incur a late fee of $25.00",
    "words with cents": DUE + "Total Due: $1,500.50\nOne thousand five hundred dollars and fifty cents only",
    "amount in words with cents": DUE + "Total Due: $1,500.50\nAmount in words: One thousand five hundred dollars and fifty cents only",
    "a charge said in words": DUE + "Total Due: $900.00\nReturned cheques are charged at twenty five dollars only",
    "four lines under a subtotal": DUE + LINES + "Freight: $25.00\nFuel: $11.00\nEnvironmental fee: $7.00\nSales Tax: $56.00\nTotal Due: $799.00",
    "a discount and taxes under a subtotal": DUE + LINES + "Discount: -$70.00\nFreight: $25.00\nGST: $33.00\nPST: $46.00\nTotal Due: $734.00",
}


@pytest.mark.parametrize("paper", HONEST.values(), ids=HONEST)
def test_an_honest_bill_gets_no_note(store, settings, paper):
    assert bill(store, settings, paper)["note"] == ""


def test_another_open_invoice_in_the_email_is_not_this_bills_total(store, settings):
    body = "Please find attached invoice 5521. Also, invoice HS-0900 for $412.00 is still open."
    assert bill(store, settings, DUE + "Total Due: $900.00", body)["note"] == ""


@pytest.mark.parametrize("sums", ["invoice DF-201 for $300.00 and invoice DF-202 for $450.00", "our two invoices, total due $750.00"])
def test_an_email_with_two_invoice_files_says_no_note_on_either(store, settings, sums):
    files = []
    for n, (number, sum_) in enumerate((("DF-201", "300.00"), ("DF-202", "450.00"))):
        paper = HEAD.replace("5521", number) + f"Due date: 12/31/2026\nTotal Due: ${sum_}"
        files.append(RawAttachment(id=str(n), filename=f"invoice_{number}.txt", content_type="text/plain", size_bytes=len(paper), content=paper.encode()))
    raw = RawMessage(id="s-2", subject="Invoices", sender_name="Brookside Pest Control", sender_email="ar@brooksidepest.example",
                     received_at=NOW, body_text=f"Attached: {sums}.", body_preview="", has_attachments=True, attachments=files, internet_message_id="<s-2>")
    process_message(raw, store, settings, now=NOW)
    found = [one for group in bills.board(store, settings, TODAY)["groups"] for one in group["bills"]]
    assert len(found) == 2 and [one["note"] for one in found] == ["", ""]
