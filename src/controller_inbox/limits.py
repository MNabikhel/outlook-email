"""A question that limits what it asks ("except Acme", "not", "before Friday", "in November", "paid", "over $5,000",
a vendor's name) and an answer made from CloseDesk's pages that didn't narrow to it says so at its top.

One check for every such answer. Each answer path puts on its ``sources`` event ``applied``: the plain words of the
limits it did apply ("due before Friday December 25", "not from Acme", "over $5,000", "unpaid", "Acme"). A limit in
the question that those words don't hold is said. A path that puts nothing there applied nothing, so all are said.
``applied: None`` is for what isn't a narrowed list: a mail search, an answer about the open email, a refusal.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from functools import wraps
from typing import Any

from controller_inbox.patterns import when_used

_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_MONTH = (r"(?:january|february|march|april|june|july|august|september|october|november|december"
          r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)\.? \d{1,2}(?:st|nd|rd|th)?|\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)\b)")
_DATE = (rf"(?:{_WEEKDAY}|today|tonight|tomorrow|yesterday|(?:this|next|last) (?:week(?:end)?|month|quarter|year)"
         rf"|(?:the )?(?:end of (?:the )?(?:month|quarter|year)|month[- ]end|year[- ]end)|{_MONTH}(?: \d{{1,2}}(?:st|nd|rd|th)?)?(?:,? 20\d\d)?"
         rf"|(?<=in )may|\d{{1,2}}/\d{{1,2}}(?:/\d{{2,4}})?|(?<![$\d,.-])20[2-3]\d(?![\d,.])|the \d{{1,2}}(?:st|nd|rd|th))")
_SUM = r"[$€£]?\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|m|grand|thousand)\b)?"
_AMOUNT = when_used(rf"\b(?P<no>not |no )?(?P<way>over|above|more than|at least|bigger than|greater than|under|below|less than|at most|smaller than|between) {_SUM}(?: and {_SUM})?", re.I)
_PAID = when_used(r"\b(?:(?:not|n[o']t)(?: yet| been| be)* paid|\w+n['’]t(?: yet| been)* paid|unpaid|paid)\b", re.I)
_DONE = when_used(r"\b(?:(?:not|\w+n['’]t)(?: yet| been)* )?(?P<what>done|finished|completed|dealt with|handled|ticked off|put off|snoozed|postponed|deferred)\b", re.I)
_WHEN = when_used(rf"\b(?:(?P<way>before|after|since|until|till|prior to) )?(?P<day>{_DATE})(?!\w)", re.I)
_BOUND = when_used(r"\b(?P<way>before|after|since|until|till|prior to) (?:the |a |an |my |our )?[\w$/-]+", re.I)
_EXCEPT = when_used(r"\b(?:except(?:ing| for)?|exept|excpet|excpt|excluding|exclude|without|besides|apart from|aside from|other than|but not|but)\b(?: (?:for|from|the))*(?: [\w&'’-]+){0,2}", re.I)
_NOT = when_used(r"(?:\bnot\b|\b\w+n['’]t\b|\b(?:isnt|arent|havent|hasnt|dont|doesnt|didnt|wasnt|werent)\b)(?: [\w&'’-]+){0,2}", re.I)
_GENERIC = frozenset("the and of inc llc ltd co corp company group services service supply supplies solutions partners bill bills invoice invoices mail email".split())


def _used(way: str | None, day: str, applied: str) -> bool:
    if way:
        way = way.lower()
        words = r"\b(?:by|through|until|to)\b" if way in ("until", "till") else r"\bbefore\b" if way == "prior to" else rf"\b{way}\b"
        if way in ("before", "prior to") and re.search(r"\bend\b|-end\b", day, re.I):
            words = r"\b(?:before|by)\b"  # "before year end" takes in the last day of the year (``asked.due``)
        if not re.search(words, applied):
            return False
    day = day.lower()
    if day in applied:
        return True
    if (year := re.search(r"20\d\d", day)) and year[0] not in applied:
        return False
    if month := re.search(r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec", day):
        number = re.search(r"\b\d{1,2}(?!\d)", day)
        return bool(re.search(rf"\b{month[0]}\w*" + (rf" {number[0]}\b" if number else ""), applied))
    if re.fullmatch(_WEEKDAY, day) or re.fullmatch(r"20\d\d", day):
        return False
    # "today", "next week", "12/28": a filter may say them as the date they are.
    return bool(re.search(rf"\b(?:{_WEEKDAY}|january|february|march|april|may|june|july|august|september|october|november|december) \d", applied))


def _left_not(words: str, applied: str) -> bool:
    """Whether what follows the "not" is what a filter left out too: "not on hold" is, "not urgent" isn't by
    "not from Summit"."""
    filler = {"yet", "been", "be", "on", "a", "an", "the", "got", "have", "had"}
    after = [word for word in words.split()[1:] if word not in filler]
    return bool(after) and bool(re.search(rf"\bnot (?:(?:{'|'.join(filler)}) )*{re.escape(after[0])}", applied))


def unused(question: str, applied: Iterable[str], names: Iterable[str] = (), senders: Iterable[str] = ()) -> list[str]:
    """The limiting words of ``question`` that ``applied`` doesn't hold, as typed. ``names``: the vendors there are; ``senders``: who sent what the answer
    numbers, so a name that all of them carry was narrowed to."""
    said = " · ".join(applied).lower()
    text = " ".join((question or "").split())
    found: list[tuple[int, str]] = []

    def each(pattern: re.Pattern, used: Callable[[re.Match], bool]) -> None:
        nonlocal text
        for match in list(pattern.finditer(text)):
            if not used(match):
                found.append((match.start(), match[0]))
            text = f"{text[:match.start()]}{'#' * len(match[0])}{text[match.end():]}"  # read once

    def amount(match: re.Match) -> bool:
        way, no = match["way"].lower(), bool(match["no"])
        over = way in ("over", "above", "more than", "at least", "bigger than", "greater than")
        if way == "between":
            return "between" in said
        return bool(re.search(r"\b(?:over|more than|at least|between)\b" if over != no else r"\b(?:under|less than|at most|between)\b", said))

    each(_AMOUNT, amount)
    each(_PAID, lambda m: bool(re.search(r"\bunpaid\b" if m[0].lower() != "paid" else r"(?<!un)\bpaid\b", said)))
    each(_DONE, lambda m: ("put off" if m["what"].lower() in ("put off", "snoozed", "postponed", "deferred") else "done") in said)
    each(_WHEN, lambda m: _used(m["way"], m["day"], said))
    each(_BOUND, lambda m: m[0].lower().endswith(" when") or bool(re.search(rf"\b{m['way'].lower()}\b", said)))
    each(_EXCEPT, lambda _m: bool(re.search(r"\b(?:not|except|without|apart)\b", said)))
    each(_NOT, lambda m: _left_not(m[0].lower(), said))
    words = {word for name in names for word in re.findall(r"[a-z][a-z'&-]{2,}", name.lower())} - _GENERIC
    for match in re.finditer(r"[A-Za-z][\w'&-]*", text):  # a name left out by "except" was read above
        word = re.sub(r"['’]s$", "", match[0].lower())
        theirs = bool(list(senders)) and all(word in sender.lower() for sender in senders)
        if word in words and not theirs and not re.search(rf"\b{re.escape(word)}", said):
            found.append((match.start(), match[0]))
            words.discard(word)
    return [words for _at, words in sorted(found)]


def note(left: list[str]) -> str:
    quoted = [f"“{words.strip(' ?.!,')}”" for words in left]
    return f"I didn't narrow this to {' or '.join(quoted)}.\n\n" if quoted else ""


def applied_by(*filters: Any, bills: bool = False) -> list[str]:
    """What the filters of an answer's list say they narrowed to: each one's days, sum, names and what it leaves out."""
    words = []
    for one in filters:
        if one is None:
            continue
        for name in ("said", "but", "who", "late", "what"):
            words.append(str(getattr(one, name, "") or ""))
        for part in (getattr(one, "when", None), getattr(one, "limit", None)):
            words.append(str(getattr(part, "said", "") or ""))
        words.append({"not_hold": "not on hold", "no_ok": "no OK · not approved · not ok · not signed", "hold": "on hold"}.get(getattr(one, "kind", ""), ""))
    if bills:
        words.append("unpaid")  # Bills to pay counts what is still owed
    return [word for word in words if word]


def checked(stream: Callable[..., Iterator[dict[str, Any]]]) -> Callable[..., Iterator[dict[str, Any]]]:
    """The one hook: says above an answer made without the model what it didn't narrow to."""

    @wraps(stream)
    def check(store, settings, question: str, **kwargs) -> Iterator[dict[str, Any]]:
        mode, applied, senders, told = "", [], [], False
        for event in stream(store, settings, question, **kwargs):
            if event["type"] == "sources":
                mode, applied = event.get("mode", ""), event.get("applied", [])
                senders = [str(card.get("sender", "")) for card in event.get("sources", [])]
                event = {key: value for key, value in event.items() if key != "applied"}
            elif event["type"] == "mode":
                mode = event.get("mode", "")
            elif event["type"] == "delta" and mode == "lookup" and applied is not None and not told:
                told = True
                if said := note(unused(question, applied, _vendors(store, settings, kwargs.get("today", "")), senders)):
                    event = {**event, "text": said + event["text"]}
            yield event

    return check


def _vendors(store, settings, today: str) -> list[str]:
    from datetime import date

    from controller_inbox import bills_asked

    try:
        day = date.fromisoformat(today)
    except ValueError:
        return []
    return [row["vendor"] for row in bills_asked._every_bill(store, settings, day) if not row["vendor"].startswith("Vendor not read")]
