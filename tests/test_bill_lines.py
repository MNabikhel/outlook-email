"""What the lines of a bill say by where they stand (bill_lines.py), and the rules beside it for numbers and sums: each with a
second wording, and with look-alikes that must stay as they were."""

from __future__ import annotations

import time
from datetime import date

import pytest

from controller_inbox import actions, bill_lines, bills, invoices
from controller_inbox.extract import extract_fields
from controller_inbox.models import AttachmentRecord, DocumentType

TODAY = date(2026, 12, 1)


def read(text: str):
    return extract_fields(text, as_of=TODAY)


def parts(text: str) -> list[tuple[str, float | None]]:
    att = AttachmentRecord(id="a", email_id="e", filename="scan.pdf", content_type="application/pdf", size_bytes=1, sha256="s", document_type=DocumentType.AP_INVOICE, document_confidence=1.0, extracted_text=text, extracted_fields=read(text))
    return [(one.number, one.amount) for one in invoices._parts(att, TODAY)]


def two(one: str, two_: str, head: str = "Alder Tool Co\n12 Mill Road") -> str:
    return f"{head}\n{one}\n{head}\n{two_}\n"


@pytest.mark.parametrize(
    "heading",
    ["INVOICE {n}", "Invoice No. {n}", "Tax Invoice # {n}", "Freight bill {n}    11/25/26"],
)
def test_two_invoices_on_one_page(heading):
    text = two(f"{heading.format(n=5120)}\nFuel 40.00\nTotal due $40.00", f"{heading.format(n=5121)}\nOil 55.00\nTotal due $55.00")
    assert parts(text) == [("5120", 40.0), ("5121", 55.0)]


def test_two_invoices_told_by_what_their_lines_come_to():
    text = two("INVOICE 5120\nFuel 40.00\nOil 2.00\n42.00", "INVOICE 5121\nFuel 50.00\nDiscount (5.00)\n45.00")
    assert parts(text) == [("5120", 42.0), ("5121", 45.0)]


def test_no_amount_when_one_of_two_has_none():
    text = two("INVOICE 5120\nFuel 40.00", "INVOICE 5121\nOil 55.00\nTotal due $55.00")
    assert [amount for _number, amount in parts(text)] == [None]


@pytest.mark.parametrize(
    "text",
    [
        # A statement: a row for each, with its sum.
        "Alder Tool Co\nSTATEMENT\nInvoice 5120  11/02/26  40.00\nInvoice 5121  11/09/26  55.00\nBalance due $95.00",
        # A reminder's sentences are no headings.
        "Alder Tool Co\nInvoice 5120 is past due.\nInvoice 5121 was sent twice.\nTotal due $95.00",
        # Pages that name each other.
        "INVOICE 5120\nsee\nINVOICE 5121\nand\nINVOICE 5120\nTotal due $95.00",
        "Alder Tool Co\nInvoice 2 of 3\nBill 30 days\nInvoice date 2026\nTotal due $95.00",
    ],
)
def test_what_is_not_split_into_invoices(text):
    assert bill_lines.split(text) == ()


@pytest.mark.parametrize(
    "lines, amount",
    [
        ("Fuel 40.00\nOil 2.00\n42.00", 42.0),
        ("Parts 100.00\nDiscount -10.00\nYou owe us 90.00", 90.0),
        # Something stands under the sum: a tax, a payment, a fee by any name.
        ("A 100.00\nB 50.00\n150.00\nSales tax 9.00", None),
        ("A 100.00\nB 50.00\n150.00\nCarriage 12.00", None),
        ("A 100.00\nB 50.00\n150.00\nPaid -150.00", None),
        ("A 10.00\nB 20.00\nC 30.00\nD 500.00", None),
        ("Mon hours 8.00\nTue hours 8.00\nTotal hours 16.00", None),
        ("Call 555.01\n12/01/26\nJob 4471", None),
    ],
)
def test_what_the_lines_come_to(lines, amount):
    assert bill_lines.added_up(lines) == amount


@pytest.mark.parametrize(
    "text",
    [
        "Deposit $444.00 due 27 December\nBalance $1,036.00 due 28 January",
        "First instalment $444.00 payable by December 27\nSecond instalment $1,036.00 payable by January 28",
        "Deposit of $444.00 due by 12/27/2026\nBalance of $1,036.00 due by 1/28/2027",
    ],
)
def test_the_next_of_several_payments(text):
    assert read(f"Invoice 9001\n{text}\nTotal $1,480.00").payable == 444.0


@pytest.mark.parametrize(
    "text",
    [
        "Deposit $444.00 paid, due 27 December\nBalance $1,036.00 due 28 January",
        "Deposit received $444.00 by 27 December\nBalance $1,036.00 due 28 January",
        # They don't come to the total.
        "Deposit $444.00 due 27 December\nBalance $900.00 due 28 January",
    ],
)
def test_no_part_is_next(text):
    assert read(f"Invoice 9001\n{text}\nTotal $1,480.00").payable == 1480.0


@pytest.mark.parametrize("line", ["PLEASE PAY   $787.92", "Please remit by 15 December 2026   $787.92", "Thank you. Please pay $787.92"])
def test_please_pay(line):
    assert read(f"Invoice 77\n{line}").payable == 787.92


@pytest.mark.parametrize(
    "line",
    ["For rush delivery please remit $40.00", "After December 30, please pay $40.00", "If paid late,\nplease pay $40.00", "Please remit a late fee of $40.00"],
)
def test_a_sum_asked_on_a_condition_is_not_the_total(line):
    assert read(f"Invoice 77\n{line}\nTotal $500.00").payable == 500.0


@pytest.mark.parametrize("number", ["55120-A", "55120-REV2", "55120-RET", "AB-CD-123", "INV-AU-0042"])
def test_whole_invoice_numbers(number):
    assert read(f"Invoice {number}").invoice_numbers == [number]
    assert read(f"Invoice No. {number}").invoice_numbers == [number]


@pytest.mark.parametrize("words", ["invoice follow-up-2027", "invoice sub-job-112", "bill to-do-2027", "bill 1-800-555-0199"])
def test_words_and_phones_are_not_numbers(words):
    assert read(f"About your {words}").invoice_numbers == []


@pytest.mark.parametrize("top", ["Acme LLC\nINVOICE\nNo. QT-5521", "Acme LLC | Revised invoice\nNumber: QT-5521"])
def test_a_number_beside_a_mere_no(top):
    assert read(top).invoice_numbers == ["QT-5521"]


def test_no_number_from_a_paper_that_only_mentions_an_invoice():
    assert read("Acme LLC\nQuote\nNo. 44\nWe send an invoice\n").invoice_numbers == []


@pytest.mark.parametrize("label", ["Notice no.", "Notice Number:"])
def test_the_number_of_a_fee_notice(label):
    assert read(f"City of Alder\n{label} 2026-3381\nAmount due $40.00").invoice_numbers == ["2026-3381"]


@pytest.mark.parametrize("line", ["Notice number: CP504", "Notice no. 12/01/2026"])
def test_a_kind_of_letter_is_not_a_notice_number(line):
    assert read(f"Tax office\n{line}\nAmount due $40.00").invoice_numbers == []


@pytest.mark.parametrize("line", ["Please pay off the balance today.", "Please pay from the trust account.", "Please pay invoice 5120."])
def test_asks_to_pay_are_still_asks(line):
    assert actions.ACTION_RE.search(line)


@pytest.mark.parametrize("line", ["Please pay from invoices, not from this statement.", "Please pay only from the original invoice.", "Please pay off invoices."])
def test_a_statements_footer_is_no_ask(line):
    assert not actions.ACTION_RE.search(line)


@pytest.mark.parametrize("unit", ["a", " ", "invoice 1 ", "bill 12\n", "$1.00 ", "1.00\n", "page 1 ", "deposit $1.00 by x ", "A-", "please pay ", "facture d'"])
def test_long_text_is_read_quickly(unit):
    text = (unit * (200_000 // len(unit) + 1))[:200_000]
    began = time.monotonic()
    bill_lines.split(text), bill_lines.added_up(text), bill_lines.next_part(text, set(), lambda _raw: None, "2026-01-01"), bill_lines.date_beside(text, "1", bool)
    assert time.monotonic() - began < 5


@pytest.mark.parametrize("line", ["This replaces 55120.", "Supersedes no. INV-55120"])
def test_one_that_says_it_replaces_a_number(line):
    assert bills._CORRECTED.search(line)


def test_a_new_order_number_corrects_no_invoice():
    assert not bills._CORRECTED.search("This supersedes PO-4471.")


@pytest.mark.parametrize("line", ["INVOICE 5120 | 11/25/26", "Invoice No. 5120 | November 25, 2026"])
def test_the_date_beside_the_heading(line):
    assert invoices.invoice_date(f"Alder Tool Co\n{line}\nFuel 40.00", TODAY, "5120") == date(2026, 11, 25)


def test_a_day_due_beside_the_heading_is_not_its_date():
    assert bill_lines.date_beside("INVOICE 5120 | 12/25/26 due", "5120", bool) == []


@pytest.mark.parametrize(
    "text, amount",
    [
        ("Invoice 9001\nBalance due by 12/28/2026 | $40.00", 40.0),
        ("Invoice 9001\nTotal in USD | 40.00", 40.0),
        ("Facture 9001\nMontant à payer 1 240,50 $", 1240.5),
    ],
)
def test_other_ways_a_total_is_labelled(text, amount):
    assert read(text).payable == amount


@pytest.mark.parametrize("name, domain", [("Northfork Dental Lab", "northforklab.example"), ("Cedar & Pine Supply", "cedarpine.example")])
def test_an_address_made_of_the_names_words(name, domain):
    assert invoices.goes_with(name, domain)


@pytest.mark.parametrize("domain", ["northfork-pay.example", "labnorthfork.example"])
def test_an_address_of_other_words(domain):
    assert not invoices.goes_with("Dental Northfork Lab", domain)


@pytest.mark.parametrize("line", ["Invoice: 5120 | Delivered: 11/25/26", "Invoice: 5120 | Service date: 11/25/26"])
def test_a_day_to_come_or_with_its_own_label_is_not_the_date_beside_the_heading(line):
    assert invoices.invoice_date(f"Alder Tool Co\n{line}\nFuel 40.00\nNet 30", TODAY, "5120") is None


@pytest.mark.parametrize(
    "terms",
    [
        "Zahlung innerhalb von 10 Tagen mit 2% Skonto, 30 Tage netto",
        "Zahlbar innerhalb von 10 Tagen abzüglich 2 % Skonto oder innerhalb von 30 Tagen netto.",
        "Bei Zahlung innerhalb von 10 Tagen gewähren wir\n2% Skonto.",
        "Pago a 10 días con 2% de descuento, neto 30 días",
        "Pagamento entro 10 giorni sconto 2%",
        "Acompte payable à 8 jours",
    ],
)
def test_days_for_a_discount_or_a_part_give_no_due_day(terms):
    text = f"Facture 9001\nDate: 01/12/2026\n{terms}\nTotal TTC 100,00 €"
    assert invoices.terms_due(text, TODAY, "9001") == (None, "")


@pytest.mark.parametrize("terms", ["Règlement à 30 jours, pas d'escompte", "Zahlbar innerhalb von 30 Tagen ohne Abzug", "Paiement à 30 jours.\nEscompte : néant"])
def test_foreign_days_to_pay_in_full_still_give_a_due_day(terms):
    day, _note = invoices.terms_due(f"Facture 9001\n{terms}\nTotal TTC 100,00 €", TODAY, "9001")
    assert day is not None


def test_the_next_part_has_its_own_day():
    text = "Invoice 9001\nDue date: February 5, 2027\nFirst payment $444.00 due January 5\nFinal payment $1,036.00 due February 5\nTotal $1,480.00"
    fields = extract_fields(text, as_of=date(2026, 12, 22))
    assert (fields.payable, fields.primary_due) == (444.0, "2027-01-05")


@pytest.mark.parametrize("label", ["Rechnungsdatum", "Datum", "Fecha", "Fecha de factura", "Data fattura", "Date de facture"])
def test_foreign_days_to_pay_count_from_the_invoices_own_date(label):
    text = f"Facture 9001\n{label}: 20.11.2026\nRèglement à 30 jours\nTotal TTC 100,00 €"
    assert invoices.terms_due(text, TODAY, "9001")[0] == date(2026, 12, 20)
