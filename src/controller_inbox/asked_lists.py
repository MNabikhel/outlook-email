"""A list of things asked for, each with its day: an auditor's request list in a file, or a close calendar in the email
with a name behind each line. Every line that is yours (or nobody's) is a task for its day; a colleague's is not."""

from __future__ import annotations

import re
from datetime import date

from controller_inbox.classify import own_words
from controller_inbox.for_whom import reader_names
from controller_inbox.patterns import when_used
from controller_inbox.the_day import days_said

_MOST = 12  # a longer list is one task, for its first day

# "- Bank recs: Wed 3/3 (Dana)"
_OWNED = when_used(r"(?m)^[ \t]*(?:[-*\u2022]|\d{1,2}[.)])[ \t]*(?P<what>[^:\n]{3,70}):[ \t]*(?P<day>[^()\n]{3,40}?)[ \t]*\((?P<who>[A-Za-z]{2,20}(?:[ \t]*(?:/|&|\+|,|\band\b)[ \t]*[A-Za-z]{2,20}){0,4})\)[ \t.]*$")
# Not any "list of items", nor a statement's "due on the dates shown": words that ask for what is on it.
_ASKS_FOR_THE_LIST = when_used(
    r"\brequest\s+list\b|\bPBC\b|\b(?:send|provide|upload|return|submit)\b[^.!?]{0,60}\b(?:by|on)\s+the\s+dates?\s+(?:shown|listed|indicated|given)\b|"
    r"\blist\s+of\s+(?:additional\s+)?(?:requests|documents)\b|\blist\s+of\s+(?:additional\s+)?items\b[^.!?]{0,40}\b(?:need(?:ed)?|requested|required)\b",
    re.IGNORECASE,
)
_WHAT = when_used(r"^(?:request|item|document|deliverable|description|information)(?:s|\s+(?:requested|needed|description))?$", re.IGNORECASE)
_DUE = when_used(r"^(?:due(?:\s+date)?|date\s+(?:due|needed)|needed\s+by|required\s+by)$", re.IGNORECASE)
_HAD = when_used(r"^(?:received|provided|complete[d]?|closed|done|uploaded|sent)\b", re.IGNORECASE)
# "Received partial", "Sent back": it came in short, or went back, so it is still owed.
_NOT_HAD = when_used(r"\bpartial|\bincomplete\b|\bsent\s+back\b|\breturned\b", re.IGNORECASE)
_CELL = when_used(r"^(?P<at>[A-Z]{1,2})\d+(?: \((?P<head>[^)]*)\))?: (?P<value>.*)$")
_ISO_DAY = when_used(r"\s*(\d{4}-\d\d-\d\d)")
_OWNER = when_used(r"(?:owner|assigned|responsible)", re.IGNORECASE)
_NAME = when_used(r"[a-z]+")


def _rows(text: str):
    """The rows of a file's tables, each as its headings and cells: "A2 (Request): ... | C2 (Due date): ..." or "A2: ..."
    under a row of headings from a workbook, or a plain "Item | Due" table. An empty cell may not be written at all."""
    heads: dict[str, str] = {}
    for line in (text or "")[:60_000].split("\n"):
        cells = [cell.strip() for cell in line.split(" | ")]
        if len(cells) < 2:
            if (alone := _CELL.match(cells[0])) and _WHAT.match(alone["head"] or ""):  # a row with nothing filled in but what is wanted
                yield {alone["head"].strip(): alone["value"].strip()}
            heads = {}
            continue
        found = [_CELL.match(cell) for cell in cells]
        if all(found):
            row = {cell["at"]: cell["value"].strip() for cell in found}
            named = {cell["at"]: cell["head"].strip() for cell in found if cell["head"]}
        else:
            row, named = {str(n): cell for n, cell in enumerate(cells)}, {}
        if any(_DUE.match(value) for value in row.values()) and any(_WHAT.match(value) for value in row.values()):
            heads = row
        elif heads or named:
            yield {named.get(at) or heads.get(at, at): value for at, value in row.items()}


def _day(said: str, sent: date) -> str | None:
    if iso := _ISO_DAY.match(said):
        return iso[1]
    days = {one.day for one in days_said(f"Due by {said}.", as_of=sent)}
    return days.pop() if len(days) == 1 else None


def names_who(own: str) -> bool:
    """Whether the email has a list whose lines each say whose they are."""
    return len(_OWNED.findall(own or "")) > 1


class Asked(list):
    """What a list asks for. ``some_left_out``: a row still owed names no day, so it has no task of its own."""

    some_left_out = False


def asked(body: str, files: list[str], *, mailbox: str, sent: date) -> Asked:
    """(what, day, the line it was read from) for each thing on a list that is asked of the reader."""
    names = reader_names([mailbox])
    body = own_words(body)  # not the calendar a reply quotes under its answer
    found: list[tuple[str, str | None, str]] = []
    lines = list(_OWNED.finditer(body or ""))
    if len(lines) > 1:
        # "Bank recs: done (Dana)" and "Rent: $4,000 (Dana)" name no day: a report, not a thing to do.
        found = [(line["what"].strip(), day, line[0].strip()) for line in lines if names & set(_NAME.findall(line["who"].lower())) and (day := _day(line["day"], sent))]
    if not _ASKS_FOR_THE_LIST.search(body or ""):
        return Asked(_short(found, "email"))
    left_out = False
    for text in files:
        for row in _rows(text):
            what = next((value for head, value in row.items() if _WHAT.match(head)), "")
            due = next((value for head, value in row.items() if _DUE.match(head)), "")
            owner = next((value for head, value in row.items() if _OWNER.match(head)), "")
            status = next((value for head, value in row.items() if head.lower() == "status"), "")
            if not what or (_HAD.match(status) and not _NOT_HAD.search(status)):
                continue
            if owner and owner != "not listed" and names and not names & set(_NAME.findall(owner.lower())):  # an empty cell is written "not listed"
                continue
            if not (day := _day(due, sent)):  # ASAP, TBD, blank
                left_out = True
                continue
            found.append((what, day, f"{what}, due {day}"))
    if found and all(day < sent.isoformat() for _what, day, _line in found):
        return Asked()  # a record of days gone by, not a list of what is wanted
    listed = Asked(_short(found, "file"))
    listed.some_left_out = left_out
    return listed


def _short(found: list, where: str) -> list:
    """A long list as one task, for its first day, so that it doesn't fill Today."""
    if len(found) <= _MOST:
        return found
    first = min(day for _what, day, _line in found)
    return [(f"{len(found)} items on the list", first, f"Open the {where}: each item has its own day.")]
