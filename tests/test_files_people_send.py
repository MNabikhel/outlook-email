"""Files the way people send them: a scan or a photo lying on its side, a Swiss or French supplier's figures and days,
boxes of headings over their values. The number, amount and day come out right, or none does."""

from __future__ import annotations

import io
import re
from datetime import date, datetime, timezone

import pytest
from PIL import Image, ImageDraw, ImageFont

from controller_inbox import documents, invoices, ocr, sheet_preview
from controller_inbox.documents import pdf_text
from controller_inbox.extract import extract_fields
from controller_inbox.money import parse_amount
from pdffactory import build_pdf
from pdffactory import Text as Drawn

SENT = date(2026, 9, 15)


@pytest.mark.parametrize("said, amount", [
    ("CHF 12'800.00", 12800.0), ("CHF 1'212'800.00", 1212800.0), ("CHF 12\u2019800.00", 12800.0), ("12'800.00 CHF", 12800.0),
    ("12'800.00", 12800.0), ("CHF 12'800.-", 12800.0), ("CHF 12'800", 12800.0),
])
def test_a_swiss_figure_is_read_whole(said, amount):
    text = f"Alpen Werkzeug AG\nInvoice\nInvoice No.: AW-5512\n\nTooling set | CHF 12'480.00\nFreight | CHF 320.00\nTotal amount due | {said}"
    fields = extract_fields(text, as_of=SENT)
    assert fields.primary_amount == amount
    assert fields.currencies.get(f"{amount:.2f}") == "CHF"
    assert float(parse_amount(said.replace(".-", ""))) == amount


def test_feet_and_inches_are_no_thousands():
    assert parse_amount("6'2") is None
    assert extract_fields("Rail 12'480 lg. Total due: $95.00", as_of=SENT).amounts == [95.0]


@pytest.mark.parametrize("text", [
    "Ateliers Dubois SARL\nFacture n° FA-2026-118\nDate de facture : 03/09/2026\nDate d'échéance : 03/10/2026\nNet à payer 4 500,00 €",
    "Dublin Pumps Ltd\nInvoice no: FA-2026-118\nInvoice date: 03/09/2026\nDue date: 03/10/2026\nTotal due €4,500.00",
])
def test_a_supplier_paid_in_euros_writes_the_day_first(text):
    fields = extract_fields(text, as_of=SENT)
    assert (fields.primary_invoice, fields.primary_amount, fields.primary_due) == ("FA-2026-118", 4500.0, "2026-10-03")
    assert invoices.invoice_date(text, SENT) in (date(2026, 9, 3), None)


def test_a_bill_in_dollars_beside_euros_keeps_the_month_first():
    text = "Invoice no: A-1180\nInvoice date: 09/03/2026\nDue date: 10/03/2026\nTotal due $4,500.00 (about €4,100.00)"
    assert extract_fields(text, as_of=SENT).primary_due == "2026-10-03"


@pytest.mark.parametrize("text, due", [
    ("Invoice no: A-1180\nInvoice date: 09/01/2026\nDue date: 10/01/2026\nTotal due \u20ac4,500.00", "2026-10-01"),  # else 10 January, eight months before it came
    ("Please approve the EUR 4,500.00 for Dublin Pumps by 10/05/2026.", "2026-10-05"),
    ("The EUR ledger closes early. Please reply by 10/05/2026.", "2026-10-05"),
    ("Invoice no: A-1180\nInvoice date: 09/03/2026\nDue date: 10/03/2026\nTotal due USD 4,500.00\nWe also take EUR.", "2026-10-03"),
])
def test_euros_alone_dont_turn_an_american_day_round(text, due):
    """Written either way, the day that lies nearer to when the mail came is meant."""
    assert extract_fields(text, as_of=SENT).primary_due == due


def test_a_german_invoices_block_of_labels_is_read():
    text = "[table]\nRechnungsnummer | 2026-0815\nRechnungsnummer: Rechnungsdatum | 2026-0815: 04.09.2026\nRechnungsnummer: Fällig am | 2026-0815: 04.10.2026\n\nGesamtbetrag 2.165,80 €"
    fields = extract_fields(text, as_of=SENT)
    assert (fields.primary_invoice, fields.primary_amount, fields.primary_due) == ("2026-0815", 2165.8, "2026-10-04")


def test_due_by_in_a_utility_bills_block_is_the_day():
    text = "[table]\nPrevious balance | $1,204.18\nCurrent charges | $1,377.64\nTotal amount due | $1,377.64\nDue by | Oct 5, 2026\nIf paid after Oct 5, 2026, pay $1,398.30"
    fields = extract_fields(text, as_of=SENT)
    assert (fields.primary_amount, fields.primary_due) == (1377.64, "2026-10-05")


def test_a_row_of_headings_parted_from_its_boxes_still_names_them():
    """The headings came out as a line of notes, and their values as the first row of the table under them."""
    text = (
        "Summit Rentals\nInvoice No | Invoice Date | Customer PO | Terms | Due Date\n\n[table]\n00045871 | 08-SEP-26 | PO 5512 | NET 30 DAYS | 08-OCT-26\n"
        "Description | (empty) | Qty | Rate | Amount\nScissor lift 26ft, 4 weeks | (empty) | 1 | 1,980.00 | 1,980.00"
    )
    fields = extract_fields(text, as_of=SENT)
    assert (fields.primary_invoice, fields.primary_due) == ("00045871", "2026-10-08")


def test_a_page_turned_by_a_program_that_leaves_a_rounding_error_is_read_upright():
    """Turned a quarter by a cosine of 90 degrees that isn't quite 0 ("0.0000000000000001 1 -1 …")."""
    plain = build_pdf([[Drawn(72, 700, "Invoice number: INV-7703"), Drawn(72, 680, "Due date: 10/05/2026"), Drawn(72, 660, "Total due: $4,575.50")]])
    head, body = plain.split(b"stream\n", 1)
    start = b"0.0000000000000001 1 -1 0.0000000000000001 700 0 cm\n"
    length = int(head.rsplit(b"/Length ", 1)[1].split()[0].rstrip(b">"))
    turned = head.replace(b"/Length %d" % length, b"/Length %d" % (length + len(start))) + b"stream\n" + start + body
    text = pdf_text(turned)
    assert "Invoice number: INV-7703" in text and "Total due: $4,575.50" in text, text


def _invoice_picture() -> Image.Image:
    sheet = Image.new("L", (1275, 1650), 255)
    draw, font = ImageDraw.Draw(sheet), ImageFont.load_default(26)
    for x, y, words in (
        (90, 90, "Miller Lumber Supply Inc"), (90, 130, "400 Mill Road, Dayton, OH 45402"), (90, 240, "Invoice number: INV-7707"), (90, 290, "Due date: 10/05/2026"),
        (90, 370, "Description"), (520, 370, "Qty"), (700, 370, "Rate"), (900, 370, "Amount"), (90, 420, "Framing lumber delivery"), (520, 420, "10"), (700, 420, "450.00"),
        (900, 420, "4,500.00"), (90, 470, "Fuel surcharge"), (520, 470, "1"), (700, 470, "75.50"), (900, 470, "75.50"), (700, 580, "Balance due"), (900, 580, "$4,575.50"),
    ):
        draw.text((x, y), words, fill=0, font=font)
    return sheet


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_scan_on_its_side_or_upside_down_is_read_as_an_upright_one(turn):
    """Fed sideways into a scanner that doesn't say so: every line was read, but its rows were columns, and the
    amount of one line stood for the total."""
    if ocr.engine_name() != "RapidOCR":
        pytest.skip("RapidOCR not installed")
    out = io.BytesIO()
    _invoice_picture().rotate(turn, expand=True).save(out, "PNG")
    fields = extract_fields(ocr.image_text(out.getvalue()), as_of=SENT)
    assert (fields.primary_invoice, fields.primary_amount, fields.primary_due) == ("INV-7707", 4575.5, "2026-10-05")


def test_a_hidden_sheets_old_invoice_is_not_the_bill(store, settings):
    """A vendor's workbook made from last year's, whose sheet is hidden and not gone: its figure was the bill's amount."""
    from openpyxl import Workbook

    from controller_inbox import bills
    from controller_inbox.models import RawAttachment, RawMessage
    from controller_inbox.pipeline import process_message

    wb = Workbook()
    old = wb.create_sheet("Old invoice")
    old.sheet_state = "hidden"
    for sheet, number, due, total in ((wb.active, "PC-6105", "10/08/2026", 6650.0), (old, "PC-5001", "01/05/2025", 99999.99)):
        for row in (("INVOICE",), ("Invoice No", number), ("Due Date", due), ("Total Due", total), ("Routing number: 021000021" if sheet is old else "",)):
            sheet.append(row)
    out = io.BytesIO()
    wb.save(out)
    now = datetime(2026, 9, 15, 15, tzinfo=timezone.utc)
    file = RawAttachment(id="a", filename="PC-6105.xlsx", content_type="", size_bytes=len(out.getvalue()), content=out.getvalue())
    process_message(RawMessage(id="m", subject="Invoice attached", sender_name="Prairie Concrete", sender_email="ar@prairie.example", received_at=now, body_text="Our invoice is attached.",
                               body_preview="", has_attachments=True, attachments=[file], internet_message_id="<m@x>"), store, settings, now=now)
    [bill] = [bill for group in bills.board(store, settings, now.date())["groups"] for bill in group["bills"]]
    assert (bill["invoice"], bill["amount"], bill["due"]) == ("PC-6105", 6650.0, "2026-10-08")
    kept = store.get_email("m").attachments[0]
    assert "99,999.99" in kept.extracted_text, "it is still read, for questions about the file"
    assert "0021" in kept.extracted_fields.account_last4, "and a bank number there still counts"


@pytest.mark.parametrize("shown, old, due", [
    ([], [("Terms", "Net 10"), ("Invoice Date", "09/10/2026")], ""),
    ([("Terms: Net 30",), ("Invoice Date", "09/10/2026")], [("Terms: Net 10",), ("Invoice Date", "01/10/2026")], "2026-10-10"),
])
def test_a_hidden_sheets_terms_are_not_the_bills(store, settings, shown, old, due):
    """The day due is worked out from the terms and the date on the sheets one sees, not last year's."""
    from openpyxl import Workbook

    from controller_inbox import bills
    from controller_inbox.models import RawAttachment, RawMessage
    from controller_inbox.pipeline import process_message

    wb = Workbook()
    hidden = wb.create_sheet("Old invoice")
    hidden.sheet_state = "hidden"
    for row in (("INVOICE",), ("Invoice No", "PC-6105"), ("Total Due", 6650.0), *shown):
        wb.active.append(row)
    for row in (("INVOICE",), *old):
        hidden.append(row)
    out = io.BytesIO()
    wb.save(out)
    now = datetime(2026, 9, 15, 15, tzinfo=timezone.utc)
    file = RawAttachment(id="a", filename="bill.xlsx", content_type="", size_bytes=len(out.getvalue()), content=out.getvalue())
    process_message(RawMessage(id="m", subject="Invoice attached", sender_name="Prairie Concrete", sender_email="ar@prairie.example", received_at=now, body_text="Our invoice is attached.",
                               body_preview="", has_attachments=True, attachments=[file], internet_message_id="<m@x>"), store, settings, now=now)
    [bill] = [bill for group in bills.board(store, settings, now.date())["groups"] for bill in group["bills"]]
    assert (bill["invoice"], bill["amount"], bill["due"]) == ("PC-6105", 6650.0, due)


@pytest.mark.parametrize("label", ["Net amount due this invoice", "Amount due this period", "Balance due on this invoice", "Total due this billing", "Amount payable for this invoice"])
@pytest.mark.parametrize("row", ["{} $45,000.00", "{}: $45,000.00", "{} | $45,000.00", "Qty: {} | Amount: $45,000.00"])
def test_what_this_invoice_asks_for_is_what_is_owed(label, row):
    """A subcontractor's bill with the retainage off: the gross billing, larger and with the same sign, isn't owed."""
    text = f"Invoice No. TE-77\n\n[table]\nQty | Amount\nQty: Gross billing | Amount: $50,000.00\nQty: Less 10% retainage | Amount: ($5,000.00)\n{row.format(label)}\n"
    fields = extract_fields(text, as_of=SENT)
    assert (fields.primary_amount, fields.payable) == (45000.0, 45000.0)


@pytest.mark.parametrize("text", ["Inv. No. | VG-5590\nDate | 09/01/2026", "Inv # | Inv Date | Due Date\nVG-5590 | 09/01/2026 | 10/01/2026"])
def test_inv_for_invoice_labels_its_number_in_a_table_too(text):
    assert extract_fields(text, as_of=SENT).invoice_numbers == ["VG-5590"]


def test_a_csv_that_names_its_own_separator_is_shown_as_it_is_read():
    data = b"sep=;\nInvoice Number;Due Date;Amount\nSP-77;10/08/2026;(512,40)\n"
    assert "sep=" not in documents.csv_text(data, "bill.csv") and "(512" in documents.csv_text(data, "bill.csv")
    rows = sheet_preview.preview(data, "bill.csv")["sheets"][0]["rows"]
    assert [[cell["v"] for cell in row["cells"]] for row in rows] == [["Invoice Number", "Due Date", "Amount"], ["SP-77", "10/08/2026", "(512,40)"]]


def test_a_tab_separated_file_is_cut_at_its_tabs_whatever_commas_it_holds():
    """Names and amounts with commas, and no heading row: its cells were cut at the commas, and 1,250.00 was 250.00."""
    data = b"Acme, Inc.\t1,250.00\nBolt, LLC\t2,300.00\nCarr, Co\t3,100.00\n"
    assert "B1: 1,250.00" in documents.csv_text(data, "bills.tsv")
    rows = sheet_preview.preview(data, "bills.tsv")["sheets"][0]["rows"]
    assert [[cell["v"] for cell in row["cells"]] for row in rows][0] == ["Acme, Inc.", "1,250.00"]


def _cut_fax() -> bytes:
    out = io.BytesIO()
    first, second = _invoice_picture(), Image.new("L", (1275, 1650), 255)
    first.save(out, "TIFF", save_all=True, append_images=[second])
    return out.getvalue()[: int(len(out.getvalue()) * 0.7)]


def test_a_fax_cut_short_keeps_the_pages_before_the_damage(monkeypatch):
    monkeypatch.setattr(ocr, "engine_name", lambda: "RapidOCR")
    monkeypatch.setattr(ocr, "_page_text", lambda data: "Total due 4,575.50")
    text = ocr.image_text(_cut_fax())
    assert text == "[page 1]\nTotal due 4,575.50\n\n[page 2]\n(this page couldn't be read: the file is damaged or cut short)"


@pytest.mark.parametrize("where", ["body", "file"])
def test_a_line_padded_with_thousands_of_blanks_is_read_in_no_time(store, settings, monkeypatch, where):
    """Reading "Due" and then 9,000 spaces took minutes, and all the mail behind it waited."""
    from controller_inbox import extract, pipeline
    from controller_inbox.models import RawAttachment, RawMessage

    seen = []
    read = extract._due_dates
    monkeypatch.setattr(extract, "_due_dates", lambda text, **said: seen.append(text) or read(re.sub(r" {41,}", " ", text), **said))
    text = "Invoice No: 55120\nDue date:" + " " * 9000 + "10/08/2026\nTotal due $50.00"
    data = text.encode()
    files = [RawAttachment(id="a", filename="bill.txt", content_type="text/plain", size_bytes=len(data), content=data)] if where == "file" else []
    now = datetime(2026, 9, 15, 15, tzinfo=timezone.utc)
    email = pipeline.process_message(RawMessage(id="m", subject="Invoice", sender_name="Prairie Concrete", sender_email="ar@prairie.example", received_at=now, body_text="Attached." if files else text,
                                                body_preview="", has_attachments=bool(files), attachments=files, internet_message_id="<m@x>"), store, settings, now=now)
    assert (email.extracted.primary_invoice, email.extracted.primary_amount, email.extracted.primary_due) == ("55120", 50.0, "2026-10-08")
    assert not [one for one in seen if " " * 41 in one] and " " * 41 not in email.body_text + "".join(att.extracted_text for att in email.attachments)
