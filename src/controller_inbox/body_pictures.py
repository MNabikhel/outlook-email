"""Which pictures shown in an email's body are files someone sent, and which are its decoration.

A photo of a receipt, a pasted screenshot and a letter sent as a picture come in the body the same way as the logo under
a signature, a social media icon or a tracking pixel. They are told apart by how large the picture is shown, where it
is (beside the signature, behind a link, in an advertisement) and what it is called:

- an icon, a line or a tracking pixel is decoration wherever it is;
- one the size of a page or a photo is a file, wherever it is;
- in between, one the size of a logo is decoration beside a signature, behind a link or in an advertisement, and a
  banner is when it is behind a link too. Any other is a file.

One beside the signature that is larger than a logo is read, and left out when it says no more than a signature does.
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from urllib.parse import unquote

from controller_inbox.patterns import when_used

SIGNATURE = "signature"  # beside a signature, and larger than a logo

ICON_SIDE = 160  # both sides at most: an icon, a badge, a portrait beside a name
THIN_SIDE = 16  # a line, a spacer, a tracking pixel
LOGO_AREA = 60_000  # 300 by 200
PAGE_SIDE, PAGE_AREA = 400, 250_000  # a photo, a page, a screenshot of a window
SURE_BYTES = 400_000  # a file this large is no logo, however it is shown

_PICTURE_NAMES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff", ".emz", ".wmz", ".emf", ".wmf", ".svg")
# What a signature's or an advertisement's picture is called; "Outlook-ab12cd34.png" is Outlook on the web's name for
# the pictures of a signature.
_DECOR_NAME = when_used(r"(?i)logo|signature|banner|icon|facebook|linkedin|twitter|instagram|youtube|\bfooter\b|\bheader\b|^outlook-")
_BULK = when_used(r"(?i)\bunsubscribe\b|\bview\s+(?:this\s+email\s+)?in\s+(?:your\s+)?browser\b")
_TAG = when_used(r"(?i)<(/?a|img|v:shape|v:imagedata)\b([^<>]*)>")
_CID = when_used(r"(?i)\bsrc\s*=\s*[\"']?\s*cid:([^\"'\s<>]+)")
_MARK = when_used("\ue000(\\d+)\ue001")

_SIGN_OFF = when_used(
    r"(?i)^\W*(?:(?:with\s+)?(?:many|much|kind|kindest|best|warm|warmest)\s+)?"
    r"(?:thanks|thank\s+you|thx|regards|wishes|cheers|sincerely|respectfully|cordially|yours|best|mit\s+freundlichen\s+gr[üu][ßs]+en|"
    r"cordialement|saludos|atentamente|cordiali\s+saluti|met\s+vriendelijke\s+groet(?:en)?)"
    r"(?:\s+(?:truly|sincerely|faithfully|again|so\s+much|very\s+much|in\s+advance|and\s+(?:kind\s+|best\s+)?regards))?\W*$"
    r"|^\W*(?:sent\s+from\s+my\b|get\s+outlook\s+for\b)"
)
_CONTACT = when_used(
    r"(?i)(?:^|[\s|•·,])(?:t|tel|telephone|p|ph|phone|m|mob|mobile|c|cell|d|direct|o|office|f|fax|e|e-?mail|w|web)\s?[.:]?\s?(?=[+(]?\d[\d\s().-]{6,}\d)"
    r"|(?:^|[\s|•·,])(?:e|e-?mail|w|web)\s?:\s?\S+\.\S+"
    r"|^\W*[+(]?\d[\d\s().-]{7,}\d\W*$|^\W*(?:www\.|https?://)\S+\W*$|^(?=[^@]*@)\W*[\w.+-]+@[\w-]+\.[\w.-]+\W*$"
)
_FROM_LINE = when_used(r"(?im)^\W*(?:from|von|de|da|van|fra|fr[åa]n)\s?:\W*([^<\n\[(]{2,80})")
_HEADER_LINE = when_used(r"^\W*[^\W\d_]{2,12}\s?:")


def is_picture(content_type: str, filename: str) -> bool:
    return (content_type or "").lower().startswith("image/") or (filename or "").lower().endswith(_PICTURE_NAMES)


@dataclass
class _Shown:
    """One place in the body where a picture is shown."""

    cid: str
    width: float  # as the HTML says, in pixels; 0 when it doesn't
    height: float
    linked: bool  # behind a link
    label: str  # its description
    placed: bool = False  # found in the text
    quoted: bool = False
    signed: bool = False  # beside a signature
    first: bool = False  # nothing is written before it


class BodyPictures:
    """The pictures in one email's HTML body. ``sender``: the name it came from, which closes its signature.
    ``bulk``: sent to a list (a newsletter), as its headers say."""

    def __init__(self, html: str, sender: str = "", *, bulk: bool = False) -> None:
        self._html = html or ""
        self._sender = sender
        self._bulk = bulk or _BULK.search(self._html) is not None
        self._found: dict[str, list[_Shown]] | None = None  # worked out for the first picture whose size doesn't settle it

    def shows(self, cid: str) -> bool:
        """Whether the body shows the picture with this Content-ID."""
        cid = (cid or "").strip().strip("<>")
        return bool(cid) and (cid in self._html or cid in unquote(self._html))

    def keeps(self, filename: str, data: bytes, cid: str) -> bool:
        """Whether a picture shown in the body is a file someone sent, rather than decoration."""
        place = self._place(filename, data, cid)
        return place is not None and not (place == SIGNATURE and _only_a_signature(data))

    def quotes(self, cid: str) -> bool:
        """Whether a picture is only shown in an earlier email this one quotes or forwards."""
        shown = self._shown().get(_key(cid), [])
        return bool(shown) and all(one.quoted for one in shown)

    def _place(self, filename: str, data: bytes, cid: str) -> str | None:
        """None for a picture that is decoration; else "", or ``SIGNATURE`` for one that must be read to tell."""
        shown = self._shown().get(_key(cid), [])
        if len(data) >= SURE_BYTES:
            return ""
        pixels = picture_size(data)
        if pixels and _tiny(*pixels):
            return None
        places = [place for one in shown or [_Shown(_key(cid), 0, 0, False, "")] if (place := self._judge(one, pixels, filename, len(data))) is not None]
        if not places:
            return None
        return "" if "" in places else SIGNATURE

    def _judge(self, one: _Shown, pixels: tuple[int, int] | None, filename: str, size: int) -> str | None:
        width, height = _size_shown(one, pixels, size)
        if _tiny(width, height):
            return None
        named = bool(_DECOR_NAME.search(f"{filename} {one.label}"))
        area = width * height
        if min(width, height) >= PAGE_SIDE and area >= PAGE_AREA:
            return None if one.linked and self._bulk else ""
        if area < LOGO_AREA:
            letterhead = one.first and width <= 320
            return None if one.signed or one.linked or named or self._bulk or letterhead or not one.placed else ""
        if (one.linked and (one.signed or width >= 3 * height or self._bulk)) or (named and one.signed):
            return None
        return SIGNATURE if one.signed else ""

    def _shown(self) -> dict[str, list[_Shown]]:
        if self._found is None:
            self._found = {}
            for one in _pictures_in(self._html, self._sender):
                self._found.setdefault(one.cid, []).append(one)
        return self._found


def _key(cid: str) -> str:
    return unquote(cid or "").strip().strip("<>").lower()


def _tiny(width: float, height: float) -> bool:
    return min(width, height) < THIN_SIDE or max(width, height) <= ICON_SIDE


def picture_size(data: bytes) -> tuple[int, int] | None:
    """A picture's width and height, from its first bytes; None for a kind that can't be opened here (HEIC, SVG)."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:
        return None


def _size_shown(one: _Shown, pixels: tuple[int, int] | None, size: int) -> tuple[float, float]:
    """How large the picture is shown: the smaller of its own size and the size the HTML gives it. Neither known (an
    iPhone's HEIC photo), it is taken by its bytes: a logo is a few KB."""
    if pixels is None:
        if one.width and one.height:
            return one.width, one.height
        return (100, 100) if size < 10_000 else (400, 200) if size < 100_000 else (1000, 1000)
    width, height = pixels
    scale = min(one.width / width if one.width else 1, one.height / height if one.height else 1, 1)
    return width * scale, height * scale


def _pictures_in(html: str, sender: str) -> list[_Shown]:
    """The pictures an email's HTML shows by Content-ID, in order, each with where it is in the text."""
    from controller_inbox.classify import QUOTE_START_RE
    from controller_inbox.extract import html_to_text

    found: list[_Shown] = []
    pieces: list[str] = []
    pos, linked, shape = 0, False, ""
    for tag in _TAG.finditer(html):
        name, attributes = tag.group(1).lower(), tag.group(2)
        if name in ("a", "/a"):
            linked = name == "a" and re.search(r"(?i)\bhref\s*=", attributes) is not None
        elif name == "v:shape":
            shape = attributes  # Word writes a floating picture's size on the shape around it
        elif source := _CID.search(attributes):
            width, height = _asked(attributes if name == "img" else shape)
            label = re.search(r"(?i)\balt\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", attributes)
            found.append(_Shown(_key(source.group(1)), width, height, linked, (label.group(1) or label.group(2) or "") if label else ""))
            pieces += [html[pos : tag.end()], f"<br>\ue000{len(found) - 1}\ue001<br>"]
            pos = tag.end()
    if not found:
        return []
    text = html_to_text("".join(pieces) + html[pos:])
    begins = [quote.start() for quote in QUOTE_START_RE.finditer(text) if quote.group(0).strip() != ">"]
    # A bare forward has nothing of its own: the forwarded email is what was sent.
    own = not begins or bool(_MARK.sub("", text[: begins[0]]).strip()) or bool(_MARK.search(text[: begins[0]]))
    at = 0
    for mark in _MARK.finditer(text):
        number = int(mark.group(1))
        if number >= len(found):
            continue
        while at < len(begins) and begins[at] < mark.start():
            at += 1
        start = begins[at - 1] if at else 0
        one = found[number]
        one.placed = True
        one.quoted = at > (0 if own else 1)
        before = _MARK.sub("", text[max(start, mark.start() - 1500) : mark.start()])
        named = _FROM_LINE.match(text[start : start + 200]) if at else None
        one.signed = _signed(before, named.group(1) if named else "" if at else sender)
        one.first = not any(line.strip() and not _HEADER_LINE.match(line) for line in before.split("\n"))
    # A floating picture is written twice, the first time where only Word looks: it is where its second copy is.
    for one, after in zip(found, found[1:], strict=False):
        if not one.placed and after.placed:
            one.placed, one.quoted, one.signed, one.first, one.linked = True, after.quoted, after.signed, after.first, after.linked
    return found


def _asked(attributes: str) -> tuple[float, float]:
    """The width and height a tag's attributes or its style ask for, in pixels; 0 when they don't say."""
    def one(side: str) -> float:
        styled = re.search(rf"(?i)(?<![\w-]){side}\s*:\s*([\d.]{{1,9}})\s*(px|pt|in|cm|mm)?", attributes)
        if styled:
            per = {"pt": 96 / 72, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4}.get((styled.group(2) or "px").lower(), 1)
            return _number(styled.group(1)) * per
        plain = re.search(rf"(?i)\b{side}\s*=\s*[\"']?\s*(\d{{1,6}})(?![\d%])", attributes)
        return _number(plain.group(1)) if plain else 0

    return one("width"), one("height")


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return 0


def _signed(before: str, name: str) -> bool:
    """Whether the text just before a picture is a signature: a closing word, how to reach the person, or their name on
    a line of its own, with only short lines since."""
    names = {part.strip(" ,.'\"").casefold() for part in (name, *name.split()[:1]) if len(part.strip(" ,.'\"")) > 1}
    lines = [line.strip() for line in before.split("\n") if line.strip()]
    for line in reversed(lines[-12:]):
        if len(line) > 160:
            return False
        if _SIGN_OFF.match(line) or _CONTACT.search(line) or line.strip(" ,.-–—").casefold() in names:
            return True
    return False


# What a document or a screenshot says and a signature doesn't: an amount, a date, an account, a bill.
_SAYS_MORE = when_used(
    r"(?i)[$€£]\s?\d|\b\d{1,3}(?:,\d{3})+\b|\b\d+\.\d{2}\b|\b\d{1,2}[/.]\d{1,2}[/.]\d{2,4}\b|"
    r"\b(?:invoice|receipt|total|balance|amount|account|routing|bank|iban|swift|statement|order|payment|due|paid|tax)\b"
)


# The same banner comes under every email of a colleague: read once.
_READ: dict[str, bool] = {}


def _only_a_signature(data: bytes) -> bool:
    """Whether a picture beside a signature says no more than one does: a name, a title, how to reach them. Not when
    there is no OCR engine to read it with: it is kept then."""
    from controller_inbox.ocr import engine_name, image_text

    if not engine_name():
        return False
    digest = hashlib.sha256(data).hexdigest()
    if digest not in _READ:
        text = image_text(data)
        if len(_READ) >= 500:
            _READ.clear()
        _READ[digest] = not _SAYS_MORE.search(text) and len(text.split()) <= 40
    return _READ[digest]
