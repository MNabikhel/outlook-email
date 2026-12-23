"""With no model: a question that goes on from the last answer ("and the day after", "how late is it", "any bills in
that", "is it paid?"), "what is due next?", and two questions asked in one. Each is answered from Bills to pay, as the
page has it."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from controller_inbox import asked, bills, bills_asked
from controller_inbox.config import Settings
from controller_inbox.patterns import when_used
from controller_inbox.store import Store

_LEAD = r"^\W*(?:(?:and|so|ok|okay|but|then)\W+)*"
_DAY_ON = when_used(_LEAD + r"(?:what\s+about\s+)?the\s+(?:day|one)\s+(?P<way>after|before)(?:\s+(?:that|then))?\W*$", re.I)
_HOW_MANY = when_used(_LEAD + r"how\s+many\s+(?:open\s+|unpaid\s+)?(?:invoices|bills)\s+(?:do|are)\s+(?:we|i|there)\s*(?:still\s+)?(?:have\s+)?(?:still\s+)?(?:open|unpaid|outstanding|to\s+pay)(?:\s+(?:right\s+)?now)?\W*$", re.I)
_BY_WHEN = when_used(_LEAD + r"(?:(?:by|until)\s+when|how\s+much\s+(?:would|will|do|can)\s+(?:i|we)\s+save)\W*$", re.I)
_NEXT = when_used(_LEAD + r"(?:(?:what(?:['’]?s|\s+is)|when(?:['’]?s|\s+is))\s+(?:the\s+)?(?:next(?:\s+(?:one|bill|invoice|payment))?\s+due|due\s+next)|next\s+(?:one|bill|payment)\s+due)\W*$", re.I)
_FIRST = when_used(_LEAD + r"(?:which\s+(?:one\s+)?(?:is\s+)?(?:due\s+)?first|(?:(?:which\s+(?:one\s+)?is\s+)?the\s+)?oldest(?:\s+one)?)\W*$", re.I)
_LATE = when_used(_LEAD + r"(?:how\s+(?:late|overdue)(?:\s+(?:is|are)\s+(?:it|that|they|those))?|how\s+many\s+days(?:\s+(?:late|overdue|past\s+due|is\s+(?:it|that)(?:\s+(?:late|overdue))?))?)\W*$", re.I)
_AVERAGE = when_used(_LEAD + r"(?:what(?:['’]?s|\s+is)\s+)?(?:the\s+)?average(?:\s+(?:amount|of\s+(?:those|them|these)))?\W*$", re.I)
_BILLS_IN = when_used(_LEAD + r"(?:are\s+there\s+)?any\s+(?:bills|invoices)\s+(?:in|among)\s+(?:that|those|them|there|these)\W*$", re.I)
_PAID = when_used(
    _LEAD + r"(?:(?:are|is)\s+(?:any|it|that|they|those|these)(?:\s+(?:of\s+(?:them|those|these)\s+)?)?\s*(?:still\s+)?(?:paid|unpaid)(?:\s+(?:yet|already))?|"
    r"(?:are|is)\s+(?:any|some)\s+(?:still\s+)?(?:paid|unpaid)|(?:are|will)\s+we\s+(?:be\s+)?pay(?:ing)?\s+(?:it|that|them))\W*$", re.I)
_SECOND = when_used(_LEAD + r"the\s+(?:second|third|fourth|fifth|2nd|3rd|4th|5th)(?:\s+one)?\W*$", re.I)

# Two questions in one: parted at "?" or at "and" before another question, when each half is about one thing and they are
# different things. A half that says "it" or "them" leans on the other, so it isn't parted.
_PART = when_used(r"\?\s*(?:and\s+)?(?=\w)|,?\s+and\s+(?=(?:any|how\s+much|how\s+many|what|whats|what['’]s|who|is|are|did|do)\b)", re.I)
_LEANS = when_used(r"\b(?:it|its|they|them|their|that|those|these|one|ones|he|she|him|her)\b", re.I)
_TOPICS = (
    r"\bfraud|\bscam", r"\bdiscounts?\b", r"\bon\s+hold\b|\bheld\s+up\b", r"\bput\s+(?:off|away)\b|\bsnoozed\b",
    r"\boverdue\b|\blate\b|\bpast\s+due\b|\bdue\b", r"\bowe\b|\bowed\b", r"\bnew\b|\bcame\s+in\b|\barrived\b",
)


def two_asked(question: str) -> tuple[str, str] | None:
    parts = _PART.split(question.strip(), maxsplit=1)
    if len(parts) != 2:
        return None
    found = []
    for part in parts:
        if len(part.split()) < 2 or _LEANS.search(part):
            return None
        found.append({n for n, topic in enumerate(_TOPICS) if re.search(topic, part, re.I)})
    if any(len(one) != 1 for one in found) or found[0] == found[1]:
        return None
    return parts[0].strip(" ,?") + "?", parts[1].strip(" ,?") + "?"


def both(answers: list[Iterator[dict[str, Any]]]) -> Iterator[dict[str, Any]]:
    """Two answers as one: an email has one number in both."""
    numbers: dict[str, int] = {}
    cards: list[dict[str, Any]] = []
    head: dict[str, Any] = {}
    drew_on: list[str] = []
    said = []
    for events in answers:
        own: dict[int, int] = {}
        text = ""
        for event in events:
            if event["type"] == "sources":
                for card in event["sources"]:
                    if card["id"] not in numbers:
                        numbers[card["id"]] = len(numbers) + 1
                        cards.append(card | {"n": numbers[card["id"]]})
                    own[card["n"]] = numbers[card["id"]]
                drew_on += event.get("drew_on", [])
                head = event | head
            elif event["type"] == "delta":
                text += event.get("text", "")
        said.append(re.sub(r"\[(\d+)\]", lambda match, own=own: f"[{own.get(int(match[1]), match[1])}]", text))
    for n, text in enumerate(said[1:], start=1):
        said[n] = text.removeprefix("The local model isn't running, so this is a straight lookup. ")
    yield head | {"type": "sources", "sources": cards, "drew_on": [one for one in dict.fromkeys(drew_on) if one not in numbers],
                  "applied": None}  # each half has said its own
    yield {"type": "delta", "text": "\n\n".join(said)}
    yield {"type": "done"}


def reworded(store: Store, settings: Settings, question: str, earlier: list[tuple[str, list[str]]], today: date) -> str:
    """The question as one the chat already answers, when it goes on from the last: "" when it doesn't."""
    if _HOW_MANY.match(question):
        return "how much do we owe?"
    if not earlier:
        return ""
    if _DAY_ON.match(question):
        day, steps = None, 0
        for text in [question, *(text for text, _ in reversed(earlier[-4:]))]:
            if step := _DAY_ON.match(text):
                steps += 1 if step["way"].lower() == "after" else -1
                continue
            window = asked.due(text, today)
            if window and len(window.spans) == 1 and window.spans[0][0] == window.spans[0][1]:
                day = window.spans[0][0]
                break
            if window:
                break
        if day is None:
            return ""
        wanted = day + timedelta(days=steps)
        return f"what is due on {wanted:%B} {wanted.day}, {wanted.year}?"
    if _BY_WHEN.match(question):
        asked_last = next((text for text, _ in reversed(earlier) if not _BY_WHEN.match(text)), "")
        if bills_asked.discounts_open(store, settings, asked_last, today):
            return asked_last
    return ""


def about_last(store: Store, settings: Settings, question: str, before: list[str], today: date) -> tuple[str, list[str]] | None:
    """What is said of the last answer's emails (``before``), or of the bill due next: the words, with ``{id}`` where an
    email's number goes, and those ids. None when the question asks neither."""
    from controller_inbox.assistant import _ADD_UP, _bill_line

    if _SECOND.match(question) and len(before) == 1:
        return "The last answer had only one email, so there is no other to show.", []
    next_due, first = _NEXT.match(question), _FIRST.match(question)
    adds, average = _ADD_UP.match(question), _AVERAGE.match(question)
    late, among, paid = _LATE.match(question), _BILLS_IN.match(question), _PAID.match(question)
    if not any((next_due, first, adds, average, late, among, paid)):
        return None
    every = [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]]
    rows = [bill for bill in every if bill["id"] in set(before)]
    if next_due:
        # "When's the next one due?" after one vendor's bills: the next of that vendor's, whichever were listed.
        vendors = {bill["vendor"] for bill in rows} if re.search(r"\bone\b", question, re.I) else set()
        rows = [bill for bill in every if not vendors or bill["vendor"] in vendors]
    if not rows:
        if among and before:
            return "No, none of the emails in the last answer has a bill in Bills to pay.", []
        return None
    named = list(dict.fromkeys(bill["id"] for bill in rows))
    numbers = {one: f"{{{one}}}" for one in named}

    def lines(found: list[dict[str, Any]]) -> list[str]:
        return [_bill_line(bill, numbers, "" if bills.is_owed(bill) else "not counted as owed, as in Bills to pay") for bill in found]

    owed = [bill for bill in rows if bills.is_owed(bill)]
    if next_due or first:
        dated = [bill for bill in owed if bill["due"] and (first or bill["due"] >= today.isoformat())]
        if not dated:
            return "No bill with a due date still to come is counted as owed.", []
        soonest = min(bill["due"] for bill in dated)
        found = [bill for bill in dated if bill["due"] == soonest]
        out = [f"{'Due soonest of those' if first else 'Next due'}:", *lines(found)]
        if next_due and (gone := sum(1 for bill in owed if bill["due"] and bill["due"] < today.isoformat())):
            out.append(f"{gone} {'is' if gone == 1 else 'are'} already overdue: ask *which bills are overdue?*")
    elif late:
        out = []
        for bill, line in zip(rows[:8], lines(rows[:8])):
            if not bill["due"]:
                how = "has no due date"
            else:
                days = (today - date.fromisoformat(bill["due"])).days
                how = f"{days} day{'' if days == 1 else 's'} overdue" if days > 0 else "due today" if days == 0 else f"not late: due in {-days} day{'' if days == -1 else 's'}"
            out.append(f"{line} — {how}")
    else:
        # Sums, the average, "any bills in that?" and "is it paid?": the bills among them, and what isn't counted.
        if (adds or average) and len(named) == len(set(before)):
            if adds:
                return None  # all bills: the chat adds them up as it is
        out = []
        if paid:
            out.append("CloseDesk can't see from the mail what has been paid. A bill stays on Bills to pay until you mark it done.")
        out += [f"{'This is the bill' if len(rows) == 1 else 'These are the bills'} among the last answer:", *lines(rows)]
        if len(owed) > 1 and (totals := bills.totals(owed)):
            out.append(f"They add up to {' and '.join(totals)}.")
        if average:
            amounts = [bill for bill in owed if bill["amount"] is not None]
            if not amounts or len({bill["currency"] for bill in amounts}) != 1:
                return None
            total = bills.totals(amounts)[0]
            figure = sum(float(bill["amount"]) for bill in amounts) / len(amounts)
            symbol = re.match(r"[^\d-]*", total)[0]
            out.append(f"The average of {len(amounts)} is {symbol}{figure:,.2f}.")
        if other := len(set(before)) - len(named):
            out.append(f"{other} of the last answer's emails {'has' if other == 1 else 'have'} no bill in Bills to pay.")
    return "\n".join(out), named
