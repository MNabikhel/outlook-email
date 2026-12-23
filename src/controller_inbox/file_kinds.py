"""What a file really is, by its first bytes, and what is said of one CloseDesk can't read: a Word document that is
really RTF or a web page, a web page saved in one file (MHTML), an XML file's fields as lines, and the note kept as the
text of a file of a kind that isn't read or that has a password."""

from __future__ import annotations

import re
from html import unescape

from controller_inbox.patterns import when_used

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # how a Word, Excel or PowerPoint 97-2003 file starts, and a protected newer one

PROTECTED = "[This file is password-protected, so CloseDesk can't read it. Open it with its password to see what it says.]"

# Kinds with no reader here: what each is called, and what to ask the sender for instead.
_WORD, _BOOK, _DECK, _ARCHIVE, _PHOTO = "a PDF or a .docx", "an .xlsx or a PDF", "a PDF or a .pptx", "the files in a .zip", "a JPG or a PDF"
_UNREAD = {
    ".doc": ("an old Word document", _WORD),
    ".dot": ("an old Word template", _WORD),
    ".odt": ("an OpenDocument text", _WORD),
    ".pages": ("an Apple Pages document", _WORD),
    ".wpd": ("a WordPerfect document", _WORD),
    ".xps": ("an XPS document", "a PDF"),
    ".oxps": ("an XPS document", "a PDF"),
    ".ods": ("an OpenDocument spreadsheet", _BOOK),
    ".xlsb": ("a binary Excel workbook", _BOOK),
    ".numbers": ("an Apple Numbers spreadsheet", _BOOK),
    ".ppt": ("an old PowerPoint deck", _DECK),
    ".pps": ("an old PowerPoint show", _DECK),
    ".odp": ("an OpenDocument presentation", _DECK),
    ".key": ("an Apple Keynote deck", _DECK),
    ".heic": ("an iPhone photo", _PHOTO),
    ".heif": ("an iPhone photo", _PHOTO),
    ".rar": ("a RAR archive", _ARCHIVE),
    ".7z": ("a 7-Zip archive", _ARCHIVE),
}


def ending(filename: str) -> str:
    return "." + filename.lower().rsplit(".", 1)[-1] if "." in (filename or "") else ""


def cant_read(kind: str) -> str:
    """The note kept as the text of a file of this kind (".doc"), or "" for a kind that is read or isn't known."""
    if kind not in _UNREAD:
        return ""
    name, instead = _UNREAD[kind]
    return f"[CloseDesk can't read this kind of file: it is {name} ({kind}). Nothing in it was read or checked. Open it to see what it says, or ask the sender for {instead}.]"


_NO_READER = "[CloseDesk can't read this kind of file"
_NOT_READ = (_NO_READER, "[This file is password-protected", "[This PDF is password-protected", "[CloseDesk didn't open this file")


def not_read(text: str) -> bool:
    """Whether a file's text is only the note saying why it wasn't read."""
    return (text or "").lstrip().startswith(_NOT_READ)


def has_text(text: str) -> bool:
    """Whether a file gave any text: the note on a kind that isn't read is none of its own."""
    return bool((text or "").strip()) and not text.lstrip().startswith(_NO_READER)


def is_heif(data: bytes) -> bool:
    """An iPhone photo by its first bytes, whatever its name."""
    return data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1")


def protected(data: bytes) -> bool:
    """A Word, Excel or PowerPoint file saved with a password: a newer one is no longer a zip but an encrypted package
    inside an OLE file; a Word 97-2003 one says so at its start. (An old workbook's reader says so itself.)"""
    if not data.startswith(OLE):
        return False
    try:
        import olefile

        ole = olefile.OleFileIO(data)
        try:
            if ole.exists("EncryptedPackage"):
                return True
            return ole.exists("WordDocument") and bool(ole.openstream("WordDocument").read(12)[11] & 0x01)
        finally:
            ole.close()
    except Exception:
        return False


_PAGE_START = when_used(
    r"(?is)\s*(?:(?:<!--(?:(?!-->).)*-->|<\?xml\b[^>]*>)\s*)*<(?:!doctype\s+html|html|head|body|meta|title|link|style|table|div|p|center|font|span|h[1-6])\b"
)


def is_page(text: str) -> bool:
    """Whether a file's first characters are those of a web page."""
    return _PAGE_START.match(text) is not None


def saved_page(data: bytes) -> str:
    """The web pages in a page saved in one file (MHTML, as Word and Excel save one and many report tools send), or ""
    when it isn't one."""
    if not re.match(rb"\s*(?:[\w-]+:[^\n]*\n(?:[ \t][^\n]*\n)*){0,30}?(?i:mime-version|content-type):", data[:4096]):
        return ""
    import email

    from controller_inbox.documents import decode_text

    try:
        parts = [part for part in email.message_from_bytes(data.lstrip()).walk() if part.get_content_type() == "text/html"]
        return "\n".join(decode_text(part.get_payload(decode=True) or b"") for part in parts)
    except Exception:  # noqa: BLE001 - a damaged one is read as the text it is
        return ""


# XML ------------------------------------------------------------------------------------------

_WORD_XML = when_used(r"<w:t(?:\s[^<>]*)?>([^<]*)</w:t>|(</w:p>|<w:br\b[^<>]*>|<w:cr\b[^<>]*>)|(</w:tc>)|(<w:(?:tab|noBreakHyphen)\s*/>)")


def word_xml_text(text: str) -> str:
    """The text of a Word document saved as one XML file (Word 2003's own, or Word's "flat" one)."""
    out = []
    for said, line, cell, mark in _WORD_XML.findall(text):
        out.append("\n" if line else " | " if cell else "-" if "Hyphen" in mark else "\t" if mark else unescape(said))
    return re.sub(r"\n(?= \| )|(?: \| )+(?=\n|$)", "", "".join(out)).strip()


_XML_TAG = when_used(r"<([^<>]*)>|([^<]+)")
_XML_FIELD = when_used(r"""(?<![\w.:-])([\w.:-]{1,100})\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_LONG_VALUE = 2_000


def _xml_label(name: str) -> str:
    """"cbc:PaymentDueDate" as "Payment due date"; "IBAN" and "TAX_ID" keep their capitals."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|[_.-]+", " ", name.rsplit(":", 1)[-1]).split()
    said = " ".join(word if word.isupper() and len(word) > 1 else word.lower() for word in words)
    return said[:1].upper() + said[1:]


def xml_text(text: str) -> str:
    """An XML file's fields, one a line, as "Payment due date: 2026-10-15": the names are in its tags, where neither a
    reader nor the checks would find them. The currency an amount's tag names is put before the amount."""
    from controller_inbox.classify import strip_html_comments

    first, *held = strip_html_comments(text).split("<![CDATA[")
    if held:  # text kept as it is, its own "<" among it
        from html import escape

        pieces = [first]
        for piece in held:
            inside, _end, after = piece.partition("]]>")
            pieces += [escape(inside), after]
        first = "".join(pieces)
    lines: list[str] = []
    label, currency = "", ""
    for tag, said in _XML_TAG.findall(first):
        if tag[:1] in ("?", "!"):
            continue
        if tag:
            closes = tag.startswith("/")
            name, *more = tag.split(None, 1)
            fields = more[0] if more else ""
            label, currency = ("", "") if closes else (_xml_label(name.rstrip("/")[:100]), "")
            for field, double, single in () if closes else _XML_FIELD.findall(fields):
                value = unescape(double or single).strip()
                if not value or field.lower().startswith(("xmlns", "xsi:", "xml:")):
                    continue
                if "currency" in field.lower() and re.fullmatch(r"[A-Z]{3}", value) and not fields.rstrip().endswith("/"):
                    currency = value + " "
                else:
                    lines.append(f"{label} {_xml_label(field).lower()}: {value}")
        elif value := unescape(said).strip():
            if len(value) > _LONG_VALUE and not re.search(r"\s", value[:_LONG_VALUE].replace("\n", "").replace("\r", "")):
                value = "(a file kept inside this one, not read here)"
            lines.append(f"{label}: {currency}{value}" if label else value)
    return "\n".join(lines)
