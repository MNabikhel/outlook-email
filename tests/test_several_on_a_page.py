"""One page of a PDF that holds several invoices which can't be told apart: the bill says so, and no total is guessed."""

from __future__ import annotations

from datetime import date, datetime, timezone
from email.message import EmailMessage

import pytest

from controller_inbox import bills, invoices, teach
from controller_inbox.config import Settings
from controller_inbox.documents import extract_document
from controller_inbox.extract import extract_fields
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.store import Store
from pdffactory import Text, build_pdf

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)


def _put(settings: Settings, name: str, subject: str, body: str, *, sender: str = "Harbor Steel <ar@harborsteel.example>", to: str = "Dana <dana@ridgeline.example>", files: tuple = ()) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Date"] = "Mon, 21 Dec 2026 09:00:00 +0000"
    message["Message-ID"] = f"<{name}@odd.example>"
    message.set_content(body)
    for filename, (kind, sub), data in files:
        message.add_attachment(data, maintype=kind, subtype=sub, filename=filename)
    settings.ensure_data_dir()
    (settings.inbox_incoming / f"{name}.eml").write_bytes(bytes(message))


def _shown(store: Store, settings: Settings) -> list[dict]:
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]


THREE = [("HS-7701", "$1,250.00", "12/28/2026"), ("HS-7702", "$830.40", "12/30/2026"), ("HS-7703", "$2,415.75", "01/05/2027")]
PROSE = [
    "Thank you for your business. Payment by check or bank transfer to", "the account on file. Late payments may be charged interest on the",
    "balance. Please write the invoice number on your check so we can", "apply it to the right account, and call us with any question."]


def _beside() -> bytes:
    """Three invoices next to each other on one page."""
    return build_pdf([[
        Text(40 + n * 190, 740 - k * 16, line, size=9) for n, (number, total, due) in enumerate(THREE)
        for k, line in enumerate(["Harbor Steel Supply", f"Invoice number: {number}", "Invoice date: 12/01/2026", f"Due date: {due}", f"Total due: {total}"])]])


def _slips(mark: str = ":") -> bytes:
    """Three slips under each other, each with a paragraph on the left and its facts on the right."""
    items = []
    for n, (number, total, due) in enumerate(THREE):
        top = 745 - n * 235
        items += [Text(50, top, "Harbor Steel Supply", size=12, bold=True), *(Text(50, top - 20 - k * 12, line, size=8) for k, line in enumerate(PROSE))]
        items += [Text(380, top - k * 13, f"{label}{mark} {value}", size=9) for k, (label, value) in enumerate([("Invoice number", number), ("Invoice date", "12/01/2026"), ("Due date", due), ("Total due", total)])]
    return build_pdf([items])


@pytest.mark.parametrize("pdf", [_slips(), _slips("")], ids=["slips", "slips without colons"])
def test_slips_that_have_their_facts_on_a_line_each_are_a_bill_each(store: Store, settings: Settings, pdf: bytes):
    """The PDF reader gives each slip's number, day and total on one line of its own (bills_in_blocks.py)."""
    _put(settings, "three", "Invoices attached", "Please see the attached.", files=(("invoices.pdf", ("application", "pdf"), pdf),))
    ingest_folder(store, settings, now=NOW)
    assert {(bill["invoice"], bill["amount"], bill["due"]) for bill in _shown(store, settings)} == {
        ("HS-7701", 1250.0, "2026-12-28"), ("HS-7702", 830.4, "2026-12-30"), ("HS-7703", 2415.75, "2027-01-05")}


def test_a_page_of_three_invoices_that_cannot_be_told_apart_says_so(store: Store, settings: Settings):
    _put(settings, "three", "Invoices attached", "Please see the attached.", files=(("invoices.pdf", ("application", "pdf"), _beside()),))
    [email] = ingest_folder(store, settings, now=NOW)
    [bill] = _shown(store, settings)
    said = "This file seems to hold 3 invoices (HS-7701, HS-7702 and HS-7703): open it to enter each"
    assert bill["amount"] is None and said in bill["note"], "one of their totals would be a guess"
    assert said in next(task.detail for task in email.actions if task.source == "invoice")
    assert email.extracted.payable is None


def test_two_columns_of_labels_and_figures_say_so_too():
    """The slips as the PDF reader gives them with their facts in a column: a [facts] block for each."""
    items = []
    for n, (number, total, due) in enumerate(THREE):
        top = 745 - n * 235
        items += [Text(50, top, "Harbor Steel Supply", size=12, bold=True), *(Text(50, top - 20 - k * 12, line, size=8) for k, line in enumerate(PROSE))]
        for k, (label, value) in enumerate([("Invoice #", number), ("Invoice date", "12/01/2026"), ("Due date", due), ("Amount due", total)]):
            items += [Text(380, top - k * 13, label, size=9), Text(480, top - k * 13, value, size=9)]
    text = extract_document("invoices.pdf", "application/pdf", build_pdf([items]))
    assert "[facts]" in text and invoices._side_by_side(text, tuple(number for number, _total, _due in THREE))


@pytest.mark.parametrize("text", [
    "Invoice number: HS-7701\nThank you for your payment of invoice # HS-7650.\nLabor total: $500.00\nMaterial total: $750.00\nTotal due: $1,250.00",
    "Invoice No. HS-7701\nDeposit invoice no. HS-7650\nContract total: $5,000.00\nPhase total: $2,000.00\nAmount due: $1,250.00",
    "Invoice # HS-7701\nTotal: $1,350.00\nLess credit against Invoice # HS-7650\nTotal: $1,250.00\nAmount due: $1,250.00",
    # Its own number written two ways.
    "Invoice number: HS-7701 Total: $1,350.00\nInvoice number: HS7701 Total: $1,250.00\nTotal due: $1,250.00",
    "Invoice number: HS-7701\nInvoice date: 12/01/2026\nTotal due: $1,250.00\nInvoice number: HS7701\nInvoice date: 12/01/2026\nTotal due: $1,250.00",
    # Another one taken off, named in the middle of a line or under one.
    "Invoice # HS-7701\nTotal: $1,350.00\nLess credit memo, Invoice # HS-7650\nTotal: $1,250.00\nTotal due: $1,250.00",
    "Invoice # HS-7701\nInvoice total: $1,350.00\nLess payment Invoice # HS-7650\nInvoice total: $1,250.00\nPlease pay $1,250.00",
    "Invoice # HS-7701\nInvoice date: 12/01/2026\nTotal: $1,350.00\nLess credit memo:\nInvoice # HS-7650\nInvoice date: 11/02/2026\nTotal: $100.00\nAmount due: $1,250.00",
    "INVOICE # HS-7701\nLINKED TO SERVICE INVOICE # HS-7650\nSub total: $1,150.00\nTotal: $1,250.00",
])
def test_an_invoice_that_names_another_keeps_its_amount(store: Store, settings: Settings, text: str):
    _put(settings, "one", "Invoice HS-7701", "Please see the attached.", files=(("invoice.txt", ("text", "plain"), text.encode()),))
    [email] = ingest_folder(store, settings, now=NOW)
    [bill] = _shown(store, settings)
    assert (bill["amount"], email.extracted.payable) == (1250.0, 1250.0) and "seems to hold" not in bill["note"]


@pytest.mark.parametrize("last", ["Credits:", "Less deposits:", "Previous balance:", "Thank you"])
def test_an_empty_credits_line_ends_one_invoice_and_the_next_still_starts(store: Store, settings: Settings, last: str):
    text = f"Acme Co\nINVOICE 5120\nDate: 12/01/2026\nWork A 100.00\nTotal due: $100.00\n{last}\nINVOICE 5121\nDate: 12/02/2026\nWork B 250.00\nTotal due: $250.00"
    _put(settings, "both", "Invoices", "Please see the attached.", files=(("both.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert {bill["invoice"]: bill["amount"] for bill in _shown(store, settings)} == {"5120": 100.0, "5121": 250.0}


@pytest.mark.parametrize("last", ["Credits:", "Less deposits:", "Previous balance:", "Less credit memo:", "Credits applied:"])
@pytest.mark.parametrize("first, second", [((600, 400), (400, 500)), ((600, 400), (500,)), ((600, 400), (400,)), ((1000,), (400, 200)), ((700, 300), (300, 300, 100))])
def test_a_second_invoice_whose_figures_happen_to_subtract_is_still_a_bill(store: Store, settings: Settings, last: str, first: tuple, second: tuple):
    def one(number: str, sums: tuple) -> str:
        lines = "\n".join(f"Work {n} {figure:,.2f}" for n, figure in enumerate(sums, 1))
        return f"INVOICE {number}\nDate: 12/01/2026\n{lines}\nTotal due: ${sum(sums):,.2f}"

    text = f"Acme Co\n{one('5120', first)}\n{last}\n{one('5121', second)}"
    _put(settings, "both", "Invoices", "Please see the attached.", files=(("both.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert {bill["invoice"]: bill["amount"] for bill in _shown(store, settings)} == {"5120": float(sum(first)), "5121": float(sum(second))}


def test_two_invoices_for_the_same_sum_are_two_bills(store: Store, settings: Settings):
    text = "Acme Co\nINVOICE 5120\nDate: 12/01/2026\nRent: $1,000.00\nTotal due: $1,000.00\nINVOICE 5121\nDate: 12/08/2026\nRent: $1,000.00\nTotal due: $1,000.00"
    _put(settings, "both", "Invoices", "Please see the attached.", files=(("both.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert {bill["invoice"]: bill["amount"] for bill in _shown(store, settings)} == {"5120": 1000.0, "5121": 1000.0}


@pytest.mark.parametrize("over", ["Revised from", "Duplicate of", "Copy of original invoice", "Previous invoice:", "Reference:", "Paid:"])
def test_an_invoice_that_one_only_names_is_no_second_bill_for_the_same_sum(store: Store, settings: Settings, over: str):
    text = f"Acme Co\nINVOICE HS-71001\nDate: 12/01/2026\nTotal due: $1,250.00\n{over}\nINVOICE HS-71002\nDate: 12/01/2026\nTotal: $1,250.00"
    _put(settings, "one", "Invoice HS-71001", "Please see the attached.", files=(("one.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert sum(bill["amount"] or 0 for bill in _shown(store, settings)) <= 1250.0


@pytest.mark.parametrize("over", ["Credits:", "Previous balance:", "Paid to date: $0.00", "ORIGINAL"])
def test_a_line_that_ends_or_heads_each_invoice_hides_none(store: Store, settings: Settings, over: str):
    head = "ORIGINAL\n" if over == "ORIGINAL" else ""
    text = f"Acme Co\n{head}INVOICE 5120\nDate: 12/01/2026\nTotal due: $1,000.00\n{over}\nINVOICE 5121\nDate: 12/08/2026\nTotal due: $1,000.00"
    _put(settings, "both", "Invoices", "Please see the attached.", files=(("both.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert {bill["invoice"]: bill["amount"] for bill in _shown(store, settings)} == {"5120": 1000.0, "5121": 1000.0}


def test_the_invoice_that_one_replaces_is_no_second_bill(store: Store, settings: Settings):
    text = "Acme Co\nINVOICE 5120\nDate: 12/01/2026\nTotal due: $1,000.00\nThis invoice replaces:\nInvoice # 5100\nInvoice date: 11/02/2026\nTotal: $1,000.00"
    _put(settings, "one", "Invoice 5120", "Please see the attached.", files=(("one.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert [(bill["invoice"], bill["amount"]) for bill in _shown(store, settings)] == [("5120", 1000.0)]


@pytest.mark.parametrize("over, figure", [("Less credit memo:", "Total: $100.00"), ("Credits applied:", "Amount: -$100.00"), ("Credits:", "Amount: ($100.00)"), ("Less invoice:", "Total: $100.00")])
def test_an_invoice_that_is_taken_off_is_no_bill(store: Store, settings: Settings, over: str, figure: str):
    text = f"Acme Co\nINVOICE 5120\nDate: 12/01/2026\nTotal: $1,350.00\n{over}\nInvoice # 5100\n{figure}\nAmount due: $1,250.00"
    _put(settings, "one", "Invoice 5120", "Please see the attached.", files=(("one.txt", ("text", "plain"), text.encode()),))
    ingest_folder(store, settings, now=NOW)
    assert [(bill["invoice"], bill["amount"]) for bill in _shown(store, settings)] == [("5120", 1250.0)]


@pytest.mark.parametrize("text", [
    # One invoice that names another, and has more than one total.
    "[page 1]\nInvoice number: HS-7701\nPrevious invoice number: HS-7650\nTotal: $1,150.00\nTotal due: $1,250.00",
    # Two numbers, one total.
    "[page 1]\nInvoice number: HS-7701\nInvoice number: HS-7702\nTotal due: $1,250.00",
    # A page of two and what both come to.
    "[page 1]\nInvoice number: HS-7701\nTotal due: $100.00\nInvoice number: HS-7702\nTotal due: $50.00\nTotal due: $150.00",
    # Each on its own page: another invoice sent to back it up.
    "[page 1]\nInvoice number: HS-7701\nTotal due: $1,250.00\n[page 2]\nInvoice number: Q-88\nTotal due: $300.00",
    # A list of invoices under one heading.
    "[page 1]\nInvoice number | Due date | Total\nHS-7701 | 12/28/2026 | $100.00\nHS-7702 | 12/30/2026 | $50.00",
])
def test_it_is_said_only_when_certain(text: str):
    assert not invoices._side_by_side(text, tuple(extract_fields(text, as_of=TODAY).invoice_numbers) or ("HS-7701", "HS-7702"))


def test_a_bill_stored_with_a_guessed_total_is_read_again(store: Store, settings: Settings):
    """The version before took one of the three totals: once CloseDesk is updated, the bills already here say so too."""
    _put(settings, "three", "Invoices attached", "Please see the attached.", files=(("invoices.pdf", ("application", "pdf"), _beside()),))
    [email] = ingest_folder(store, settings, now=NOW)

    def as_before(one) -> bool:
        one.extracted.payable, one.extracted.payable_in_file, one.extracted.amount_unsure = 1250.0, True, False
        return True

    store.change_email(email.id, as_before)
    store.set_state("figures_read", "11:all")  # as the version before left it
    assert store.get_email(email.id).extracted.payable == 1250.0
    teach.bills_read_again(store, settings)
    assert store.get_email(email.id).extracted.payable is None


# What an ordinary invoice says of others, or of itself again, between its lines and its total. {n} is its own number, {o} another's.
MENTIONS = [
    ("", "Credit memo CM-{o} applied to invoice # {o}: $80.00"),
    ("", "Less credit memo, Invoice # {o}\nCredit: -$80.00"),
    ("Invoice total: $1,330.00\n", "Less credit memo, Invoice # {o}\nInvoice total: $80.00"),
    ("Invoice total: $1,330.00\n", "Less payment Invoice # {o}\nInvoice total: $80.00"),
    ("Total: $1,330.00\n", "Less deposit, Invoice # {o}\nTotal: $80.00"),
    ("Total: $1,330.00\n", "Less deposit:\nInvoice # {o}\nInvoice date: 11/02/2026\nTotal: $80.00"),
    ("", "Deposit invoice no. {o} paid 11/14/2026: $400.00"),
    ("Total: $1,400.00\n", "Less retainage billed on Invoice # {o}\nTotal: $150.00"),
    ("", "Retainage 10% will be billed on invoice number: {o}"),
    ("", "Previous invoice number: {o}\nPrevious balance: $900.00\nPayment received: $900.00"),
    ("", "Balance forward from invoice # {o}: $0.00"),
    ("", "Past due: invoice # {o}, 11/02/2026, $310.00 (sent on its own)"),
    ("", "Account activity\nInvoice # {o} | 11/02/2026 | $310.00 | paid"),
    ("", "Statement of account\nInvoice | Date | Amount | Status\n{o} | 11/02/2026 | $310.00 | Paid\n{n} | 12/01/2026 | $1,250.00 | This invoice"),
    ("", "This invoice replaces invoice number: {o}"),
    ("", "See also invoice # {o} for the first delivery"),
    ("", "Thank you for your payment of invoice # {o} ($310.00)."),
    ("", "Please write invoice number: {n} on your check"),
    ("", "Customer copy\nInvoice number: {n}\nInvoice date: 12/01/2026"),
    ("", "Remittance slip\nInvoice number: {flat}\nDue date: 12/28/2026"),
]
LAYOUTS = {
    "labels on lines of their own": "Harbor Steel Supply\nINVOICE\nInvoice number: {n}\nInvoice date: 12/01/2026\nDue date: 12/28/2026\nSteel plate: $1,000.00\nFreight: $250.00\n{first}{more}\nTotal due: $1,250.00",
    "a row of cells": "[page 1]\nHarbor Steel Supply | INVOICE\nInvoice # {n} | Invoice date: 12/01/2026 | Due date: 12/28/2026\nDescription | Amount\nSteel plate | $1,000.00\nFreight | $250.00\n{first}{more}\nAmount due: $1,250.00",
    "a heading and the total first": "INVOICE NO. {n}\nDate: 12/01/2026\nTotal due: $1,250.00 by 12/28/2026\nSteel plate $1,000.00\nFreight $250.00\n{first}{more}\nHarbor Steel Supply, Baltimore",
}


def test_sixty_ordinary_invoices_that_name_others_keep_their_amount(store: Store, settings: Settings):
    texts = {}
    for n, ((first, more), layout) in enumerate((mention, layout) for mention in MENTIONS for layout in LAYOUTS.values()):
        number, other = f"HS-{71000 + n}", f"HS-{52000 + n}"
        texts[number] = layout.format(n=number, first=first, more=more.format(n=number, o=other, flat=number.replace("-", "")))
        _put(settings, number, f"Invoice {number}", "Please see the attached.", files=((f"{number}.txt", ("text", "plain"), texts[number].encode()),))
    assert len(texts) == 60 == len(ingest_folder(store, settings, now=NOW))
    shown = {}
    for bill in _shown(store, settings):
        shown.setdefault(bill["subject"].removeprefix("Invoice "), []).append((bill["invoice"], bill["amount"], bill["counted"], "seems to hold" in bill["note"]))
    wrong = {number: (shown.get(number), text) for number, text in texts.items() if shown.get(number) != [(number, 1250.0, True, False)]}
    assert not wrong, "\n\n".join(f"{was}\n{text}" for was, text in wrong.values())
