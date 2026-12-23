"""What a file really is, by its first bytes, and what is said of one CloseDesk can't read: a Word document that is
really RTF or a web page, a web page saved in one file (MHTML), an XML file's fields as lines, and the note kept as the
text of a file of a kind that isn't read or that has a password."""

from __future__ import annotations

import io
import re
import zipfile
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


# Endings that are looked inside to see whether the file is something else; any other name is taken at its word.
_MAY_BE_MISNAMED = {"", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".docx", ".xlsx", ".pptx", ".doc", ".xls"}
_PICTURE_ENDINGS = (".png", ".jpg", ".jpeg", ".gif")
_OFFICE_PARTS = {"word/document.xml": ".docx", "xl/workbook.xml": ".xlsx", "ppt/presentation.xml": ".pptx"}


def may_be_misnamed(filename: str) -> bool:
    return ending(filename) in _MAY_BE_MISNAMED


def _what_it_is(data: bytes) -> str:
    """".pdf", ".png", ".jpg", ".docx", ".xlsx" or ".pptx" by the file's first bytes and, for a zip, what is in it;
    "" for anything else, and for an Office file that holds macros."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if re.match(rb"%PDF-\d\.\d\s", data) and b" obj" in data[:4096]:
        return ".pdf"
    if not data.startswith(b"PK\x03\x04"):
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = set(archive.namelist())
    except Exception:  # noqa: BLE001 - a damaged one keeps its name, and its reader says what is wrong
        return ""
    if "[Content_Types].xml" not in names or any(name.lower().endswith("vbaproject.bin") for name in names):
        return ""
    return next((kind for part, kind in _OFFICE_PARTS.items() if part in names), "")


def true_name(filename: str, data: bytes) -> str:
    """The name to read, show and save a file by: its own, or with the ending of what it really is added
    ("scan.pdf.png")."""
    named = ending(filename)
    if named not in _MAY_BE_MISNAMED:
        return filename
    real = _what_it_is(data)
    # Readers already open a picture under another picture's ending, and the old Office endings on newer files.
    if not real or real == named or (real in _PICTURE_ENDINGS and named in _PICTURE_ENDINGS):
        return filename
    if (named, real) in ((".doc", ".docx"), (".xls", ".xlsx")):
        return filename
    return f"{filename}{real}"


# XML ------------------------------------------------------------------------------------------

_WORD_XML = when_used(
    r"<w:t(?:\s[^<>]*)?>([^<]*)</w:t>|(</w:p>|<w:br\b[^<>]*>|<w:cr\b[^<>]*>)|(</w:tc>)|(<w:(?:tab|noBreakHyphen)\s*/>)"
    r"|<(/?)w:(r|p|pPr|rPrChange)(?=[\s/>])([^<>]*)>|<w:(vanish|rStyle|pStyle)(?=[\s/>])([^<>]*)>"
)
_XML_STYLE = when_used(r"(?s)<w:style(?=\s)([^<>]*)>(.*?)</w:style>")
_XML_VALUE = when_used(r"""\bw:val\s*=\s*["']([^"']*)["']""")


def _xml_value(attributes: str) -> str | None:
    found = _XML_VALUE.search(attributes)
    return found[1] if found else None


def _hiding_styles(text: str) -> tuple[dict[str, bool], str]:
    """Which styles of a Word XML document say their words are hidden or shown, its own or by the style each is based
    on, and the name of the style a paragraph has when it names none."""
    said: dict[str, bool] = {}
    based: dict[str, str] = {}
    normal = ""
    for attributes, inside in _XML_STYLE.findall(text):
        if not (name := re.search(r"""\bw:styleId\s*=\s*["']([^"']*)["']""", attributes)):
            continue
        if re.search(r"""\bw:default\s*=\s*["'](?:1|on|true)["']""", attributes) and "paragraph" in attributes:
            normal = name[1]
        inside = re.sub(r"(?s)<w:pPr\b.*?</w:pPr>", "", inside)
        if vanish := re.search(r"<w:vanish(?=[\s/>])([^<>]*)>", inside):
            said[name[1]] = _xml_value(vanish[1]) not in ("0", "false", "off")
        if parent := re.search(r"<w:basedOn(?=[\s/>])([^<>]*)>", inside):
            based[name[1]] = _xml_value(parent[1]) or ""
    for name in based:
        at, seen = name, set()
        while at in based and at not in said and at not in seen:
            seen.add(at)
            at = based[at]
        if at in said:
            said[name] = said[at]
    return said, normal


def word_xml_text(text: str, *, hidden_words: str = "marked") -> str:
    """The text of a Word document saved as one XML file (Word 2003's own, or Word's "flat" one). Words Word doesn't
    show are "marked" as "[hidden text: …]", as in a .docx, or "left out"."""
    from controller_inbox.documents import _said_hidden

    styles, normal = _hiding_styles(text) if "vanish" in text else ({}, "")
    out = []
    runs: list[list] = []  # each open run: what it says of hiding itself, and its character style
    paragraphs: list[str] = []  # each open paragraph's style
    within = {"pPr": 0, "rPrChange": 0}  # the paragraph mark's own settings and old formatting hide no words

    def unseen() -> bool:
        for said, style in runs:  # a text box in a hidden run is hidden with it
            if said is None:
                by = [styles.get(style), styles.get(paragraphs[-1] if paragraphs else normal)]
                said = sum(one is True for one in by) % 2 == 1
            if said:
                return True
        return False

    for match in _WORD_XML.finditer(text):
        said, line, cell, mark, closes, tag, attributes, setting, value = match.groups()
        if line:
            out.append("\n")
            if line == "</w:p>" and paragraphs:
                paragraphs.pop()
        elif cell:
            out.append(" | ")
        elif mark:
            out.append("-" if "Hyphen" in mark else "\t")
        elif tag:
            if attributes.endswith("/"):
                continue
            if tag in within:
                within[tag] = max(0, within[tag] + (-1 if closes else 1))
            elif tag == "r":
                if not closes:
                    runs.append([None, ""])
                elif runs:
                    runs.pop()
            elif not closes:
                paragraphs.append(normal)
        elif setting:
            if within["rPrChange"]:
                continue
            if setting == "pStyle":
                if paragraphs:
                    paragraphs[-1] = _xml_value(value) or ""
            elif runs and not within["pPr"]:
                if setting == "rStyle":
                    runs[-1][1] = _xml_value(value) or ""
                else:
                    runs[-1][0] = _xml_value(value) not in ("0", "false", "off")
        else:
            said = unescape(said)
            if said.strip() and unseen():
                said = f"\ue000{said}\ue001" if hidden_words == "marked" else ""
            out.append(said)
    joined = _said_hidden("".join(out))
    return re.sub(r"\n(?= \| )|(?: \| )+(?=\n|$)", "", joined).strip()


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
