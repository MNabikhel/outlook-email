"""A file named as one kind that is really another (a picture or a workbook named ".pdf") is read, shown and saved as
what it is."""

from __future__ import annotations

import io
import zipfile

import pytest
from docx import Document
from openpyxl import Workbook

from controller_inbox import file_kinds
from controller_inbox.demo import make_pdf
from controller_inbox.extract import EXTRACTION_ERROR, extract_text_from_bytes
from helpers import PAGE
from test_web_files import _zip_client


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(out, "PNG")
    return out.getvalue()


def _xlsx() -> bytes:
    book, out = Workbook(), io.BytesIO()
    book.active.append(["Vendor", "Amount"])
    book.active.append(["Beta Paper", 2000])
    book.save(out)
    return out.getvalue()


def _docx() -> bytes:
    doc, out = Document(), io.BytesIO()
    doc.add_paragraph("Offsite memo from Beta Paper")
    doc.save(out)
    return out.getvalue()


def _with_macros(data: bytes) -> bytes:
    out = io.BytesIO(data)
    with zipfile.ZipFile(out, "a") as archive:
        archive.writestr("word/vbaProject.bin", b"macro")
    return out.getvalue()


@pytest.mark.parametrize("name", ["lines.pdf", "lines.docx", "lines.png", "lines"])
def test_a_workbook_under_another_name_is_read(name):
    text = extract_text_from_bytes(name, "application/pdf" if name.endswith(".pdf") else "", _xlsx())
    assert "Beta Paper" in text and not text.startswith(EXTRACTION_ERROR)


@pytest.mark.parametrize("name", ["memo.pdf", "memo.xlsx"])
def test_a_word_document_under_another_name_is_read(name):
    assert "Offsite memo" in extract_text_from_bytes(name, "", _docx())


@pytest.mark.parametrize("name", ["scan.pdf", "scan.docx", "scan.xlsx", "scan.doc"])
def test_a_picture_under_another_name_is_not_called_unreadable(name):
    text = extract_text_from_bytes(name, "application/pdf", _png())
    assert not text.startswith(EXTRACTION_ERROR) and not file_kinds.not_read(text)


@pytest.mark.parametrize(
    "name, data",
    [
        ("memo.pdf", _with_macros(_docx())),  # macros: never taken for a document
        ("memo.docm", _docx()),
        ("pack.zip", _docx()),
        ("notes.txt", _png()),
        ("setup.exe", _png()),
        ("notes.pdf", b"Just some words, not a PDF."),
        ("damaged.pdf", make_pdf([["Invoice"]])[:40]),
        ("photo.jpg", _png()),
        ("program.pdf", b"MZ\x90\x00" + _docx()),
        ("book.xls", _xlsx()),
    ],
)
def test_look_alikes_keep_their_names(name, data):
    assert file_kinds.true_name(name, data) == name


def test_a_damaged_pdf_still_says_so():
    assert extract_text_from_bytes("damaged.pdf", "", make_pdf([["Invoice"]])[:40]).startswith(EXTRACTION_ERROR)


def test_misnamed_files_are_shown_and_saved_as_what_they_are(store, settings):
    files = {"sheet.pdf": _xlsx(), "scan.pdf": _png()}
    client, email, _ = _zip_client(store, settings, files=files)
    detail = client.get(f"/api/mail/{email.id}", headers=PAGE).json()
    sheet, scan = (next(f for f in detail["attachments"] if f["name"].endswith(name)) for name in files)
    assert sheet["show"] == "sheet" and not sheet["view"] and not sheet["preview"] and sheet["download"]
    assert scan["show"] == "image" and scan["view"] and scan["download"]

    grid = client.get(f"/api/mail/{email.id}/files/{sheet['n']}/sheet", headers=PAGE)
    assert grid.status_code == 200 and "Beta Paper" in grid.text
    view = client.get(f"/inbox/{email.id}/files/{scan['n']}/view")
    assert view.status_code == 200 and view.headers["content-type"] == "image/png"
    saved = client.get(f"/inbox/{email.id}/files/{sheet['n']}/download")
    assert saved.status_code == 200 and "sheet.pdf.xlsx" in saved.headers["content-disposition"]
    assert client.get(f"/inbox/{email.id}/files/{scan['n']}").status_code == 200
