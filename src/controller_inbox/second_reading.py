"""A total or a due day that the same paper, or its email, gives another reading of: said in a plain note on the bill,
so a figure is never wrong without a word. An ordinary bill, whose figures and days go together, gets none."""

from __future__ import annotations

import re
from datetime import date
from itertools import combinations

from controller_inbox import invoices
from controller_inbox.clock import day_words
from controller_inbox.extract import parse_due_date
from controller_inbox.patterns import plain_letters, when_used

_FIG = r"(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d+)\.\d\d(?![\d%]|[.,]\d)"
_ANY_FIG = when_used(_FIG)
_MARKS = r"(?:(?:USD|US\$|CAD|AUD|GBP|EUR)\s?)?[$€£]?\s?"
_REVISED = r"(?:revised|corrected|adjusted|amended|new)\s+(?:invoice\s+)?(?:total|amount)(?:\s+due)?"
_OWED_LABEL = r"(?:total(?:\s+amount)?\s+(?:due|payable)|amount\s+(?:due|payable)|balance\s+due|invoice\s+total|grand\s+total|pay\s+this\s+amount|please\s+pay)"
# A label at the start of a line or a cell, with its figure and nothing after it.
_OWED_ROW = when_used(r"(?:^|\|)[ \t]*" + _OWED_LABEL + r"[ \t]*(?:\((?:USD|CAD|GBP|EUR)\))?[ \t]*[:|]?[ \t]*" + _MARKS + "(" + _FIG + r")(?=[ \t]*(?:$|\||USD\b))", re.I | re.M)
_REVISED_ROW = when_used(r"\b" + _REVISED + r"[ \t]*(?:is\b)?[ \t]*[:|=-]?[ \t]*" + _MARKS + "(" + _FIG + ")", re.I)
_SUBTOTAL_ROW = when_used(r"(?:^|\|)[ \t]*sub-?[ \t]?total[ \t]*[:|]?[ \t]*" + _MARKS + "(" + _FIG + r")(?=[ \t]*(?:$|\|))", re.I | re.M)
# What makes two sums on one bill differ with nothing wrong.
_IN_PARTS = when_used(r"\b(?:instal?ments?|deposit|schedule|milestone|progress|part\s+payment|retain\w*|application)\b", re.I)
_PERCENT = when_used(r"(\d{1,2}(?:\.\d{1,3})?)[ \t]?%")
_HEADER = when_used(r"(?i)^(?=.*\b(?:description|item|service)\b).*\|[ \t]*(?:line[ \t]+)?(?:amount|total)[ \t]*$")
_ITEM = when_used(r"\|[ \t]*" + _MARKS + "(-?" + _FIG + r")[ \t]*$")

# A table read from a file writes its rows "Qty: 2 | Amount: $40.00", a workbook "B9 (Amount): $40.00".
_CELL_REF = when_used(r"^[A-Z]{1,3}\d{1,7}(?: \((.*?)\))?: ")

# A row that sums up the lines is not one of them, and a page's own subtotal only stops partway.
_SUM_ROW = when_used(r"(?i)^\s*(?:sub-?\s?total|total|tax|vat|amount|balance|gross|net(?![ \t-]?\d))\b|^[^|]*\b(?:sub-?\s?)?total[ \t]*(?:\([^)|]*\))?[ \t]*\|")
_PARTWAY = when_used(r"(?i)^[^|]*\b(?:page|carried|brought)\b")

_WORD_VALUES = {
    **{word: n for n, word in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())},
    **{word: n * 10 for n, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)},
}
_NUMBER_WORDS = r"(?:(?:" + "|".join(sorted(_WORD_VALUES, key=len, reverse=True)) + r"|hundred|thousand|million|and)(?![a-z])[\s,-]*){1,40}"  # no figure has more
# A sum written out as a bill's own: "Amount in words: ... dollars", "... dollars only", "... and 00/100".
_IN_WORDS = when_used(
    r"(?:\b(?:in\s+words|the\s+sum\s+of)\b[\s:|-]*(?P<a>" + _NUMBER_WORDS + r")(?:(?:dollars|pounds|euros)\b)?(?:[\s,]*(?:and\s+)?(?:(?P<c1>\d\d)/100|(?P<w>" + _NUMBER_WORDS + r")(?:cents|pence)\b))?)"
    r"|(?:\b(?P<b>" + _NUMBER_WORDS + r")(?:(?:and\s+)?(?P<c2>\d\d)/100(?:\s*(?:dollars|pounds|euros))?|(?:dollars|pounds|euros)\s+only\b))",
    re.I,
)

# "Returned cheques are charged at twenty five dollars only": a charge's sum, not the bill's.
_A_CHARGE = when_used(r"(?i)\b(?:fees?|charged?|charges|returned|penalty|late|interest)\b")
# "Pay by 12/28/2026 and take a 2% discount": the day the discount ends, not a second day it is due.
_FOR_LESS = when_used(r"(?i)^[^.;|]{0,50}?\b(?:discount|save)\b")
_DAY = r"(?:\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|\d{4}-\d{2}-\d{2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?[ \t]+\d{1,2}(?:st|nd|rd|th)?,?[ \t]+\d{4}|\d{1,2}[ \t-](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[ \t-]\d{4})"
_DUE_ROW = when_used(r"\b(?:(?:payment\s+)?due(?:\s+date)?(?:\s+(?:by|on))?|pay(?:able)?\s+by)[ \t]*[:|]?[ \t]*(" + _DAY + ")", re.I)
_NOT_THE_DAY = when_used(r"\b(?:discount|save|was|previous|prior|instal?ments?|if)\b|%", re.I)
_NUMERIC = when_used(r"(\d{1,2})([/.])(\d{1,2})[/.](\d{2,4})")
_BODY_SUM = when_used(r"(?:\binvoice\b[^.;\n$]{0,40}?\b(?:for|of|totall?ing|in\s+the\s+amount\s+of)|\b(?:amount|total|balance)\s+(?:due|owed|payable)(?:\s+(?:is|of))?)[ \t:]*" + _MARKS + "(" + _FIG + ")", re.I)
# A sentence about another paper, or money already paid: its sum is no second total of this one.
_ANOTHERS = when_used(r"\b(?:previous|prior|earlier|last|other|paid|credit|deposit|quote|estimate|statement|(?:all|open)\s+invoices)\b", re.I)
# An invoice named by its number: a sum said of another number is not this bill's.
_BILL_NAMED = when_used(r"\binvoice[\s#:]*(?:(?:no\.?|number)[\s#:]*)?([A-Z0-9/-]*\d[A-Z0-9/-]*)", re.I)
# Something else that has a day of its own: a return, a claim, the next bill, a payment that drafts itself.
_OTHER_THING = when_used(r"(?i)\b(?:returns?|claims?|disputes?|next|auto-?pay|automatic(?:ally)?|rsvp|repl(?:y|ies)|renewals?|registration|forms?|reports?)\b")
_AFTER_DAY = when_used(r"\b(?:after|if\s+paid\s+after|if\s+received\s+after)[ \t]+(" + _DAY + r")([^\n$\d]{0,30}?)" + _MARKS + "(" + _FIG + ")", re.I)


def _cents(raw: str) -> int:
    return round(float(raw.replace(",", "")) * 100)


def _money(cents: int) -> str:
    return f"{cents / 100:,.2f}"


def _in_digits(words: str) -> int:
    total = group = 0
    for word in re.findall(r"[a-z]+", plain_letters(words)):
        if word == "hundred":
            group = (group or 1) * 100
        elif word in ("thousand", "million"):
            total, group = total + (group or 1) * (1000 if word == "thousand" else 1_000_000), 0
        else:
            group += _WORD_VALUES.get(word, 0)
    return total + group


def _explained(gap: int, base: int, others: list[int], text: str) -> bool:
    """Whether two sums ``gap`` apart go together: by other figures printed (tax, shipping, a payment), or a rate."""
    if any(abs(base * float(rate) / 100 - abs(gap)) <= 1 for rate in _PERCENT.findall(text)):
        return True
    if len(others) > 40:
        return True  # too many figures to tell: say nothing
    return any(abs(sum(sign * one for sign, one in zip(signs, chosen))) == abs(gap)
               for size in (1, 2, 3) for chosen in combinations(others, size)
               for signs in ([1] * size, [1] * (size - 1) + [-1], [1] + [-1] * (size - 1)))


def _under_subtotal(text: str) -> int:
    """What the rows between the subtotal and the total add to it, or take off: freight, a fee, two taxes, a discount."""
    added, under = 0, False
    for line in text.splitlines():
        if _SUBTOTAL_ROW.search(line):
            added, under = 0, True
        elif under:
            if _OWED_ROW.search(line):
                break
            if found := _ANY_FIG.findall(line):
                less = re.search(r"(?i)-\s?(?:[$€£]\s?)?\d|\(\s?[$€£]?\s?\d|\b(?:discount|credit|less)\b", line)
                added += -_cents(found[-1]) if less else _cents(found[-1])
    return added


def _without(figures: list[int], *taken: int) -> list[int]:
    left = list(figures)
    for one in taken:
        if one in left:
            left.remove(one)
    return left


_TOTAL_WORDS = when_used(r"(?i)\b(?:total|balance|amount due)\b")


def _item_rows(text: str) -> tuple[list[int], list[int]]:
    """The amounts of the lines under a "Description | Amount" heading, and every figure those lines print."""
    runs: list[tuple[list[int], list[int]]] = [([], [])]
    seen: list[list[int]] = []  # the runs of this page so far
    rows: list[int] = []
    printed: list[int] = []
    under = False

    def close() -> None:
        amounts, figures = runs.pop()
        # The same lines again on the same page are the table read a second way, not more to pay.
        if amounts and sorted(amounts) not in seen:
            seen.append(sorted(amounts))
            rows.extend(amounts)
            printed.extend(figures)
        runs.append(([], []))

    for line in text.splitlines():
        if _HEADER.match(line.strip()):
            close()
            under = True
        elif line.startswith("[page "):
            close()
            seen.clear()
        elif under and not _PARTWAY.match(line):
            found = _ITEM.search(line)
            if not found or _SUM_ROW.match(line):
                under = False  # a later page may head its lines again
                continue
            amount = _cents(found.group(1))
            # A total written among the lines, under words the check for a total row didn't know.
            if len(runs[-1][0]) > 1 and amount == sum(runs[-1][0]) and _TOTAL_WORDS.search(line):
                under = False
                continue
            runs[-1][0].append(amount)
            runs[-1][1].extend(_cents(one) for one in _ANY_FIG.findall(line))
    close()
    return rows, printed


def _as_printed(text: str) -> str:
    """The text with each table row as the paper shows it: its cells, without the headings and the empty ones."""
    headings: set[str] = set()
    lines = []
    for line in text.splitlines():
        cells = []
        for cell in line.split(" | "):
            ref = _CELL_REF.match(cell)
            if ref:
                cell = cell[ref.end() :]
            else:
                label, colon, value = cell.partition(": ")
                if colon and label in headings:
                    cell = value
            if cell != "not listed":
                cells.append(cell)
        if len(cells) > 1:
            headings.update(cell for cell in cells if not _ANY_FIG.search(cell))
        lines.append(" | ".join(cells))
    return "\n".join(lines)


def total_notes(text: str, body: str, amount: float, today: date, received: date, amount_text: str, number: str = "") -> list[str]:
    """What else the paper or the email says the total is."""
    text = _as_printed(text)
    mine = round(amount * 100)
    figures = [_cents(one) for one in _ANY_FIG.findall(text)]
    notes: list[str] = []
    late: set[int] = set()
    for found in _AFTER_DAY.finditer(text):
        day, figure = parse_due_date(found.group(1), as_of=received, past=True), _cents(found.group(3))
        # "incur a late fee of $25.00": what is added, not what the bill then comes to.
        if figure != mine and not (figure < mine and _A_CHARGE.search(found.group(2))):
            late.add(figure)
            if day and date.fromisoformat(day) < today:
                notes.append(f"It asks {_money(figure)} after {_on(date.fromisoformat(day))}: check which to pay")
    revised = next((c for one in _REVISED_ROW.findall(text) if (c := _cents(one)) != mine), None)
    if revised is not None:
        notes.append(f"It also gives a changed total, {_money(revised)}: check which to pay")
    in_parts = _IN_PARTS.search(text)
    subtotals = [_cents(one) for one in _SUBTOTAL_ROW.findall(text)]
    if not in_parts and revised is None:
        owed = [_cents(one) for one in _OWED_ROW.findall(text)]
        for other in dict.fromkeys(owed):
            # What is left after a payment may be printed nowhere but as the payment: that figure still explains it.
            taken = (other, mine) if mine in owed else (other,)
            if other != mine and other not in late and other not in subtotals and not _explained(mine - other, min(mine, other), _without(figures, *taken), text):
                notes.append(f"It gives two totals, {_money(min(mine, other))} and {_money(max(mine, other))}: check which to pay")
                break
    for words in _IN_WORDS.finditer(text):
        if _A_CHARGE.search(text[text.rfind("\n", 0, words.start()) + 1 : words.start()]):
            continue
        cents = _in_digits(words["w"]) if words["w"] else int(words["c1"] or words["c2"] or 0)
        said = _in_digits(words["a"] or words["b"]) * 100 + cents
        if said and said != mine and said not in figures:
            notes.append(f"Its sum in words is {_money(said)}, not {amount_text}: check which to pay")
            break
    if not notes and not in_parts:
        lines = subtotals[0] if len(set(subtotals)) == 1 else None
        what = "Its subtotal is" if lines is not None else "Its lines add up to"
        rows, in_rows = _item_rows(text)
        lines = lines if lines is not None else sum(rows) if len(rows) > 1 else None
        # A line's own figures say nothing about what is added under the lines.
        if lines is not None and lines != mine and lines + _under_subtotal(text) != mine and not _explained(mine - lines, lines, _without(figures, mine, lines, *in_rows), text):
            notes.append(f"{what} {_money(lines)} and nothing printed makes up the difference to {amount_text}: check it")
    for found in _BODY_SUM.finditer(body):
        said = _cents(found.group(1))
        sentence = re.split(r"[.!?;]\s|\n", body[: found.start()])[-1] + found.group(0) + re.split(r"[.!?;](?:\s|$)|\n", body[found.end() :])[0]
        if _ANOTHERS.search(sentence) or _names_another(sentence, number):
            continue
        if said != mine and said not in figures and said not in late:
            notes.append(f"The email says {_money(said)}, the file {amount_text}: check which to pay")
            break
    return notes


def _names_another(sentence: str, number: str) -> bool:
    """Whether the sentence names invoices by number, and none of them is this one."""
    plain = lambda one: re.sub(r"[^a-z0-9]", "", one.lower())
    mine, named = plain(number), [plain(one) for one in _BILL_NAMED.findall(sentence)]
    return bool(mine and named) and not any(mine.endswith(one) or one.endswith(mine) for one in named)


def _on(day: date) -> str:
    return day_words(day.isoformat())


def _days(text: str, received: date) -> list[date]:
    found: list[date] = []
    for line in text.splitlines():
        for one in _DUE_ROW.finditer(line):
            before = line[: one.start()]
            if "due date" not in one.group(0).lower() and _FOR_LESS.search(line[one.end() :]):
                continue
            if not (_NOT_THE_DAY.search(before) or _OTHER_THING.search(re.split(r"[.;]\s|\|", before)[-1])):
                read = parse_due_date(one.group(1), as_of=received, past=True)
                if read:
                    found.append(date.fromisoformat(read))
    return list(dict.fromkeys(found))


def day_notes(text: str, body: str, due: date, received: date, number: str) -> list[str]:
    """What else says when it is due: a second day on the paper, its terms, the email, or the other order of a
    day written in figures."""
    notes: list[str] = []
    printed = _days(text, received)
    other = next((day for day in printed if day != due), None)
    if due in printed and other and not _IN_PARTS.search(text):
        notes.append(f"It gives two due days, {_on(min(due, other))} and {_on(max(due, other))}: check which")
    dated = invoices.invoice_date(text, received, number)
    if due in printed and dated and not other and not _IN_PARTS.search(text):
        worked, how = invoices.terms_due(text, received, number)
        # A few days apart is a weekend or a holiday moved over.
        if worked and how.startswith("Net ") and abs((worked - due).days) > 4:
            notes.append(f"Its terms ({how}) come to {_on(worked)}, not the day printed: check which")
    for one in _DUE_ROW.finditer(text):
        parts = _NUMERIC.fullmatch(one.group(1))
        if parts and dated and int(parts[1]) <= 12 and int(parts[3]) <= 12 and parts[1] != parts[3]:
            year = int(parts[4]) % 100 + 2000
            readings = {date(year, int(parts[1]), int(parts[3])), date(year, int(parts[3]), int(parts[1]))}
            swapped = next(iter(readings - {due}), None)
            if due in readings and swapped and (due - dated).days > 75 and 0 <= (swapped - dated).days <= 62:
                notes.append(f"{one.group(1)} could also be {_on(swapped)}: check the day")
                break
    said = next((day for day in _days(body, received) if day != due), None)
    if said and due not in _days(body, received):
        notes.append(f"The email says it is due {_on(said)}, not {_on(due)}: check which")
    return notes
