"""The parts of an email whose header names the line between them wrongly. Python's email package reads "boundary=cut:1"
as "cut", as the standard has it, and then finds no parts; many mail programs read it whole and show them. Its text was
then only letters and figures (base64) here, and a payment-fraud request in it was not seen by the check. Which line
stands between the parts is told from the email itself: only one that is really there counts. An email whose parts were
found is left as it was read, unless it also holds the lines another reading of its header would divide it by."""

from __future__ import annotations

import quopri
import re
from collections import Counter
from collections.abc import Iterator
from email.message import EmailMessage
from email.parser import Parser

from controller_inbox.documents import decode_text
from controller_inbox.patterns import when_used

# So many times one email is divided anew: each goes over its text again. What is left then is said to be unread.
_MOST = 20
# No program names its line in more than 70 letters, or gives it so often in one header.
_LONGEST, _MOST_NAMED = 200, 10
_DASHED = when_used(r"--(?<![^\r\n]--)([^\r\n]+)(?:\r\n|\r|\n|\Z)")
_NAMED = when_used(r"boundary\s{0,20}(?:\*\d{0,6}\*?\s{0,20})?=\s{0,20}", re.I)
_QUOTED = when_used(r'"([^"\\]*(?:\\.[^"\\]*)*)"')
_ENDS = when_used(r"[\s;\"'<>(),]|\Z")
# A line that starts a part, for a header that doesn't name it at all: what the part is stands right below.
_STARTS = when_used(r"--(?<![^\r\n]--)(?=\S)([^\r\n]+)(?:\r\n|\r|\n)Content-[A-Za-z-]{1,40}:", re.I)
_OF_A_PART = when_used(r"(?<![^\r\n])Content-[A-Za-z-]{1,40}:", re.I)
# What a check can't read in a text that couldn't be divided: how a part is encoded, and lines of nothing but its
# letters. Lines that only divide it or say what a part is go with them.
_CODING = when_used(r"(?<![^\r\n])[ \t]{0,20}Content-Transfer-Encoding[ \t]{0,20}:\s{0,20}(?!(?:7bit|8bit|binary)\b)(quoted-printable\b)?", re.I)
_CODED_LINE = when_used(r"(?<![^\r\n])[ \t]{0,20}[A-Za-z0-9+/]{16,}+={0,2}[ \t]{0,20}(?:\r\n|\r|\n|\Z)")
_MARK_LINE = when_used(r"(?<![^\r\n])[ \t]{0,20}(?:--[^\s]*+|Content-[A-Za-z-]{1,40}:[ \t]{0,20}[^\s;]*+(?:;[ \t]{0,20}[^\s;]*+)*+)[ \t]{0,20}(?:\r\n|\r|\n|\Z)", re.I)
_LAST_LINE_END = when_used(r"(?:\r\n|(?<!\r)\n|\r)\Z")
_SAYS_NOTHING = when_used(r"(?:this is a (?:(?:multi-?part|cryptographically signed) message in MIME format|MIME-encapsulated message)\.{0,3})?", re.I)


def find_parts(message: EmailMessage, data: bytes) -> None:
    """Divide what Python left whole. ``data``: the email as it came, as Python drops what follows a line that ends the
    parts before the first of them. A piece of text outside the parts is kept as one marked ``aside``, and the text as it
    was, which another mail program may show, as one marked ``undivided``. What can't be divided though it plainly has
    parts is marked ``garbled``."""
    left, loose, whole = _MOST, None, None
    for part in _walked(message):
        kinds = [re.sub(r"[\r\n]+", "", str(said)) for name, said in part.raw_items() if name.lower() == "content-type"]
        if not any(said.lstrip(" \t\"'(").lower().startswith("multipart") for said in kinds):
            continue
        if loose is None:
            loose = {said for holder in _walked(message) for _name, text in _texts(holder) for said in _lines(text)}
        used = part.get_boundary()
        cuts = list(dict.fromkeys([*(cut for said in kinds for cut in _as_written(said)), *([used] if used else [])]))
        if not part.is_multipart():
            raw = part.get_payload() or ""
            texts = [raw]
            if str(part.get("content-transfer-encoding") or "").strip().lower() in ("base64", "quoted-printable"):
                texts.append((part.get_payload(decode=True) or b"").decode("ascii", "surrogateescape"))
            found = next(((text, cut) for text in texts if (cut := _cut_of(text, cuts))), None)
            if found is None and used and left:
                whole = data.decode("ascii", "surrogateescape") if whole is None else whole
                left -= 1
                if rest := _after_the_end(whole, used):
                    found = (rest, used)
            if found is None or not left:
                # Under two Content-Types a file can come first: it is that file, as before.
                file = part.get_content_maintype() != "text" and not part.get_content_type().strip(" \t\"'(").startswith("multipart")
                if not file and (not left or any(_OF_A_PART.search(text) for text in texts)):
                    part.garbled = True  # type: ignore[attr-defined]
                continue
            left -= 1
            text, cut = found
            outside, parts = _divided(text, cut, part)
            if text not in texts:
                outside.append(raw)
            part.set_payload([*parts, *_aside(outside), _piece(text, undivided=True)])
            loose.update(_lines(text))
        # An attached email whose own headers ran into those of its part: the parts are that email's.
        host = part.get_payload()[0] if part.get_content_maintype() == "message" else part
        while standing := loose.intersection(cuts):
            if not left:
                host.set_payload([*_parts_of(host), _piece("", garbled=True)])
                break
            left -= 1
            named = _line_of(*standing)
            held = ((holder, name, text, found["cut"]) for holder in _walked(part) for name, text in _texts(holder) for found in named.finditer(text) if not found["ends"])
            if (first := next(held, None)) is None:
                break
            holder, name, text, cut = first
            outside, parts = _divided(text, cut, part)
            setattr(holder, name, outside[0])
            host.set_payload([*_parts_of(host), *parts, *_aside(outside[1:]), _piece(text, undivided=True)])


def readable(text: str) -> tuple[str, bool]:
    """Of a text that couldn't be divided what a person and the check can read, and whether some of it was left out."""
    codings = {bool(found.group(1)) for found in _CODING.finditer(text)}
    if False in codings:
        text = _MARK_LINE.sub("", _CODED_LINE.sub("", text))
    if True in codings:
        text = decode_text(quopri.decodestring(text.encode("utf-8", "surrogateescape")))
    return text.strip(), False in codings


def _walked(part: EmailMessage) -> Iterator[EmailMessage]:
    """The part and all in it. An attached email that is encoded is left as it came: it is decoded and read later
    (folder_mail._attached_email), and what is changed in it here would be written into it."""
    yield part
    encoded = part.get_content_maintype() == "message" and str(part.get("content-transfer-encoding") or "").strip().lower() in ("base64", "quoted-printable")
    if part.is_multipart() and not encoded:
        for sub in part.get_payload():
            yield from _walked(sub)


def _line_of(*cuts: str) -> re.Pattern[str]:
    """The lines these would divide an email by, and the ones they would end it with."""
    either = "|".join(re.escape(cut) for cut in sorted(cuts, key=len, reverse=True))
    return re.compile(rf"--(?<![^\r\n]--)(?P<cut>{either})(?P<ends>--)?[ \t]*(?:\r\n|\r|\n|\Z)")


def _parts_of(host: EmailMessage) -> list[EmailMessage]:
    """The parts it has. One that was only a text has that text beside its parts from now on."""
    return host.get_payload() if host.is_multipart() else _aside([host.get_payload() or ""])


def _texts(part: EmailMessage) -> Iterator[tuple[str, str]]:
    """What of a part was not divided: its text, and what stands before and after its own parts."""
    for name in () if hasattr(part, "undivided") else ("_payload", "preamble", "epilogue"):
        if isinstance(text := getattr(part, name, None), str):
            yield name, text


def _lines(text: str) -> set[str]:
    return {line.group(1).rstrip(" \t") for line in _DASHED.finditer(text)}


def _as_written(said: str) -> Iterator[str]:
    """What a Content-Type can mean by its boundary: in quotes, what they hold; without them, all up to any mark it might
    end at, the longest first."""
    starts = [found.end() for found in _NAMED.finditer(said)]
    half = _MOST_NAMED // 2
    for start in starts if len(starts) <= _MOST_NAMED else starts[:half] + starts[-half:]:
        given = said[start : start + _LONGEST]
        if quoted := _QUOTED.match(given):
            yield from filter(None, (quoted.group(1).rstrip(), re.sub(r"\\(.)", r"\1", quoted.group(1)).rstrip()))
            continue
        for bare in (given, given.lstrip("\"'<(")):
            ends = [end.start() for end in _ENDS.finditer(bare)]
            yield from filter(None, (bare[:end].rstrip() for end in reversed(ends)))


def _cut_of(text: str, cuts: list[str]) -> str:
    """The line that stands between the parts of this text: one the header names, else the first that plainly starts one
    and stands there again."""
    there = Counter(line.group(1).rstrip(" \t") for line in _DASHED.finditer(text))
    if named := next((cut for cut in cuts if cut in there), ""):
        return named
    starts = (line.group(1).rstrip(" \t") for line in _STARTS.finditer(text))
    return next((cut for cut in starts if there[cut] > 1 or there[f"{cut}--"]), "")


def _after_the_end(whole: str, cut: str) -> str:
    """What follows when the line that ends the parts stands before the first of them, "" when it doesn't."""
    ended = 0
    for line in _line_of(cut).finditer(whole):
        if not line["ends"]:
            return whole[ended:] if ended else ""
        ended = ended or line.end()
    return ""


def _divided(text: str, cut: str, part: EmailMessage) -> tuple[list[str], list[EmailMessage]]:
    """The text outside the parts (what stands before them first), and the parts."""
    outside: list[str] = []
    parts: list[EmailMessage] = []
    at, inside = 0, False

    def take(end: int) -> None:
        piece = text[at:end]
        if not inside:
            outside.append(piece)
        elif piece:
            # A digest's parts are emails without saying so.
            digest = "Content-Type: message/rfc822\n" if piece[0] in "\r\n" and part.get_content_type() == "multipart/digest" else ""
            parts.append(Parser(policy=part.policy).parsestr(digest + _LAST_LINE_END.sub("", piece)))  # type: ignore[arg-type]

    for line in _line_of(cut).finditer(text):
        take(line.start())
        at, inside = line.end(), not line["ends"]
    take(len(text))
    return outside, parts


def _aside(outside: list[str]) -> list[EmailMessage]:
    text = "\n".join(said for piece in outside if not _SAYS_NOTHING.fullmatch(said := piece.strip()))
    return [_piece(text, aside=True)] if text else []


def _piece(text: str, **marks: bool) -> EmailMessage:
    piece = EmailMessage()
    piece._payload = text  # as Python keeps a part it has read: letters that are no ASCII as the bytes they came as
    vars(piece).update(marks)
    return piece
