"""Mail that came sealed in one file: signed with its text inside (S/MIME), or encrypted (S/MIME, PGP, Microsoft's
protected messages). A signed one is only wrapped, so it is unwrapped and read. An encrypted one can't be read here:
its text then says so, and the email is kept with what needs the person."""

from __future__ import annotations

from collections.abc import Iterator
from itertools import islice

ENCRYPTED = "This email is encrypted, so CloseDesk couldn't read it. Open it in Outlook."
SIGNED = "This email is signed in a way CloseDesk couldn't read. Open it in Outlook."
GARBLED = "This email is put together in a way CloseDesk couldn't read. Open it in Outlook."

SMIME_TYPES = {"application/pkcs7-mime", "application/x-pkcs7-mime"}
PGP_BEGINS, PGP_ENDS = "-----BEGIN PGP MESSAGE-----", "-----END PGP MESSAGE-----"

_SIGNED_KIND = bytes.fromhex("2a864886f70d010702")  # 1.2.840.113549.1.7.2
_OCTETS, _OCTETS_IN_PIECES = 0x04, 0x24
_DEEPEST, _MOST_PIECES = 12, 200_000


def not_opened(body: str) -> bool:
    """Whether an email's text says that the email itself couldn't be read."""
    says = (ENCRYPTED, SIGNED, GARBLED)
    return (body or "").startswith(says) or (body or "").endswith(says)


def why_sealed(filename: str, content_type: str, data: bytes, *, alone: bool) -> str:
    """What to say of an email that came in this file, "" when the file isn't a sealed email. ``alone``: the email has
    no text of its own. An encrypted file on an email that does have a text is only a file."""
    name = (filename or "").lower()
    if name.endswith(".rpmsg"):
        return ENCRYPTED
    if name == "smime.p7m" or (alone and (content_type or "").lower() in SMIME_TYPES):
        return SIGNED if _SIGNED_KIND in data[:40] else ENCRYPTED
    return ENCRYPTED if alone and data[:100].lstrip().startswith(PGP_BEGINS.encode()) else ""


def without_armor(body: str) -> str:
    """A text without the block of letters an email encrypted with PGP has in its place, which says nothing."""
    if not body.lstrip().startswith(PGP_BEGINS):
        return body
    end = body.find(PGP_ENDS)
    return f"{ENCRYPTED}\n\n{body[end + len(PGP_ENDS):].strip() if end >= 0 else ''}".strip()


def signed_content(data: bytes) -> bytes | None:
    """The email inside a signed S/MIME file, None when the file is something else or is damaged. The signature isn't
    checked: Outlook does that."""
    try:
        whole = _value(data, 0, len(data))
        kind, holder = islice(_values(data, whole), 2)
        if data[kind[1] : kind[2]] != _SIGNED_KIND:
            return None
        _version, _digests, content = islice(_values(data, next(_values(data, holder))), 3)
        _type, wrapped = islice(_values(data, content), 2)
        return b"".join(_octets(data, next(_values(data, wrapped)))) or None
    except (ValueError, IndexError, StopIteration, RuntimeError):
        return None


# A value in such a file: (its tag, where its content starts and ends, where the next value starts).
_Value = tuple[int, int, int, int]


def _value(data: bytes, pos: int, end: int, depth: int = 0) -> _Value:
    """The value at ``pos``. One written as a stream doesn't give its length: it goes on to two zero bytes."""
    if depth > _DEEPEST or pos + 2 > end or data[pos] & 0x1F == 0x1F:
        raise ValueError("not a sealed email")
    tag, length = data[pos], data[pos + 1]
    start = pos + 2
    if length == 0x80:
        at = start
        for _ in range(_MOST_PIECES):
            if data[at : at + 2] == b"\x00\x00":
                return tag, start, at, at + 2
            at = _value(data, at, end, depth + 1)[3]
        raise ValueError("not a sealed email")
    if length > 0x80:
        size = length & 0x7F
        if size > 8:
            raise ValueError("not a sealed email")
        length = int.from_bytes(data[start : start + size], "big")
        start += size
    if start + length > end:
        raise ValueError("cut short")
    return tag, start, start + length, start + length


def _values(data: bytes, inside: _Value) -> Iterator[_Value]:
    _tag, pos, end, _next = inside
    while pos < end:
        found = _value(data, pos, end)
        yield found
        pos = found[3]


def _octets(data: bytes, value: _Value, depth: int = 0) -> Iterator[bytes]:
    if value[0] == _OCTETS:
        yield data[value[1] : value[2]]
    elif value[0] == _OCTETS_IN_PIECES and depth < _DEEPEST:
        for piece in _values(data, value):
            yield from _octets(data, piece, depth + 1)
    else:
        raise ValueError("not a sealed email")
