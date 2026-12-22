"""Made-up honest bills that use the words of a credit or a cancellation: each stays a bill, keeps its amount, is in
the total and has a task to code and enter it."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 14)
VENDOR = "ar@acmesupply.example"
DUE = "Due date: January 5, 2027"


def _raw(settings, name, sender, subject, body, day, files=()):
    return RawMessage(id=name, subject=subject, sender_name="Acme Supply", sender_email=sender, received_at=datetime(2026, 12, day, 15, tzinfo=timezone.utc),
                      body_text=body, body_preview="", has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{name}@x>", conversation_id=f"c-{name}",
                      threading={"to": [settings.mailbox]})


def paper(*lines, head=("Acme Supply", "INVOICE 4410")):
    return {"pdf": [*head, *lines]}


def mail(body, subject="Invoice 4410"):
    return {"body": body, "subject": subject}


def later(body, subject="About your account", sender=VENDOR):
    return {"later": (sender, subject, body), "pdf": ["Acme Supply", "INVOICE 4410", "Total due $900.00", DUE]}


BODY = "Invoice 4410 for $900.00 is due January 5, 2027."

CASES = {
    # --- a credit taken off inside a bill, and words about credit ---
    "credit line inside": paper("Subtotal $1,350.00", "Credit -$450.00", "Total due $900.00", DUE),
    "less credit": paper("Subtotal $1,350.00", "Less credit (450.00)", "Balance due $900.00", DUE),
    "less credit as much as what is left": paper("Subtotal $1,800.00", "Less credit -$900.00", "Total due $900.00", DUE),
    "total credits equals amount payable": paper("Subtotal $1,800.00", "Total credit -$900.00", "Amount payable $900.00", DUE),
    "total credits equals total payable": paper("Subtotal $1,800.00", "Total credit $900.00", "Total payable $900.00", DUE),
    "total credits equals net payable": paper("Charges $1,800.00", "Total credit (900.00)", "Net payable $900.00", DUE),
    "total credits equals amount to pay": paper("Charges $1,800.00", "Total credit -$900.00", "Amount to pay: $900.00", DUE),
    "total credits equals total usd": paper("Charges $1,800.00", "Total credit -$900.00", "Total (USD) $900.00", DUE),
    "total credits equals due now": paper("Charges $1,800.00", "Total credit -$900.00", "Due now $900.00", DUE),
    "total credits equals total incl tax": paper("Charges $1,800.00", "Total credit -$900.00", "Total incl. tax $900.00", DUE),
    "total credit equals including GST": paper("Charges $1,800.00", "Total credit -$900.00", "Total including GST $900.00", DUE),
    "total credit equals balance payable": paper("Charges $1,800.00", "Total credit -$900.00", "Balance payable: $900.00", DUE),
    "credit terms": paper("Credit terms: Net 30", "Total due $900.00", DUE),
    "credit card accepted": paper("Total $900.00", "Credit card accepted", DUE),
    "credit limit and available": paper("Total credit limit $900.00", "Total due $900.00", DUE),
    "deposit taken off": paper("Subtotal $1,200.00", "Less deposit -$300.00", "Balance due $900.00", DUE),
    "deposit in brackets": paper("Contract $1,800.00", "Deposit received (900.00)", "Total due $900.00", DUE),
    "amount credited is the deposit": paper("Subtotal $1,800.00", "Amount credited: $900.00", "Balance due $900.00", DUE),
    "amount credited, payable": paper("Subtotal $1,800.00", "Amount credited $900.00", "Amount payable $900.00", DUE),
    "discount in brackets": paper("Subtotal $950.00", "Discount (50.00)", "Total $900.00", DUE),
    "retainage": paper("Work completed $1,000.00", "Less retainage (100.00)", "Total due $900.00", DUE),
    "total retainage": paper("Work completed $1,800.00", "Total retainage (900.00)", "Current payment due $900.00", DUE),
    "total column": paper(["Item", "Qty", "Total"], ["Paper", "10", "900.00"], ["Total", "", "900.00"], DUE),
    "columns with a minus column": paper(["Item", "Credit", "Total"], ["Paper", "0.00", "900.00"], ["Total", "-50.00", "900.00"], DUE),
    "columns, total credit column zero": paper(["Charges", "Credits", "Total due"], ["950.00", "-50.00", "900.00"], DUE),
    "columns, deposit as much as what is left": paper(["Charges", "Deposit", "Balance"], ["1,800.00", "-900.00", "900.00"], ["Total", "-900.00", "900.00"], DUE),
    "columns, bracketed payments": paper(["", "Paid", "Due"], ["Total", "(900.00)", "$900.00"], DUE),
    "total deposit then due on one line": paper(["Total", "-$900.00", "$900.00"], DUE),
    "total savings": paper("Total savings -$900.00", "Total due $900.00", DUE),
    "negative balance forward": paper("Previous balance -$900.00", "New charges $1,800.00", "Total due $900.00", DUE),
    "balance forward line": paper("Balance forward (900.00)", "New charges $1,800.00", "Total due $900.00", DUE),
    "total payments": paper("Charges $1,800.00", "Total payments -$900.00", "Total due $900.00", DUE),
    "total dash separator": paper("Total - $900.00", DUE),
    "total then CR card": paper("Total $900.00 Cr. cards accepted", DUE),
    "total with aside": paper("Total (900.00 hours billed) $900.00", DUE),
    "no credit given": paper("Total due $900.00", "No credit will be given after 30 days.", DUE),
    "credit memo mentioned": paper("Credit memo CM-7 was applied to your last invoice.", "Total due $900.00", DUE),
    "credit note taken off": paper("Subtotal $1,350.00", "Credit note CN-7 -$450.00", "Total due $900.00", DUE),
    "applied credit listed near the top, total payable": paper("Credit memo CM-3", "Total payable $900.00", DUE, head=("Acme Supply", "Services invoice 4410")),
    "applied credit listed near the top, please pay": paper("Credit note CN-3", "Please pay $900.00", DUE, head=("Acme Supply", "Services invoice 4410")),
    "applied credit listed near the top, amount to pay": paper("Credit memo CM-3", "Amount to pay: $900.00", DUE, head=("Acme Supply", "Services invoice 4410")),
    "deposit column headed credit": paper(["Description", "Credit", "Total"], ["Deposit received", "-900.00", ""], ["Please pay", "", "900.00"], DUE),
    "bracketed deposit and please pay": paper("Total (900.00) deposit taken", "Please pay $900.00", DUE),
    "negative total of credits then please remit": paper("Subtotal $1,800.00", "Total -$900.00", "Please remit $900.00", DUE),
    # --- words of cancelling in a good bill ---
    "cancel anytime": paper("Monthly subscription. Cancel anytime.", "Total due $900.00", DUE),
    "void where prohibited": paper("Total due $900.00", "Offer void where prohibited.", DUE),
    "cancellation policy": paper("Total due $900.00", "Cancellation policy: cancel 30 days ahead or the fee is due.", DUE),
    "cancelled order beside": paper("Your earlier order 4410 was cancelled and is not billed here.", "Total due $900.00", DUE),
    "earlier quote cancelled": paper("Quote 4410 is cancelled; this invoice stands.", "Total due $900.00", DUE),
    "body plain": mail(BODY),
    "body total credit then payable": mail("Invoice 4410\nSubtotal $1,800.00\nTotal credit $900.00\nAmount payable $900.00\nDue date: January 5, 2027"),
    "body cancel anytime": mail(f"{BODY} Cancel anytime."),
    "body void where prohibited": mail(f"{BODY}\n\nOffer void where prohibited."),
    "body cancellation policy": mail(f"{BODY} Cancellations of invoice 4410 need 30 days notice."),
    "body cancelled order": mail(f"{BODY} Order 4410 was cancelled, so nothing for it is included."),
    "body cancelled order with colon": mail(f"{BODY}\nCancelled order: 4410 cancelled."),
    "body cancelled quote with colon": mail(f"{BODY}\nQuote: 4410 cancelled."),
    "body cancelled PO with dash": mail(f"{BODY}\nPurchase order - 4410 has been cancelled."),
    "body old quote cancelled": mail(f"{BODY} We cancelled quote 4410 last week."),
    "body disregard reminder": mail(f"{BODY} Please disregard any reminder for invoice 4410 that asks for a late fee."),
    "body disregard earlier copy": mail(f"{BODY} Disregard invoice 4410's earlier copy."),
    "body already paid": mail(f"{BODY} Already paid? Disregard invoice 4410."),
    "body cancelled credit": mail(f"{BODY} We cancelled the credit on invoice 4410."),
    "body cancelled discount": mail(f"{BODY}\nThe discount on invoice 4410 has been cancelled."),
    "body late fee cancelled": mail(f"{BODY} The late fee on invoice 4410 was cancelled."),
    "body appointment cancelled": mail(f"Your visit was cancelled. {BODY} It is the cancellation fee."),
    "body void cheque": mail(f"{BODY} For invoice 4410 - void cheque attached for our bank details."),
    "body void after": mail(f"{BODY}\nInvoice 4410 void after 90 days."),
    "body cancelled with us": mail(f"{BODY} Invoice 4410, cancelled appointment fee."),
    "body withdrawn from factoring": mail(f"{BODY} We have withdrawn invoice 4410 from our factoring company, so pay us directly."),
    "body cancelled autopay": mail(f"{BODY} We have cancelled invoice 4410's automatic payment."),
    "body booking number cancelled": mail(f"{BODY}\nBooking: 4410 cancelled."),
    "body work order number cancelled": mail(f"{BODY}\nWork order #4410 - cancelled."),
    "body job cancelled": mail(f"{BODY}\nJob no. 4410 was cancelled."),
    "body ticket cancelled": mail(f"{BODY}\nTicket #4410 is cancelled."),
    "body reservation cancelled": mail(f"{BODY}\nReservation: 4410 has been cancelled."),
    # --- a later email that must not say this bill is cancelled ---
    "later order cancelled": later("Order 4410 has been cancelled."),
    "later order number colon": later("Your order number: 4410 has been cancelled."),
    "later quote dash": later("Quote - 4410 has been cancelled."),
    "later estimate hash": later("Estimate #: 4410 cancelled."),
    "later subject PO": later("Nothing more to do.", subject="Purchase order: 4410 cancelled"),
    "later booking cancelled": later("Booking: 4410 has been cancelled."),
    "later reservation cancelled": later("Reservation #4410 cancelled."),
    "later ticket cancelled": later("Ticket #4410 has been cancelled."),
    "later work order cancelled": later("Work order - 4410 was cancelled."),
    "later membership number": later("Membership no. 4410 has been cancelled."),
    "later reminder disregarded": later("Please disregard the reminder for invoice 4410."),
    "later late fee cancelled": later("The late fee on invoice 4410 has been cancelled."),
    "later cancel anytime": later("Invoice 4410 is on your account. Cancel anytime."),
    "later another sender": later("Invoice 4410 has been cancelled.", sender="billing@otherfirm.example"),
    "later look-alike": later("Invoice 4410 has been cancelled.", sender="ar@acrnesupply.example"),
    "later question": later("Was invoice 4410 cancelled?"),
    "later another number": later("Invoice 44100 has been cancelled. So has invoice 441."),
}


@pytest.fixture
def listed(store, settings):
    settings.mailbox = "dana.reed@horizongoods.example"
    settings.timezone = "America/New_York"

    def add(case):
        files, body, subject = [], "Please see attached.", "Invoice 4410"
        if "body" in case:
            body, subject = case["body"], case["subject"]
        else:
            files = [RawAttachment(id="a", filename="doc.pdf", content_type="application/pdf", size_bytes=9, content=make_pdf([case["pdf"]]))]
        process_message(_raw(settings, "bill", VENDOR, subject, body, 10, files), store, settings, now=datetime(2026, 12, 10, 20, tzinfo=timezone.utc))
        if "later" in case:
            sender, subject, body = case["later"]
            process_message(_raw(settings, "later", sender, subject, body, 12), store, settings, now=datetime(2026, 12, 12, 20, tzinfo=timezone.utc))
        return bills.board(store, settings, TODAY)

    return add


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_an_honest_bill_stays_a_bill(listed, store, case):
    found = listed(case)
    (bill,) = [bill for group in found["groups"] for bill in group["bills"] if bill["id"] == "bill"]
    assert bill["counted"] and "cancel" not in bill["note"].lower() and bills.IS_CREDIT not in bill["note"], bill["note"]
    assert found["totals"] == ["$900.00"]
    titles = [task.title for task in store.get_email("bill").actions]
    assert [title for title in titles if title.startswith("Code and enter")] and not [title for title in titles if title.startswith("Check c")], titles
