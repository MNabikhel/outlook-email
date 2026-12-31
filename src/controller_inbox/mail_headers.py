"""The lines above an email (From, Subject, Content-Type) that are longer than any mail program writes. Python's own
reader goes over what it has read again for every word: 100,000 letters took it minutes, and 200 parts of 5,000 letters
half a minute. Such a line is read plainly here, each letter once and nothing of it left out: what stands beyond a cut
would be shown by Outlook and never looked at for payment fraud. An ordinary one is read by Python as before."""

from __future__ import annotations

import binascii
import re
from email.policy import EmailPolicy
from types import MappingProxyType
from urllib.parse import quote, unquote_to_bytes

from controller_inbox.documents import decode_text
from controller_inbox.patterns import when_used

LONG = 1_000
_BLANKS = when_used(r"[ \t\r\n\f\v]+")


class MailPolicy(EmailPolicy):
    """How the lines of one email are read. Each is asked for up to ten times and read once: made anew for every email."""

    def __init__(self, **given):
        super().__init__(**given)
        object.__setattr__(self, "_read", {})

    def header_fetch_parse(self, name: str, value: str):
        if (name, value) not in self._read:
            read = self._parsed(name, value)
            read._parse_tree = None  # hundreds of times the size of the line, and only used to write it anew
            self._read[name, value] = read
        return self._read[name, value]

    def _parsed(self, name: str, value: str):
        if len(value) <= LONG:
            return super().header_fetch_parse(name, value)
        value = _BLANKS.sub(" ", value).strip(" ")
        # Most long ones are only a few words among thousands of blanks.
        return super().header_fetch_parse(name, value) if len(value) <= LONG else _Read(name, value)

    def fold_binary(self, name: str, value: str) -> bytes:
        """An email written out again (one attached to another) keeps its long lines as they came."""
        if len(value) <= LONG:
            return super().fold_binary(name, value)
        return "".join(f"{line}{self.linesep}" for line in re.split(r"\r\n|\r|\n", f"{name}: {value}")).encode("utf-8", "surrogateescape")


class _Read(str):
    """A long header as text, with what Python's email package asks of its own ones."""

    def __new__(cls, name: str, value: str):
        low = name.lower()
        params: dict[str, str] = {}
        if low in ("content-type", "content-disposition", "content-transfer-encoding"):
            text, params = _settings(_letters(value))
            text = re.sub(r"\s*/\s*", "/", text) if low == "content-type" else text.partition(" ")[0]
        else:
            text = words(value)
        # Python reads the settings from the text again: written so that nothing in them can be taken for a mark.
        self = super().__new__(cls, text + "".join(f"; {key}*=utf-8''{quote(said, safe='')}" for key, said in params.items()))
        self.name, self.defects, self.params = name, (), MappingProxyType(params)
        self.content_type = self.content_disposition = self.cte = text.lower()
        self.maintype, _, self.subtype = self.content_type.partition("/")
        return self


def words(value: str) -> str:
    """A header's text on one line, its coded words (=?utf-8?Q?...?=) decoded, also where it holds raw 8-bit letters."""
    return _BLANKS.sub(" ", _decoded(_letters(value))).strip()


_NAME_OR_REMARK = when_used(r'"[^"\\]*(?:\\.[^"\\]*)*(?:"|\\?\Z)|\([^()]*\)', re.S)
_ADDRESS = when_used(r"(?<![^\s<>,;:])[^\s<>,;:]+@[^\s<>,;:]+")


def addresses_alone(value: str) -> str:
    """The addresses in a list of people, without their names: of "ap@taz.com <x@evil.example>", the one it goes to."""
    found = []
    for person in _NAME_OR_REMARK.sub(" ", _letters(value)).split(","):
        if given := _ADDRESS.search(person, person.rfind("<") + 1):
            found.append(f"<{given.group()}>")
    return ", ".join(found)


def _letters(value: str) -> str:
    """Raw 8-bit letters as they were meant: UTF-8, else Windows-1252."""
    return value if value.isascii() else decode_text(value.encode("utf-8", "surrogateescape"))


_CODED = when_used(r"=\?([^?]+)\?([bBqQ])\?([^?]*)\?=")


def _decoded(text: str) -> str:
    """With its coded words decoded. The blanks between two of them are no part of the text, and a letter of several
    bytes can be split over two."""
    if "=?" not in text:
        return text
    out: list[str] = []
    held: list[bytes] = []
    charset, end = "", 0

    def write_held() -> None:
        from controller_inbox.folder_mail import _decode_with

        if held:
            out.append(_decode_with(b"".join(held), charset))
            held.clear()

    for word in _CODED.finditer(text):
        between, this = text[end : word.start()], word.group(1).partition("*")[0].strip().lower()
        if between.strip() or this != charset:
            write_held()
        if between.strip() or not end:
            out.append(between)
        held.append(_bytes_of(word.group(2), word.group(3)))
        charset, end = this, word.end()
    write_held()
    return "".join([*out, text[end:]])


def _bytes_of(kind: str, said: str) -> bytes:
    raw = said.encode("utf-8", "replace")
    if kind in "qQ":
        return binascii.a2b_qp(raw, header=True)
    try:
        return binascii.a2b_base64(raw + b"==")
    except binascii.Error:
        return raw


# A header's marks: quotes hold ";" and brackets as letters, and \" in them is a letter too. Outside them \ is a letter.
_PIECE = when_used(r'"[^"\\]*(?:\\.[^"\\]*)*(?:"|\\?\Z)|[();]|[^"();]+', re.S)
_IN_REMARK = when_used(r"[()]|\\.?|[^()\\]+", re.S)
_QUOTED = when_used(r'"([^"\\]*(?:\\.[^"\\]*)*)', re.S)
_NUMBERED = when_used(r"([^*]+)\*(?:(\d{1,6})(\*)?)?", re.S)
# A setting without quotes ends at one of these marks, for Python as for this; after a ' or a * it is no setting to Python.
_BARE = when_used(r"[^\s()<>@,:;\"\[\]/?=\\*']++(?!')")
_LETTERS = when_used(r"[^'\"]*'[^']*'")
# What an email is read by. Any other setting is left out, however many there are.
_READ_BY = ("boundary", "charset", "name", "filename")


def _settings(value: str) -> tuple[str, dict[str, str]]:
    """What a Content-... header says, without its remarks in brackets, and the settings that count."""
    parts: list[list[str]] = [[]]
    at, inside = 0, 0
    while at < len(value):
        piece = (_IN_REMARK if inside else _PIECE).match(value, at)
        at, mark = piece.end(), piece.group()
        if mark == "(":
            inside += 1
            parts[-1].append(" ")
        elif inside:
            inside -= mark == ")"
        elif mark == ";":
            parts.append([])
        else:
            parts[-1].append(mark)
    found: dict[str, list[tuple[int, bool, str]]] = {}
    odd: dict[str, list[tuple[int, bool, str]]] = {}  # "boundary=<cut>": passed over by Python, so it must not stand before one that is right
    for part in parts[1:]:
        name, _, said = "".join(part).partition("=")
        name, said = name.strip().lower(), said.strip()
        numbered = _NUMBERED.fullmatch(name)
        key = numbered.group(1).strip() if numbered else name
        if key not in _READ_BY:
            continue
        number = int(numbered.group(2) or 0) if numbered else 0
        coded = bool(numbered) and (numbered.group(2) is None or bool(numbered.group(3)))
        # A coded one says its letters first: utf-8''new%20bank.txt. In quotes they are inside them, or before them.
        starts = _LETTERS.match(said) if coded and not number else None
        quoted = _QUOTED.match(said, starts.end() if starts else 0)
        whole = re.sub(r"\\(.)", r"\1", quoted.group(1), flags=re.S) if quoted else ""
        if coded and not number and not starts and whole.count("'") < 2:
            odd.setdefault(key, [(0, True, whole or said.partition(" ")[0])])
            continue
        if quoted:
            said = (starts.group() if starts else "") + whole
        elif bare := _BARE.match(said, starts.end() if starts else 0):
            said = said[: bare.end()]  # a name with blanks and no quotes is seen to by folder_mail._part_name
        else:
            odd.setdefault(key, [(0, coded, said if "=?" in said else said.partition(" ")[0])])
            continue
        found.setdefault(key, []).append((number, coded, said))
    return "".join(parts[0]).strip(), {key: _joined(given) for key, given in (odd | found).items()}


def _joined(given: list[tuple[int, bool, str]]) -> str:
    """A setting sent in numbered pieces (filename*0=, filename*1=), in their order. Of one given twice, the first counts."""
    from controller_inbox.folder_mail import _decode_with

    given.sort(key=lambda piece: piece[0])
    if len(given) > 1 and not given[0][1] and given[1][0] == 0:
        given = given[:1]
    charset, out, held, count = "", [], "", 0

    def written(coded: str) -> str:
        return _decode_with(unquote_to_bytes(coded), charset)  # together, as a letter can be split over two pieces

    for number, coded, said in given:
        if number != count and not coded:
            continue
        if coded and not number and said.count("'") >= 2:
            charset, _language, said = said.split("'", 2)
        count += 1
        if coded:
            held += said
        else:
            out += [written(held), _decoded(said)]
            held = ""
    return "".join([*out, written(held)])
