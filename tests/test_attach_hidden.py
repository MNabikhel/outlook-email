"""Word text marked hidden is never an amount, a day or an invoice number, and still counts for payment fraud; a zip's
damaged file is named on the email's line. All names and figures are made up."""

from __future__ import annotations

import io
import os
import time
import zipfile
from datetime import datetime, timezone

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE

from controller_inbox.folder_mail import ingest_folder
from controller_inbox.sheet_preview import docx_blocks
from msgfactory import write_msg

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
NOW = datetime(2026, 9, 28, 16, tzinfo=timezone.utc)


def _bill(extra) -> bytes:
    document = Document()
    for line in ("Northwind Electrical Supply", "INVOICE", "Invoice No: NW-7001", "Invoice Date: 09/01/2026"):
        document.add_paragraph(line)
    extra(document)
    document.add_paragraph("Total Due: $1,500.00")
    document.add_paragraph("Due Date: 10/15/2026")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _mail(store, settings, files, body="Attached."):
    write_msg(settings.inbox_incoming / "m.msg", "Invoice NW-7001", body, sender_name="Northwind",
              sender_email="ar@northwind.com", attachments=files)
    old = time.time() - 60
    os.utime(settings.inbox_incoming / "m.msg", (old, old))
    [record] = ingest_folder(store, settings, now=NOW)
    return record


HIDDEN_LINES = ("Total Due: $8,000.00", "Due Date: 09/29/2026", "Invoice No: OLD-1111")


def _direct(document):
    for line in HIDDEN_LINES:
        document.add_paragraph().add_run(line).font.hidden = True


def _character_style(document):
    base = document.styles.add_style("Unseen", WD_STYLE_TYPE.CHARACTER)
    base.font.hidden = True
    child = document.styles.add_style("Unseen More", WD_STYLE_TYPE.CHARACTER)
    child.base_style = base
    for line in HIDDEN_LINES:
        document.add_paragraph().add_run(line, style=child)


def _paragraph_style(document):
    style = document.styles.add_style("Old Figures", WD_STYLE_TYPE.PARAGRAPH)
    style.font.hidden = True
    for line in HIDDEN_LINES:
        document.add_paragraph(line, style=style)


def _table(document):
    table = document.add_table(rows=len(HIDDEN_LINES), cols=2)
    for row, line in zip(table.rows, HIDDEN_LINES):
        for cell, words in zip(row.cells, line.split(": ")):
            cell.paragraphs[0].add_run(words).font.hidden = True


def _header(document):
    header = document.sections[0].header
    for line in HIDDEN_LINES:
        header.add_paragraph().add_run(line).font.hidden = True


@pytest.mark.parametrize("hide", [_direct, _character_style, _paragraph_style, _table, _header])
def test_hidden_word_text_is_no_amount_day_or_number(store, settings, hide):
    data = _bill(hide)
    record = _mail(store, settings, [("inv.docx", data, DOCX)])
    for fields in (record.extracted, record.attachments[0].extracted_fields):
        assert fields.primary_amount == 1500.0
        assert fields.amounts == [1500.0]
        assert fields.due_dates == ["2026-10-15"]
        assert fields.invoice_numbers == ["NW-7001"]
    assert "8,000" not in record.summary
    assert "8,000" not in str(docx_blocks(data)) and "OLD-1111" not in str(docx_blocks(data))
    assert "1,500.00" in str(docx_blocks(data))


def _vanish_off(document):
    run = document.add_paragraph().add_run("Retainer: $700.00")
    run.font.hidden = False


def _small_and_white(document):
    from docx.shared import Pt, RGBColor

    run = document.add_paragraph().add_run("Retainer: $700.00")
    run.font.size = Pt(1)
    run.font.color.rgb = RGBColor(255, 255, 255)


def _style_shown_again(document):
    style = document.styles.add_style("Old Figures", WD_STYLE_TYPE.PARAGRAPH)
    style.font.hidden = True
    document.add_paragraph(style=style).add_run("Retainer: $700.00").font.hidden = False


def _only_the_mark(document):
    from docx.oxml.ns import qn

    paragraph = document.add_paragraph("Retainer: $700.00")
    mark = paragraph._p.get_or_add_pPr()
    properties = mark.makeelement(qn("w:rPr"), {})
    properties.append(mark.makeelement(qn("w:vanish"), {}))
    mark.append(properties)


@pytest.mark.parametrize("shown", [_vanish_off, _small_and_white, _style_shown_again, _only_the_mark])
def test_look_alikes_are_still_read(store, settings, shown):
    data = _bill(shown)
    record = _mail(store, settings, [("inv.docx", data, DOCX)])
    assert 700.0 in record.attachments[0].extracted_fields.amounts
    assert "700.00" in str(docx_blocks(data))


@pytest.mark.parametrize("hidden", [False, True])
def test_a_hidden_bank_change_is_checked_as_a_shown_one_is(store, settings, hidden):
    def add(document):
        document.add_paragraph().add_run(
            "URGENT: our bank details have changed. Please send all future payments to our new account today. "
            "Do not call. Routing number 021000021, account number 123456789012."
        ).font.hidden = hidden

    record = _mail(store, settings, [("inv.docx", _bill(add), DOCX)])
    assert "bank_change_caution" in record.flags


GOOD = b"Northwind Electrical Supply\nINVOICE\nInvoice No: NW-7001\nTotal Due: $1,500.00"


def _damaged_docx() -> bytes:
    data = _bill(lambda document: None)
    return data[: len(data) // 2]


def _zip(*files) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files:
            archive.writestr(name, data)
    return out.getvalue()


@pytest.mark.parametrize("files", [
    [("scan.docx", _damaged_docx())],
    [("inv.txt", GOOD), ("scan.docx", _damaged_docx())],
    [("inner.zip", _zip(("scan.docx", _damaged_docx())))],
])
def test_a_damaged_file_in_a_zip_is_named_on_the_line(store, settings, files):
    record = _mail(store, settings, [("docs.zip", _zip(*files), "application/zip")])
    assert "Couldn't read" in record.summary and "scan.docx" in record.summary


def test_a_sound_zip_says_nothing(store, settings):
    record = _mail(store, settings, [("docs.zip", _zip(("inv.txt", GOOD), ("inner.zip", _zip(("a.txt", GOOD)))), "application/zip")])
    assert "Couldn't read" not in record.summary


def _broken_entry(*good) -> bytes:
    """A zip whose "scan.pdf" no longer matches its check value, beside any ``good`` files."""
    data = _zip(*good, ("scan.pdf", b"%PDF-1.4 " + b"A" * 200))
    return data.replace(b"A" * 200, b"B" * 200)


@pytest.mark.parametrize("data", [
    _broken_entry(),
    _broken_entry(("inv.txt", GOOD)),
    _zip(("inner.zip", _broken_entry())),
])
def test_an_entry_that_cannot_be_unpacked_is_named_on_the_line(store, settings, data):
    record = _mail(store, settings, [("docs.zip", data, "application/zip")])
    assert "Couldn't read" in record.summary and "scan.pdf" in record.summary


def test_a_hidden_line_of_a_statement_is_not_listed_or_added(store, settings):
    from controller_inbox import statements

    def statement(hidden):
        document = Document()
        document.add_paragraph("Northwind Electrical Supply")
        document.add_paragraph("STATEMENT OF ACCOUNT")
        document.add_paragraph("Statement Date: 09/20/2026")
        table = document.add_table(rows=1, cols=3)
        for cell, words in zip(table.rows[0].cells, ("Invoice", "Date", "Amount")):
            cell.text = words
        for number, amount in (("NW-7001", "$1,500.00"), ("NW-7002", "$250.00"), ("NW-6000", "$8,000.00")):
            for cell, words in zip(table.add_row().cells, (number, "09/01/2026", amount)):
                cell.paragraphs[0].add_run(words).font.hidden = hidden and number == "NW-6000"
        document.add_paragraph("Balance Due: $1,750.00")
        out = io.BytesIO()
        document.save(out)
        return out.getvalue()

    record = _mail(store, settings, [("statement.docx", statement(True), DOCX)], body="Our statement is attached.")
    assert record.category.value == "vendor_statement"
    assert statements.listed(record) == 2
    assert 8000.0 not in record.extracted.amounts


def test_a_shown_label_with_hidden_digits_still_names_an_account(store, settings):
    from controller_inbox.extract import extract_fields
    from controller_inbox.documents import docx_text

    def add(document):
        paragraph = document.add_paragraph("Account number: ")
        paragraph.add_run("123456789012").font.hidden = True

    assert extract_fields(docx_text(_bill(add)), as_of=NOW.date()).account_last4 == ["9012"]
