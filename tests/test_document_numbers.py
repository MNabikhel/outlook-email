"""The numbers mail names: a PO's is read whole ("24118-44"), an invoice's with the letters it ends in ("GC-1180R"), and
each of several ("invoices 55120 and 55163"); and an invoice's own block of labels, however it is laid out in its file."""

from __future__ import annotations

import re
import io
from datetime import date, datetime, timedelta, timezone

import pytest
from docx import Document
from openpyxl import Workbook

from controller_inbox import bills, invoices
from controller_inbox.extract import extract_fields, extract_text_from_bytes
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE
from pdffactory import Text, build_pdf, grid

TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)


def _drop(store, settings, number, body, *, subject="", sender="ar@lonestar.example", name="Lone Star Supply", files=(), hours=1):
    raw = RawMessage(
        id=f"n-{number}", subject=subject or f"Invoice {number}", sender_name=name, sender_email=sender, received_at=NOW - timedelta(hours=hours),
        body_text=body, body_preview="", has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{number}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


def _bills(store, settings):
    return {bill["invoice"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}


# PO numbers -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, number",
    [
        ("PO 24118-44", "24118-44"), ("PO# 2401-0088", "2401-0088"), ("PO 24-1187", "24-1187"), ("PO Number: 24-118-031", "24-118-031"),
        ("P.O. No. 24118-44-02 for the slab", "24118-44-02"), ("PO SC-24118-03", "SC-24118-03"), ("Purchase order: 24118-SC-04", "24118-SC-04"),
        ("PO 24118-44A", "24118-44A"), ("PO 2026-044", "2026-044"), ("PO 4500123", "4500123"), ("PO-88213", "88213"),
        ("PO 1001-1002", "1001"),  # a run of POs, by its first
    ],
)
def test_a_po_number_is_read_whole(text, number):
    assert extract_fields(text, as_of=TODAY).po_numbers == [number]


@pytest.mark.parametrize("text", ["PO 12-18-2026", "PO 2026-12-18", "PO 12-2026", "PO 555-123-4567", "PO 1-800-555-0199", "PO 18-Dec-2026", "P.O. Box 24-1187", "PO 24-12"])
def test_a_day_a_phone_number_and_a_box_are_no_po(text):
    assert extract_fields(text, as_of=TODAY).po_numbers == []


def test_two_pos_on_one_job_are_two_pos(store, settings):
    from controller_inbox import links

    one = _drop(store, settings, "LS-88214", "Invoice LS-88214 for PO 24118-44, $4,310.00 due January 17, 2027.")
    two = _drop(store, settings, "TX-4411", "Invoice TX-4411 for PO 24118-31, $980.00 due January 17, 2027.", sender="ar@tex.example", name="Tex Pipe")
    same = _drop(store, settings, "TX-4412", "Invoice TX-4412 for PO 24118-31, $120.00 due January 17, 2027.", sender="ar@tex.example", name="Tex Pipe")
    assert links.related(store, one)["groups"] == []
    assert [[email.id for email in group["emails"]] for group in links.related(store, two)["groups"]] == [[same.id]]


def test_both_pages_of_bills_show_the_po(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    _drop(store, settings, "LS-88214", "Invoice LS-88214 for PO 24-1187, $4,310.00 due January 17, 2027.")
    assert _bills(store, settings)["LS-88214"]["po_label"] == "PO 24-1187"
    assert "PO 24-1187" in TestClient(create_app(settings)).get("/bills").text


def test_each_of_several_invoices_has_its_own_po(store, settings):
    def file(number, po):
        words = [f"Invoice number: {number}", po, "Total due: $1,000.00" if number == "LS-1001" else "Total due: $2,000.00", "Due date: January 17, 2027"]
        return RawAttachment(id=number, filename=f"{number}.pdf", content_type="application/pdf", size_bytes=1, content=build_pdf([[Text(54, 740 - 20 * n, line) for n, line in enumerate(words) if line]]))

    _drop(store, settings, "two", "Two invoices attached.", subject="Invoices", files=[file("LS-1001", "PO 24-1187"), file("LS-1002", "")])
    found = _bills(store, settings)
    assert {number: bill["po"] for number, bill in found.items()} == {"LS-1001": "24-1187", "LS-1002": ""}


# Invoice numbers --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, numbers",
    [
        ("Invoice GC-1180R", ["GC-1180R"]), ("Invoice GC-1180-R for the retainage", ["GC-1180-R"]), ("Invoice GC-1180-RET", ["GC-1180-RET"]),
        ("Invoice 10482A", ["10482A"]), ("Invoice 10482due", ["10482"]), ("INVOICE 10482DUE", ["10482"]), ("invoice 5000lb", ["5000"]),
        ("Invoices 55120 and 55163", ["55120", "55163"]), ("Where is our payment? Invoices 55120 ($2,310.00), 55163 & KP-9", ["55120", "55163"]),
        ("Invoices 1201 for 2,310.00 and 1203 for 900.00", ["1201", "1203"]), ("invoices #55120/55163", ["55120", "55163"]),
        ("Invoices 2026 and 2025", []), ("invoices 120 days past due", []), ("Invoices 12/18/2026", []), ("invoices over 5,000.00", []),
    ],
)
def test_each_invoice_number_is_read_whole(text, numbers):
    assert extract_fields(text, as_of=TODAY).invoice_numbers == numbers


def test_a_retainage_invoice_is_no_copy_of_the_progress_invoice(store, settings):
    _drop(store, settings, "GC-1180", "Invoice GC-1180 for progress billing. Amount due $31,275.00 by January 10, 2027.", hours=3)
    _drop(store, settings, "GC-1180R", "Invoice GC-1180R for the retainage on GC-1180. Amount due $31,275.00 by January 10, 2027.")
    found = _bills(store, settings)
    assert [found[number]["counted"] for number in ("GC-1180", "GC-1180R")] == [True, True] and not found["GC-1180R"]["note"]


def test_a_number_with_a_letter_more_says_to_check_when_it_may_be_a_corrected_copy(store, settings):
    _drop(store, settings, "GC-1180", "Invoice GC-1180. Amount due $31,275.00 by January 10, 2027.", hours=3)
    _drop(store, settings, "GC-1180A", "Invoice GC-1180A. Amount due $30,275.00 by January 10, 2027.")
    assert _bills(store, settings)["GC-1180A"]["note"] == "GC-1180 is on this list too: check this isn't a corrected copy of it"


# The block of labels at the top of an invoice, in each kind of file --------------------------------------------------

DOWN = [["Invoice Number", "LS-88214"], ["Invoice Date", "12/14/2026"], ["Customer PO", "24-1187"], ["Terms", "Net 30"]]
ACROSS = [["Invoice Number", "LS-88214", "Invoice Date", "12/14/2026"], ["Customer PO", "24-1187", "Terms", "Net 30"]]
UNDER = [["Invoice #", "Invoice Date", "Customer PO", "Job", "Terms"], ["LS-88214", "12/14/2026", "24-1187", "24-118 Harbor", "Net 30"]]
ITEMS = [["Item", "Description", "Qty", "Amount"], ["A", "Conduit", "4", "$4,310.00"], ["", "", "Total", "$4,310.00"]]


def _docx(block):
    doc = Document()
    doc.add_paragraph("INVOICE")
    for rows in (block, ITEMS):
        table = doc.add_table(rows=len(rows), cols=len(rows[0]))
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                table.cell(r, c).text = cell
        doc.add_paragraph("")
    out = io.BytesIO()
    doc.save(out)
    return "invoice.docx", out.getvalue()


def _xlsx(block):
    book = Workbook()
    for row in [["INVOICE"], [], *block, [], *ITEMS]:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return "invoice.xlsx", out.getvalue()


def _pdf(block, *, ruled=False):
    drawn, top = [Text(54, 750, "INVOICE", size=14, bold=True)], 700
    for rows in (block, ITEMS):
        xs = (54, 160, 260, 360, 460)[: len(rows[0])]
        drawn += grid([*xs, 560], rows, top=top) if ruled else [Text(x, top - 15 * r, cell) for r, row in enumerate(rows) for x, cell in zip(xs, row) if cell]
        top -= 17 * len(rows) + 40
    return "invoice.pdf", build_pdf([drawn])


@pytest.mark.parametrize("block", [DOWN, ACROSS, UNDER], ids=["down", "across", "under"])
@pytest.mark.parametrize("make", [_docx, _xlsx, _pdf, lambda block: _pdf(block, ruled=True)], ids=["word", "excel", "pdf", "ruled pdf"])
def test_an_invoices_labels_are_read_in_any_layout(make, block):
    name, data = make(block)
    text = extract_text_from_bytes(name, "", data)
    fields = extract_fields(text, as_of=TODAY)
    assert (fields.invoice_numbers, fields.po_numbers) == (["LS-88214"], ["24-1187"])
    assert invoices.terms_due(text, TODAY, "LS-88214") == (date(2027, 1, 13), "Net 30 from Dec 14")


@pytest.mark.parametrize(
    "text",
    [
        "Invoice # Customer PO Terms Due Date\nLS-88214 24-1187 Net 30 01/17/2027",
        "Invoice # Customer PO Terms Due Date\nLS-88214 Net 30 01/17/2027",
        "Invoice # Your PO Job Project Due Date\nLS-88214 24-1187 24-118 Harbor 01/17/2027",
    ],
)
def test_a_web_pages_headings_are_read_with_a_customer_po_among_them(text):
    fields = extract_fields(text, as_of=TODAY)
    assert (fields.invoice_numbers, fields.due_dates) == (["LS-88214"], ["2027-01-17"])


# Whose bill it is, and what is to be paid ------------------------------------------------------------------------------


def _from_file(store, settings, number, *, sender, name, printed="Summit Electrical LLC", more=()):
    lines = [printed, "1200 Harbor Way, Tacoma, WA 98402", "INVOICE", f"Invoice number: {number}", "Contract price: $96,000.00", "Labor: $3,000.00", *more, "Total due: $4,310.00", "Due date: January 17, 2027"]
    data = build_pdf([[Text(54, 740 - 18 * n, line) for n, line in enumerate(lines)]])
    file = RawAttachment(id=number, filename=f"{number}.pdf", content_type="application/pdf", size_bytes=len(data), content=data)
    return _drop(store, settings, number, "Our invoice is attached.", sender=sender, name=name, files=[file])


@pytest.mark.parametrize(
    "sender, name, vendor, who",
    [
        ("rosa@summitelectric.com", "Rosa Summit", "Summit Electrical LLC", "from Rosa Summit"),
        ("ar@summitelectric.com", "Summit Electrical", "Summit Electrical", ""),  # it is the sender's own name
        ("rosa@acct-payments.net", "Rosa Summit", "Rosa Summit", "the invoice says Summit Electrical LLC"),
        ("rosa@summitpay.net", "Rosa Summit", "Rosa Summit", "the invoice says Summit Electrical LLC"),  # one word alike
        ("rosa@gmail.com", "Rosa Summit", "Rosa Summit", "the invoice says Summit Electrical LLC"),
    ],
)
def test_a_bill_names_the_company_on_it_when_it_goes_with_who_sent_it(store, settings, sender, name, vendor, who):
    _from_file(store, settings, "SE-2201", sender=sender, name=name)
    bill = _bills(store, settings)["SE-2201"]
    assert (bill["vendor"], bill["who"], bill["vendor_email"]) == (vendor, who, sender)
    row = bills.as_csv(bills.board(store, settings, TODAY)).splitlines()[1]
    assert vendor in row and (not who or who in row) and sender in row


def _facts(settings, email):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    client = TestClient(create_app(settings))
    return client.get(f"/api/mail/{email.id}", headers=PAGE).json()["fields"], client.get(f"/inbox/{email.id}").text


def test_the_amount_to_pay_comes_first_and_the_others_are_only_on_it(store, settings):
    fields, page = _facts(settings, _from_file(store, settings, "SE-2202", sender="rosa@summitelectric.com", name="Rosa Summit"))
    assert fields["to_pay"] and fields["amount"] == "$4,310.00" and "$96,000.00" in fields["also"] and "$4,310.00" not in fields["also"]
    assert fields["vendors"] == ["Summit Electrical LLC"]
    assert "<span>To pay</span><b>$4,310.00</b>" in page
    assert re.search(r'<span>Vendor</span><b><a [^>]*href="/vendor/summitelectric.com">Summit Electrical LLC</a></b>', page), "the name opens the vendor's page"


def test_a_colleague_who_asks_something_is_no_vendor(store, settings):
    settings.trusted_domains = "taz.com"
    email = _drop(store, settings, "ask", "Can you send me the accrual support by Friday?", subject="Accruals", sender="maya@taz.com", name="Maya Chen")
    fields, page = _facts(settings, email)
    assert fields["vendors"] == [] and not fields["to_pay"] and "<span>Vendor</span>" not in page


def test_mail_held_as_fraud_names_no_vendor_and_nothing_to_pay(store, settings):
    email = _drop(store, settings, "held", "Our bank details have changed. Please wire $48,000.00 for invoice NW-77 to account 5566778899 today.",
                  subject="Updated bank details", sender="cfo@taz-office.net", name="CFO Office")
    fields, page = _facts(settings, email)
    assert "fraud_risk" in email.flags and fields["vendors"] == [] and not fields["to_pay"] and "<span>Vendor</span>" not in page


def test_an_open_email_says_how_its_day_was_worked_out(store, settings):
    fields, page = _facts(settings, _drop(store, settings, "TX-1", "Invoice TX-1\nInvoice date: December 15, 2026\nTerms: Net 30\nTotal: $980.00"))
    assert fields["due_note"] == "Net 30 from Dec 15" and "<small>Net 30 from Dec 15</small>" in page
