"""The parts of an email whose header names the line between them wrongly. Python's email package reads "boundary=cut:1"
as "cut", as the standard has it, and then finds no parts; many mail programs read it whole and show them. Its text was
then only letters and figures (base64) here, and a payment-fraud request in it was not seen by the check. Which line
stands between the parts is told from the email itself: only one that is really there counts. An email whose parts were
found is left as it was read, unless it also holds the lines another reading of its header would divide it by.

A header can also fail to say that there are parts: "Content-Type : multipart/mixed" (a blank before the colon) ends the
header for Python, as does a line that is no header line, and there can be no Content-Type, or one that says text and yet
names a line. Such an email is divided only when it plainly has parts. One that quotes another's source has words of its
own around it, and stays as it is.

Another mail program may show such an email undivided, and the check for payment fraud held some for what stands in the
letters as they came. So one that is divided is read a second time without any of this (``both_ways``), and the pipeline
runs the check on both readings."""

from __future__ import annotations

import logging
import quopri
import re
from collections import Counter
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from email.errors import MissingHeaderBodySeparatorDefect
from email.message import EmailMessage
from email.parser import Parser
from typing import TypeVar

from controller_inbox import trouble
from controller_inbox.documents import decode_text
from controller_inbox.extract import html_to_text
from controller_inbox.patterns import when_used

log = logging.getLogger(__name__)

T = TypeVar("T")
# Whether mail is read just now as it was before there was any dividing, and what of it was read in a new way. Each
# thread has its own.
_AS_BEFORE: ContextVar[bool] = ContextVar("read_as_before", default=False)
_ANEW: ContextVar[list[bool] | None] = ContextVar("read_anew", default=None)


def as_before() -> bool:
    """Whether mail is read just now as it was before there was any dividing (``both_ways``)."""
    return _AS_BEFORE.get()


def anew() -> bool:
    """Asked before something is read in another way than it was before there was any dividing: whether it may be. It is
    noted, so the email is read in both ways. Every such change asks this first."""
    if as_before():
        return False
    if (noted := _ANEW.get()) is not None:
        noted.append(True)
    return True


def both_ways(read: Callable[[], T], *, always: bool = False) -> tuple[T, T | None]:
    """What ``read`` gives, and what it gives when nothing is divided at any depth: None when that is the same, which is
    known without reading twice. ``always``: it is known to be another."""
    if as_before():
        return read(), None
    noted: list[bool] = []
    token = _ANEW.set(noted)
    try:
        now = read()
    except Exception:
        if not noted:
            raise
        log.warning("Couldn't read an email that was divided anew: it is read as it came", exc_info=True)
        return _undivided(read), None
    finally:
        _ANEW.reset(token)
    if not (noted or always):
        return now, None
    try:
        return now, _undivided(read)
    except Exception as exc:
        if trouble.said(exc):
            raise  # the disk is full, say: no fault of the email
        log.info("An email could be read only divided anew", exc_info=True)
        return now, None


def _undivided(read: Callable[[], T]) -> T:
    token = _AS_BEFORE.set(True)
    try:
        return read()
    finally:
        _AS_BEFORE.reset(token)


# So many times one email is divided anew: each goes over its text again. What is left then is said to be unread.
_MOST = 20
# No program names its line in more than 70 letters, or gives it so often in one header.
_LONGEST, _MOST_NAMED = 200, 10
_DASHED = when_used(r"--(?<![^\r\n]--)([^\r\n]+)(?:\r\n|\r|\n|\Z)")
_NAMED = when_used(r"boundary\s{0,20}(?:\*\d{0,6}\*?\s{0,20})?=\s{0,20}", re.I)
_QUOTED = when_used(r'"([^"\\]*(?:\\.[^"\\]*)*)"')
_ENDS = when_used(r"[\s;\"'<>(),]|\Z")
_OF_A_PART = when_used(r"(?<![^\r\n])Content-[A-Za-z-]{1,40}:", re.I)
# Header lines that Python took for text, as one of them has a blank before its colon, and what each says.
_RUN_ON = when_used(r"(?:(?!--)[!-9;-~]{1,100}+[ \t]{0,20}:[^\r\n]*+(?:\r\n|\r|\n|\Z)(?:[ \t]+[^\r\n]*+(?:\r\n|\r|\n|\Z))*+)++")
# One that is no header line at all, and ended the header for Python: ">From ...", a wrapped line that lost its blank.
_ODD_LINE = when_used(r"(?!--)[^\r\n]{1,1000}+(?:\r\n|\r|\n)")
_SAYS_KIND = when_used(r"(?<![^\r\n])(?:Content-Type[ \t]{0,20}:((?:[^\r\n]|(?:\r\n|\r|\n)[ \t])*+)|MIME-Version[ \t]{0,20}:[^\r\n]*+)(?:\r\n|\r|\n|\Z)", re.I)
_A_KIND = when_used(r"[\s\"'(]{0,20}[\w.+-]{1,100}+\s{0,20}/\s{0,20}[\w.+-]")
_HEADER_LINE = when_used(r"[^\r\n]++(?:\r\n|\r|\n|\Z)(?:[ \t]+[^\r\n]*+(?:\r\n|\r|\n|\Z))*+")
_BLANK_BEFORE_COLON = when_used(r"(?<![^\r\n])(Content-[A-Za-z-]{1,40})[ \t]{1,20}:", re.I)
# Below the line that starts a part: what the part is, after no more than a few other lines about it.
_HEADED = when_used(r"(?:(?!Content-)[!-9;-~]{1,100}+[ \t]{0,20}:[^\r\n]*+(?:\r\n|\r|\n)){0,9}+Content-[A-Za-z-]{1,40}[ \t]{0,20}:", re.I)
_ONLY_CODED = when_used(r"(?:[ \t]{0,20}(?:[A-Za-z0-9+/]++={0,2}[ \t]{0,20})?(?:\r\n|\r|\n|\Z))*+")
_WORDS = when_used(r"\w")
# What a check can't read in a text that couldn't be divided: how a part is encoded, and lines of nothing but its
# letters. Lines that only divide it or say what a part is go with them.
_CODING = when_used(r"(?<![^\r\n])[ \t]{0,20}Content-Transfer-Encoding[ \t]{0,20}:\s{0,20}(?!(?:7bit|8bit|binary)\b)(quoted-printable\b)?", re.I)
_CODED_LINE = when_used(r"(?<![^\r\n])[ \t]{0,20}[A-Za-z0-9+/]{16,}+={0,2}[ \t]{0,20}(?:\r\n|\r|\n|\Z)")
_MARK_LINE = when_used(r"(?<![^\r\n])[ \t]{0,20}(?:--[^\s]*+|Content-[A-Za-z-]{1,40}:[ \t]{0,20}[^\s;]*+(?:;[ \t]{0,20}[^\s;]*+)*+)[ \t]{0,20}(?:\r\n|\r|\n|\Z)", re.I)
# A part in base64: its header, and its letters. And a header line that says what a part is, with a name in it.
_CODED_PART = when_used(r"(?<![^\r\n])(Content-Transfer-Encoding[ \t]{0,20}:\s{0,20}base64\b[^\r\n]*+(?:\r\n|\r|\n)(?:[^\r\n]++(?:\r\n|\r|\n)){0,50}+)(?:\r\n|\r|\n)(?:[ \t]{0,20}(?:[A-Za-z0-9+/]++={0,2}[ \t]{0,20})?(?:\r\n|\r|\n|\Z))++", re.I)
_ABOUT_PART = when_used(r"(?<![^\r\n])Content-(?:Type|Disposition|Transfer-Encoding|ID)[ \t]{0,20}:[^\r\n]*+(?:(?:\r\n|\r|\n)[ \t]+[^\r\n]++)*+(?:\r\n|\r|\n|\Z)", re.I)
_QUOTED_NAME = when_used(r'"([^"\r\n]{0,300})"')
_WORD = when_used(r"\w+")
# What the header says of that line, on a line that lost the blank before it.
_LEFT_OF_HEADER = when_used(r'(?<![^\r\n])boundary=(?:"[^"\r\n]{1,200}"|[^\s"]{1,200});?[ \t]{0,20}(?=[\r\n]|\Z)', re.I)
_LAST_LINE_END = when_used(r"(?:\r\n|(?<!\r)\n|\r)\Z")
_SAYS_NOTHING = when_used(r"(?:this is a (?:(?:multi-?part|cryptographically signed) message|message with multiple parts) in MIME format\.{0,3}|this is a MIME-encapsulated message\.{0,3}|this is an (?:S/MIME|OpenPGP/MIME) signed message(?: \(RFC \d{4} and \d{4}\))?\.?|this is a MIME-formatted message\.\s{1,4}If you see this text it means that your\s{1,4}E-mail software does not support MIME-formatted messages\.|this message is in MIME format\.\s{1,4}Since your mail reader does not understand\s{1,4}this format, some or all of this message may not be legible\.)?", re.I)


def find_parts(message: EmailMessage, data: bytes) -> None:
    """Divide what Python left whole. ``data``: the email as it came, as
    Python drops what follows a line that ends the parts before the first of them. A piece of text outside the parts is
    kept as one marked ``aside``. What can't be divided though it plainly has parts is marked ``garbled``."""
    if as_before():
        return
    left, loose, whole = _MOST, None, None
    for part in _walked(message):
        if vars(part).keys() & {"aside", "garbled"}:
            continue  # a piece made here, seen to already
        kinds = [re.sub(r"[\r\n]+", "", str(said)) for name, said in part.raw_items() if name.lower() == "content-type"]
        if not any(said.lstrip(" \t\"'(").lower().startswith("multipart") for said in kinds):
            if mended := _mended(part):
                part.set_payload(mended)
            elif (divided := _unsaid(part, kinds)) and left:
                left -= 1
                anew()
                part.set_payload(divided)
                loose = None  # the lines in it are looked at anew, for the parts that come after
            elif divided is not None:
                part.garbled = anew()  # type: ignore[attr-defined]
            continue
        if loose is None:
            loose = {said for holder in _walked(message) for _name, text in _texts(holder) for said in _lines(text)}
        used = part.get_boundary()
        cuts = list(dict.fromkeys([*(cut for said in kinds for cut in _as_written(said)), *([used] if used else [])]))
        if not part.is_multipart():
            raw = part._payload or ""
            texts = _ways_to_read(part, raw)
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
                    part.garbled = anew()  # type: ignore[attr-defined]
                continue
            left -= 1
            anew()
            text, cut = found
            outside, parts = _divided(text, cut, part)
            if text not in texts:
                outside.append(raw)
            part.set_payload([*parts, *_aside(outside)])
            loose.update(_lines(text))
        # An attached email whose own headers ran into those of its part: the parts are that email's.
        host = part.get_payload()[0] if part.get_content_maintype() == "message" else part
        while standing := loose.intersection(cuts):
            anew()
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
            host.set_payload([*_parts_of(host), *parts, *_aside(outside[1:])])


def _unsaid(part: EmailMessage, kinds: list[str]) -> list[EmailMessage] | None:
    """The parts of a text whose header doesn't say that it has any. None when it doesn't plainly have them, and an empty
    list when it says so in a line Python took for text, and they can't be found."""
    if part.is_multipart() or part.get_content_maintype() == "message" or not isinstance(text := part._payload, str):
        return None
    head = ""
    if _ended_early(part):
        run_on = _RUN_ON.match(text)
        head = (not kinds and _header_with_odd_lines(text)) or (run_on.group() if run_on else "")
        kinds = [*kinds, *_kinds_in(head)]
    several = any(said.lstrip(" \t\"'(").lower().startswith("multipart") for said in kinds)
    cuts = list(dict.fromkeys(cut for said in kinds for cut in _as_written(said)))
    if not (several or cuts) and any(_A_KIND.match(said) for said in kinds):
        return None
    if not several and (part.get_content_disposition() == "attachment" or part.get_filename()):
        return None
    text = text[len(head) :]
    for given in (way.removeprefix(head) for way in _ways_to_read(part, text)):
        if several:
            cut = _cut_of(given, cuts)
        else:
            there = _headed(given) if cuts else set()
            cut = next((cut for cut in cuts if cut in there), "") or _nothing_but_parts(given)
        if cut:
            outside, parts = _divided(given, cut, part)
            return [*parts, *_aside([_SAYS_KIND.sub("", head), *outside])]
    return [] if several and readable(text)[1] else None


def _kinds_in(head: str) -> list[str]:
    return [re.sub(r"[\r\n]+", "", found.group(1)) for found in _SAYS_KIND.finditer(head) if found.group(1)]


def _ended_early(part: EmailMessage) -> bool:
    """Whether a line that Python takes for none of a header ended this one, and no empty line."""
    return any(isinstance(defect, MissingHeaderBodySeparatorDefect) for defect in part.defects)


def _header_with_odd_lines(text: str) -> str:
    """The rest of a header that was ended by a line that is none: up to the first empty line, with no more than three
    such lines in it. Only when it names the line that stands above the parts: else it can be somebody's words."""
    at = 0
    for _ in range(4):
        if run_on := _RUN_ON.match(text, at):
            at = run_on.end()
        if text.startswith(("\r", "\n"), at):
            several = [said for said in _kinds_in(text[:at]) if said.lstrip(" \t\"'(").lower().startswith("multipart")]
            return text[:at] if several and _headed(text[at:]).intersection(_as_written(several[0])) else ""
        if not (odd := _ODD_LINE.match(text, at)):
            break
        at = odd.end()
    return ""


def _ways_to_read(part: EmailMessage, text: str) -> list[str]:
    """The text as it stands in the email, and what it says when its header calls it encoded, the likelier one first: a
    header can say so of parts that aren't. "=3D" is a "=" only where the whole is quoted-printable, as each part's
    "charset=utf-8" then is written with it."""
    coding = str(part.get("content-transfer-encoding") or "").strip().lower()
    if coding not in ("base64", "quoted-printable"):
        return [text]
    said = (part.get_payload(decode=True) or b"").decode("ascii", "surrogateescape")
    return [said, text] if coding == "quoted-printable" and "=3D" in text else [text, said]


def _mended(part: EmailMessage) -> list[EmailMessage]:
    """A text or file whose header has a blank before a colon ("Content-Transfer-Encoding : base64"): read by all its
    header says. Empty when it has none, or when it has parts (``_unsaid``)."""
    text = part._payload
    head = _RUN_ON.match(text) if isinstance(text, str) and _ended_early(part) else None
    if not head or not _BLANK_BEFORE_COLON.search(head.group()):
        return []
    anew()  # first, as Python fails on some of what a header can say
    about: list[str] = []
    others: list[str] = []
    for line in _HEADER_LINE.findall(_BLANK_BEFORE_COLON.sub(r"\1:", head.group())):
        (about if line.lower().startswith("content-") else others).append(line)
    whole = "".join([*(f"{name}: {said}\n" for name, said in part.raw_items() if name.lower().startswith("content-")), *about])
    read = Parser(policy=part.policy).parsestr(f"{whole}\n{text[head.end() :].removeprefix(chr(13)).removeprefix(chr(10))}")  # type: ignore[arg-type]
    if read.get_content_maintype() == "multipart" or read.get_param("boundary"):
        return []
    return [read, *_aside([_SAYS_KIND.sub("", "".join(others))])]  # type: ignore[list-item]


def _headed(text: str) -> set[str]:
    """The lines that stand above what a part is."""
    return {line.group(1).rstrip(" \t") for line in _DASHED.finditer(text) if _HEADED.match(text, line.end())}


def _nothing_but_parts(text: str) -> str:
    """The line between the parts of a text that nothing in the header speaks of: the text starts with it, and has no words
    outside the parts. Else it can be somebody's words about an email whose source they quote."""
    first = _DASHED.search(text)
    if not first or first.start() > 1_000 or not _SAYS_NOTHING.fullmatch(text[: first.start()].strip()):
        return ""
    cut = first.group(1).rstrip(" \t")
    if not cut or cut not in _headed(text):
        return ""
    ended = None
    for line in _line_of(cut).finditer(text):
        if ended is not None and _WORDS.search(text, ended, line.start()):
            return ""
        ended, last = (line.end() if line["ends"] else None), line.end()
    if ended is not None:
        return "" if _WORDS.search(text, ended) else cut
    # The line that ends them is missing: what follows the last one is a part when it is encoded to its end.
    said, _empty, rest = text[last:].replace("\r\n", "\n").replace("\r", "\n").partition("\n\n")
    coding = _CODING.search(said)
    return cut if coding and not coding.group(1) and rest.strip() and _ONLY_CODED.fullmatch(rest) else ""


def readable(text: str) -> tuple[str, bool]:
    """Of a text that couldn't be divided what a person and the check can read, and whether some of it was left out."""
    codings = {bool(found.group(1)) for found in _CODING.finditer(text)}
    if False in codings:
        text = _MARK_LINE.sub("", _CODED_LINE.sub("", text))
    if True in codings:
        text = decode_text(quopri.decodestring(text.encode("utf-8", "surrogateescape")))
    return text.strip(), False in codings


def words_in(text: str, *, coded: bool = False) -> set[str]:
    """The words of a text. ``coded``: it is the letters of parts. What they encode is left out, and so are the lines that
    divide them or say what they are, but for the names in these."""
    if coded:
        html = "text/html" in text.lower()
        text = _CODED_PART.sub(r"\1\n", text)
        if any(found.group(1) for found in _CODING.finditer(text)):
            text = decode_text(quopri.decodestring(text.encode("utf-8", "surrogateescape")))
        text = _ABOUT_PART.sub(lambda about: "\n".join(name for name in _QUOTED_NAME.findall(about.group()) if " " in name) + "\n", text)
        text = html_to_text(_MARK_LINE.sub("", text)) if html else _MARK_LINE.sub("", text)
    return set(_WORD.findall(text.lower()))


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
    return host.get_payload() if host.is_multipart() else _aside([host._payload or ""])


def _texts(part: EmailMessage) -> Iterator[tuple[str, str]]:
    """What of a part was not divided: its text, and what stands before and after its own parts."""
    for name in ("_payload", "preamble", "epilogue"):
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
    headed = _headed(text)
    return next((cut for cut in there if cut in headed and (there[cut] > 1 or there[f"{cut}--"])), "")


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
    if "\n" not in text:  # Python's reader of quoted-printable drops all that follows a "=" at the end of such a line
        text = text.replace("\r", "\n")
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
    text = "\n".join(said for piece in outside if not _SAYS_NOTHING.fullmatch(said := _LEFT_OF_HEADER.sub("", piece).strip()))
    return [_piece(text, aside=True)] if text else []


def _piece(text: str, **marks: bool) -> EmailMessage:
    piece = EmailMessage()
    piece._payload = text  # as Python keeps a part it has read: letters that are no ASCII as the bytes they came as
    vars(piece).update(marks)
    return piece
