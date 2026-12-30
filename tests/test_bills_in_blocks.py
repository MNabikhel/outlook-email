"""Several invoices written out under each other in one email or on one page are a bill each, with its own sum and day. Where
they can't be listed one by one the page says there are several, and what is no bill of its own never becomes one."""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills_in_blocks, mail_words, teach
from controller_inbox.bills import board
from controller_inbox.models import DocumentType
from controller_inbox.web import create_app
from test_plain_bills import SENT, US, drop, eml, rows

SENT_ON = date(2026, 9, 22)
FIRST = "Invoice 3301\nAmount due: $4,480.00\nDue date: 09/30/2026\n"
SECOND = "Invoice 3309\nAmount due: $2,275.00\nDue date: 10/15/2026\n"
BOTH = [("3301", 4480.0, "2026-09-30"), ("3309", 2275.0, "2026-10-15")]


@pytest.fixture
def us(settings):
    settings.mailbox = US
    return settings


def listed(store, settings):
    return sorted((bill["invoice"], bill["amount"], bill["due"]) for bill in rows(store, settings))


def in_a_file(text):
    return eml("Attached", "Hi Pat, please see attached.\n\nLou", files=[("invoices.pdf", f"Varga Trades LLC\n12 Elm St\n\n{text}")])


TWO = {
    "blocks": f"Hi Pat,\n\n{FIRST}\n{SECOND}\nLou",
    "their total after them": f"{FIRST}\n{SECOND}\nTotal due: $6,755.00\n\nThank you for your business.",
    "their total right under": f"{FIRST}\n{SECOND}Total for both: $6,755.00",
    "their total before": f"Please pay $6,755.00 for the two invoices below.\n\n{FIRST}\n{SECOND}",
    "subtotal and total each": "Invoice 3301\nSubtotal: $4,000.00\nTax: $480.00\nTotal: $4,480.00\nDue date: 09/30/2026\n\n"
    "Invoice 3309\nSubtotal: $2,000.00\nTax: $275.00\nTotal: $2,275.00\nDue date: 10/15/2026\n",
    "sentences": "Please find two invoices.\n\nInvoice No. 3301. Total due $4,480.00. Due by 09/30/2026.\nInvoice No. 3309. Total due $2,275.00. Due by 10/15/2026.",
    "a paragraph each": "Invoice 3301 is for the crane. The amount due is $4,480.00, payable by September 30, 2026.\n\n"
    "Invoice 3309 is for the stone. The amount due is $2,275.00, payable by October 15, 2026.\n\nLou",
    "a word on paying": f"{FIRST}\n{SECOND}\nIf you have already paid, please ignore this. We accept credit cards. Payment must be received by the due date.",
}


@pytest.mark.parametrize("name", TWO)
def test_each_invoice_of_an_email_is_a_bill_of_its_own(store, us, name):
    [email] = drop(store, us, eml("Two invoices", TWO[name]))
    assert listed(store, us) == BOTH
    assert board(store, us, today=SENT_ON)["totals"] == ["$6,755.00"]
    assert not any(bill["note"] for bill in rows(store, us))
    assert [task.title for task in email.actions if task.source == "invoice"] == ["Code and enter invoice 3301 ($4,480.00)", "Code and enter invoice 3309 ($2,275.00)"]
    # Read again from what is kept, as after an update: the same two.
    teach.bill_read_again(store, us, email)
    assert listed(store, us) == BOTH


@pytest.mark.parametrize("name", TWO)
def test_and_of_a_file(store, us, name):
    drop(store, us, in_a_file(TWO[name]))
    assert listed(store, us) == BOTH
    assert board(store, us, today=SENT_ON)["totals"] == ["$6,755.00"]


def test_the_pages_of_one_are_no_invoices():
    assert bills_in_blocks.told_apart("Invoice 1 of 2\nTotal $50.00\n\nInvoice 2 of 2\nTotal $60.00", SENT_ON) == []


def test_one_done_leaves_the_other(store, us):
    [email] = drop(store, us, eml("Two invoices", TWO["blocks"]))
    first = next(bill for bill in rows(store, us) if bill["invoice"] == "3301")
    page = TestClient(create_app(us), base_url="http://127.0.0.1", headers={"X-CloseDesk": "1"})
    assert page.post("/api/bills/mark", json={"id": email.id, "bill": first["key"], "mark": "done"}).status_code == 200
    assert listed(store, us) == [BOTH[1]]


def test_the_word_stands_on_the_page(store, us):
    drop(store, us, eml("Invoices", f"One of these is disputed.\n\n{FIRST}\n{SECOND}"))
    said = TestClient(create_app(us), base_url="http://127.0.0.1").get("/bills").text
    assert "This email names more than one invoice (3301, 3309)" in said


def test_two_of_the_same_sum_are_two(store, us):
    drop(store, us, eml("Invoices", "Invoice 3301\nAmount due: $500.00\nDue date: 09/30/2026\n\nInvoice 3309\nAmount due: $500.00\nDue date: 10/15/2026\n"))
    assert listed(store, us) == [("3301", 500.0, "2026-09-30"), ("3309", 500.0, "2026-10-15")]


def test_the_day_said_of_both_is_each_ones(store, us):
    drop(store, us, eml("Invoices", "Invoice 3301\nAmount: $4,480.00\n\nInvoice 3309\nAmount: $2,275.00\n\nBoth are due October 15, 2026."))
    assert listed(store, us) == [("3301", 4480.0, "2026-10-15"), ("3309", 2275.0, "2026-10-15")]


def test_dollars_and_euros_are_not_added_up(store, us):
    [email] = drop(store, us, eml("Invoices", "Invoice 3301\nAmount due: $4,480.00\n\nInvoice 3309\nAmount due: EUR 2,275.00\n"))
    assert [bill["amount_label"] for bill in rows(store, us)] == ["$4,480.00", "€2,275.00"]
    assert email.extracted.primary_amount is None and email.extracted.several == 2


def test_two_in_euros_by_their_code_in_a_sentence(store, us):
    drop(store, us, eml("Invoices", "Invoice 3301 (EUR 4,480.00) is due 9/30 and invoice 3309 (EUR 2,275.00) is due 10/15."))
    assert listed(store, us) == BOTH and board(store, us, today=SENT_ON)["totals"] == ["€6,755.00"]


def test_two_german_ones(store, us):
    drop(store, us, eml("Rechnungen", "Guten Tag,\n\nRechnung Nr. 4711\nRechnungsbetrag: 1.234,00 EUR\nFällig am 09.10.2026\n\nRechnung Nr. 4712\nRechnungsbetrag: 500,00 EUR\nFällig am 16.10.2026\n"))
    assert listed(store, us) == [("4711", 1234.0, "2026-10-09"), ("4712", 500.0, "2026-10-16")]


def test_a_number_that_starts_with_inv_keeps_it(store, us):
    drop(store, us, eml("Invoices", "INV-3301 Amount due $4,480.00 due 09/30/2026\nINV-3309 Amount due $2,275.00 due 10/15/2026"))
    assert [bill["invoice"] for bill in rows(store, us)] == ["INV-3301", "INV-3309"]


# --- What isn't a bill of its own ------------------------------------------------------------------------------------------

NOT_TWO = {
    "one is paid": ("Invoice 3301\nAmount: $4,480.00\nStatus: Paid\n\n" + SECOND, "3309", 2275.0),
    "earlier ones quoted": (SECOND + "\nEarlier invoices:\nInvoice 3290 $500.00\nInvoice 3295 $300.00\n", "3309", 2275.0),
    "a reminder that names an earlier one": (SECOND + "\nFor reference, previous invoices:\nInvoice 3290\nTotal: $500.00\n", "3309", 2275.0),
    "it replaces the other": ("Invoice 3309\nAmount due: $2,275.00\nThis replaces:\nInvoice 3301\nAmount: $4,480.00", "3309", 2275.0),
    "the last is all of them": ("Invoice 3301\nTotal: $4,480.00\n\nInvoice 3309\nTotal: $2,275.00\n\nInvoice 3310\nTotal: $6,755.00", "3310", 6755.0),
}


@pytest.mark.parametrize("name", NOT_TWO)
@pytest.mark.parametrize("bring", [lambda text: eml("Invoice 3309", text), in_a_file], ids=["email", "file"])
def test_one_row_with_its_own_number_and_a_word_that_there_are_more(store, us, name, bring):
    text, number, amount = NOT_TWO[name]
    drop(store, us, bring(text))
    [bill] = rows(store, us)
    assert (bill["invoice"], bill["amount"]) == (number, amount)
    assert "names more than one invoice" in bill["note"]


@pytest.mark.parametrize("intro", ["Please pay $5,000.00 now.", "One of these is disputed."])
def test_when_it_cant_be_told_the_page_says_there_are_several(store, us, intro):
    drop(store, us, eml("Invoices", f"{intro}\n\n{FIRST}\n{SECOND}"))
    [bill] = rows(store, us)
    assert "This email names more than one invoice (3301, 3309)" in bill["note"]


def test_a_sum_before_each_number_is_never_given_to_the_other(store, us):
    drop(store, us, eml("Invoices", "Amount due: $4,480.00\nInvoice: 3301\n\nAmount due: $2,275.00\nInvoice: 3309\n\nTotal: $6,755.00"))
    [bill] = rows(store, us)
    assert (bill["invoice"], bill["amount"]) == ("3301", 4480.0) and "more than one invoice" in bill["note"]


@pytest.mark.parametrize(
    "subject, body",
    [
        ("Invoice 3309", "Invoice 3309\nSubtotal: $2,000.00\nTax: $275.00\nTotal: $2,275.00\nDue date: 10/15/2026"),
        ("Invoice 3309", SECOND + "\nStone, 20 tons\n\nInvoice 3309 total: $2,275.00"),
        ("Re: invoice 3309", SECOND + "\nOn Mon, Sep 1, 2026 at 9:00 AM Lou Varga <lou@vargatrades.example> wrote:\n> Invoice 3301\n> Amount due: $4,480.00\n> Due date: 09/30/2026\n"),
        ("RE: invoice 3309", SECOND + f"\nFrom: Lou Varga <lou@vargatrades.example>\nSent: Tuesday, September 1, 2026 9:00 AM\nTo: Pat <{US}>\nSubject: Invoice 3301\n\n{FIRST}"),
    ],
)
def test_one_invoice_is_one_and_nothing_is_said(store, us, subject, body):
    drop(store, us, eml(subject, body))
    assert listed(store, us) == [("3309", 2275.0, "2026-10-15")] and not rows(store, us)[0]["note"]


@pytest.mark.parametrize(
    "subject, body",
    [
        ("Statement of account", f"Statement of account as of 09/22/2026\n\n{FIRST}\n{SECOND}\nTotal balance: $6,755.00"),
        ("Payment received", "Thank you, we received your payment. These invoices are now paid:\n\nInvoice 3301\nAmount: $4,480.00\n\nInvoice 3309\nAmount: $2,275.00\n"),
    ],
)
def test_a_statement_and_a_list_of_paid_ones_bring_no_bill(store, us, subject, body):
    drop(store, us, eml(subject, body))
    assert rows(store, us) == []


def test_a_reminder_of_two_that_came_before_counts_neither_twice(store, us):
    bills = [eml(f"Invoice {number}", text, n=n, sent=SENT - timedelta(days=10)) for n, (number, text) in enumerate((("3301", FIRST), ("3309", SECOND)), 1)]
    drop(store, us, *bills, eml("Second reminder", f"These two are still open, please pay.\n\n{FIRST}\n{SECOND}", n=9))
    assert board(store, us, today=SENT_ON)["totals"] == ["$6,755.00"]


def test_a_file_that_is_missing_is_said(store, us):
    drop(store, us, eml("Two invoices", f"{FIRST}\n{SECOND}", files=[("invoice_3309.pdf", "Varga Trades LLC\nInvoice 3309\nStone\nTotal: $2,275.00\nDue date: 10/15/2026")]))
    [bill] = rows(store, us)
    assert bill["invoice"] == "3309" and "This email names more than one invoice (3301, 3309)" in bill["note"]


@pytest.mark.parametrize("piece", ["Invoice 3301 $4\n", "invoice ", "INV-12 ", "  \n", "1) bill ", "Invoice 3301\nTotal $4.00\n\nInvoice 3302\nTotal $5.00\n\n"])
def test_long_text_takes_no_time(piece):
    start = time.process_time()
    text = piece * (200_000 // len(piece))
    bills_in_blocks.told_apart(text, SENT_ON)
    bills_in_blocks.EARLIER.search(text)
    mail_words.SUM_TO_PAY.search(text)
    assert time.process_time() - start < 3


# --- The sum by its other names --------------------------------------------------------------------------------------------

NAMED = {
    "Pay this amount: $418.20": 418.2,
    "Hello,\n\nPay this amount $418.20\n\nVarga Trades": 418.2,
    "Payee: Varga Trades\nPay this amount: $418.20": 418.2,
    "Total to pay: $418.20": 418.2,
    "Amount to pay: $418.20": 418.2,
    "Rechnungsbetrag EUR 1.234,00": 1234.0,
    "Guten Tag,\n\nRechnungsbetrag: 1.234,00 €\n\nMit freundlichen Grüßen": 1234.0,
    "Zu zahlender Betrag: 1.234,00 EUR": 1234.0,
    "Montant à payer : 1 234,00 €": 1234.0,
    "Importe a pagar: 1.234,00 EUR": 1234.0,
}


@pytest.mark.parametrize("body", NAMED)
def test_a_sum_to_pay_by_another_name_is_a_bill(store, us, body):
    [email] = drop(store, us, eml("September", body))
    assert email.category == DocumentType.AP_INVOICE
    assert [bill["amount"] for bill in rows(store, us)] == [NAMED[body]]


@pytest.mark.parametrize("body", NAMED)
def test_and_on_a_file(store, us, body):
    drop(store, us, eml("September", "Hi Pat, please see attached.\n\nLou", files=[("september.pdf", f"Varga Trades LLC\n12 Elm St\n\n{body}")]))
    assert [bill["amount"] for bill in rows(store, us)] == [NAMED[body]]


@pytest.mark.parametrize(
    "body",
    [
        "Pay this amount: $0.00",
        "What does it mean when the form says pay this amount: $418.20?",
        "Rechnungsbetrag EUR 1.234,00\nBezahlt am 01.09.2026. Vielen Dank.",
        "Rechnungsbetrag EUR 1.234,00\nDer Betrag wird von Ihrem Konto abgebucht.",
        "Quittung\nZu zahlen 12,00 EUR\nBar 20,00 EUR",
        "Lohnabrechnung\nBrutto 3.000,00 EUR\nZahlbetrag 2.300,00 EUR",
        "Montant à payer : 1 200,00 €\nPayé le 3 septembre par carte.",
        "Angebot Nr. 88\nGesamtbetrag 1.234,00 EUR",
    ],
)
def test_one_that_is_paid_or_none_is_no_bill(store, us, body):
    drop(store, us, eml("September", body))
    assert rows(store, us) == []
