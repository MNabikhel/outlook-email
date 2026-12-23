"""Days, numbers and names a file prints that were read wrong, or not at all: each by why it was missed."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, classify, invoices
from controller_inbox.extract import extract_fields
from controller_inbox.demo import make_pdf
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

AS_OF = date(2026, 12, 22)


def _read(text):
    fields = extract_fields(text, as_of=AS_OF)
    day = invoices.invoice_date(text, AS_OF, "")
    return fields, day.isoformat() if day else ""


def test_a_day_behind_its_columns_heading_is_read():
    fields, day = _read("Mill Co: 4 Low Rd | INVOICE: Date 11/13/2026\nMill Co: not listed | INVOICE: Terms Net 30\nTotal due | $50.00")
    assert day == "2026-11-13"
    due, note = invoices.terms_due("Mill Co: 4 Low Rd | INVOICE: Date 11/13/2026\nMill Co: x | INVOICE: Terms Net 30", AS_OF)
    assert (due, note) == (date(2026, 12, 13), "Net 30 from Nov 13")
    fields, _day = _read("Acme: x | ELECTRIC: Payment due | STATEMENT: Nov 30, 2026\nAmount due | $5.00")
    assert fields.due_dates == ["2026-11-30"]


def test_a_heading_over_its_day_is_due_not_the_bills_own_date():
    text = "TAX POINT | TAX INVOICE: 27 November 2026\n\n[heading]\nDUE BY\n\n[notes]\n27 December 2026\n\nTotal payable | £40.00"
    fields, day = _read(text)
    assert day == "2026-11-27" and fields.due_dates == ["2026-12-27"]


def test_a_french_column_named_for_the_invoice_heads_dates_not_numbers():
    text = "Papier SARL | FACTURE\nPapier SARL: 2 rue X | Facture n° | FACTURE: FA-118\nPapier SARL: y | Date | FACTURE: 03/12/2026\nPapier SARL: z | Échéance | FACTURE: 02/01/2027\nNet à payer TTC | 12,00 €"
    fields, day = _read(text)
    assert day == "2026-12-03" and fields.due_dates == ["2027-01-02"] and fields.invoice_numbers == ["FA-118"]


def test_a_sheets_date_columns_with_one_day_are_read():
    head = 'A1: invoice_number | B1: invoice_date | C1: due_date | D1: amount\n'
    row = "A{n} (invoice_number): K-7 | B{n} (invoice_date): 2026-12-01 | C{n} (due_date): {due} | D{n} (amount): 5.00\n"
    fields, day = _read(head + row.format(n=2, due="2026-12-31") + row.format(n=3, due="2026-12-31"))
    assert day == "2026-12-01" and fields.due_dates == ["2026-12-31"]
    fields, _day = _read(head + row.format(n=2, due="2026-12-31") + row.format(n=3, due="2027-01-15"))
    assert fields.due_dates == []  # two days: neither is made the one


def test_numbers_under_stacked_labels_and_a_pro_number():
    assert _read("Gas Co: x | Account number Bill number | SERVICE: 4411-02 GC-5531\nAmount due | $5.00")[0].invoice_numbers == ["GC-5531"]
    assert _read("Customer: PRO number | QF-440917\nTotal charges | $5.00")[0].invoice_numbers == ["QF-440917"]


def test_due_on_receipt_counts_from_a_dated_bills_date():
    due, note = invoices.terms_due("Invoice date: Dec 1, 2026\nDue on receipt", AS_OF)
    assert (due, note) == (date(2026, 12, 1), "Due on receipt, dated Dec 1")
    assert invoices.terms_due("Due on receipt", AS_OF) == (AS_OF, "Due on receipt")


def test_a_dutch_invoice_is_read():
    text = "Theehuis B.V.\nFACTUUR\nKlant | Factuurnummer | 2026-77\nX | Factuurdatum | 10-12-2026\nY | Vervaldatum | 24-12-2026\nTotaal te voldoen | 92,96 €"
    fields, day = _read(text)
    assert (day, fields.due_dates, fields.invoice_numbers, fields.payable) == ("2026-12-10", ["2026-12-24"], ["2026-77"], 92.96)
    found = classify.classify_document(subject="Factuur 2026-77", body="Beste klant, hierbij de factuur.", filename="doc.pdf", sender="a@theehuis.example", extracted_text=text)
    assert found.document_type == DocumentType.AP_INVOICE


@pytest.mark.parametrize("text, vendor", [
    ("TAX INVOICE | Kestrel Forwarding Ltd\nTAX INVOICE: INVOICE | Kestrel Forwarding Ltd: Prepared for", "Kestrel Forwarding Ltd"),
    ("Ironwood Construction LLC | APPLICATION FOR PAYMENT\n12 Kiln Avenue", "Ironwood Construction LLC"),
    ("Brightwell Dental Lab INVOICE\n8 Enamel Way\nDate 11/25/2026", "Brightwell Dental Lab"),
])
def test_a_title_beside_the_name_is_no_part_of_it(text, vendor):
    assert invoices.vendor_name(text, set()) == vendor


def test_our_own_payables_aging_is_no_bill():
    text = "Pine & Co\nA/P AGING SUMMARY\nAs of 12/15/2026\nBILL TO All vendors\nTotal outstanding | $4,603.92"
    found = classify.classify_document(subject="AP aging", body="FYI, current aging.", filename="aging.pdf", sender="lee@pine.example", extracted_text=text)
    assert found.document_type != DocumentType.AP_INVOICE
    bill = "INVOICE 44\nAccounts payable: ap@pine.example\nTotal due $10.00"
    assert classify.classify_document(subject="Invoice 44", body="", filename="inv.pdf", sender="b@v.example", extracted_text=bill).document_type == DocumentType.AP_INVOICE


@pytest.mark.parametrize("sender, address, letterhead, shown", [
    ("Dana Ruiz", "dana@ironwoodbuild.example", "Ironwood Construction LLC", "Ironwood Construction LLC"),
    ("Kestrel Accounts", "ar@kestrelfwd.example", "Kestrel Forwarding Ltd", "Kestrel Forwarding Ltd"),
    ("Front Desk Scanner", "scanner@ourclinic.example", "Brightwell Dental Lab LLC", "Brightwell Dental Lab LLC"),
    ("Kestrel", "ar@kestrelfwd.example", "Kestrel Forwarding Ltd", "Kestrel"),  # the same name, as the sender writes it
    ("Dana Ruiz", "dana@freemail.example", "Ironwood Construction LLC", "Dana Ruiz"),  # not the company's own address
    ("Dana Ruiz", "dana@gmail.com", "Ironwood Construction LLC", "Dana Ruiz"),
])
def test_the_printed_company_is_shown_for_a_person_or_a_desk(store, settings, sender, address, letterhead, shown):
    pdf = make_pdf([[letterhead, "12 Kiln Avenue", "INVOICE", "Invoice number: QZ-501", "Invoice date: 12/10/2026", "Total due: $40.00"]])
    now = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
    raw = RawMessage(
        id="m1", subject="Invoice QZ-501", sender_name=sender, sender_email=address, received_at=now, body_text="Invoice attached.",
        body_preview="", has_attachments=True, attachments=[RawAttachment(id="a1", filename="QZ-501.pdf", content_type="application/pdf", size_bytes=len(pdf), content=pdf)],
        internet_message_id="<m1@x>",
    )
    process_message(raw, store, settings, now=now)
    found = [bill for group in bills.board(store, settings, AS_OF)["groups"] for bill in group["bills"]]
    assert [bill["vendor"] for bill in found] == [shown]
