"""Bad attachments and bad mail files dropped in with good mail: nothing stops the rest, and each says what happened."""

from __future__ import annotations

import io
import os
import random
import time
import zipfile
from email.message import EmailMessage
from html import unescape

import pytest
from fastapi.testclient import TestClient
from pdffactory import Text, build_pdf

from controller_inbox.folder_mail import EMPTY_FILE, ingest_folder
from controller_inbox.web import create_app


def _pdf(number: str) -> bytes:
    return build_pdf([[Text(50, 700, "Acme Supplies Ltd"), Text(50, 680, f"INVOICE {number}"), Text(50, 660, "Total due: $500.00")]])


def _zipped(name: str, data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(name, data)
    return out.getvalue()


def _too_deep() -> bytes:
    name, data = "inv.pdf", _pdf("Z-8")
    for level in range(8):
        name, data = f"level{level}.zip", _zipped(name, data)
    return data


def _mail(number: int, filename: str, data: bytes) -> bytes:
    message = EmailMessage()
    message["From"] = "Billing <ap@acme.example.com>"
    message["To"] = "me@example.org"
    message["Subject"] = f"Invoice {number} from Acme"
    message["Date"] = "Tue, 22 Dec 2026 10:00:00 +0000"
    message.set_content(f"Please pay invoice {number}, total $500.00, by 2027-01-10.")
    message.add_attachment(data, maintype="application", subtype="octet-stream", filename=filename)
    return message.as_bytes()


def _drop(settings, name: str, data: bytes) -> None:
    settings.ensure_data_dir()
    path = settings.inbox_incoming / name
    path.write_bytes(data)
    os.utime(path, (time.time() - 3600,) * 2)


@pytest.mark.parametrize(
    "filename, data",
    [("empty.pdf", b""), ("cut.pdf", _pdf("T-1")[:200]), ("deep.zip", _too_deep())],
    ids=["empty", "cut-short", "zips-too-deep"],
)
def test_the_email_line_and_the_bill_name_a_file_that_was_not_read(store, settings, filename, data):
    _drop(settings, "one.eml", _mail(551, filename, data))
    ingest_folder(store, settings)
    (email,) = store.list_emails()
    assert f"Couldn't read {filename}" in email.summary
    page = unescape(TestClient(create_app(settings, store)).get("/bills").text)
    assert f"Couldn't read {filename}: check the amount against it" in page


def test_a_bill_whose_file_was_read_has_no_such_note(store, settings):
    _drop(settings, "one.eml", _mail(552, "good.pdf", _pdf("552")))
    ingest_folder(store, settings)
    page = unescape(TestClient(create_app(settings, store)).get("/bills").text)
    assert "check the amount against it" not in page


def _why(settings, name: str) -> str:
    return (settings.inbox_failed / f"{name}.why.txt").read_text(encoding="utf-8")


def test_an_empty_outlook_message_is_said_to_be_empty(store, settings):
    _drop(settings, "empty.msg", b"")
    report: dict = {}
    ingest_folder(store, settings, report=report)
    assert report["failed"] == [{"file": "empty.msg", "error": EMPTY_FILE, "moved": True}]


@pytest.mark.parametrize("data", [b"nonsense" * 100, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600], ids=["junk", "cut-short"])
def test_a_damaged_outlook_message_is_said_in_plain_words(store, settings, data):
    _drop(settings, "bad.msg", data)
    _drop(settings, "good.eml", _mail(553, "good.pdf", _pdf("553")))
    report: dict = {}
    ingest_folder(store, settings, report=report)
    assert report["read"] == 1
    assert "damaged or cut short" in _why(settings, "bad.msg")
    assert "OLE" not in _why(settings, "bad.msg")


@pytest.mark.parametrize("data", [random.Random(3).randbytes(3000), _pdf("554")], ids=["noise", "a-pdf"])
def test_a_file_that_is_no_email_is_not_listed_as_one(store, settings, data):
    _drop(settings, "bad.eml", data)
    report: dict = {}
    ingest_folder(store, settings, report=report)
    assert [row["file"] for row in report["failed"]] == ["bad.eml"]
    assert store.list_emails() == []
    assert "not an email" in _why(settings, "bad.eml")
