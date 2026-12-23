"""A bill's amount and days as French suppliers and spreadsheets write them, and why a bill shows no amount."""

from __future__ import annotations

import io
import re
from datetime import date
from email.message import EmailMessage

import pytest
from openpyxl import Workbook

from controller_inbox import services
from controller_inbox.documents import xlsx_text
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


def test_a_due_date_typed_as_a_plain_number_is_read(store, settings):
    rows = [["Invoice 2201"], ["Invoice Date", 46374], ["Due Date", 46404], ["Total Due", 500]]
    email = _mail(store, settings, "bill.xlsx", _book(rows))
    assert email.extracted.due_dates[0] == "2027-01-17"
    assert email.extracted.primary_amount == 500


def test_a_plain_number_under_a_due_date_heading_is_read(store, settings):
    rows = [["Invoice No", "Invoice Date", "Due Date", "Terms"], ["2201", 46374, 46404, "Net 30"]]
    assert _mail(store, settings, "bill.xlsx", _book(rows)).extracted.due_dates == ["2027-01-17"]


@pytest.mark.parametrize(
    "rows",
    [
        [["Amount", 46374]],
        [["Amount Due", 46374]],
        [["PO Number", 46000]],
        [["Account", 46000]],
        [["Due", 46374]],
        [["Due Date", 12]],
        [["Due Date", 99999]],
        [["Due Date", 46374.5]],
        [["Amount"], [46374]],
        [["Due Date", "Amount"], [None, 46374]],
        [["Due Date"], ["PO Number", 46374]],
    ],
)
def test_a_number_that_is_no_date_stays_a_number(rows):
    text = xlsx_text(_book(rows))
    assert not re.search(r"\b20\d\d-\d\d-\d\d\b", text)


def test_a_number_already_shown_with_a_format_is_left_as_it_is():
    text = xlsx_text(_book([["Due Date", 46374]], lambda sheet: setattr(sheet["B1"], "number_format", "#,##0.00")))
    assert "2026-" not in text


def _formula(sheet):
    sheet["B2"] = "=SUM(B3:B4)"


def _lines(store, settings):
    payload = services.digest_now(store, settings, TODAY, whole=True)
    return [row["summary"] for row in [*payload["focus"], *payload["came"]["filed"]]]


@pytest.mark.parametrize("rows", [[["Invoice 2201"], ["Total Due", None]], [["Invoice 2201"], ["Item", "Qty", "Amount"], ["Audit", 1, 5], ["Total", None, "=SUM(C3:C3)"]]])
def test_a_total_that_is_a_formula_with_no_saved_value_is_said(store, settings, rows):
    change = _formula if len(rows) == 2 else None
    email = _mail(store, settings, "bill.xlsx", _book(rows, change))
    assert email.extracted.primary_amount is None
    assert "No amount: the total in bill.xlsx is a formula with no saved value" in email.summary
    assert email.summary in _lines(store, settings)


@pytest.mark.parametrize(
    "name,data",
    [
        ("cm.xlsx", _book([["CREDIT MEMO CM-7"], ["Total Credit", "(405.94)"]])),
        ("cm.pdf", build_pdf([[Text(72, 700, "CREDIT MEMO CM-7"), Text(72, 660, "Total Credit (405.94)")]])),
    ],
)
def test_a_bracketed_credit_total_is_said(store, settings, name, data):
    email = _mail(store, settings, name, data, subject="Credit memo CM-7")
    assert email.extracted.primary_amount is None
    assert "No amount to pay: it is a credit of (405.94)." in email.summary


@pytest.mark.parametrize(
    "rows",
    [
        [["Invoice 2201"], ["Total Due", 500]],
        [["Invoice 2201"], ["Notes", "=A1"]],
        [["Invoice 2201"], ["Subtotal", "(405.94)"]],
    ],
)
def test_no_reason_is_given_where_there_is_none(store, settings, rows):
    assert "No amount" not in _mail(store, settings, "bill.xlsx", _book(rows)).summary
