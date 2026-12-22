"""A bill's amount and days as French suppliers and spreadsheets write them, and why a bill shows no amount."""

from __future__ import annotations

import io
from datetime import date
from email.message import EmailMessage

import pytest
from openpyxl import Workbook

from controller_inbox.extract import extract_fields
from controller_inbox.folder_mail import ingest_folder
from pdffactory import Text, build_pdf

TODAY = date(2026, 12, 22)


def _book(rows, change=None) -> bytes:
    book = Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    if change:
        change(sheet)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _mail(store, settings, name, data, *, subject="Invoice 2201", body="Please find it attached.\n"):
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "Maya Chen <billing@taz.com>"
    message["Date"] = "Tue, 22 Dec 2026 09:00:00 -0500"
    message.set_content(body)
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    (settings.inbox_incoming / "one.eml").write_bytes(message.as_bytes())
    return ingest_folder(store, settings)[0]


@pytest.mark.parametrize("figure", ["1 234,56", "1\u202f234,56", "1\u00a0234,56"])
def test_a_total_ttc_in_a_sheet_is_read_without_the_word_facture(store, settings, figure):
    email = _mail(store, settings, "bill.xlsx", _book([["Total TTC", figure]]))
    assert email.extracted.primary_amount == 1234.56


def test_a_total_ttc_in_a_pdf_is_read_without_the_word_facture(store, settings):
    pdf = build_pdf([[Text(72, 700, "Invoice 2201"), Text(72, 660, "Total TTC"), Text(400, 660, "1 234,56")]])
    assert _mail(store, settings, "bill.pdf", pdf).extracted.primary_amount == 1234.56


@pytest.mark.parametrize("line", ["Qty 3 500,00 €", "Qté : 3 500,00 €", "Quantity 3 500,00 EUR"])
def test_a_quantity_before_a_price_is_not_its_thousands(line):
    assert 3500.0 not in extract_fields(line, as_of=TODAY).amounts


@pytest.mark.parametrize("line", ["page 1 234", "Total TTC page 1 234", "Tel 01 23 45 67 89", "Total TTC | 1 234"])
def test_spaced_digits_without_cents_are_no_amount(line):
    assert extract_fields(line, as_of=TODAY).amounts == []
