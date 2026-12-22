"""A zip inside a zip, or on an email inside one, is unpacked too, within one limit for them all; what isn't is said."""

from __future__ import annotations

import io
import os
import zipfile

import pytest

from controller_inbox import agent
from controller_inbox.demo import make_pdf
from controller_inbox.extract import MAX_UNZIPPED, explode_archives, extract_text_from_bytes
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import RawAttachment
from test_body_pictures import BANK_LETTER

INVOICE = make_pdf([["Northwind Supply", "Invoice INV-9000", "Total due $4,250.00"]])


def zipped(*files: tuple[str, bytes], method=zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", method) as archive:
        for name, data in files:
            archive.writestr(name, data)
    return out.getvalue()


def attached(name: str, data: bytes, kind: str = "application/zip") -> RawAttachment:
    return RawAttachment(id=name, filename=name, content_type=kind, size_bytes=len(data), content=data)


def names(name: str, data: bytes, kind: str = "application/zip") -> list[str]:
    return [part.filename for part in explode_archives([attached(name, data, kind)])]


def mail(name: str, data: bytes, body: str = "Please see the attached.") -> bytes:
    from email.message import EmailMessage

    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Acme Billing <ar@acme-billing.net>", "ap@taz.com", "September documents"
    message["Date"], message["Message-ID"] = "Mon, 21 Sep 2026 08:00:00 -0400", "<z1@acme-billing.net>"
    message.set_content(body)
    message.add_attachment(data, maintype="application", subtype="zip" if name.endswith("zip") else "pdf", filename=name)
    return bytes(message)


def filed(store, settings, data: bytes):
    settings.ensure_data_dir()
    (settings.inbox_incoming / "m.eml").write_bytes(data)
    ingest_folder(store, settings)
    (email,) = store.list_emails(limit=5)
    return email


def test_an_invoice_in_a_zip_in_a_zip_is_read_and_can_be_opened(store, settings):
    email = filed(store, settings, mail("docs.zip", zipped(("September.zip", zipped(("Invoice 9000.pdf", INVOICE))))))
    (att,) = email.attachments
    assert att.filename == "Invoice 9000.pdf" and "INV-9000" in att.extracted_text and att.document_type.value == "ap_invoice"
    assert agent.original_data(settings, email, att) == INVOICE


def test_a_bank_letter_in_a_zip_in_a_zip_gets_the_caution(store, settings):
    letter = make_pdf([BANK_LETTER])
    email = filed(store, settings, mail("docs.zip", zipped(("letter.zip", zipped(("Letter.pdf", letter))))))
    assert "bank_change_caution" in email.flags or attachments_locked(email), email.flags


def test_a_zip_on_an_email_in_a_zip_is_unpacked():
    inner = mail("invoices.zip", zipped(("Invoice 9000.pdf", INVOICE)))
    assert names("mails.zip", zipped(("September documents.eml", inner))) == ["September documents.txt", "Invoice 9000.pdf"]


def test_zips_nested_too_deep_are_named_in_the_zips_text():
    data = zipped(("Deep.pdf", INVOICE))
    for level in ("four.zip", "three.zip", "two.zip"):
        data = zipped((level, data), (f"beside {level}.txt", b"hello"))
    found = names("one.zip", data)
    assert "one.zip" in found and "Deep.pdf" not in found and "beside two.zip.txt" in found
    text = extract_text_from_bytes("one.zip", "application/zip", data)
    assert "two.zip › three.zip › four.zip" in text


def test_the_files_left_out_of_an_inner_zip_are_named():
    data = zipped(("one.txt", b"1"), ("many.zip", zipped(*((f"f{n:02}.txt", b"x") for n in range(45)))))
    found = names("batch.zip", data)
    assert len(found) == 41 and "batch.zip" in found, "40 files for the zip and those inside it together"
    text = extract_text_from_bytes("batch.zip", "application/zip", data)
    assert "46 files" in text and "many.zip › f44.txt" in text


def test_nested_zips_share_one_limit_of_bytes():
    block = os.urandom(20_000_000)
    inner = zipped(("a.bin", block), ("b.bin", block), method=zipfile.ZIP_STORED)
    parts = explode_archives([attached("outer.zip", zipped(("x.zip", inner), ("y.zip", inner), ("c.bin", block), method=zipfile.ZIP_STORED))])
    assert sum(len(part.content) for part in parts if part.filename != "outer.zip") <= MAX_UNZIPPED
    assert "outer.zip" in [part.filename for part in parts]


def test_a_damaged_inner_zip_is_kept_as_it_came():
    assert names("docs.zip", zipped(("broken.zip", b"PK\x03\x04 not a zip"), ("a.txt", b"hello"))) == ["broken.zip", "a.txt"]


@pytest.mark.parametrize("kind", ["application/zip", "application/x-zip-compressed"])
def test_a_workbook_sent_as_a_zip_is_still_a_workbook(kind):
    # An Office file is a zip inside, and some mail programs send it as one.
    from openpyxl import Workbook

    out = io.BytesIO()
    book = Workbook()
    book.active["A1"] = "Invoice"
    book.save(out)
    assert names("Accruals.xlsx", out.getvalue(), kind) == ["Accruals.xlsx"]


def test_invoices_of_the_same_name_in_several_zips_are_each_a_bill_of_their_own(store, settings):
    """The keys go from row to row by each bill's key: two alike, and j never got past the first."""
    from datetime import date

    from controller_inbox import bills

    filed(store, settings, mail("all.zip", zipped(*(
        (f"INV-{n}.zip", zipped(("invoice.pdf", make_pdf([["Northwind Supply", f"Invoice INV-{n}", f"Total due ${n}.00"]])))) for n in (501, 502, 503)
    ))))
    rows = [bill for group in bills.board(store, settings, date(2026, 9, 22))["groups"] for bill in group["bills"]]
    assert sorted(bill["invoice"] for bill in rows) == ["INV-501", "INV-502", "INV-503"]
    assert len({(bill["id"], bill["key"]) for bill in rows}) == 3
