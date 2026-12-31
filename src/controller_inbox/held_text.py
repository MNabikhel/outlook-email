"""A held email's own sentences, found in another email's text.

A forward or a reply quotes the email it is about, and mail programs mark where the quote begins in many ways. Mail held
as possible payment fraud must not reach the model or a task by way of a quote whose first line nobody has seen before,
so a quote of it is also known by what it says: word for word, whatever the line breaks, marks and spaces between.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from controller_inbox import memo, trouble
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    from controller_inbox.store import Store

_WORD = when_used(r"[^\W_]+")
# Where a sentence ends: not at a line's end, which a mail program puts anywhere.
_END = when_used(r"[.!?:]+(?=\s|$)|\n[^\S\n]*\n")
# Shorter ones ("Thank you for your business.") are said by everyone.
MIN_WORDS = 6
# And so are these, however long.
_COMMON = when_used(
    r"\b(?:any\s+(?:\w+\s+)?questions?|hope\s+(?:you|this|all|everything)|thank(?:s|\s+you)\s+(?:for|in|so|again|very)|(?:please\s+)?(?:find|see)\s+(?:the\s+)?attached|"
    r"(?:is|are)\s+attached\s+for\s+your|hesitate\s+to|let\s+(?:me|us)\s+know|look(?:ing)?\s+forward|have\s+a\s+(?:great|good|nice|lovely)|"
    r"at\s+your\s+(?:earliest\s+)?convenience|get\s+back\s+to\s+(?:me|us|you)|feel\s+free)\b",
    re.I,
)
# Below it comes the signature, which stands under every email of that sender's.
_CLOSING = when_used(
    r"^[^\S\n]*(?:(?:best|kind|warm|with\s+kind)\s+)?(?:regards|wishes|best|sincerely|yours\s+\w+|cheers|thanks|thank\s+you|many\s+thanks)[ ,.!]*$",
    re.I | re.M,
)
# A number, an amount or a masked account: four digits or more that are no year and no date.
_FIGURE = when_used(r"(?<![\d/.,-])(?!(?:19|20)\d\d(?![\d/.,-]*\d))(?!\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b)\d(?:[,.]?\d){3,}")


@dataclass(frozen=True)
class Sentence:
    said: str  # its words in lower case, one space around each
    first: int  # which of the email's words it begins with
    words: int
    figure: bool  # it gives a number or an amount
    asks: bool  # it asks to change bank details or to buy gift cards
    longest: str  # its longest word: a text without it hasn't the sentence


@dataclass(frozen=True)
class HeldText:
    """What a held email says, as it is looked for in other mail."""

    id: str
    subject: str
    sender_email: str
    sender_name: str
    came: str  # when it was sent, or read here if its own date says later: anyone can write a date
    words: tuple[str, ...]
    sentences: tuple[Sentence, ...]
    gone: bool = False  # it was deleted in Outlook while it was held (``Store.held_gone``)
    keys: frozenset[str] = frozenset()  # then: what its conversation is known by

    @classmethod
    def of(cls, email_id: str, body: str, *, subject: str = "", sender_email: str = "", sender_name: str = "", received_at: str = "",
           read_at: str = "", gone: bool = False, keys: Iterable[str] = ()) -> HeldText:
        words, sentences = _READ.get_or(body or "", lambda: _read(body or ""))
        came = min(received_at, read_at) if received_at and read_at else received_at or ""
        return cls(email_id, subject or "", (sender_email or "").strip().lower(), (sender_name or "").strip(), came, words, sentences,
                   gone, frozenset(keys))

    def before(self, received_at: str) -> bool:
        """Whether it came no later than an email that would pass it on."""
        return not (received_at and self.came > received_at)


def held_texts(store: Store) -> list[HeldText]:
    """Every email held as possible payment fraud, as it is looked for in other mail: also one deleted in Outlook since,
    whose copies stay locked. One that was divided anew is looked for in the words it came in too (``models.OtherReading``)."""
    held = store.held_mail()
    others = store.other_readings([row["id"] for row in held]) if held else {}
    return [
        HeldText.of(row["id"], (body or "").replace("\r\n", "\n"), subject=row["subject"], sender_email=row["sender_email"],
                    sender_name=row["sender_name"], received_at=row["received_at"], read_at=row["created_at"],
                    gone=bool(row["gone"]), keys=json.loads(row["keys"] or "[]"))
        for row in held
        for body in (row["body_text"], *([others[row["id"]].text] if row["id"] in others else []))
    ]


def text_key(text: str | None) -> str:
    """What a file's text is known by where the file itself was saved again; "" for one with next to no text."""
    said = " ".join((text or "").split())
    return hashlib.sha256(said.encode("utf-8", "replace")).hexdigest() if len(said) >= 40 else ""


_READ = memo.LRU(512)
_SAID = memo.LRU(8)


def _read(body: str) -> tuple[tuple[str, ...], tuple[Sentence, ...]]:
    from controller_inbox.classify import own_words
    from controller_inbox.fraud import asks_in

    # The email's own words: a thread it quotes is other people's, who may well say it again. One with next to nothing
    # of its own passes on what it quotes, so of that the sentences that ask for the change count.
    try:
        own = own_words(body)
    except Exception as exc:
        trouble.in_one_email("a held email", exc)
        own = body  # all of it counts as the held email's then: more is kept back, never less
    bare = len(_WORD.findall(own)) < MIN_WORDS
    text = body if bare else own
    words = tuple(word.lower() for word in _WORD.findall(text))
    closing = _CLOSING.search(text)
    signed = closing.start() if closing and not bare else len(text)
    sentences, start, first = [], 0, 0
    for end in [*(match.end() for match in _END.finditer(text)), len(text)]:
        part, at, start = text[start:end], start, end
        said = [word.lower() for word in _WORD.findall(part)]
        if len(said) >= MIN_WORDS:
            asks = asks_in(part)
            if asks or not (bare or at >= signed or _COMMON.search(part)):
                sentences.append(Sentence(f" {' '.join(said)} ", first, len(said), bool(_FIGURE.search(part) or "****" in part), asks, max(said, key=len)))
        first += len(said)
    return words, tuple(sentences)


def _said(text: str) -> str:
    return f" {' '.join(_WORD.findall(text.lower()))} "


def carried(body: str, held: Iterable[HeldText], *, sender_email: str, received_at: str = "", colleague: bool = False) -> list[HeldText]:
    """The held emails whose words are in ``body``: a sentence that asks for the change, or, from a colleague, half of
    what the email says (a figure among it, or a dozen words). Another company may well use the sender's own standing
    sentences: a lookalike copies the vendor's. Not the held email's own sender, whose mail is checked for itself, nor
    mail that came before it, whose words the held email may have copied."""
    sender = (sender_email or "").strip().lower()
    held = [text for text in held if (text.sentences or colleague) and text.sender_email != sender and text.before(received_at)]
    if not held or not (body or "").strip():
        return []
    # Asked of every email of a list (Bills to pay), nearly all of which carry nothing: taking a text apart into words
    # is the slow part, so only one with a sentence's longest word in it is, or for a held email with no sentence of its
    # own, its sender's address (``_whole``).
    low = body.lower()
    held = [text for text in held if (any(sentence.longest in low for sentence in text.sentences) if text.sentences else text.sender_email in low)]
    if not held:
        return []
    said = _SAID.get_or(body, lambda: _said(body))
    found = []
    for text in held:
        hits = [sentence for sentence in text.sentences if sentence.said in said]
        if not text.sentences and _whole(body, text) is not None:
            found.append(text)
        if not hits:
            continue
        shared = sum(sentence.words for sentence in hits)
        half = 2 * shared >= sum(sentence.words for sentence in text.sentences)
        if any(sentence.asks for sentence in hits) or (
            colleague and half and (shared >= 2 * MIN_WORDS or any(sentence.figure for sentence in hits))
        ):
            found.append(text)
    return found


def _whole(body: str, held: HeldText) -> int | None:
    """Where a held email with no sentence of its own to know it by ("Invoice 7731 attached.") stands whole in ``body``,
    counted in words: below its sender's address, and with a figure in it or its subject in the text too. None if it
    doesn't."""
    if len(held.words) < 3 or not held.sender_email:
        return None
    address = body.lower().find(held.sender_email)
    if address < 0:
        return None
    said = _SAID.get_or(body, lambda: _said(body))
    words = f" {' '.join(held.words)} "
    subject = _said(held.subject)
    if not (any(len(word) >= 4 and word.isdigit() for word in held.words) or (len(subject.split()) >= 2 and subject in said)):
        return None
    at = said.find(words, len(_said(body[:address])) - 1)
    return said.count(" ", 0, at) if at >= 0 else None


def begins(body: str, held: HeldText) -> int | None:
    """Where in ``body`` the held email's words begin: at the first of its sentences there, going back over what comes
    before that in both (its greeting) and over a line above that names its sender with an address or a time."""
    said = _SAID.get_or(body, lambda: _said(body))
    places = [(said.find(sentence.said), sentence.first) for sentence in held.sentences]
    places = [(said.count(" ", 0, at), first) for at, first in places if at >= 0]
    if not places:
        whole = None if held.sentences else _whole(body, held)
        if whole is None:
            return None
        places = [(whole, 0)]
    at, first = min(places)
    words = list(_WORD.finditer(body))
    while at and first and words[at - 1].group(0).lower() == held.words[first - 1]:
        at, first = at - 1, first - 1
    # From the start of its line, so that a mark in front ("| ", "> ") goes with it.
    start = body.rfind("\n", 0, words[at].start()) + 1
    if _WORD.search(body, start, words[at].start()):
        start = words[at].start()
    return _with_header(body, start, held)


_TIME = when_used(r"\d{1,2}[:.h]\d{2}|\b(?:19|20)\d\d\b")


def _with_header(body: str, start: int, held: HeldText) -> int:
    lines, end = [], start
    while end > 0 and len(lines) < 8:
        begin = body.rfind("\n", 0, end - 1) + 1
        lines.append((begin, body[begin:end].lower()))
        end = begin
    name = held.sender_name.lower()
    for begin, line in reversed(lines):
        named = len(name) >= 4 and name in line and _TIME.search(line)
        if (held.sender_email and held.sender_email in line) or named:
            return begin
    return start
