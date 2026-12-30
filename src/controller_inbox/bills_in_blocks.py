"""Several invoices written out in one email, or on one page, each under its own heading:

    Invoice 3301                 Invoice No. 3301. Total due $4,480.00. Due by 09/30/2026.
    Amount due: $4,480.00        Invoice No. 3309. Total due $2,275.00. Due by 10/15/2026.
    Due date: 09/30/2026

Read as one text, only one of them was found: one's number stood beside another's sum, and a bill was missing. ``told_apart``
gives each its own sum and day, and gives none unless it is sure of all of them: no two sums under one heading, nothing said to
be paid, replaced or an earlier one, and no other sum beside them that they don't come to. ``named`` says which invoices have
a sum of their own, sure or not, so the page can say there are several where they can't be listed one by one.

Invoices named in one sentence are read by ``invoices.said_apart``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from controller_inbox.extract import extract_fields, in_english
from controller_inbox.models import ExtractedFields
from controller_inbox.patterns import when_used
from controller_inbox.store import invoice_key

MOST = 12_000  # characters read: invoices written out one by one stand well before that
MOST_BLOCKS = 20

# "Invoice 3301", "2) Invoice no. 3301:", "INV-3301", at the start of a line or of a sentence. "Bill 9/30" is a day.
_HEADING = when_used(
    r"(?:^|(?<=[.!?;][ ]))[ \t]{0,20}(?:(?:[-*\u2022\u2013]|\(?\d{1,2}[.)])[ \t]{1,5})?(?:(?:our|your|the|tax|sales)[ \t]{1,5}){0,2}"
    r"(?:(?:invoice|inv|bill)\b\.?[ \t]{0,5}(?:(?:number|num|no|nr)\b\.?|#)?[ \t:#]{0,6}(?=[A-Z0-9/-]{0,24}\d)(?!\d{1,2}[/-]\d{1,2}(?![\d/-])|\d{1,4}[/-]\d{1,2}[/-]\d{1,4}(?!\d)|\d{1,3}(?:,\d{3})|\d{1,9}\.\d\d(?!\d))"
    r"(?P<number>[A-Z0-9]{1,16}(?:[/-][A-Z0-9]{1,16}){0,5})|(?P<alone>INV[-_]?\d{2,12}(?:-\d{1,10}){0,3}))(?![\w/-])(?![ \t]{0,3}(?:of[ \t]{0,3}\d|days?\b|pages?\b))",
    re.IGNORECASE | re.MULTILINE,
)
# "Must be received by October 1", "please have these paid", "we take credit cards", "if you have already paid, thank you": said of any bill.
_OF_ANY_BILL = when_used(
    r"\b(?:to|must|should|can|may|get|have\s+(?:it|this|these|them|both|all))\s+(?:be\s+)?(?:paid|received|settled)\b|\bcredit\s+(?:cards?|terms|department|dept|control)\b|\bnot\s+(?:yet\s+)?(?:been\s+)?(?:paid|received|settled)\b|"
    r"\b(?:if|unless|once|when)\b[^.\n]{0,60}\b(?:paid|received|settled|disput\w*|sent)\b|\b(?:goods|services|work)\s+received\b",
    re.IGNORECASE,
)
# What makes it unsure that each of them is still to pay, or is one of its own.
_UNSURE = when_used(
    r"\b(?:paid|payments?\s+received|received|credit\w*|refund\w*|void\w*|replac\w*|supersed\w*|instead|cancel\w*|correct(?:ed|s|ion)|duplicate|revised|applied|settled|cleared|on\s+hold|(?:do\s+not|don['\u2019]t)\s+pay|not\s+due|disput\w*|"
    r"taken\s+care|got\s+your|statement(?!\s+of\s+work)|quot(?:e|ation)|estimate|pro[\s-]?forma|includ(?:es|ed|ing)\s+(?:in\s+)?(?:invoice|inv)|consolidat\w*|covers|history|ageing|aging|open\s+items|"
    r"(?:previous|prior|earlier|past|older|other|last\s+(?:month|year|quarter)['\u2019]?s?)\s+(?:open\s+|unpaid\s+)?(?:invoices?|bills?|balance|charges)|balance\s+(?:brought\s+)?forward|for\s+(?:your\s+)?(?:records?|reference|information|files?))\b",
    re.IGNORECASE,
)

# "Earlier invoices:", "For reference, previous bills:" over a list of them. Not "previous unpaid invoices:".
EARLIER = when_used(r"\b(?:earlier|previous|prior|past)[ \t]{1,5}(?:invoices|bills)[ \t]{0,5}:", re.IGNORECASE)
_OF_THEM_ALL = when_used(r"\b(?:both|all|these|they)\b[^.\n]{0,40}\b(?:due|payable|paid)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Block:
    number: str
    amount: float
    due: str
    fields: ExtractedFields
    text: str


def _pieces(text: str) -> tuple[str, list[tuple[str, str]], str]:
    """What stands before the first heading, each invoice's number with its own lines, and what stands after the last. The last
    one has no more paragraphs than the ones before it: what follows is about them all."""
    starts: list[tuple[int, str]] = []
    for match in _HEADING.finditer(text):
        number = match.group("number") or match.group("alone")
        if not starts or invoice_key(starts[-1][1]) != invoice_key(number):
            starts.append((match.start(), number))
            if len(starts) > MOST_BLOCKS:
                return text, [], ""
    if len(starts) < 2 or len({invoice_key(number) for _at, number in starts}) < len(starts):
        return text, [], ""  # one comes back after another: they name each other
    ends = [at for at, _number in starts[1:]] + [len(text)]
    own = [text[at:end] for (at, _number), end in zip(starts, ends, strict=True)]
    most = max(len(re.split(r"\n[ \t]*\n", piece.strip())) for piece in own[:-1])
    last = re.split(r"(\n[ \t]*\n)", own[-1].strip())
    own[-1], after = "".join(last[: 2 * most - 1]), "".join(last[2 * most - 1 :])
    return text[: starts[0][0]], [(number, piece) for (_at, number), piece in zip(starts, own, strict=True)], after


def _sum(fields: ExtractedFields) -> float | None:
    """What one of them comes to: the sum called so, or the only one there is."""
    if fields.payable is not None:
        return fields.payable
    sums = {amount for amount in fields.amounts if amount not in fields.not_owed}
    return sums.pop() if len(sums) == 1 else None


def _sums(pieces: tuple[tuple[str, str, ExtractedFields], ...]) -> list[float | None]:
    """What each comes to. "Total for both: $6,755.00" right under the last one is what they come to together, not its own."""
    sums = [_sum(fields) for _number, _piece, fields in pieces]
    if sums and None not in sums:
        others = round(sum(sums[:-1]), 2)
        sums[-1] = next((amount for amount in pieces[-1][2].amounts if round(others + amount, 2) == sums[-1]), sums[-1])
    return sums


@lru_cache(maxsize=64)
def _read(text: str, received: date) -> tuple[str, tuple[tuple[str, str, ExtractedFields], ...], str]:
    text = in_english(text[:MOST].replace("\r\n", "\n"))
    if len(re.findall(r"(?i)inv|bill", text)) < 2:
        return text, (), ""
    before, pieces, after = _pieces(text)
    return before, tuple((number, piece, extract_fields(piece, as_of=received)) for number, piece in pieces), after


def named(text: str, received: date, *, still_open: bool = False) -> list[str]:
    """The numbers of the invoices that each have a heading and a sum under it, whatever is said of them; with ``still_open``,
    without those said to be paid, replaced or the like."""
    return [number for number, piece, fields in _read(text, received)[1] if fields.amounts and not (still_open and _UNSURE.search(_OF_ANY_BILL.sub(" ", piece)))]


def whose(text: str, received: date, amount: float) -> tuple[str, list[str]] | None:
    """The number and the days of the one invoice that comes to ``amount``; None when it is no one's, or more than one's."""
    pieces = _read(text, received)[1]
    found = [(number, list(fields.due_dates)) for (number, _piece, fields), its in zip(pieces, _sums(pieces), strict=True) if its == amount]
    return found[0] if len(found) == 1 else None


def told_apart(text: str, received: date) -> list[Block]:
    """The invoices of a text, each with its own sum and day. Empty when that can't be said of every one of them."""
    from controller_inbox.invoices import terms_due

    before, pieces, after = _read(text, received)
    if not pieces or _UNSURE.search(_OF_ANY_BILL.sub(" ", "\n".join([before, *(piece for _number, piece, _fields in pieces), after]))):
        return []
    sums = _sums(pieces)
    if any(not amount or amount < 0 for amount in sums):
        return []
    if len(sums) > 2 and round(sum(sums[:-1]), 2) == sums[-1] or any(amount in pieces[0][2].amounts and amount != sums[0] for amount in sums[1:]):
        return []  # the last is what they all come to, or a later one is a line of the first: its backup
    total = round(sum(sums), 2)
    around = extract_fields(f"{before}\n\n{after}", as_of=received)
    if any(amount != total for amount in around.amounts):
        return []  # another sum beside them, which they don't come to
    days = [fields.primary_due or "" for _number, _piece, fields in pieces]
    for n, (_number, piece, _fields) in enumerate(pieces):
        if not days[n] and (net := terms_due(piece, received)[0]):
            days[n] = net.isoformat()
    if days[-1] and not any(days[:-1]) and _OF_THEM_ALL.search(pieces[-1][1]):
        days = [days[-1]] * len(days)
    if not any(days):  # "Both are due October 15" is said of them all
        said = around.due_dates if len(around.due_dates) == 1 else [net.isoformat()] if (net := terms_due(f"{before}\n\n{after}", received)[0]) else []
        days = [said[0] if said else ""] * len(days)
    return [Block(number, amount, day, fields, f"{before}{piece}\n\n{after}") for (number, piece, fields), amount, day in zip(pieces, sums, days, strict=True)]
