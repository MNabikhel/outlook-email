"""What is attached inside a winmail.dat (TNEF), as Outlook sends it to recipients of mail written in Rich Text.

Each file's name (attTransportFilename, the long name among its MAPI properties, else attAttachTitle) and its bytes
(attAttachData); an email attached inside is a stream of its own among its MAPI properties. The message's own Rich Text
body is left out. What the stream only names (an embedded object, an entry cut short) is given without bytes, so it can
be said. A damaged stream gives what was read up to that point.
"""

from __future__ import annotations

import logging
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath, PureWindowsPath

log = logging.getLogger(__name__)

SIGNATURE = 0x223E9F78
MAX_STREAM = 60_000_000
MAX_FILES = 200

_LEVEL_ATTACHMENT = 2
_CUT_SHORT = -1
_ATT_RENDDATA = 0x00069002  # an attachment starts
_ATT_TITLE = 0x00018010
_ATT_DATA = 0x0006800F
_ATT_TRANSPORT_NAME = 0x00019001
_ATT_MAPI = 0x00069005  # the attachment's MAPI properties
_ATT_MESSAGE = 0x00069003  # the message's own
_ATT_SUBJECT = 0x00018004
_ATT_BODY = 0x0002800C

_PR_SUBJECT, _PR_BODY, _PR_HTML, _PR_RTF = 0x0037, 0x1000, 0x1013, 0x1009
_PR_SENT, _PR_DELIVERED = 0x0039, 0x0E06
_PR_FROM_NAMES, _PR_FROM_ADDRESSES = (0x0042, 0x0C1A), (0x5D01, 0x5D02, 0x0C1F, 0x0065)
_PR_ATTACH_DATA, _PR_ATTACH_LONG_FILENAME = 0x3701, 0x3707
MESSAGE = bytes.fromhex("0703020000000000c000000000000046")  # what an attached email's bytes begin with (IID_IMessage)

# MAPI property types with a fixed size (each value padded to 4 bytes).
_FIXED = {0x0002: 2, 0x0003: 4, 0x0004: 4, 0x0005: 8, 0x0006: 8, 0x0007: 8, 0x000A: 4, 0x000B: 2, 0x0014: 8,
          0x0040: 8, 0x0048: 16}
_VARIABLE = {0x000D, 0x001E, 0x001F, 0x0102}


@dataclass
class Message:
    """An email attached inside: ``rtf`` is its Rich Text body as it is kept (compressed), ``items`` what it carries."""

    subject: str = ""
    sender: str = ""
    sent: datetime | None = None
    body: str = ""
    html: bytes = b""
    rtf: bytes = b""
    items: list[Item] = field(default_factory=list)


@dataclass
class Item:
    """One thing attached: a file (``data``), an email (``message``), or only a name for what can't be read."""

    name: str
    data: bytes = b""
    message: Message | None = None


def is_tnef(data: bytes) -> bool:
    return len(data) >= 6 and struct.unpack_from("<I", data)[0] == SIGNATURE


def attached(data: bytes) -> list[Item]:
    """Everything attached inside the stream."""
    return _read(data, 0).items if is_tnef(data) and len(data) <= MAX_STREAM else []


MAX_NESTING = 3


def _read(data: bytes, depth: int) -> Message:
    message = Message()
    found: list[dict] = []
    cut = False
    for level, attr, value in _entries(data):
        if level == _CUT_SHORT:
            cut = True
            break
        if level != _LEVEL_ATTACHMENT:
            _read_message(message, attr, value)
            continue
        if attr == _ATT_RENDDATA or not found:
            if len(found) > MAX_FILES:
                break
            found.append({})
        current = found[-1]
        if attr == _ATT_TITLE:
            current["title"] = _text(value)
        elif attr == _ATT_TRANSPORT_NAME:
            current["transport"] = _text(value)
        elif attr == _ATT_DATA:
            current["data"] = value
        elif attr == _ATT_MAPI:
            for number, kind, item in _properties(value):
                if number == _PR_ATTACH_LONG_FILENAME and kind in (0x001E, 0x001F):
                    current["long"] = _string(kind, item)
                elif number == _PR_ATTACH_DATA and kind == 0x000D and item.startswith(MESSAGE) and is_tnef(item[16:]):
                    current["message"] = item[16:]
    for item in found[:MAX_FILES]:
        name = _safe_name(item.get("transport") or item.get("long") or item.get("title") or "")
        inner = _read(item["message"], depth + 1) if "message" in item and depth < MAX_NESTING else None
        if name or item.get("data") or inner:
            message.items.append(Item(name, item.get("data") or b"", inner))
    if len(found) > MAX_FILES:
        message.items.append(Item(f"The files past the first {MAX_FILES}"))
    elif cut and not (message.items and message.items[-1].name and not message.items[-1].data):
        message.items.append(Item("The rest of the files"))
    return message


def _entries(data: bytes) -> Iterator[tuple[int, int, bytes]]:
    pos = 6
    while pos + 9 <= len(data):
        level, attr, length = struct.unpack_from("<BII", data, pos)
        end = pos + 9 + length
        if end + 2 > len(data):
            log.warning("A winmail.dat ended in the middle of an entry")
            yield _CUT_SHORT, 0, b""  # what was read so far is kept
            return
        yield level, attr, data[pos + 9 : end]
        pos = end + 2  # the checksum


def _read_message(message: Message, attr: int, value: bytes) -> None:
    if attr == _ATT_SUBJECT:
        message.subject = message.subject or _text(value)
    elif attr == _ATT_BODY:
        message.body = message.body or _text(value)
    elif attr == _ATT_MESSAGE:
        texts: dict[int, str] = {}
        for number, kind, item in _properties(value):
            if kind in (0x001E, 0x001F):
                texts.setdefault(number, _string(kind, item))
            elif number == _PR_HTML:
                message.html = item
            elif number == _PR_RTF:
                message.rtf = item
            elif kind == 0x0040 and (number == _PR_SENT or (number == _PR_DELIVERED and message.sent is None)):
                message.sent = _when(item)
        message.subject = texts.get(_PR_SUBJECT) or message.subject
        message.body = texts.get(_PR_BODY) or message.body
        name = next((texts[number] for number in _PR_FROM_NAMES if texts.get(number)), "")
        address = next((texts[number] for number in _PR_FROM_ADDRESSES if "@" in texts.get(number, "")), "")
        message.sender = f"{name} <{address}>".strip() if address else name


def _when(value: bytes) -> datetime | None:
    try:
        return datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=struct.unpack("<Q", value[:8])[0] // 10)
    except (struct.error, OverflowError):
        return None


def _text(value: bytes) -> str:
    return value.split(b"\x00", 1)[0].decode("cp1252", errors="replace").strip()


def _string(kind: int, value: bytes) -> str:
    return value.decode("utf-16-le", errors="replace").split("\x00", 1)[0].strip() if kind == 0x001F else _text(value)


def _safe_name(name: str) -> str:
    """Only the file's own name: a path written into the stream ("..\\..\\x.pdf") is not followed."""
    name = PureWindowsPath(PurePosixPath(name.replace("\x00", "")).name).name.strip()
    return "" if name in {"", ".", ".."} else name[:200]


def _properties(blob: bytes) -> Iterator[tuple[int, int, bytes]]:
    """(number, type, value) of each MAPI property, up to one that can't be read. The named ones are passed over."""
    try:
        (count,) = struct.unpack_from("<I", blob, 0)
        pos = 4
        for _ in range(min(count, 1000)):
            ptype, pid = struct.unpack_from("<HH", blob, pos)
            pos += 4
            named = pid >= 0x8000
            if named:  # its GUID, then a number or a name
                (kind,) = struct.unpack_from("<I", blob, pos + 16)
                pos += 20
                if kind == 0:
                    pos += 4
                else:
                    (size,) = struct.unpack_from("<I", blob, pos)
                    pos += 4 + _pad(size)
            multi = bool(ptype & 0x1000)
            base = ptype & ~0x1000
            values = 1
            if multi or base in _VARIABLE:
                (values,) = struct.unpack_from("<I", blob, pos)
                pos += 4
            if base not in _VARIABLE and base not in _FIXED:
                return  # a type not known here: the rest can't be found
            for _ in range(min(values, 10_000)):
                size = _FIXED.get(base, 0)
                if base in _VARIABLE:
                    (size,) = struct.unpack_from("<I", blob, pos)
                    pos += 4
                if pos + size > len(blob):
                    return
                if not named:
                    yield pid, base, blob[pos : pos + size]
                pos += _pad(size)
    except struct.error:
        return


def _pad(size: int) -> int:
    return (size + 3) & ~3
