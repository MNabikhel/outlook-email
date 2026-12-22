"""Mail that came whole but isn't written as plainly as most: files without a name, encrypted and signed mail, emails
inside a winmail.dat, and .eml files with other bytes around them. Each is read, or says that it couldn't be."""

from __future__ import annotations

import base64
import struct
import time
from datetime import datetime, timezone

import msgfactory
import pytest
from fastapi.testclient import TestClient

from controller_inbox import folder_mail, links, sealed, tnef
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import collect_batches, ingest_folder
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import ingest_mailbox
from controller_inbox.reading import overlay_reading
from controller_inbox.web import create_app

NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)
INVOICE = make_pdf([["Northwind Supply", "Invoice INV-7741", "Total due $4,210.00"]])
LETTER = make_pdf([["We have changed our bank details.", "Please update your records and pay all future invoices to:", "Routing 021000021 Account 123456789"]])
HEAD = ("From: Acme Billing <billing@acme.com>\r\nTo: ap@taz.com\r\nSubject: Documents\r\nDate: Mon, 21 Sep 2026 08:00:00 -0400\r\n"
        "Message-ID: <a1@acme.com>\r\nMIME-Version: 1.0\r\n")

# Made with OpenSSL: a message signed "opaque" (its text and lines.csv are inside), in one piece and as a stream, and an
# encrypted one.
SIGNED = base64.b64decode(
    "MIIBzQYJKoZIhvcNAQcCoIIBvjCCAboCAQExDTALBglghkgBZQMEAgEwggEQBgkqhkiG9w0BBwGgggEBBIH+Q29udGVudC1UeXBlOiBtdWx0aXBhcnQvbWl4ZWQ7IGJvdW"
    "5kYXJ5PVoNCg0KLS1aDQpDb250ZW50LVR5cGU6IHRleHQvcGxhaW4NCg0KUGxlYXNlIHBheSBpbnZvaWNlIDU1MTIgYnkgRnJpZGF5Lg0KLS1aDQpDb250ZW50LVR5cGU6"
    "IHRleHQvY3N2OyBuYW1lPSJsaW5lcy5jc3YiDQpDb250ZW50LURpc3Bvc2l0aW9uOiBhdHRhY2htZW50OyBmaWxlbmFtZT0ibGluZXMuY3N2Ig0KDQpsaW5lLGFtb3VudA"
    "0KRnJlaWdodCwxMjAuMDANCi0tWi0tDQoxgZEwgY4CAQEwJzAPMQ0wCwYDVQQDDARUZXN0AhRM9bR5irsLQZZ1/JDX0wJMMx/OfDALBglghkgBZQMEAgEwCgYIKoZIzj0E"
    "AwIERzBFAiEA8YIsrfaZX7ssSQjoxHc1bVk6sZ6kIACKz2IR2AZ+8YECIAyW463LN1MovcN+a34Epkzp1FcTri1rzqgW6kLEjdFk"
)
SIGNED_AS_A_STREAM = base64.b64decode(
    "MIAGCSqGSIb3DQEHAqCAMIACAQExDTALBglghkgBZQMEAgEwgAYJKoZIhvcNAQcBoIAkgASB/kNvbnRlbnQtVHlwZTogbXVsdGlwYXJ0L21peGVkOyBib3VuZGFyeT1aDQ"
    "oNCi0tWg0KQ29udGVudC1UeXBlOiB0ZXh0L3BsYWluDQoNClBsZWFzZSBwYXkgaW52b2ljZSA1NTEyIGJ5IEZyaWRheS4NCi0tWg0KQ29udGVudC1UeXBlOiB0ZXh0L2Nz"
    "djsgbmFtZT0ibGluZXMuY3N2Ig0KQ29udGVudC1EaXNwb3NpdGlvbjogYXR0YWNobWVudDsgZmlsZW5hbWU9ImxpbmVzLmNzdiINCg0KbGluZSxhbW91bnQNCkZyZWlnaH"
    "QsMTIwLjAwDQotLVotLQ0KAAAAAAAAMYGRMIGOAgEBMCcwDzENMAsGA1UEAwwEVGVzdAIUTPW0eYq7C0GWdfyQ19MCTDMfznwwCwYJYIZIAWUDBAIBMAoGCCqGSM49BAMC"
    "BEcwRQIgMvfZ0p6IoJhh4toZaSN0IgxUkTvGSOc08R3g+7tDNOECIQDKJT+djQyHkc59WuHpeF3CMlxDxmhvpOi/HSQRhzw/BwAAAAAAAA=="
)
ENCRYPTED = base64.b64decode(
    "MIICBQYJKoZIhvcNAQcDoIIB9jCCAfICAQIxgbqhgbcCAQOgUaFPMAkGByqGSM49AgEDQgAEh9Fgof/1Ds+FPSZ0+c+wJHFDfxAThEp8nLdMHbH2xJyUwayh2u8qIOt+Nv"
    "+XBUllRXBeWPSXOb7XaiWyVJlzbjAYBgkrgQUQhkg/AAIwCwYJYIZIAWUDBAEFMEUwQzAnMA8xDTALBgNVBAMMBFRlc3QCFEz1tHmKuwtBlnX8kNfTAkwzH858BBjcEcW/"
    "PM34/Vs+Su4tylP6FJHrF1qYF10wggEuBgkqhkiG9w0BBwEwHQYJYIZIAWUDBAECBBAH6Mhcs+YzDh0zFOev0Iw6gIIBAO5xl3iIvmaS+1CbjeAIanTMmBaATSoxvQccMg"
    "dtXGYrmKDJo+lUx55S5oGUxdF/UokY06qOeXf0VwnIF09zX3NdL0pYkNpVS1IczC7rgN6+c+qbqJM6D6Bvbidm1kQ0C8i1HEhx31NOt3WHFm5/izg4Hi9fRpzGgy2YGZE8"
    "QJOClf1A3BxPjhfCop9PDiK2RlFlYA5N9YrRRyVfn9N1M3I3SS+Kp0O/SO2UoAWU1CjBBnA0KrMpUPfEe88VVCWOtPfa8fWO8rU+tP80RUVWFj42I6aeKvsdT9iK9Pme94"
    "kaJMzZHCTKwR78nda1QTiaFVuFp6+gfvrgWVtVvT5tfBE="
)


def drop(store, settings, data: bytes, name: str = "m.eml"):
    settings.ensure_data_dir()
    (settings.inbox_incoming / name).write_bytes(data)
    report: dict = {}
    ingest_folder(store, settings, now=NOW, report=report)
    assert not report["failed"], report["failed"]
    return store.get_email(store.list_emails(limit=5)[0].id)


def mail(*parts: tuple[str, bytes], text: str = "Hi, see below.") -> bytes:
    """An email of a text and ``parts``, each the headers it has and its bytes."""
    out = f"{HEAD}Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: text/plain\r\n\r\n{text}\r\n".encode()
    for headers, data in parts:
        out += f"--B\r\n{headers}\r\nContent-Transfer-Encoding: base64\r\n\r\n".encode() + base64.encodebytes(data) + b"\r\n"
    return out + b"--B--\r\n"


def names(email) -> list[str]:
    return sorted(att.filename for att in email.attachments)


# --- Files without a name, or with one written badly -------------------------------------------------------------------


@pytest.mark.parametrize("headers,name", [
    ("Content-Type: application/pdf", "attachment-1.pdf"),
    ("Content-Type: application/pdf\r\nContent-Disposition: inline", "attachment-1.pdf"),
    ("Content-Type: application/pdf\r\nContent-Disposition: attachment", "attachment-1.pdf"),
    ("Content-Type: application/octet-stream", "attachment-1.pdf"),
    ("Content-Type: application/pdf\r\nContent-Description: Invoice 7741.pdf", "Invoice 7741.pdf"),
    ("Content-Type: application/pdf; name=Invoice 7741.pdf\r\nContent-Disposition: attachment; filename=Invoice 7741.pdf; size=900", "Invoice 7741.pdf"),
    ("Content-Type: application/pdf; name=Invoice 7741.pdf", "Invoice 7741.pdf"),
    ('Content-Type: application/pdf; name="Invoice"', "Invoice.pdf"),
    ("Content-Type: application/pdf\r\nContent-Disposition: attachment;filename=Rechnung M\u00e4rz 7741.pdf", "Rechnung M\u00e4rz 7741.pdf"),
])
def test_a_file_without_a_proper_name_is_kept_and_read(store, settings, headers, name):
    email = drop(store, settings, mail((headers, INVOICE)))
    assert names(email) == [name]
    assert "INV-7741" in email.attachments[0].extracted_text and "missing_attachment" not in email.flags
    assert (folder_mail.kept_folder(settings, email.id) / name).read_bytes() == INVOICE


def test_an_email_that_is_only_a_file_has_the_file(store, settings):
    email = drop(store, settings, f"{HEAD}Content-Type: application/pdf\r\nContent-Transfer-Encoding: base64\r\n\r\n".encode() + base64.encodebytes(INVOICE))
    assert names(email) == ["attachment-1.pdf"] and email.extracted.primary_invoice == "INV-7741"


def test_a_bank_letter_without_a_name_gets_the_caution(store, settings):
    email = drop(store, settings, mail(("Content-Type: application/pdf", LETTER), text="Please see attached."))
    assert {"payment_caution", "fraud_risk"} & set(email.flags) and "missing_attachment" not in email.flags


def test_the_parts_a_mail_program_adds_are_no_files(store, settings):
    report = (f"{HEAD}Content-Type: multipart/report; report-type=delivery-status; boundary=R\r\n\r\n--R\r\nContent-Type: text/plain\r\n\r\n"
              "Your message could not be delivered.\r\n--R\r\nContent-Type: message/delivery-status\r\n\r\nReporting-MTA: dns; mail.taz.com\r\n\r\n"
              "Final-Recipient: rfc822; a@b.com\r\nStatus: 5.1.1\r\n\r\n--R\r\nContent-Type: text/rfc822-headers\r\n\r\nFrom: me@taz.com\r\n\r\n--R--\r\n")
    email = drop(store, settings, report.encode())
    assert not email.attachments and email.body_text == "Your message could not be delivered."
    signed = (f"{HEAD.replace('a1@', 'a2@')}Content-Type: multipart/signed; protocol=\"application/pgp-signature\"; boundary=S\r\n\r\n--S\r\nContent-Type: text/plain\r\n\r\n"
              "Thanks, received.\r\n--S\r\nContent-Type: application/pgp-signature; name=\"signature.asc\"\r\n\r\n-----BEGIN PGP SIGNATURE-----\r\n--S--\r\n")
    (body, files) = folder_mail._eml_content(folder_mail.parsed_mail(signed.encode()))
    assert body == "Thanks, received." and not files


def test_a_body_in_several_html_parts_is_read_whole():
    # As Apple Mail writes a file put in the middle of a message.
    data = (f"{HEAD}Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: text/html\r\n\r\n<p>Two things to pay.</p>\r\n--B\r\n"
            "Content-Type: text/csv; name=\"a.csv\"\r\n\r\na,1\r\n--B\r\nContent-Type: text/html\r\n\r\n<p>Our bank details have changed.</p>\r\n--B--\r\n")
    body, files = folder_mail._eml_content(folder_mail.parsed_mail(data.encode()))
    assert "Two things" in body and "bank details have changed" in body and [att.filename for att in files] == ["a.csv"]


# --- Encrypted and signed mail -----------------------------------------------------------------------------------------

SMIME = (f'{HEAD}Content-Type: application/pkcs7-mime; smime-type=%s; name="smime.p7m"\r\nContent-Transfer-Encoding: base64\r\n'
         'Content-Disposition: attachment; filename="smime.p7m"\r\n\r\n')


def asks_to_open_it(email) -> bool:
    assert email.body_text.startswith(sealed.ENCRYPTED) and "not_read" in email.flags
    assert email.folder == "important" and email.summary == sealed.ENCRYPTED.split(". ")[0] + "."
    assert [task.title for task in email.actions if task.status.value == "open"] == [f"Read in Outlook: {email.subject}"]
    return True


def test_an_encrypted_email_says_so_and_needs_the_person(store, settings):
    email = drop(store, settings, (SMIME % "enveloped-data").encode() + base64.encodebytes(ENCRYPTED))
    assert asks_to_open_it(email) and names(email) == ["smime.p7m"]
    # The local model is given the same sentence, and may not file the email as needing nothing.
    read = overlay_reading(email, {"category": "other", "folder": "informational", "importance": "low", "summary": "Nothing to do.", "actions": []}, now=NOW)
    assert asks_to_open_it(read)


def test_the_fraud_check_doesnt_vouch_for_an_email_it_couldnt_read(store, settings):
    email = drop(store, settings, (SMIME % "enveloped-data").encode() + base64.encodebytes(ENCRYPTED))
    page = TestClient(create_app(settings, store)).get(f"/inbox/{email.id}").text
    assert "not checked: it couldn&#39;t be read" in page.replace("couldn't", "couldn&#39;t") and "nothing suspicious" not in page


def test_an_email_encrypted_with_pgp_says_so(store, settings):
    armor = "-----BEGIN PGP MESSAGE-----\r\n\r\nhQEMA7\r\n=abcd\r\n-----END PGP MESSAGE-----\r\n"
    email = drop(store, settings, (f'{HEAD}Content-Type: multipart/encrypted; protocol="application/pgp-encrypted"; boundary=Q\r\n\r\n--Q\r\n'
                 "Content-Type: application/pgp-encrypted\r\n\r\nVersion: 1\r\n--Q\r\nContent-Type: application/octet-stream; name=encrypted.asc\r\n\r\n"
                 f"{armor}--Q--\r\n").encode())
    assert asks_to_open_it(email) and names(email) == ["encrypted.asc"]
    inline = drop(store, settings, f"{HEAD.replace('a1@', 'a2@').replace('Documents', 'Second')}Content-Type: text/plain\r\n\r\n{armor}".encode())
    found = next(store.get_email(row.id) for row in store.list_emails(limit=5) if row.subject == "Second")
    assert asks_to_open_it(found) and "BEGIN PGP" not in found.body_text and inline


def test_an_email_with_microsofts_protection_says_so(store, settings):
    email = drop(store, settings, mail(('Content-Type: application/x-microsoft-rpmsg-message; name="message.rpmsg"', b"\x76\xe8\x04\x60"),
                                       text="This message is protected. Open it in Microsoft Outlook."))
    assert asks_to_open_it(email) and "This message is protected" in email.body_text


@pytest.mark.parametrize("data", [SIGNED, SIGNED_AS_A_STREAM], ids=["one piece", "stream"])
def test_an_email_signed_with_its_text_inside_is_read(store, settings, data):
    email = drop(store, settings, (SMIME % "signed-data").encode() + base64.encodebytes(data))
    assert email.body_text == "Please pay invoice 5512 by Friday." and names(email) == ["lines.csv"] and "not_read" not in email.flags


def test_a_signed_email_that_cant_be_read_says_so(store, settings):
    email = drop(store, settings, (SMIME % "signed-data").encode() + base64.encodebytes(SIGNED[:200]))
    assert email.body_text == sealed.SIGNED and "not_read" in email.flags and email.folder == "important" and names(email) == ["smime.p7m"]


def test_a_file_signed_on_its_own_is_only_a_file(store, settings):
    # An Italian e-invoice comes signed as "....xml.p7m", on an email with its own text.
    email = drop(store, settings, mail(('Content-Type: application/pkcs7-mime; name="IT0123_00001.xml.p7m"', SIGNED)))
    assert email.body_text == "Hi, see below." and "not_read" not in email.flags and names(email) == ["IT0123_00001.xml.p7m"]


@pytest.mark.parametrize("data,text", [(ENCRYPTED, sealed.ENCRYPTED), (SIGNED, "Please pay invoice 5512 by Friday.")], ids=["encrypted", "signed"])
def test_an_outlook_msg_that_is_sealed(store, settings, tmp_path, data, text):
    message = msgfactory.build_message("Payroll", "", attachments=[("smime.p7m", data, "application/pkcs7-mime")])
    message.save(str(tmp_path / "m.msg"))
    email = drop(store, settings, (tmp_path / "m.msg").read_bytes(), "m.msg")
    assert email.body_text == text and ("not_read" in email.flags) == (data is ENCRYPTED)
    # The same one attached to another email.
    outer = msgfactory.build_message("Fwd: Payroll", "See attached.", sender_email="b@taz.com", forwarded=[("Payroll", message)])
    outer.save(str(tmp_path / "o.msg"))
    raw = folder_mail.parse_msg(tmp_path / "o.msg")
    assert text in raw.attachments[0].content.decode() and raw.body_text == "See attached."


@pytest.mark.parametrize("data,text", [(ENCRYPTED, sealed.ENCRYPTED), (SIGNED, "Please pay invoice 5512 by Friday.")], ids=["encrypted", "signed"])
def test_a_sealed_email_from_microsoft_365(store, settings, data, text):
    class Mailbox:
        def list_messages(self, received_after=None):
            return [RawMessage(id="m1", subject="Payroll", sender_name="Maya", sender_email="maya@taz.com", received_at=NOW, body_text="", body_preview="", has_attachments=True)]

        def get_attachments(self, message_id):
            return [RawAttachment(id="f", filename="smime.p7m", content_type="application/pkcs7-mime", size_bytes=len(data), content=data)]

    ingest_mailbox(Mailbox(), store, settings, now=NOW)
    email = store.get_email("m1")
    assert email.body_text == text and names(email) == (["smime.p7m"] if data is ENCRYPTED else ["lines.csv"])


def test_a_damaged_seal_is_never_a_long_wait():
    for data in (b"", b"\x30", b"\x30\x80" * 200_000, b"\x24\x80" * 200_000, SIGNED[:60], b"\x30\x84\xff\xff\xff\xff" + b"0" * 50, bytes(2_000_000)):
        began = time.perf_counter()
        assert sealed.signed_content(data) is None
        assert time.perf_counter() - began < 2


# --- winmail.dat -------------------------------------------------------------------------------------------------------


def _entry(level: int, attr: int, value: bytes) -> bytes:
    return struct.pack("<BII", level, attr, len(value)) + value + struct.pack("<H", sum(value) & 0xFFFF)


def _props(*items: tuple[int, int, bytes]) -> bytes:
    out = struct.pack("<I", len(items))
    for kind, number, value in items:
        out += struct.pack("<HH", kind, number)
        out += value if kind == 0x0040 else struct.pack("<II", 1, len(value)) + value + b"\0" * (-len(value) % 4)
    return out


def _wide(text: str) -> bytes:
    return (text + "\0").encode("utf-16-le")


def _stream(*entries: bytes) -> bytes:
    return struct.pack("<IH", tnef.SIGNATURE, 1) + b"".join(entries)


def _file(name: str, data: bytes | None = None, item: bytes | None = None, kind: bytes = tnef.MESSAGE) -> bytes:
    out = _entry(2, 0x00069002, b"\x01\x00" + bytes(12)) + _entry(2, 0x00018010, name.encode("cp1252", "replace") + b"\0")
    props = [(0x001F, 0x3707, _wide(name))]
    if data is not None:
        out += _entry(2, 0x0006800F, data)
    if item is not None:
        props.append((0x000D, 0x3701, kind + item))
    return out + _entry(2, 0x00069005, _props(*props))


def _message(subject: str, body: str, *files: bytes) -> bytes:
    sent = int((datetime(2026, 9, 20, 9, 0, tzinfo=timezone.utc).timestamp() + 11_644_473_600) * 10_000_000)
    props = _props((0x001F, 0x0037, _wide(subject)), (0x001F, 0x0C1A, _wide("Lena Ortiz")), (0x001F, 0x5D01, _wide("lena@acme.com")),
                   (0x0040, 0x0039, struct.pack("<Q", sent)), (0x001F, 0x1000, _wide(body)))
    return _stream(_entry(1, 0x00069003, props), *files)


def winmail(*files: bytes) -> tuple[str, bytes]:
    return 'Content-Type: application/ms-tnef; name="winmail.dat"', _stream(_entry(1, 0x00089006, struct.pack("<I", 0x10000)), *files)


def test_an_email_inside_a_winmail_dat_is_read_with_its_files(store, settings):
    inner = _message("New bank details", "Our bank details have changed. Please pay future invoices to routing 021000021, account 123456789.", _file("Letter.pdf", LETTER))
    email = drop(store, settings, mail(winmail(_file("Invoice.pdf", INVOICE), _file("New bank details", item=inner))))
    assert names(email) == ["winmail.dat › Invoice.pdf", "winmail.dat › New bank details › Letter.pdf", "winmail.dat › New bank details.txt"]
    text = next(att.extracted_text for att in email.attachments if att.filename.endswith("details.txt"))
    assert "From: Lena Ortiz <lena@acme.com>" in text and "Date: 2026-09-20" in text and "bank details have changed" in text
    assert {"payment_caution", "fraud_risk"} & set(email.flags)


@pytest.mark.parametrize("files", [(_file("Invoice.pdf", INVOICE), _file("FW: New bank details")), (_file("FW: New bank details"),)], ids=["beside a file", "alone"])
def test_what_a_winmail_dat_only_names_is_said(store, settings, files):
    email = drop(store, settings, mail(winmail(*files)))
    note = next(att for att in email.attachments if att.filename == "winmail.dat › FW: New bank details (not read).txt")
    assert "Open the email in Outlook" in note.extracted_text and len(email.attachments) == len(files)


def test_an_object_in_a_winmail_dat_that_isnt_an_email_is_named(store, settings):
    email = drop(store, settings, mail(winmail(_file("Worksheet", item=b"\xd0\xcf\x11\xe0rest", kind=bytes(16)))))
    assert names(email) == ["winmail.dat › Worksheet (not read).txt"]


def test_a_file_without_a_name_in_a_winmail_dat_is_kept(store, settings):
    email = drop(store, settings, mail(winmail(_file("", INVOICE))))
    assert names(email) == ["winmail.dat › attachment-1.pdf"]


def test_emails_nested_deep_in_a_winmail_dat_stop():
    inner = _message("Deep", "text")
    for _ in range(12):
        inner = _message("Outer", "text", _file("Inner", item=inner))
    found = folder_mail.mail_file_attachments("winmail.dat", "application/ms-tnef", _stream(_file("Top", item=inner)))
    assert found and len(found) < 12 and found[-1].filename.endswith("(not read).txt")


# --- .eml files with other bytes around them ----------------------------------------------------------------------------

PLAIN = mail(("Content-Type: application/pdf; name=\"Invoice.pdf\"", INVOICE))


@pytest.mark.parametrize("data", [
    b"\xef\xbb\xbf" + PLAIN, b"\r\n\r\n" + PLAIN, PLAIN.decode().encode("utf-16"), b"\xfe\xff" + PLAIN.decode().encode("utf-16-be"),
    PLAIN.replace(b"\r\n", b"\r\r\n"), b"\xef\xbb\xbf\r\n" + PLAIN,
], ids=["byte-order mark", "blank lines first", "utf-16", "utf-16 big-endian", "doubled line ends", "both"])
def test_an_eml_with_other_bytes_around_it_is_read(store, settings, data):
    email = drop(store, settings, data)
    assert (email.subject, email.sender_email, email.received_at[:10], names(email)) == ("Documents", "billing@acme.com", "2026-09-21", ["Invoice.pdf"])
    assert "INV-7741" in email.attachments[0].extracted_text and email.body_text == "Hi, see below."
    (found, *_rest) = folder_mail.mail_file_attachments("m.eml", "message/rfc822", data)
    assert b"Subject: Documents" in found.content
    path = settings.inbox_incoming / "again.eml"
    path.write_bytes(data.replace(b"MIME-Version", b"References: <r1@acme.com>\r\nMIME-Version") if b"MIME-Version" in data else data)
    assert b"MIME-Version" not in data or "r1@acme.com" in str(links._file_threading(path))


# --- Many files at once ------------------------------------------------------------------------------------------------


def test_many_emails_and_many_files_are_paired_at_once(settings):
    settings.ensure_data_dir()
    for number in range(400):
        (settings.inbox_incoming / f"mail {number}.eml").write_bytes(b"x")
        (settings.inbox_incoming / f"{'mail' if number < 10 else 'file'} {number}.pdf").write_bytes(b"x")
    began = time.perf_counter()
    batches = collect_batches(settings)
    took = time.perf_counter() - began
    assert sum(len(files) for _path, files in batches) == 10 and len(batches) == 790
    assert took < 5, took


def test_a_file_belongs_to_the_message_beside_it_or_named_like_its_folder(settings):
    settings.ensure_data_dir()
    here, there = settings.inbox_incoming, settings.inbox_attachments
    paths = [here / "Invoice.eml", here / "invoice.pdf", here / "Invoice" / "b.pdf", here / "sub" / "Invoice.eml", here / "sub" / "INVOICE.xlsx",
             there / "Invoice" / "a.pdf", there / "Invoice" / "deep" / "c.pdf", here / "incoming.eml", there / "attachments.pdf"]
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    waiting: list[str] = []
    found = {path.relative_to(settings.inbox_dir).as_posix(): [file.relative_to(settings.inbox_dir).as_posix() for file in files] for path, files in collect_batches(settings, waiting)}
    assert found["incoming/Invoice.eml"] == ["incoming/Invoice/b.pdf", "incoming/invoice.pdf", "attachments/Invoice/a.pdf"]
    assert found["incoming/sub/Invoice.eml"] == ["incoming/sub/INVOICE.xlsx"] and found["incoming/incoming.eml"] == []
    assert waiting == ["c.pdf"]
