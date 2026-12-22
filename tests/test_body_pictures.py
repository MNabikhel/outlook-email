"""The pictures shown in an email's body: a photo of a receipt or a pasted screenshot is a file someone sent, and is
read and checked like one; a signature's logo, an icon, a tracking pixel or an advertisement's banner is not."""

from __future__ import annotations

import base64
import io
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

from controller_inbox.body_pictures import BodyPictures
from controller_inbox.folder_mail import _parse_eml, ingest_folder, parse_msg
from controller_inbox.fraud import attachments_locked
from controller_inbox.graph import GraphMailbox
from controller_inbox.ocr import engine_name
from msgfactory import build_message, require

RECEIPT = ["HARBOR HARDWARE", "Receipt / Invoice INV-3317", "Paint and rollers   $ 612.40", "Delivery            $  25.00", "Total due           $ 637.40"]
BANK_LETTER = ["Dear customer,", "We have changed our bank account. Please update our bank details", "before your next payment.",
               "New routing number 021000021", "New account number 123456789", "Regards, Acme Billing"]
SIGNED = "<p>Kind regards,</p><p>Maya Chen<br>Controller, Taz Industries<br>T: +1 415 555 0134 | maya@taz.com</p>"


# What a picture says is read by the real OCR reader, which isn't built for Python 3.13 and newer yet. What CloseDesk does
# without one is tried on every Python.
READ_HERE = pytest.mark.skipif(not engine_name(), reason="no OCR reader on this computer")


def picture(width: int, height: int, lines=(), kind: str = "PNG", size: int = 34) -> bytes:
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    if min(width, height) > 8:
        draw.rectangle((2, 2, width - 3, height - 3), outline="navy")
    for n, line in enumerate(lines):
        draw.text((40, 40 + n * (size * 2)), line, fill="black", font=ImageFont.load_default(size))
    out = io.BytesIO()
    image.save(out, kind)
    return out.getvalue()


def eml(html: str, pictures: list[tuple[str, str, bytes]], *, subject="Harbor Hardware", sender="Dave Ruiz <dave@taz.com>", plain="", headers="", number=1) -> bytes:
    """``pictures``: each its Content-ID, its file name and its bytes, shown inline as mail programs send them."""
    head = f"From: {sender}\r\nTo: maya@taz.com\r\nSubject: {subject}\r\nDate: Mon, 21 Sep 2026 08:0{number}:00 -0400\r\nMessage-ID: <p{number}@taz.com>\r\n{headers}MIME-Version: 1.0\r\n"
    body = "Content-Type: multipart/related; boundary=R\r\n\r\n--R\r\n"
    if plain:
        body += f"Content-Type: multipart/alternative; boundary=A\r\n\r\n--A\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{plain}\r\n--A\r\n"
    body += f"Content-Type: text/html; charset=utf-8\r\n\r\n<html><body>{html}</body></html>\r\n"
    body += "--A--\r\n" if plain else ""
    out = (head + body).encode()
    for cid, name, data in pictures:
        kind = "jpeg" if name.lower().endswith((".jpg", ".jpeg")) else name.rsplit(".", 1)[-1]
        out += (f"--R\r\nContent-Type: image/{kind}; name={name}\r\nContent-Disposition: inline; filename={name}\r\n"
                f"Content-ID: <{cid}>\r\nContent-Transfer-Encoding: base64\r\n\r\n").encode() + base64.encodebytes(data)
    return out + b"--R--\r\n"


def files(tmp_path, *args, **kwargs) -> list[str]:
    path = tmp_path / "mail.eml"
    path.write_bytes(eml(*args, **kwargs))
    return [att.filename for att in _parse_eml(path).attachments]


def drop(store, settings, *mails: bytes):
    settings.ensure_data_dir()
    for number, data in enumerate(mails):
        (settings.inbox_incoming / f"{number}.eml").write_bytes(data)
        ingest_folder(store, settings)
    return store.list_emails(limit=20)


PHOTO = picture(1000, 1300, RECEIPT, "JPEG", 40)


# --- Kept -----------------------------------------------------------------------------------------------------------


@READ_HERE
def test_an_iphone_photo_of_an_invoice_is_read_and_isnt_a_missing_attachment(store, settings):
    assert len(PHOTO) < 400_000
    text = "Hi Maya, please pay this one, invoice attached."
    html = f'<div dir="auto">{text}<br><img src="cid:9E23A1@home" id="x" alt="image0.jpeg"><br>Sent from my iPhone</div>'
    (email,) = drop(store, settings, eml(html, [("9E23A1@home", "image0.jpeg", PHOTO)], plain=f"{text}\r\n\r\nSent from my iPhone"))
    (att,) = email.attachments
    assert att.filename == "image0.jpeg" and "637.40" in att.extracted_text
    assert "missing_attachment" not in email.flags
    assert not any("missing" in action.title.lower() for action in store.get_email(email.id).actions)


def test_without_an_ocr_reader_a_photo_and_what_is_under_a_signature_are_kept(store, settings, tmp_path, monkeypatch):
    monkeypatch.setattr("controller_inbox.ocr.engine_name", lambda: "")
    text = "Hi Maya, please pay this one, invoice attached."
    (email,) = drop(store, settings, eml(f'<div>{text}<br><img src="cid:a@b"></div>', [("a@b", "image0.jpeg", PHOTO)], plain=text))
    assert [att.filename for att in email.attachments] == ["image0.jpeg"] and "missing_attachment" not in email.flags
    html = f'<p>See below.</p>{SIGNED}<p><img src="cid:c@d"></p>'
    assert files(tmp_path, html, [("c@d", "image002.png", picture(560, 300, ["Deposit slip", "Total 4,250.00"], size=40))]) == ["image002.png"]


def test_a_photo_sent_from_a_phone_with_nothing_written_is_kept(tmp_path):
    html = '<div dir="auto"><br></div><div dir="auto">Sent from my iPhone</div><img src="cid:a@b"><div>Begin</div>'
    assert files(tmp_path, html, [("a@b", "image1.jpeg", PHOTO)]) == ["image1.jpeg"]


@pytest.mark.parametrize("width,height", [(1240, 760), (700, 260), (420, 150), (900, 40)])
def test_a_screenshot_pasted_in_outlook_is_kept_beside_the_signatures_logo(width, height):
    require()
    html = (f'<p>Can you check these two lines?</p><p><img width={width} height={height} src="cid:image001.png@01DB"></p><p>Thanks!</p>'
            f'{SIGNED}<p><img width=220 height=80 src="cid:image002.png@01DB"></p>')
    message = build_message("Two lines", "Can you check these two lines?", html=html, logo=picture(width, height))
    message.add_attachment("image002.png", picture(220, 80), mime_type="image/png", content_id="image002.png@01DB")
    assert [att.filename for att in _parse(message)] == ["image001.png"]


def _parse(message):
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "m.msg"
        message.save(str(path))
        return parse_msg(path).attachments


@READ_HERE
def test_a_bank_letter_pasted_as_a_picture_gets_the_caution_an_attached_one_does(store, settings):
    letter = picture(1100, 700, BANK_LETTER)
    data = eml('<p>Please see the letter.</p><img src="cid:a@b">', [("a@b", "letter.png", letter)], sender="Acme Billing <ar@acme-billing.net>", subject="September documents")
    (email,) = drop(store, settings, data)
    assert "bank_change_caution" in email.flags or attachments_locked(email), email.flags


def test_a_receipt_under_the_signature_is_kept(tmp_path):
    html = f'<p>Receipt below.</p>{SIGNED}<p><img src="cid:logo@x" width="180" height="60"></p><p><img src="cid:a@b"></p>'
    assert files(tmp_path, html, [("logo@x", "image001.png", picture(180, 60)), ("a@b", "image002.png", PHOTO)]) == ["image002.png"]


@READ_HERE
def test_a_smaller_picture_under_the_signature_is_kept_when_it_says_more_than_a_signature(tmp_path):
    slip = picture(560, 300, ["Deposit slip", "Total 4,250.00"], size=40)
    banner = picture(560, 160, ["Taz Industries"], size=40)
    html = f'<p>See below.</p>{SIGNED}<p><img src="cid:banner@x"></p><p><img src="cid:a@b"></p>'
    assert files(tmp_path, html, [("banner@x", "image001.png", banner), ("a@b", "image002.png", slip)]) == ["image002.png"]


def test_a_picture_in_a_forwarded_email_is_kept(tmp_path):
    html = ('<p>Please book this.</p><div><b>From:</b> Harbor Hardware &lt;ar@harbor.com&gt;<br><b>Sent:</b> Monday, September 21, 2026 8:00 AM<br>'
            '<b>Subject:</b> Receipt</div><p>Your receipt:</p><img src="cid:a@b">')
    assert files(tmp_path, html, [("a@b", "image001.png", picture(700, 300, ["Total 4,250.00"]))], subject="FW: Receipt") == ["image001.png"]


def test_a_photo_the_computer_cant_open_is_kept_and_a_small_one_is_not(tmp_path):
    html = '<p>Photo of the check:</p><img src="cid:a@b"><img src="cid:c@d">'
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x07" * 200_000
    assert files(tmp_path, html, [("a@b", "IMG_0412.heic", heic), ("c@d", "image002.heic", heic[:3000])]) == ["IMG_0412.heic"]


# --- Left out ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("html,name,size", [
    (f'<p>Approved.</p>{SIGNED}<img width=250 height=90 src="cid:a@b">', "image001.png", (250, 90)),  # Outlook's signature
    (f'<p>Approved.</p>{SIGNED}<img width=125 height=45 src="cid:a@b">', "image001.png", (1000, 360)),  # a sharp logo, shown small
    ('<p>Approved.</p><div id="Signature"><p>Maya Chen</p><img style="width:2.1in;height:.8in" src="cid:a@b"></div>', "Outlook-k2x1abcd.png", (400, 150)),
    ('<p>Approved.</p><p>Follow us</p><a href="https://linkedin.com/x"><img src="cid:a@b"></a>', "image003.png", (32, 32)),
    ('<p>Approved.</p><img src="cid:a@b" width="1" height="1">', "pixel.gif", (1, 1)),
    ('<p>Approved.</p><img src="cid:a@b">', "line.png", (900, 3)),
    ('<img src="cid:a@b"><p>Dear customer, your statement is ready.</p>', "image001.png", (280, 90)),  # a letterhead
    (f'<p>Approved.</p>{SIGNED}<a href="https://taz.com/award"><img src="cid:a@b"></a>', "image004.png", (600, 150)),  # a linked banner
    (f'<p>Approved.</p>{SIGNED}<img src="cid:a@b">', "Taz logo.png", (640, 300)),
])
def test_a_logo_an_icon_a_line_or_a_banner_is_left_out(tmp_path, html, name, size):
    kind = "GIF" if name.endswith("gif") else "PNG"
    assert files(tmp_path, html, [("a@b", name.replace(" ", "_"), picture(*size, kind=kind))]) == []


def test_a_marketing_mails_pictures_are_left_out(tmp_path):
    html = ('<table><tr><td><a href="https://shop.example/1"><img src="cid:hero@x" width="600" height="300"></a></td></tr>'
            '<tr><td>Autumn sale: 20% off all shelving until Sunday.</td></tr><tr><td><img src="cid:side@x"></td>'
            '<td><a href="https://shop.example/2"><img src="cid:shelf@x"></a></td></tr></table><p><a href="https://shop.example/u">Unsubscribe</a></p>')
    shown = [("hero@x", "hero.png", picture(1200, 600)), ("side@x", "side.png", picture(280, 200)), ("shelf@x", "shelf.jpg", picture(800, 800, kind="JPEG"))]
    assert files(tmp_path, html, shown, headers="List-Unsubscribe: <https://shop.example/u>\r\n") == []


def test_the_missing_attachment_is_still_asked_for_when_only_a_logo_came(store, settings):
    html = f'<p>Please find attached invoice 7741.</p>{SIGNED}<img src="cid:a@b" width=200 height=70>'
    (email,) = drop(store, settings, eml(html, [("a@b", "image001.png", picture(200, 70))]))
    assert not email.attachments and "missing_attachment" in email.flags


def test_a_reply_quoting_the_picture_doesnt_file_the_invoice_again(store, settings):
    first = eml('<p>Please pay this one.</p><img src="cid:a@b">', [("a@b", "image0.jpeg", PHOTO)])
    quote = '<p>On Mon, Sep 21, 2026 at 8:01 AM Dave Ruiz &lt;dave@taz.com&gt; wrote:</p><blockquote><p>Please pay this one.</p><img src="cid:a@b"></blockquote>'
    reply = eml(f"<p>Paid today, thanks.</p>{quote}", [("a@b", "image0.jpeg", PHOTO)], subject="RE: Harbor Hardware", sender="Maya Chen <maya@taz.com>",
                headers="In-Reply-To: <p1@taz.com>\r\n", number=2)
    emails = {email.subject: email for email in drop(store, settings, first, reply)}
    assert [att.filename for att in emails["Harbor Hardware"].attachments] == ["image0.jpeg"]
    assert not emails["RE: Harbor Hardware"].attachments
    # Dropped again, it brings nothing new either; and a reply whose first email isn't here keeps the picture.
    assert len(drop(store, settings, reply)) == 2
    assert not store.get_email(emails["RE: Harbor Hardware"].id).attachments


def test_a_reply_quoting_a_picture_that_isnt_here_keeps_it(store, settings):
    quote = '<p>On Mon, Sep 21, 2026 at 8:01 AM Dave Ruiz &lt;dave@taz.com&gt; wrote:</p><blockquote><p>Please pay this one.</p><img src="cid:a@b"></blockquote>'
    (email,) = drop(store, settings, eml(f"<p>Can you take this one?</p>{quote}", [("a@b", "image0.jpeg", PHOTO)], subject="RE: Harbor Hardware"))
    assert [att.filename for att in email.attachments] == ["image0.jpeg"]


# --- Microsoft 365 ----------------------------------------------------------------------------------------------------


class _Graph:
    """Microsoft 365, which says an email with only pictures in its body has no attachments."""

    mailbox = ""

    def __init__(self, html: str, pictures: list[tuple[str, str, bytes]]) -> None:
        self.html, self.pictures = html, pictures

    def _user_root(self) -> str:
        return "/me"

    def signed_in_user(self) -> dict:
        return {"mail": "maya@taz.com"}

    def get_json(self, path: str, params=None) -> dict:
        if path.endswith("/attachments"):
            return {"value": [{"@odata.type": "#microsoft.graph.fileAttachment", "id": cid, "name": name, "contentType": "image/png", "isInline": True,
                               "contentId": cid, "contentBytes": base64.b64encode(data).decode()} for cid, name, data in self.pictures]}
        return {"value": [{"id": "m1", "subject": "Two lines", "from": {"emailAddress": {"name": "Dave Ruiz", "address": "dave@taz.com"}},
                           "receivedDateTime": "2026-09-21T12:00:00Z", "body": {"contentType": "html", "content": self.html}, "hasAttachments": False}]}


def test_microsoft_365_mail_keeps_a_screenshot_and_leaves_the_logo_out(store, settings):
    from controller_inbox.pipeline import ingest_mailbox

    html = f'<p>Can you check this?</p><img src="cid:a@b">{SIGNED}<img src="cid:logo@x">'
    shown = [("a@b", "image.png", picture(700, 260)), ("logo@x", "image001.png", picture(250, 90))]
    ingest_mailbox(GraphMailbox(_Graph(html, shown)), store, settings)
    (email,) = store.list_emails(limit=5)
    assert [att.filename for att in email.attachments] == ["image.png"] and email.has_attachments
    ingest_mailbox(GraphMailbox(_Graph(html.replace('<img src="cid:a@b">', ""), shown[1:])), store, settings)
    assert len(store.list_emails(limit=5)) == 1


# --- Speed ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("html", [
    "<img " * 60_000, "<a href=x " * 40_000, "<img src=cid:a@b " + "width=" * 60_000 + ">", "<p>x</p>" * 40_000 + '<img src="cid:a@b">',
    '<img src="cid:a@b">' * 12_000, "<v:shape " * 30_000 + "style='width:" + "9" * 100_000,
])
def test_a_long_or_odd_body_is_read_quickly(html):
    began = time.perf_counter()
    BodyPictures(html, "Maya Chen").keeps("image001.png", picture(300, 120), "a@b")
    assert time.perf_counter() - began < 15
