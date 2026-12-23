"""An attachment is read as what it is, with all it says: the words around a table in a web page saved as .xls, Word's
footnotes and content controls, RTF or a web page named .doc, a whole XML file. What can't be read says which kind it is."""

from __future__ import annotations

import io
import struct
import time
import zipfile

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import OxmlElement, parse_xml
from fastapi.testclient import TestClient

from controller_inbox import file_kinds, sheet_preview, table_lookup, web
from controller_inbox.extract import extract_text_from_bytes
from controller_inbox.folder_mail import READER_KEY, ingest_folder, reread_attachments
from helpers import PAGE

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
CHANGED = "We have changed our bank details. Please send all future payments to our new bank account."
INVOICE_PAGE = (
    "<html><head><title>Export</title><style>td{color:red}</style></head><body><h1>Northwind Supply</h1><p>Invoice <b>INV</b>-4410</p>"
    f"<p>{CHANGED}</p><table><caption>Lines</caption><tr><th>Item</th><th>Amount</th></tr><tr><td>Pipe</td><td>$9,870.00</td></tr></table>"
    "Freight is extra.<br>Total due: $10,020.00<p>Due date: October 12, 2026</p></body></html>"
).encode()
RTF = rb"{\rtf1\ansi\ansicpg1252 INVOICE INV-7100\par Total due: {\fs20\deleted\revauthdel1 $12,500.00}{\revised $10,250.00}\par " + CHANGED.encode() + rb"\par}"


def text_of(name: str, data: bytes, kind: str = "") -> str:
    return extract_text_from_bytes(name, kind, data)


def saved(document) -> bytes:
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def ole(**streams: bytes) -> bytes:
    """An OLE file holding these streams, as Word and Excel 97-2003 files and protected newer ones are."""
    names, body, fat = list(streams), b"", [0xFFFFFFFD]
    entries = [struct.pack("<64sHBBIII16sIQQIII", "Root Entry".encode("utf-16-le"), 22, 5, 1, 0xFFFFFFFF, 0xFFFFFFFF, 1, b"", 0, 0, 0, 0xFFFFFFFE, 0, 0)]
    sectors = [streams[name].ljust(4096, b"\0") for name in names]
    sectors = [data + b"\0" * (-len(data) % 512) for data in sectors]
    first = 1 + (len(names) // 4 + 1)
    start = first
    for at, (name, data) in enumerate(zip(names, sectors), start=1):
        after = at + 1 if at < len(names) else 0xFFFFFFFF
        entries.append(struct.pack("<64sHBBIII16sIQQIII", name.encode("utf-16-le"), 2 * len(name) + 2, 2, 1, 0xFFFFFFFF, after, 0xFFFFFFFF, b"", 0, 0, 0, start, len(data), 0))
        body += data
        start += len(data) // 512
    fat += [*range(2, first), 0xFFFFFFFE]
    at = first
    for data in sectors:
        size = len(data) // 512
        fat += [*range(at + 1, at + size), 0xFFFFFFFE]
        at += size
    head = file_kinds.OLE + b"\0" * 16 + struct.pack("<HHHHH6sIIIIIIIII", 0x3E, 3, 0xFFFE, 9, 6, b"", 0, 1, 1, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0)
    head += struct.pack("<109I", 0, *[0xFFFFFFFF] * 108)
    table = struct.pack(f"<{len(fat)}I", *fat).ljust(512, b"\xff")
    folder = b"".join(entries).ljust((first - 1) * 512, b"\0")
    return head + table + folder + body


OLD_WORD = ole(WordDocument=struct.pack("<HH6xH", 0xA5EC, 0xC1, 0) + CHANGED.encode())


def filed(store, settings, name: str, data: bytes):
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Ann Lee <ann@northwindsupply.com>", "ap@taz.com", "Documents"
    message["Date"], message["Message-ID"] = "Mon, 21 Sep 2026 08:00:00 -0400", f"<{name}@northwindsupply.com>"
    message.set_content("Hi, please see the attached.")
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    settings.ensure_data_dir()
    (settings.inbox_incoming / "m.eml").write_bytes(bytes(message))
    ingest_folder(store, settings)
    (email,) = store.list_emails(limit=5)
    return email


# A web page saved as .xls ------------------------------------------------------------------------


def test_what_a_web_page_named_xls_says_around_its_table_is_read_in_its_place():
    text = text_of("invoice.xls", INVOICE_PAGE)
    lines = [line for line in text.splitlines() if line]
    assert lines == [
        "Northwind Supply", "Invoice INV-4410", CHANGED, "Lines", '[sheet "invoice.xls" A1:B2]', "A1: Item | B1: Amount",
        "A2 (Item): Pipe | B2 (Amount): $9,870.00", "Freight is extra.", "Total due: $10,020.00", "Due date: October 12, 2026",
    ]
    (table,) = table_lookup.tables_in(text)
    assert len(table.rows) == 1


def test_a_bank_change_beside_the_table_of_an_xls_web_page_is_warned_of(store, settings):
    email = filed(store, settings, "invoice.xls", INVOICE_PAGE)
    assert "bank_change_caution" in email.flags and email.extracted.invoice_numbers == ["INV-4410"]
    assert email.attachments[0].extracted_fields.primary_amount == 10_020.00 and email.extracted.due_dates == ["2026-10-12"]


def test_only_blanks_between_two_tables_still_joins_a_header_table_to_its_rows():
    head, rows = "<table><tr><th>Vendor</th><th>Amount</th></tr></table>", "<table><tr><td>Contoso</td><td>800.00</td></tr></table>"
    assert "A2 (Vendor): Contoso | B2 (Amount): 800.00" in text_of("a.xls", f"<html><body>{head}\n&nbsp;\n{rows}</body></html>".encode())


def test_the_settings_of_an_xml_workbook_are_not_its_text():
    book = (
        b'<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"><DocumentProperties><Author>Sam</Author>'
        b"</DocumentProperties><Worksheet><Table><Row><Cell><Data>Vendor</Data></Cell><Cell><Data>Amount</Data></Cell></Row>"
        b"<Row><Cell><Data>Acme</Data></Cell><Cell><Data>1250</Data></Cell></Row></Table><WorksheetOptions><Zoom>85</Zoom></WorksheetOptions>"
        b"</Worksheet></Workbook>"
    )
    for name in ("a.xls", "a.xml"):
        text = text_of(name, book)
        assert "A2 (Vendor): Acme" in text and "Sam" not in text and "85" not in text


def test_a_page_saved_in_one_file_is_read_as_the_page():
    page = b'MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary="b"\r\n\r\n--b\r\nContent-Type: text/html; charset="utf-8"\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n'
    page += b"<html><body><p>Remit to Acme</p><table><tr><td>Invoice</td><td>Total due</td></tr><tr><td>INV-5</td><td x=3D1>$5=\r\n,000.00</td></tr></table></body></html>\r\n--b--\r\n"
    assert "B2 (Total due): $5,000.00" in text_of("a.xls", page) and "Remit to Acme" in text_of("a.xls", page)
    assert "$5,000.00" in text_of("a.doc", page) and "MIME" not in text_of("a.doc", page)


# Word ---------------------------------------------------------------------------------------------


def with_notes(kind: str) -> bytes:
    document = Document()
    document.add_paragraph("Total due: $8,000.00").add_run()._r.append(parse_xml(f'<w:{kind}Reference {W} w:id="2"/>'))
    note = f'<w:{kind} w:id="2"><w:p><w:r><w:t>{CHANGED}</w:t></w:r></w:p></w:{kind}>'
    line = f'<w:{kind} w:type="separator" w:id="0"><w:p><w:r><w:t>SEPARATOR</w:t></w:r></w:p></w:{kind}>'
    blob = f"<w:{kind}s {W}>{line}{note}</w:{kind}s>".encode()
    package = document.part.package
    part = Part(PackURI(f"/word/{kind}s.xml"), f"application/vnd.openxmlformats-officedocument.wordprocessingml.{kind}s+xml", blob, package)
    document.part.relate_to(part, RT.FOOTNOTES if kind == "footnote" else RT.ENDNOTES)
    return saved(document)


@pytest.mark.parametrize("kind", ["footnote", "endnote"])
def test_a_word_files_notes_are_read_and_shown(kind):
    text = text_of("a.docx", with_notes(kind))
    assert text.splitlines()[0] == "Total due: $8,000.00"
    assert text.endswith(f"{kind.title()}s in the document:\n- {CHANGED}") and "SEPARATOR" not in text
    assert sheet_preview.docx_blocks(with_notes(kind))[1:] == [{"t": "h4", "text": f"{kind.title()}s"}, {"t": "li", "text": CHANGED, "num": "1."}]


def test_a_bank_change_in_a_footnote_is_warned_of(store, settings):
    assert "bank_change_caution" in filed(store, settings, "Invoice.docx", with_notes("footnote")).flags


def test_rows_in_content_controls_are_read():
    document = Document()
    table = document.add_table(rows=3, cols=2)
    for row, words in zip(table.rows, (("Description", "Amount"), ("Consulting", "$7,000.00"), ("Total due", "$7,000.00"))):
        for cell, word in zip(row.cells, words):
            cell.text = word
    for row in list(table.rows)[1:]:
        outer, inner = (parse_xml(f"<w:sdt {W}><w:sdtContent/></w:sdt>") for _ in range(2))
        row._tr.addprevious(outer)
        outer[0].append(inner)
        inner[0].append(row._tr)
    assert text_of("a.docx", saved(document)).splitlines() == ["Description | Amount", "Consulting | $7,000.00", "Total due | $7,000.00"]


def test_a_hyphen_that_doesnt_break_is_kept():
    document = Document()
    run = document.add_paragraph("Invoice INV").add_run()
    run._r.append(OxmlElement("w:noBreakHyphen"))
    run.add_text("2026, credit ")
    run._r.append(OxmlElement("w:noBreakHyphen"))
    run.add_text("$1,250.00")
    assert text_of("a.docx", saved(document)) == "Invoice INV-2026, credit -$1,250.00"
    assert sheet_preview.docx_blocks(saved(document))[0]["text"] == "Invoice INV-2026, credit -$1,250.00"


def test_the_lines_of_a_text_box_stay_apart_in_the_preview():
    document = Document()
    lines = "".join(f"<w:p><w:r><w:t>{said}</w:t></w:r></w:p>" for said in ("Amount due: $4,310.00", "Due date: October 14, 2026"))
    document.add_paragraph().add_run()._r.append(parse_xml(f"<w:pict {W}><w:txbxContent>{lines}</w:txbxContent></w:pict>"))
    assert sheet_preview.docx_blocks(saved(document))[0]["text"] == "Amount due: $4,310.00\nDue date: October 14, 2026"


@pytest.mark.parametrize("name, kind", [("a.dotx", "openxmlformats-officedocument.wordprocessingml.template"), ("a.docm", "ms-word.document.macroEnabled")])
def test_a_word_template_or_a_document_with_macros_is_read(name, kind):
    document = Document()
    document.add_paragraph(CHANGED)
    data = retyped(saved(document), "openxmlformats-officedocument.wordprocessingml.document", kind)
    assert text_of(name, data) == CHANGED and sheet_preview.preview(data, name)["blocks"][0]["text"] == CHANGED


def retyped(data: bytes, was: str, now: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w") as new:
        for name in old.namelist():
            part = old.read(name)
            new.writestr(name, part.replace(f"{was}.main+xml".encode(), f"{now}.main+xml".encode()) if name == "[Content_Types].xml" else part)
    return out.getvalue()


# .doc and RTF -------------------------------------------------------------------------------------


def test_a_doc_is_read_as_what_it_is():
    document = Document()
    document.add_paragraph("Total due: $10,250.00")
    assert "Total due: [deleted: $12,500.00]$10,250.00" in text_of("a.doc", RTF)
    assert "Total due: $10,020.00" in text_of("a.doc", INVOICE_PAGE) and "<" not in text_of("a.doc", INVOICE_PAGE)
    assert text_of("a.doc", saved(document)) == "Total due: $10,250.00"
    xml = f"<?xml version='1.0'?><?mso-application progid='Word.Document'?><w:wordDocument {W}><w:p><w:r><w:t>Total due: $10,</w:t></w:r><w:r><w:t>250.00</w:t></w:r></w:p><w:p><w:r><w:t>A &amp; B</w:t></w:r></w:p></w:wordDocument>"
    assert text_of("a.doc", xml.encode()) == "Total due: $10,250.00\nA & B"
    assert text_of("a.doc", b"Total due: $10,250.00") == "Total due: $10,250.00"
    assert sheet_preview.preview(RTF, "a.doc")["text"].splitlines()[:2] == ["INVOICE INV-7100", "Total due: $10,250.00"]
    assert sheet_preview.preview(INVOICE_PAGE, "a.doc")["blocks"][0] == {"t": "h2", "text": "Northwind Supply"}


def test_an_rtf_named_doc_gives_its_amount_and_its_warning(store, settings):
    email = filed(store, settings, "Invoice.doc", RTF)
    assert email.attachments[0].extracted_fields.primary_amount == 10_250.00 and "bank_change_caution" in email.flags


def test_what_a_tracked_change_deleted_from_an_rtf_ends_where_it_does():
    text = text_of("a.rtf", rb"{\rtf1 A \deleted gone\plain  kept {\deleted one\par two {\b three}} and \deleted x\deleted0 y\par}")
    assert text.splitlines()[1:] == ["A [deleted: gone] kept [deleted: one]", "[deleted: two three] and [deleted: x]y"]
    assert sheet_preview.file_text(RTF, "a.rtf").splitlines()[1] == "Total due: $10,250.00"


# What isn't read ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, data, said",
    [
        ("Invoice.doc", OLD_WORD, "an old Word document (.doc)"),
        ("Invoice.ods", b"PK\x03\x04\0\0", "an OpenDocument spreadsheet (.ods)"),
        ("Invoice.xlsb", b"PK\x03\x04\0\0", "a binary Excel workbook (.xlsb)"),
        ("IMG_1.HEIC", b"\0\0\0\x18ftypheic\0\0\0\0", "an iPhone photo (.heic)"),
        ("IMG_1.jpg", b"\0\0\0\x18ftypheic\0\0\0\0", "an iPhone photo (.heic)"),
        ("Invoices.rar", b"Rar!\x1a\x07\0", "a RAR archive (.rar)"),
    ],
)
def test_a_kind_that_isnt_read_says_so_and_sets_nothing_off(store, settings, name, data, said):
    email = filed(store, settings, name, data)
    (att,) = email.attachments
    assert said in att.extracted_text and "Nothing in it was read or checked" in att.extracted_text and file_kinds.not_read(att.extracted_text)
    assert not {"bank_change_caution", "payment_caution"} & set(email.flags) and not email.extracted.amounts
    page = TestClient(web.create_app(settings, store)).get(f"/api/mail/{email.id}", headers=PAGE).json()["attachments"][0]
    assert said in page["clip"]


def test_a_file_with_a_password_says_so_everywhere():
    biff = struct.pack("<HHHHHHII", 0x0809, 16, 0x0600, 5, 0, 0, 0, 6) + struct.pack("<HHH", 0x002F, 6, 1) + b"\x01\0\x01\0" + struct.pack("<HH", 0x0A, 0)
    locked = ole(EncryptedPackage=b"x", EncryptionInfo=b"y")
    old = ole(WordDocument=struct.pack("<HH6xH", 0xA5EC, 0xC1, 0x0100))
    for name, data in [("a.xls", ole(Workbook=biff)), ("a.xls", locked), ("a.xlsx", locked), ("a.docx", locked), ("a.pptx", locked), ("a.doc", locked), ("a.doc", old)]:
        assert text_of(name, data) == file_kinds.PROTECTED, name
        assert sheet_preview.preview(data, name)["note"].startswith("This file is password-protected"), name


# Text files and XML --------------------------------------------------------------------------------


def test_an_xml_invoice_is_read_to_its_end_by_its_fields(store, settings):
    lines = "".join(f"<cac:Line><cbc:Name>Address line {n}, Rotterdam</cbc:Name></cac:Line>\n" for n in range(60))
    xml = (
        f"<?xml version='1.0'?><Invoice xmlns:cbc='urn:x'><!-- <ID>no</ID> --><cbc:ID>INV-6060</cbc:ID>{lines}<cbc:Note><![CDATA[{CHANGED} <now>]]></cbc:Note>"
        "<cbc:PaymentDueDate>2026-10-15</cbc:PaymentDueDate><cbc:PayableAmount currencyID='EUR'>7123.45</cbc:PayableAmount>"
        f"<cbc:EmbeddedDocumentBinaryObject mimeCode='application/pdf'>{'QUJD' * 2000}</cbc:EmbeddedDocumentBinaryObject></Invoice>"
    )
    email = filed(store, settings, "invoice.xml", xml.encode())
    text = email.attachments[0].extracted_text
    assert "Payment due date: 2026-10-15\nPayable amount: EUR 7123.45" in text and f"Note: {CHANGED} <now>" in text and "QUJDQUJD" not in text
    assert "bank_change_caution" in email.flags and email.extracted.due_dates == ["2026-10-15"] and email.extracted.amounts == [7123.45]


def test_a_long_text_file_is_read_to_its_end():
    for name in ("export.json", "run.log", "notes.asc"):
        assert text_of(name, b"line\n" * 1000 + b"Total due: $55.00").endswith("Total due: $55.00")


def test_a_file_made_to_be_slow_is_read_quickly():
    start = time.monotonic()
    text_of("a.xml", b"<![CDATA[" * 40_000)
    text_of("a.xml", b"<a b='" * 40_000)
    text_of("a.xml", b"<" + b"a" * 200_000)
    text_of("a.xml", b"<a " + b"b" * 200_000 + b">")
    text_of("a.doc", b"<!---->" * 40_000)
    text_of("a.xls", b"<!---->" * 40_000 + b"<")
    text_of("a.rtf", rb"{\rtf1 " + rb"{\deleted a" * 40_000)
    sheet_preview.ics_blocks("BEGIN:VEVENT\nDTSTART" + ';A="b"' * 40_000)
    assert time.monotonic() - start < 10


# PowerPoint shows, web pages, calendar files --------------------------------------------------------


@pytest.mark.parametrize("name, kind", [("a.ppsx", "slideshow"), ("a.potx", "template")])
def test_a_powerpoint_show_or_template_is_read_as_a_deck(name, kind):
    from pptx import Presentation

    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[5]).shapes.title.text = "Amount due $6,100.00"
    out = io.BytesIO()
    deck.save(out)
    data = retyped(out.getvalue(), "presentationml.presentation", f"presentationml.{kind}")
    assert "Amount due $6,100.00" in text_of(name, data, "application/octet-stream")
    assert sheet_preview.preview(data, name)["slides"][0]["title"] == "Amount due $6,100.00"


def test_a_page_without_the_end_of_its_head_and_a_tables_caption_are_shown():
    page = b"<!doctype html><html><head><meta charset=utf-8><title>Inv</title><body><p>Total due: $55.00</p></body></html>"
    assert sheet_preview.preview(page, "a.html")["blocks"] == [{"t": "p", "text": "Total due: $55.00"}]
    table = b"<table><caption>Invoice INV-77</caption><tr><td>a</td><td>b</td></tr></table><p>Thanks</p>"
    assert sheet_preview.preview(table, "a.html")["blocks"] == [{"t": "p", "text": "Invoice INV-77"}, {"t": "table", "rows": [["a", "b"]]}, {"t": "p", "text": "Thanks"}]


CALENDAR = """BEGIN:VCALENDAR
{method}BEGIN:VEVENT
{status}SUMMARY:Close meeting
DTSTART;TZID="(UTC-05:00) Eastern Time (US & Canada)":20261024T140000
ORGANIZER;CN="AP: Dana":mailto:dana@x.com
BEGIN:VALARM
DESCRIPTION:REMINDER
END:VALARM
LOCATION:Room 4
END:VEVENT
END:VCALENDAR
"""


def test_a_calendar_files_zone_and_alarm_dont_garble_its_event():
    title, table = sheet_preview.ics_blocks(CALENDAR.format(method="METHOD:REQUEST\n", status=""))
    assert table["rows"] == [["Starts", "Sat, Oct 24, 2026, 2:00 PM (UTC-05:00) Eastern Time (US & Canada)"], ["Where", "Room 4"], ["Organizer", "AP: Dana dana@x.com"]]


@pytest.mark.parametrize("said", [{"method": "METHOD:CANCEL\n", "status": ""}, {"method": "", "status": "STATUS:CANCELLED\n"}])
def test_a_cancelled_event_says_so(said):
    assert sheet_preview.ics_blocks(CALENDAR.format(**said))[1]["text"].startswith("Cancelled")


# Downloads -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("name, downloads", [("photo.webp", True), ("photo.jfif", True), ("a.ods", True), ("a.xml", True), ("a.ppsx", True), ("a.html", False), ("a.zip", False), ("a.xlsm", False), ("a.exe", False)])
def test_a_harmless_file_downloads_and_the_others_say_why_not(store, settings, name, downloads):
    email = filed(store, settings, name, b"<p>not really one</p>")
    client = TestClient(web.create_app(settings, store))
    card = client.get(f"/api/mail/{email.id}", headers=PAGE).json()["attachments"][0]
    assert card["download"] is downloads and bool(card["why_blocked"]) is not downloads
    assert client.get(f"/inbox/{email.id}/files/1/download").status_code == (200 if downloads else 403)
    if name == "a.zip":
        assert "zip" in card["why_blocked"] and "Programs, scripts" not in card["why_blocked"]
        assert client.get(f"/api/mail/{email.id}/files/1/sheet", headers=PAGE).json()["note"] == "This zip couldn't be opened. Open the original."


def test_nothing_says_download_it_of_a_file_that_has_no_download(store, settings):
    email = filed(store, settings, "book.xlsm", b"PK\x03\x04 cut short")
    client = TestClient(web.create_app(settings, store))
    clip = client.get(f"/api/mail/{email.id}", headers=PAGE).json()["attachments"][0]["clip"]
    assert "looks damaged" in clip and "Download" not in clip and "Open the original to check" in clip
    for page in (f"/inbox/{email.id}", f"/inbox/{email.id}/files/1"):
        shown = client.get(page).text
        assert "Open the original to check" in shown and "extraction error" not in shown, page


# Mail already here ----------------------------------------------------------------------------------


def test_files_here_from_before_are_read_again_when_they_read_differently(store, settings):
    email = filed(store, settings, "Invoice.doc", RTF)
    store.set_attachment_text(email.attachments[0].id, r"{\rtf1 cut")
    for before, again in (("25", 0), ("24", 1)):
        store.set_state(READER_KEY, before)
        assert reread_attachments(store, settings) == again
    assert "$10,250.00" in store.get_email(email.id).attachments[0].extracted_text
