"""A file that can't be read says so: damaged pictures and zips, pictures too big to open, a ".xls" of noise, a PDF
under another kind's name, and the mail's line on Today and in the digest."""

from __future__ import annotations

import io
import random
import zipfile
from email.message import EmailMessage

import pytest

from controller_inbox import file_kinds
from controller_inbox.demo import make_pdf
from controller_inbox.extract import extract_text_from_bytes, extraction_failed
from controller_inbox.folder_mail import ingest_folder

INVOICE = make_pdf([["Northwind Supply", "Invoice INV-9000", "Total due $4,250.00"]])
NOISE = random.Random(7).randbytes(3000)


def picture(width: int = 40, height: int = 40, kind: str = "PNG") -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("1", (width, height), 1).save(out, kind)
    return out.getvalue()


def zipped(*files: tuple[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, data in files:
            archive.writestr(name, data)
    return out.getvalue()


@pytest.mark.parametrize("name, data", [
    ("scan.png", NOISE),
    ("scan.jpg", picture(600, 400, "JPEG")[:100]),
    ("files.zip", NOISE),
    ("files.zip", zipped(("a.pdf", INVOICE))[:100]),
], ids=["png of noise", "jpg cut off", "zip of noise", "zip cut off"])
def test_a_damaged_picture_or_zip_says_it_could_not_be_read(name, data):
    assert extraction_failed(extract_text_from_bytes(name, "application/octet-stream", data))


@pytest.mark.parametrize("name, data", [
    ("blank.png", picture()),
    ("empty.zip", zipped()),
    ("one.zip", zipped(("a.pdf", INVOICE))),
    ("drawing.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
], ids=["png", "empty zip", "zip", "svg"])
def test_a_sound_picture_or_zip_is_not_called_damaged(name, data):
    kind = "image/svg+xml" if name.endswith("svg") else "application/octet-stream"
    assert not extraction_failed(extract_text_from_bytes(name, kind, data))


def test_a_picture_too_large_to_open_says_so():
    text = extract_text_from_bytes("plan.png", "image/png", picture(10_000, 9_000))
    assert file_kinds.not_read(text) and "too large" in text


@pytest.mark.parametrize("name", ["export.xls", "export.XLS"])
def test_noise_called_a_workbook_is_not_shown_as_rows(name):
    assert extraction_failed(extract_text_from_bytes(name, "application/vnd.ms-excel", NOISE))


@pytest.mark.parametrize("data", [
    b"Vendor\tAmount\nAcme\t10.00\n",
    "Vendor\tAmount\nÄcme\t10.00\n".encode("utf-16"),
    "Vendor,Amount\nCaf\xe9 \x93Nord\x94,10.00\n\x0c".encode("latin-1"),
])
def test_text_called_a_workbook_is_still_read(data):
    assert "10.00" in extract_text_from_bytes("export.xls", "application/vnd.ms-excel", data)


@pytest.mark.parametrize("name", ["Invoice.docx", "Invoice.xlsx", "Invoice.txt", "Invoice.png"])
def test_a_pdf_under_another_name_is_read_as_a_pdf(name):
    text = extract_text_from_bytes(name, "application/octet-stream", INVOICE)
    assert "INV-9000" in text and "%PDF" not in text


def test_a_note_that_only_mentions_pdf_is_left_as_it_is():
    data = b"%PDF- is how such a file starts.\n"
    assert extract_text_from_bytes("note.txt", "text/plain", data).startswith("%PDF- is how")


def filed(store, settings, name: str, data: bytes, body: str = "Please see the attached invoice."):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Acme Billing <ar@acme-billing.net>", "ap@taz.com", "September invoice"
    message["Date"], message["Message-ID"] = "Mon, 21 Sep 2026 08:00:00 -0400", "<b1@acme-billing.net>"
    message.set_content(body)
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    settings.ensure_data_dir()
    (settings.inbox_incoming / "m.eml").write_bytes(bytes(message))
    ingest_folder(store, settings)
    (email,) = store.list_emails(limit=5)
    return email


@pytest.mark.parametrize("name, data", [
    ("Invoice 7.pdf", INVOICE[:100]),
    ("Invoice 7.pdf", b""),
    ("Invoice 7.docx", NOISE),
])
def test_the_line_on_today_names_a_file_that_could_not_be_read(store, settings, name, data):
    email = filed(store, settings, name, data)
    assert f"Couldn't read {name}" in email.summary, email.summary


def test_the_line_says_nothing_of_it_when_the_file_was_read(store, settings):
    assert "Couldn't read" not in filed(store, settings, "Invoice 9000.pdf", INVOICE).summary


def test_the_line_on_today_names_a_zip_with_a_password(store, settings):
    locked = bytearray(zipped(("Invoice.pdf", INVOICE)))
    locked[locked.find(b"PK\x03\x04") + 6] |= 1
    locked[locked.find(b"PK\x01\x02") + 8] |= 1
    email = filed(store, settings, "Invoices.zip", bytes(locked))
    assert "Couldn't read Invoices.zip" in email.summary, email.summary
