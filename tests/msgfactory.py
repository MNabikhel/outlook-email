"""Build real Outlook .msg files for tests, shaped like the ones Outlook saves.

Two sender shapes matter: mail from outside arrives with Internet headers
(From, Reply-To, Date, Message-ID), and mail from a colleague on the same
Exchange server carries an /O=EXCHANGELABS/… address plus a separate SMTP
address property.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest

try:
    from aspose.email_foss import msg
except ImportError:  # the dev extra isn't installed: only the tests that build a .msg file skip
    msg = None

SENDER_SMTP = 0x5D01


def require() -> None:
    """Skip the test when .msg files can't be built here. Called where a test starts, it also covers .msg files
    built later on another thread (a background sync), where a skip would only stop that thread."""
    if msg is None:
        pytest.skip("building .msg files needs aspose-email-foss (the dev extra)")


def build_message(
    subject: str,
    body: str,
    *,
    sender_name: str = "Maya Chen",
    sender_email: str = "maya@taz.com",
    exchange: bool = False,
    reply_to: str = "",
    sent: datetime | None = None,
    message_id: str = "",
    attachments: list[tuple[str, bytes, str]] | None = None,
    forwarded: list[tuple[str, "msg.MapiMessage"]] | None = None,
    logo: bytes | None = None,
    html: str = "",
    headers: list[str] | None = None,
    conversation_index: bytes = b"",
    in_reply_to: str = "",
    references: str = "",
):
    """``headers``: more Internet headers ("In-Reply-To: <...>"). ``conversation_index``, ``in_reply_to`` and
    ``references``: the message's own properties, as Exchange mail without Internet headers has them."""
    require()
    sent = sent or datetime(2026, 9, 28, 14, 30, tzinfo=timezone.utc)
    message = msg.MapiMessage.create(subject, body)
    string = msg.PropertyTypeCode.PTYP_STRING
    message.set_property(msg.PropertyId.SENDER_NAME, string, sender_name)
    if exchange:
        message.set_property(msg.PropertyId.SENDER_ADDRESS_TYPE, string, "EX")
        message.set_property(
            msg.PropertyId.SENDER_EMAIL_ADDRESS,
            string,
            f"/O=EXCHANGELABS/OU=EXCHANGE ADMINISTRATIVE GROUP/CN=RECIPIENTS/CN={sender_name.replace(' ', '').lower()}",
        )
        message.set_property(SENDER_SMTP, string, sender_email)
    else:
        lines = [
            f"From: {sender_name} <{sender_email}>",
            f"Date: {format_datetime(sent)}",
            f"Subject: {subject}",
            f"Message-ID: {message_id or '<' + subject.replace(' ', '-').lower() + '@' + sender_email.split('@')[-1] + '>'}",
        ]
        if reply_to:
            lines.append(f"Reply-To: {reply_to}")
        message.set_property(msg.PropertyId.TRANSPORT_MESSAGE_HEADERS, string, "\r\n".join(lines + (headers or [])) + "\r\n")
    if conversation_index:
        message.set_property(0x0071, msg.PropertyTypeCode.PTYP_BINARY, conversation_index)
    if in_reply_to:
        message.set_property(0x1042, string, in_reply_to)
    if references:
        message.set_property(0x1039, string, references)
    message.set_property(msg.PropertyId.MESSAGE_DELIVERY_TIME, msg.PropertyTypeCode.PTYP_TIME, sent)
    if html:
        message.body_html = html
    for name, data, mime in attachments or []:
        message.add_attachment(name, data, mime_type=mime)
    if logo is not None:
        message.add_attachment("image001.png", logo, mime_type="image/png", content_id="image001.png@01DB")
    for name, inner in forwarded or []:
        message.add_embedded_message_attachment(inner, filename=name, mime_type="application/vnd.ms-outlook")
    return message


def write_msg(path: Path, subject: str, body: str, **kwargs) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build_message(subject, body, **kwargs).save(str(path))
    return path


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF = "application/pdf"


def without_the_file(message, method: int, url: str = "") -> bytes:
    """The .msg with its first attachment kept as Outlook keeps one it doesn't hold: no data, and PR_ATTACH_METHOD
    ``method`` (7 is a link shared from OneDrive or SharePoint, whose address is ``url``)."""
    import struct

    from aspose.email_foss.msg import MsgWriter
    from aspose.email_foss.msg.writer import MsgStream

    document = message.to_msg_document()
    attachment = next(storage for storage in document.root.storages if storage.name.startswith("__attach"))
    properties = attachment.find_stream("__properties_version1.0")
    kept = bytearray(properties.data[:8])
    for at in range(8, len(properties.data), 16):
        entry = bytearray(properties.data[at : at + 16])
        (tag,) = struct.unpack_from("<I", entry)
        if tag == 0x37050003:
            struct.pack_into("<I", entry, 8, method)
        if tag != 0x37010102:  # PR_ATTACH_DATA_BIN
            kept += entry
    properties.data = bytes(kept)
    dropped = {"__substg1.0_37010102", "__substg1.0_370D001F"}
    attachment.streams = [stream for stream in attachment.streams if stream.name not in dropped]
    if url:
        attachment.streams.append(MsgStream("__substg1.0_370D001F", url.encode("utf-16-le")))
    return MsgWriter.to_bytes(document)
