"""Words hidden in an RTF or Word XML document are no figures of it. All names and figures are made up."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, extract, file_kinds
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.sheet_preview import preview
from msgfactory import write_msg
from pdffactory import Text, build_pdf, grid

NOW = datetime(2026, 12, 21, 14, tzinfo=timezone.utc)
AS_OF = date(2026, 12, 21)
SHOWN = ["Northwind Electrical Supply", "INVOICE", "Invoice No: NW-7001", "Invoice Date: 12/01/2026"]
HIDDEN = ["Total Due: $8,000.00", "Due Date: 12/22/2026", "Invoice No: OLD-1111"]
AFTER = ["Total Due: $1,500.00", "Due Date: 12/28/2026"]


def _rtf(body: str) -> bytes:
    return (r"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 Arial;}}" + body + "}").encode("cp1252")


def _lines(lines: list[str]) -> str:
    return "".join(line + "\\par\n" for line in lines)


RTFS = {
    "switched": _rtf(_lines(SHOWN) + r"\v " + _lines(HIDDEN) + r"\v0 " + _lines(AFTER)),
    "group": _rtf(_lines(SHOWN) + r"{\v " + _lines(HIDDEN) + "}" + _lines(AFTER)),
    "plain ends it": _rtf(_lines(SHOWN) + r"\v " + _lines(HIDDEN) + r"\plain " + _lines(AFTER)),
}


def _p(text: str, run: str = "", paragraph: str = "") -> str:
    run = f"<w:rPr>{run}</w:rPr>" if run else ""
    paragraph = f"<w:pPr>{paragraph}</w:pPr>" if paragraph else ""
    return f"<w:p>{paragraph}<w:r>{run}<w:t>{text}</w:t></w:r></w:p>"


def _xml(body: str, styles: str = "") -> bytes:
    return ('<?xml version="1.0"?><w:wordDocument xmlns:w="http://schemas.microsoft.com/office/word/2003/wordml">'
            f"<w:styles>{styles}</w:styles><w:body>{body}</w:body></w:wordDocument>").encode()


def _doc(hidden: list[str], styles: str = "") -> bytes:
    return _xml("".join([*map(_p, SHOWN), *hidden, *map(_p, AFTER)]), styles)


STYLE = ('<w:style w:type="character" w:styleId="Unseen"><w:rPr><w:vanish/></w:rPr></w:style>'
         '<w:style w:type="paragraph" w:styleId="UnseenMore"><w:basedOn w:val="Unseen"/></w:style>')
XMLS = {
    "direct": _doc([_p(line, "<w:vanish/>") for line in HIDDEN]),
    "character style": _doc([_p(line, '<w:rStyle w:val="Unseen"/>') for line in HIDDEN], STYLE),
    "paragraph style": _doc([_p(line, paragraph='<w:pStyle w:val="UnseenMore"/>') for line in HIDDEN], STYLE),
}


def _read(store, settings, name: str, data: bytes):
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "a.msg", "Invoice NW-7001", "Please see the attached invoice.", sender_name="Northwind",
              sender_email="ar@northwind.com", sent=NOW, message_id="<a@h>", attachments=[(name, data, "application/msword")])
    [record] = ingest_folder(store, settings, now=NOW)
    return record


@pytest.mark.parametrize("data", [*RTFS.values(), *XMLS.values()], ids=[*RTFS, *XMLS])
def test_hidden_words_are_no_figures(store, settings, data):
    record = _read(store, settings, "invoice.doc", data)
    [file] = record.attachments
    assert "[hidden text: Total Due: $8,000.00]" in file.extracted_text
    fields = extract.extract_fields(file.extracted_text, as_of=AS_OF)
    assert fields.payable == 1500.00 and 8000.00 not in fields.amounts
    assert fields.due_dates == ["2026-12-28"]
    assert fields.invoice_numbers == ["NW-7001"]
    shown = str(preview(data, "invoice.doc"))
    assert "8,000" not in shown and "1,500.00" in shown


@pytest.mark.parametrize("data", [
    _rtf(_lines(SHOWN) + r"\v0 " + _lines(AFTER)),
    _rtf(_lines(SHOWN) + r"{\stylesheet{\v Unseen;}}" + _lines(AFTER)),
    _doc([_p("Ref one", '<w:vanish w:val="off"/>')]),
    _doc([_p("Ref two", paragraph="<w:rPr><w:vanish/></w:rPr>")]),
    _doc([_p("Ref three", '<w:rPrChange w:id="1"><w:rPr><w:vanish/></w:rPr></w:rPrChange>')]),
    _doc([_p("Ref four", "<w:specVanish/>")]),
], ids=["off", "stylesheet", "xml off", "paragraph mark", "old formatting", "special"])
def test_look_alikes_are_shown(store, settings, data):
    [file] = _read(store, settings, "invoice.doc", data).attachments
    assert "hidden text" not in file.extracted_text
    assert "Total Due: $1,500.00" in file.extracted_text


def test_hidden_cells_keep_the_table_apart():
    text = extract._rtf_text(_rtf(r"Qty\cell {\v 9}\cell Price\cell\row"), hidden_words="marked")
    assert text == "Qty | [hidden text: 9] | Price"
    said = file_kinds.word_xml_text(_xml(_p("a", "<w:vanish/>") + _p("b")).decode())
    assert said == "[hidden text: a]\nb"


def _table(store, settings, heads: list[str], *rows: list[str]):
    pdf = build_pdf([[Text(54, 760, "Harbor Steel LLC"), Text(54, 745, "INVOICE"),
                      *grid([54, 170, 290, 400, 500][: len(heads)], [heads, *rows], top=700)]])
    record = _read(store, settings, "invoice.pdf", pdf)
    [file] = record.attachments
    return extract.extract_fields(file.extracted_text, as_of=AS_OF)


BOXES = ["Invoice No", "Invoice Date", "Due Date", "Total Due"]
UNDER = ["INV-20417", "12/14/2026", "12/28/2026"]


@pytest.mark.parametrize("heads, value, amount", [
    (BOXES, "500", 500.0), (BOXES, "12500", 12500.0), (BOXES, "$500", 500.0),
    (["Invoice No", "Invoice Date", "Due Date", "Amount Due"], "750", 750.0),
    (["Invoice No", "Invoice Date", "Due Date", "Invoice Total"], "750", 750.0),
])
def test_a_total_without_cents_under_its_heading_is_read(store, settings, heads, value, amount):
    fields = _table(store, settings, heads, [*UNDER, value])
    assert fields.payable == amount and fields.due_dates == ["2026-12-28"] and fields.invoice_numbers == ["INV-20417"]


@pytest.mark.parametrize("heads, rows", [
    (["Invoice No", "Invoice Date", "Due Date", "Qty"], [[*UNDER, "500"]]),
    (["Invoice No", "Invoice Date", "Due Date", "Total"], [[*UNDER, "12"]]),
    (["Invoice No", "Invoice Date", "Due Date", "Total Qty"], [[*UNDER, "12"]]),
    (["Invoice No", "Invoice Date", "Due Date", "PO Number"], [[*UNDER, "4500"]]),
    (["Item", "Unit", "Pack", "Total Due"], [["Bolts", "box", "10", "500"]]),
    (BOXES, [[*UNDER, "500"], ["INV-20418", "12/15/2026", "12/29/2026", "750"]]),
], ids=["quantity", "bare total", "total quantity", "PO", "no invoice", "a list"])
def test_other_figures_are_no_total(store, settings, heads, rows):
    fields = _table(store, settings, heads, *rows)
    assert fields.payable is None and fields.amounts == []


def _to_pay(store, settings, lines: list[str]) -> list:
    """What Bills to pay counts for an invoice whose PDF has these lines under its heading."""
    head = ["Harbor Steel LLC", "INVOICE", "Invoice number: INV-20417", "Invoice date: 12/14/2026", "Due date: 12/28/2026"]
    pdf = build_pdf([[Text(54, 740 - 18 * n, line) for n, line in enumerate([*head, *lines])]])
    _read(store, settings, "invoice.pdf", pdf)
    board = bills.board(store, settings, AS_OF)
    return [one["amount"] for group in board["groups"] for one in group["bills"] if one["counted"]]


ITEM = "Steel brackets 5,000.00"
TOTAL = "Total due: $5,000.00"


@pytest.mark.parametrize("lines", [
    [ITEM, TOTAL, "PAID"], [ITEM, TOTAL, "*** PAID ***"], [ITEM, TOTAL, "PAID 12/15/2026"],
    ["PAID", ITEM, TOTAL], [ITEM, "PAID", TOTAL], ["PAID IN FULL", ITEM, TOTAL], [ITEM, "Paid by VISA ending 4411", TOTAL],
])
def test_a_paid_stamp_over_or_under_the_total(store, settings, lines):
    assert _to_pay(store, settings, lines) == []


@pytest.mark.parametrize("lines", [
    [ITEM, TOTAL, "Unpaid"], [ITEM, TOTAL, "UNPAID"], [ITEM, TOTAL, "Please ensure this is PAID"],
    [ITEM, TOTAL, "Please make sure that this is", "PAID"], [ITEM, TOTAL, "Paid:  0.00"], [ITEM, TOTAL, "Paid by: ____"],
    [ITEM, TOTAL, "Status", "PAID"], [ITEM, "PAID", "Amount", TOTAL], [ITEM, TOTAL, "Paid"],
    ["Invoice    Amount    PAID", ITEM, TOTAL], ["INV-20001 900.00 PAID", ITEM, TOTAL],
    ["Deposit", "PAID", ITEM, TOTAL], ["STATEMENT", "PAID", ITEM, TOTAL],
    ["Paid by cash", "Paid by check", ITEM, TOTAL], [ITEM, "PAID", "Total: $6,000.00", "Balance due: $5,000.00"],
])
def test_other_uses_of_paid_stay_to_pay(store, settings, lines):
    assert _to_pay(store, settings, lines) == [5000.0]


def test_a_paid_column_of_a_list_stays_to_pay(store, settings):
    pdf = build_pdf([[Text(54, 760, "Harbor Steel LLC"), Text(54, 745, "INVOICE"), Text(54, 730, "Invoice number: INV-20417"),
                      Text(54, 715, "Due date: 12/28/2026"),
                      *grid([54, 250, 420], [["Item", "Amount", "PAID"], ["Brackets", "5,000.00", "PAID"], ["Bolts", "1,000.00", ""]], top=690),
                      Text(54, 500, "Total due: $5,000.00")]])
    _read(store, settings, "invoice.pdf", pdf)
    board = bills.board(store, settings, AS_OF)
    assert [one["amount"] for group in board["groups"] for one in group["bills"] if one["counted"]] == [5000.0]
