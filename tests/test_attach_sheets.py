"""Spreadsheets sent as attachments: what Today and the email say about them."""

from __future__ import annotations

import io
from datetime import date
from email.message import EmailMessage

from openpyxl import Workbook

from controller_inbox import services
from controller_inbox.folder_mail import ingest_folder

TODAY = date(2026, 12, 22)


def _book(rows, change=None) -> bytes:
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    if change:
        change(book, sheet)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _mail(store, settings, name, data, *, subject="Monthly report", body="Hi,\n\nHere is the report.\n\nThanks\nMaya"):
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "Maya Chen <maya@taz.com>"
    message["Date"] = "Tue, 22 Dec 2026 09:00:00 -0500"
    message.set_content(body)
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    (settings.inbox_incoming / "one.eml").write_bytes(message.as_bytes())
    return ingest_folder(store, settings)[0]


def _today_amounts(store, settings):
    payload = services.digest_now(store, settings, TODAY, whole=True)
    return [row["amount_label"] for row in [*payload["focus"], *payload["came"]["filed"]] if row["amount_label"]]


REPORT = [["Department", "Total"], ["Sales", 4200], ["Operations", 3100], ["Total", 7300]]


def test_a_colleagues_report_with_a_total_row_shows_no_amount(store, settings):
    email = _mail(store, settings, "report.xlsx", _book(REPORT))
    assert email.extracted.primary_amount is None
    assert "$" not in email.summary
    assert _today_amounts(store, settings) == []


def test_a_csv_report_shows_no_amount_either(store, settings):
    email = _mail(store, settings, "report.csv", b"Account,Balance\nCash,12500.00\nReceivable,8000.25\nTotal,20500.25\n")
    assert email.extracted.primary_amount is None
    assert _today_amounts(store, settings) == []


def test_an_amount_the_email_itself_says_stays(store, settings):
    email = _mail(store, settings, "report.xlsx", _book(REPORT), body="Hi,\n\nPlease approve the total of $500.00.\n\nMaya")
    assert email.extracted.primary_amount == 500.0


INVOICE = [
    ["Harbor Packaging LLC"], ["INVOICE"], ["Invoice Number", "HP-2291"], ["Invoice Date", date(2026, 12, 18)],
    ["Due Date", date(2027, 1, 17)], [], ["Description", "Qty", "Price", "Amount"], ["Cartons", 100, 4.5, 450],
    ["Tape", 20, 3, 60], ["Total Due", None, None, 510],
]


def test_a_spreadsheet_invoice_keeps_its_total(store, settings):
    email = _mail(store, settings, "HP-2291.xlsx", _book(INVOICE), subject="Invoice HP-2291", body="Attached is our invoice.")
    fields = email.extracted
    assert (fields.primary_invoice, fields.primary_amount, fields.primary_due) == ("HP-2291", 510.0, "2027-01-17")


def test_a_report_sent_for_information_shows_no_amount(store, settings):
    _mail(store, settings, "report.xlsx", _book(REPORT), subject="FYI", body="Hi, FYI the numbers.\n\nMaya")
    assert _today_amounts(store, settings) == []


def test_a_quantity_beside_the_total_due_is_not_taken_for_it(store, settings):
    rows = [*INVOICE[:-1], ["Total Due", 120, None, 510.5]]
    email = _mail(store, settings, "HP-2291.xlsx", _book(rows), subject="Invoice HP-2291", body="Attached is our invoice.")
    assert email.extracted.primary_amount != 120


def test_a_csv_invoice_with_a_whole_total_keeps_it(store, settings):
    data = b"INVOICE,HP-2292\nDescription,Amount\nCartons,450\nInvoice Total,450\n"
    email = _mail(store, settings, "HP-2292.csv", data, subject="Invoice HP-2292", body="Attached is our invoice.")
    assert email.extracted.primary_amount == 450.0
