"""Words hidden in an RTF or Word XML document are no figures of it. All names and figures are made up."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import extract, file_kinds
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.sheet_preview import preview
from msgfactory import write_msg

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
