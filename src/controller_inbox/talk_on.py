"""With no model: a question that goes on from the last answer ("and the day after", "how late is it", "any bills in
that", "is it paid?"), "what is due next?", and two questions asked in one. Each is answered from Bills to pay, as the
page has it."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

from controller_inbox import asked, bills, bills_asked, quick_asks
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
# Of one thing: "it", "that", or no word for it at all.
_ONE_ASKED = when_used(_LEAD + r"(?:(?:how\s+(?:much|late|overdue|many\s+days)|is|are\s+we|will\s+we)\b(?!.*\b(?:they|them|those|these|all|both|any|total|altogether|together|combined)\b)).*$", re.I)
_BILLS_IN = when_used(_LEAD + r"(?:are\s+there\s+)?any\s+(?:bills|invoices)\s+(?:in|among)\s+(?:that|those|them|there|these)\W*$", re.I)
_PAID = when_used(
    _LEAD + r"(?:(?:are|is)\s+(?:any|it|that|they|those|these)(?:\s+(?:of\s+(?:them|those|these)\s+)?)?\s*(?:still\s+)?(?:paid|unpaid)(?:\s+(?:yet|already))?|"
    r"(?:are|is)\s+(?:any|some)\s+(?:still\s+)?(?:paid|unpaid)|(?:are|will)\s+we\s+(?:be\s+)?pay(?:ing)?\s+(?:it|that|them))\W*$", re.I)
_SECOND = when_used(_LEAD + r"the\s+(?:second|third|fourth|fifth|2nd|3rd|4th|5th)(?:\s+one)?\W*$", re.I)

# "Why?", "why is it on hold?", "why is Harbor not in the total?": what Bills to pay has against a bill.
_WHY = when_used(
    _LEAD + r"why(?:\s+(?P<verb>is|are|was|were|isn['’]?t|aren['’]?t)(?:\s+(?P<who>[^?.!]{1,40}?))??\s+"
    r"(?P<what>overdue|late|past\s+due|on\s+hold|held(?:\s+up)?|(?:not\s+)?(?:in\s+the\s+total|counted|included)))?\W*$", re.I)
_POINTS = when_used(r"(?:it|that|they|those|these|this)(?:\s+(?:one|ones|bill|bills|invoice|invoices))?|the\s+(?:bill|invoice)s?", re.I)
_ABOUT_BILLS = when_used(r"\b(?:overdue|late|due|owe|owed|total|hold|held|bills?|invoices?)\b", re.I)
_BEFORE_IT = when_used(_LEAD + r"(?:(?:what\s+about|show\s+me)\s+)?the\s+(?:one|bill|invoice)\s+before(?:\s+(?:that|it|this|then))?\W*$", re.I)
MOST_WHY = 10

# "And when?" after "who do I owe most".
_WHEN = when_used(_LEAD + r"(?:by\s+)?when(?:(?:['’]s|\s+is|\s+are)\s+(?:it|that|they|those|these)(?:\s+due)?|\s+(?:do|must|should)\s+(?:we|i)\s+(?:have\s+to\s+)?pay(?:\s+(?:it|that|them))?)?\W*$", re.I)
_ONE_VENDOR = when_used(r"\b(?:most|least|largest|biggest|smallest)\b", re.I)

# "Why isn't Northgate in the total?", asked of someone whose mail is held. Every other word has to be their name.
# "Northgate total" asks what they are owed.
_LEFT_OUT = when_used(
    r"\b(?:in|from|on|part\s+of)\s+(?:the\s+|that\s+|this\s+|my\s+|our\s+)?(?:total|sum|bills\s+to\s+pay)\b|\bcounted\b|\bincluded\b|\badded\s+up\b|\bleft\s+(?:out|off)\b|"
    r"(?:\bwhy\b|\bnot\b|n['’]t\b)[^?.!]*\b(?:count|include|(?:on|in)\s+the\s+list)\b", re.I)
_MONEY = when_used(r"[$€£]\s?\d[\d,.]*")
_NOT_A_NAME = set("""why isn isnt wasn wasnt aren arent not total sum counted included added left out off missing happened where show showing
    count include does doesnt didnt dont see you your payment payments listed list bill bills invoice invoices pay""".split())

# Two questions in one: parted at "?" or at "and" before another question, when each half is about one thing and they are
# different things. A half that says "it" or "them" leans on the other, so it isn't parted.
_PART = when_used(r"\?\s*(?:and\s+)?(?=\w)|,?\s+and\s+(?:also\s+)?(?=(?:any|how\s+much|how\s+many|what|whats|what['’]s|who|is|are|did|do|which(?!\s+(?:are|is|have|has|ones?)\b))\b)", re.I)
_LEANS = when_used(r"\b(?:it|its|they|them|their|that|those|these|one|ones|he|she|him|her)\b", re.I)
_TOPICS = (
    r"\bfraud|\bscam", r"\bdiscounts?\b", r"\bon\s+hold\b|\bheld\s+up\b", r"\bput\s+(?:off|away)\b|\bsnoozed\b",
    r"\boverdue\b|\blate\b|\bpast\s+due\b|\bdue\b", r"\bowe\b|\bowed\b", r"\bnew\b|\bcame\s+in\b|\barrived\b",
    r"\brepl(?:y|ies|ied)\b|\brespon(?:d|se)\b|\banswer", r"\bmeetings?\b|\bcalendar\b", r"\burgent\b|\bneeds\s+me\b",
    r"\bapprov|\bsign(?:[- ]?off)?\b",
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
    part = False  # whether either half needs the model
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
                part = part or bool(event.get("part"))
                head = event | head
            elif event["type"] == "delta":
                text += event.get("text", "")
        said.append(re.sub(r"\[(\d+)\]", lambda match, own=own: f"[{own.get(int(match[1]), match[1])}]", text))
    for n, text in enumerate(said[1:], start=1):
        said[n] = text.removeprefix("The local model isn't running, so this is a straight lookup. ")
    head.pop("about", None)  # each half may be about another email
    yield head | {"type": "sources", "sources": cards, "part": part, "drew_on": [one for one in dict.fromkeys(drew_on) if one not in numbers],
                  "applied": None}  # each half has said its own
    yield {"type": "delta", "text": "\n\n".join(said)}
    yield {"type": "done"}


def asked_before(earlier: list[tuple[str, list[str]]]) -> str:
    """The last question asked that wasn't itself a "why"."""
    return next((text for text, _ in reversed(earlier) if not _WHY.match(text) and not _WHEN.match(text)), "")


def reworded(store: Store, settings: Settings, question: str, earlier: list[tuple[str, list[str]]], today: date) -> str:
    """The question as one the chat already answers, when it goes on from the last: "" when it doesn't."""
    if _HOW_MANY.match(question):
        return "how much do we owe?"
    if not earlier:
        return ""
    from controller_inbox.assistant import _ADD_UP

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
            # An older day is not the one counted from once something else has been asked ("how much are they" hasn't).
            if window or not any(said.match(text) for said in (_ADD_UP, _WHY, _PAID, _LATE, _AVERAGE, _BILLS_IN, _FIRST, _BY_WHEN)):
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


def _why(store: Store, settings: Settings, asked_it: re.Match[str], before: list[str], today: date, last: str) -> tuple[str, list[str]] | None:
    """Why a bill of the last answer (or one named) is overdue, on hold or left out of the total. None when there is no
    such bill to speak of: mail held as possible payment fraud has its own answer."""
    from controller_inbox.assistant import _bill_line

    what = " ".join((asked_it["what"] or "").lower().split())
    who = " ".join((asked_it["who"] or "").split())
    every = [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]]
    if who and not _POINTS.fullmatch(who):
        name = re.compile(rf"(?<!\w){re.escape(who.removeprefix('the '))}(?!\w)", re.I)
        rows = [bill for bill in every if name.search(f"{bill['vendor']} {bill['invoice']}")]
        if any(name.search(f"{mail['sender_name']} {mail['sender_email']} {mail['subject']}") for mail in store.held_mail()) and what.startswith("held"):
            return None
    else:
        if not what and not _ABOUT_BILLS.search(last):
            return None
        rows = [bill for bill in every if bill["id"] in set(before)]
    if not rows:
        return None
    left_out = what.startswith("not ") or (asked_it["verb"] or "").lower().endswith(("n't", "n’t", "nt")) and what in {"in the total", "counted", "included"}
    if what in {"in the total", "counted", "included"} and not left_out:
        return None
    named = list(dict.fromkeys(bill["id"] for bill in rows))
    numbers = {one: f"{{{one}}}" for one in named}

    def gone(bill: dict[str, Any]) -> int:
        return (today - date.fromisoformat(bill["due"])).days if bill["due"] else 0

    def line(bill: dict[str, Any], late: bool = False) -> str:
        old = f"{'due' if bill['due'] else 'came'} more than {bills.OLD_DAYS} days ago, most likely paid already" if bill["group"] == "old" and bill["counted"] else ""
        said = _bill_line(bill, numbers, old)
        if late and (days := gone(bill)) > 0:
            said += f" — the due date was {days} day{'' if days == 1 else 's'} ago and it isn't marked done"
        return said

    def listed(head: str, found: list[dict[str, Any]], late: bool = False) -> tuple[str, list[str]]:
        out = [head, *(line(bill, late) for bill in found[:MOST_WHY])]
        if len(found) > MOST_WHY:
            out.append(f"- and {len(found) - MOST_WHY} more")
        return "\n".join(out), list(dict.fromkeys(bill["id"] for bill in found[:MOST_WHY]))

    one = len(rows) == 1
    unpaid = "CloseDesk can't see from the mail whether it was paid."
    if what in {"overdue", "late", "past due"}:
        if late := [bill for bill in rows if gone(bill) > 0]:
            return listed(f"A bill is overdue once its due date has passed and it isn't marked done. {unpaid}", late, True)
        return listed("It isn't overdue:" if one else "None of them is overdue:", rows)
    if what.startswith(("on hold", "held")):
        if held := [bill for bill in rows if bill["hold"]]:
            return listed("On hold because of what was written about paying:", held)
        if set(before).intersection(store.held_ids()):
            return None
        return listed(f"Bills to pay has no hold on {'it' if one else 'any of them'}:", rows)
    if left_out:
        if out := [bill for bill in rows if not bills.is_owed(bill)]:
            return listed("Not counted in the total, as in Bills to pay:", out)
        return listed("It is counted in the total:" if one else "They are all counted in the total:", rows)
    if marked := [bill for bill in rows if gone(bill) > 0 or bill["hold"] or not bills.is_owed(bill)]:
        return listed(f"What Bills to pay has against {'it' if len(marked) == 1 else 'them'}. {unpaid}", marked, True)
    return listed(f"Nothing is marked against {'it' if one else 'them'} in Bills to pay:", rows)


def _when_owed(store: Store, settings: Settings, asked_last: str, today: date) -> tuple[str, list[str]] | None:
    """When what is owed to the vendors of "who do we owe?" falls due: to the first of them alone, after "the most"."""
    from controller_inbox.assistant import day_words

    owed = bills_asked.who_is_owed(store, settings, asked_last, today)
    if owed is None or not owed.vendors:
        return None
    vendors = owed.vendors[: 1 if _ONE_VENDOR.search(asked_last) else MOST_WHY]
    out, named = [], []
    for bill in (bill for theirs in vendors for bill in sorted(theirs, key=lambda bill: bill["due"] or "9999")):
        what = " ".join(part for part in (bill["invoice"] or bill["pay_app"], bill["amount_label"]) if part) or "their bill"
        if bill["due"]:
            due = date.fromisoformat(bill["due"])
            when = f"{'was' if due < today else 'is'} due {day_words(bill['due'], due)}"
        else:
            when = "has no due date"
        named.append(bill["id"])
        out.append(f"**{bill['vendor']}**: {what} {when} [{{{bill['id']}}}]")
    return "\n".join(out), list(dict.fromkeys(named))


def held_left_out(store: Store, settings: Settings, question: str, today: date) -> tuple[str, list[str]] | None:
    """Why someone with mail held as possible payment fraud isn't in the total: that it is held, and their other bills.
    Nothing the held mail says is repeated. None when the question asks something else."""
    from controller_inbox.assistant import _as_typed, _bill_line, _has_term, _names_mail, _spaced

    if not _LEFT_OUT.search(question):
        return None
    said = re.sub(r"\b\w+n['’]t\b", " ", _MONEY.sub(" ", question), flags=re.I)
    terms = [term for term in _names_mail(said) if term not in _NOT_A_NAME]

    def theirs(name: str) -> bool:
        return all(_has_term(_spaced(name), term) for term in terms)

    held = sum(1 for mail in store.held_mail() if not mail["gone"] and theirs(f"{mail['sender_name']} {mail['sender_email']}")) if terms else 0
    if not held:
        return None
    who = " ".join(_as_typed(term, question) for term in terms)
    some = "1 email from them is" if held == 1 else f"{held} emails from them are"
    out = [f"**{who}**: {some} held as possible payment fraud, so it is left out of Bills to pay and its total. "
           "Verify by phone, on a number you already have, before paying anything."]
    rows = [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"] if theirs(f"{bill['vendor']} {bill['who']}")]
    named = []
    for head, found in (("Their other bills counted in the total:", [bill for bill in rows if bills.is_owed(bill)]),
                        ("Theirs not counted, as in Bills to pay:", [bill for bill in rows if not bills.is_owed(bill)])):
        if found:
            out.append(head)
            out += [_bill_line(bill, {bill["id"]: f"{{{bill['id']}}}"}) for bill in found[:MOST_WHY]]
            named += [bill["id"] for bill in found[:MOST_WHY]]
    return "\n".join(out), list(dict.fromkeys(named))


def _the_one_before(store: Store, settings: Settings, before: list[str], today: date) -> tuple[str, list[str]] | None:
    """"The one before": that vendor's bill that came before the last answer's."""
    from controller_inbox.assistant import _bill_line

    if not before:
        return None
    every = [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]]
    rows = [bill for bill in every if bill["id"] in set(before)]
    if len({bill["vendor"] for bill in rows}) != 1:
        return "Which one do you mean? Name the vendor or the invoice number, and I'll look for the one before it.", []
    first = min(rows, key=lambda bill: bill["received_at"] or "")
    had = {bill["invoice"] for bill in rows}
    earlier = [bill for bill in every if bill["vendor"] == first["vendor"] and bill["invoice"] not in had and (bill["received_at"] or "") < (first["received_at"] or "")]
    if not earlier:
        said = f"Bills to pay has no earlier bill from {first['vendor']} than {first['invoice'] or 'that one'} [{{{first['id']}}}] that isn't marked done."
        return said, [first["id"]]
    found = max(earlier, key=lambda bill: bill["received_at"] or "")
    note = "" if bills.is_owed(found) else "not counted as owed, as in Bills to pay"
    head = f"The one from {found['vendor']} before {first['invoice'] or 'that'}:"
    return f"{head}\n{_bill_line(found, {found['id']: '{' + found['id'] + '}'}, note)}", [found["id"]]


def about_last(store: Store, settings: Settings, question: str, before: list[str], today: date, last: str = "") -> tuple[str, list[str]] | None:
    """What is said of the last answer's emails (``before``), or of the bill due next: the words, with ``{id}`` where an
    email's number goes, and those ids. None when the question asks neither."""
    from controller_inbox.assistant import _ADD_UP, _bill_line

    if _WHEN.match(question) and bills_asked.asks_who_is_owed(last):
        return _when_owed(store, settings, last, today)
    if why := _WHY.match(question):
        return _why(store, settings, why, before, today, last)
    if _BEFORE_IT.match(question):
        return _the_one_before(store, settings, before, today)
    if _SECOND.match(question) and len(before) == 1:
        return "The last answer had only one email, so there is no other to show.", []
    next_due, first = _NEXT.match(question), _FIRST.match(question)
    adds, average = _ADD_UP.match(question), _AVERAGE.match(question)
    late, among, paid = _LATE.match(question), _BILLS_IN.match(question), _PAID.match(question)
    if not any((next_due, first, adds, average, late, among, paid)):
        return None
    every = [bill for group in bills.board(store, settings, today)["groups"] for bill in group["bills"]]
    rows = [bill for bill in every if bill["id"] in set(before)]
    if (adds or late or paid) and _ONE_ASKED.match(question) and len({bill["id"] for bill in rows}) < len(set(before)):
        return None  # "how much was it?" after several emails: the one that is a bill needn't be the one meant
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
        if first and quick_asks.due_sooner(store, before, {bill["id"] for bill in every}, soonest):
            return None  # a tax filing in that list comes before them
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
