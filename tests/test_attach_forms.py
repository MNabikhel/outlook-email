"""The same made-up invoice sent in different forms: the same figures, or a plain reason for none."""

from __future__ import annotations

import io
import zipfile
from dataclasses import replace
from datetime import date
from email.message import EmailMessage

from pypdf import PdfReader, PdfWriter

from controller_inbox import bills, documents, pdf_layout
from controller_inbox.folder_mail import ingest_folder
from pdffactory import Text, build_pdf

TODAY = date(2026, 12, 22)
LINES = ["Northwind Supply Co", "INVOICE", "Invoice Number: NW-4471", "Due Date: 01/15/2027", "Total Due: $1,284.50"]


def _page(lines, size=12, step=24):
    return [Text(72, 750 - step * n, line, size=size) for n, line in enumerate(lines)]


def _bills(store, settings, *files):
    settings.ensure_data_dir()
    message = EmailMessage()
    message["Subject"] = "Invoice NW-4471"
    message["From"] = "Northwind <billing@northwind-supply.com>"
    message["Date"] = "Tue, 22 Dec 2026 09:00:00 -0500"
    message.set_content("Please find it attached.\n")
    for name, data in files:
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    (settings.inbox_incoming / "one.eml").write_bytes(message.as_bytes())
    ingest_folder(store, settings)
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]


def _long(pages, at):
    filler = [[f"Section {n} clause {k}: goods are delivered subject to the general terms of sale in this booklet and no other." for k in range(3)] for n in range(pages)]
    filler[at - 1] = LINES
    return build_pdf([_page(lines, size=8) for lines in filler])


def test_a_bill_far_into_a_very_long_pdf_is_still_read(store, settings, monkeypatch):
    """Longer than the most CloseDesk keeps of a file. Reading half a million letters one by one off the pages took most of
    the time, so a page of the booklet has three lines, and the rest of it is ruled once it is read, as a form's is."""
    page_text = pdf_layout.page_text

    def ruled(*args, **kwargs):
        page = page_text(*args, **kwargs)
        return replace(page, text=page.text + ("\n" + "_" * 108) * 25) if "clause" in page.text else page

    monkeypatch.setattr(pdf_layout, "page_text", ruled)
    [bill] = _bills(store, settings, ("booklet.pdf", _long(180, 170)))
    [email] = store.list_emails()
    assert documents.STOPPED in email.attachments[0].extracted_text and len(email.attachments[0].extracted_text) > 390_000
    assert (bill["amount"], bill["due"], bill["invoice"]) == (1284.5, "2027-01-15", "NW-4471")


def test_a_bill_past_the_last_page_read_says_why_it_has_no_amount(store, settings):
    [bill] = _bills(store, settings, ("booklet.pdf", build_pdf([_page(["Terms of sale"])] * 300 + [_page(LINES)])))
    assert bill["amount"] is None
    assert "didn't read the whole file" in bill["note"]


def _locked(data):
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(data)))
    writer.encrypt("secret")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _locked_zip(data):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("invoice.pdf", data)
    packed = bytearray(out.getvalue())
    for signature, flags in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        packed[packed.find(signature) + flags] |= 1
    return bytes(packed)


def test_a_password_protected_file_says_why_its_bill_has_no_amount(store, settings):
    [bill] = _bills(store, settings, ("invoice.pdf", _locked(build_pdf([_page(LINES)]))))
    assert bill["amount"] is None
    assert "password-protected" in bill["note"]


def test_a_password_protected_zip_says_why_its_bill_has_no_amount(store, settings):
    [bill] = _bills(store, settings, ("invoice.zip", _locked_zip(build_pdf([_page(LINES)]))))
    assert "password-protected" in bill["note"]


def _changed(old, new):
    return build_pdf([_page([line.replace(old, new) for line in LINES])])


def test_two_files_of_one_email_that_give_one_number_two_totals_say_so(store, settings):
    [bill] = _bills(store, settings, ("invoice.pdf", _changed("", "")), ("invoice.pdf", _changed("1,284.50", "1,284.60")))
    assert bill["counted"]
    assert "$1,284.50" in bill["note"] and "$1,284.60" in bill["note"]


def test_the_same_bill_in_two_files_says_nothing(store, settings):
    [bill] = _bills(store, settings, ("invoice.pdf", _changed("", "")), ("copy.pdf", _changed("INVOICE", "Invoice copy")))
    assert (bill["amount"], bill["note"]) == (1284.5, "")


def test_a_backup_that_prints_the_total_too_says_nothing(store, settings):
    backup = build_pdf([_page(["Backup for invoice NW-4471", "Invoice Number: NW-4471", "Labour $1,000.00", "Total Due: $1,000.00", "Invoice total $1,284.50"])])
    [bill] = _bills(store, settings, ("invoice.pdf", _changed("", "")), ("backup.pdf", backup))
    assert "different totals" not in bill["note"]
