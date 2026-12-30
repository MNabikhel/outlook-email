"""A bill that is only words and is payable in parts: a deposit now and the balance later, two instalments.

``read`` gives each part its own name, sum and day, so none of them is lost in one task. It gives nothing when the words
can't be told apart safely: a part with no sum, a sum that is neither a part nor what the parts come to, or words that
say something is paid already, or is only quoted.

``whole`` is for the parts that ``read`` can't tell apart: the bill is still one, for the whole sum, and says so."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import date
from functools import lru_cache

from controller_inbox import money
from controller_inbox.extract import _MONTH, parse_due_date, reads_day_first
from controller_inbox.models import ExtractedFields
from controller_inbox.patterns import when_used

_NOT_TWO_BILLS = when_used(
    r"\breceived\b|\breceipt\b|(?<!\bbe )\bpaid\b|\bsettled\b|\btaken\b|\bdirect debit\b|\bdebited\b|\bcollected\b(?=[^.\n]{0,40}\b(?:direct debit|from your)\b)|\b(?:we|have|has)\s+(?:been\s+|now\s+)?collected\b|\bthank(?:s| you) for (?:your |the )?(?:payment|deposit)\b|\brefund\w*|\bstatement\b|"
    r"\bon your account\b|\baccount balance\b|\bquot(?:e|es|ed|ation)\b|\bestimate\b|\bproposal\b|\bon acceptance\b|"
    r"\bif you (?:accept|wish|would like|want|go ahead|proceed)\b|\b(?:less|minus)\b[^.\n]{0,20}\b(?:deposit|payment)\b|\bto (?:accept|go ahead)\b|\bcredit note\b|\b(?:has|have) cleared\b|\boverdue\b|\bcancel\w*|\bmonthly\b",
    re.I,
)
_SUM = when_used(r"[$\u20ac\u00a3]\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d\d)?(?![\dkm]|[.,]\d)", re.I)
_PERCENT = when_used(r"(?<![\d.])(\d{1,2})\s?%", re.I)
_TOTAL = when_used(r"\b(?:total\w*|order value|price|comes to|confirmed (?:at|for))\b[^\u00a3$\u20ac.\n]{0,20}" + _SUM.pattern, re.I)
_CLAUSES = when_used(
    r"(?<=[.!?:;])\s+|\n+|(?:,\s+|(?<!\s)\s+|(?<=\n)\s{1,200})(?:and|then|with)\s+(?=(?:(?:the|a)\s+)?(?:balance|remain|second|final|rest\b|\d{1,2}\s?%|[$\u20ac\u00a3]))",
    re.I,
)
# "Due now, balance $4,500 on January 29" is two parts; "your deposit is in, balance ..." and "balance forward" are not.
_AT_BALANCE = when_used(r",\s+(?=(?:(?:the|a)\s+)?balance\b(?!\s+(?:forward|brought|carried)))", re.I)
_ASKS_FIRST = when_used(r"\b(?:due|payable|pay|now)\b", re.I)
_FIRST = when_used(r"\b(deposit|(?:first|1st)\s+(?:instal?lment|payment|half))\b", re.I)
_LATER = when_used(r"\b(balance|remainder|remaining|the rest|(?:second|2nd|final)\s+(?:instal?lment|payment|half))\b", re.I)
_NOW = when_used(r"\b(?:now|up\s?front|with (?:the )?order)\b", re.I)
# A part to be paid at once, however late the other parts are.
_DUE_NOW = when_used(r"\b(?:due|payable|pay)\b[^.\n]{0,30}?\b(?:now|immediately|at once)\b|\bnow\s+(?:due|payable)\b", re.I)
# ... said of a sum or a part, and not denied: not "nothing is due now", nor "you can pay online now".
_A_PART = when_used(r"[$\u20ac\u00a3]\s?\d|\b(?:first|1st|deposit|half)\b", re.I)
_NONE_NOW = when_used(r"\b(?:no|not|nothing)\b|n't\b", re.I)
_AFTERWARDS = when_used(r"\b(?:on|before|after|upon) (?:delivery|completion|installation|collection)\b", re.I)
# A third part and on, or money kept back for later: more than the two named here, so which is owed when can't be told.
_MORE = when_used(r"\b(?:third|3rd|fourth|4th|fifth|5th|sixth|6th)\s+(?:instal?lment|payment)\b|\b(?:another|further)\s+[$\u20ac\u00a3]|\bretention\b|\bretainage\b", re.I)
_PAY_WORD = when_used(r"\b(?:due|payable|pay|payments?\s+(?:is\s+)?in)\b", re.I)
_THEN = when_used(r"\bthen\b", re.I)
_DATE = r"(?:\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"\.?(?:\s+\d{4})?|" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)"
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_DAY = when_used(r"\b(?:by|on|due|before|no later than)\s+(?:the\s+)?(?:" + _WEEKDAY + r",?\s+(?=\d))?(" + _DATE + r"|(?:(?:this|next)\s+)?" + _WEEKDAY + r"|tomorrow|today)\b", re.I)


# "In three instalments", "4 equal stages": how many parts there are said to be, and what each is when that is said.
_COUNTS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
_HOW_MANY = r"(" + "|".join(_COUNTS) + r"|[2-9]|1[0-2])\s+(?:equal\s+|monthly\s+|stage\s+)?"
# "3 parts" alone may be goods: "in 3 parts" is money.
_COUNT = when_used(r"\b(?:in\s+" + _HOW_MANY + r"parts|" + _HOW_MANY + r"(?:instal?lments|stages|payments))\b(?:\s+of\s+" + _SUM.pattern + r")?", re.I)
_ORDINAL = when_used(r"\b(first|1st|second|2nd|third|3rd|fourth|4th|fifth|5th|sixth|6th|final)\s+(?:instal?lment|payment|stage)\b", re.I)
_SHARE_OF = when_used(r"\d\s?%\s+of\s+(?:the\s+)?" + _SUM.pattern, re.I)
_EITHER = when_used(r"\bor\b[^.\n]{0,40}\bin full\b|\bin full,?\s+or\s+(?:in|by)\b", re.I)

# The words ask for what is left, or for one instalment of several: that is what is owed, not the whole.
_ALREADY = when_used(r"\b(?:already|deducted|cleared)\b|\bfurther to your (?:deposit|payment)\b", re.I)
_A_LATER_ONE = when_used(
    r"\b(?:second|2nd|third|3rd|fourth|4th|final|last|next)\s+(?:of\s+(?:the\s+|your\s+)?\w+\s+)?(?:instal?lment|payment|stage)\b|\b(?:second|2nd|third|3rd|fourth|4th)\s+of\s+(?:two|three|four|five|six|\d)\b",
    re.I,
)
_ITS_START = when_used(r"\b(?:first|1st|deposit)\b", re.I)
_DUE_SUM = when_used(r"\b(?:amount|balance)\s+(?:now\s+)?due\b[^\u00a3$\u20ac.\n]{0,15}" + _SUM.pattern, re.I)

UNCLEAR = "Payable in parts that aren't clear: check what is owed and when"
SEVERAL = "Payable in {n} parts, more after the first day: this is the whole sum, check the email for each"
MORE_THAN_THIS = "Payable in parts, and there is more than is shown here: check the email for the rest"


def _cents(found) -> int:
    return round(float(found[1].replace(",", "") + (found[2] or "")) * 100)


def _named(label: str) -> str:
    words = " ".join(label.lower().split()).replace("installment", "instalment").replace("1st", "first").replace("2nd", "second").replace("half", "payment")
    return "balance" if words in ("balance", "remainder", "remaining", "the rest") else words


def _sums_in(clause: str) -> tuple[list[int], list[int]]:
    """The sums said before any total in a clause, and those from the first total on."""
    found = list(_SUM.finditer(clause))
    if not _TOTAL.search(clause):  # asked once: a long line can hold thousands of sums
        return [_cents(one) for one in found], []
    first = next((n for n, one in enumerate(found) if _TOTAL.search(clause[: one.end()])), len(found))
    return [_cents(one) for one in found[:first]], [_cents(one) for one in found[first:]]


def _clauses(text: str) -> list[str]:
    out = []
    for clause in _CLAUSES.split(text):
        cut = _AT_BALANCE.split(clause, maxsplit=1)
        out += cut if len(cut) == 2 and _ASKS_FIRST.search(cut[0]) else [clause]
    return out


def _part_due_now(text: str) -> bool:
    pieces = [piece for clause in _clauses(text) for piece in re.split(r",\s", clause)]
    return any(_DUE_NOW.search(piece) and _A_PART.search(piece) and not _NONE_NOW.search(piece) and not _DAY.search(piece) for piece in pieces)


def read(text: str, received: date) -> list[tuple[str, float, str]]:
    """The parts a bill is payable in, as (what it is called, its sum, the day it is due or ""); [] unless there are two
    or more that are told apart for certain."""
    return list(_read(money.with_commas(text), received))


# One bill asks this twice, once by itself and once for ``whole``.
@lru_cache(maxsize=8)
def _read(text: str, received: date) -> list[tuple[str, float, str]]:
    if _NOT_TWO_BILLS.search(text) or _MORE.search(text) or len({found[0][0] for found in _SUM.finditer(text)}) > 1:
        return []
    day_first = reads_day_first(text, received)
    totals = {_cents((None, found[1], found[2])) for found in _TOTAL.finditer(text)}
    parts, others = [], []
    for clause in _clauses(text[:6000]):
        first, later = _FIRST.search(clause), _LATER.search(clause)
        percents = _PERCENT.findall(clause)
        sums, after_total = _sums_in(clause)
        others += after_total
        if not (first or later) and (len(percents) == 1 or (len(sums) == 1 and _PAY_WORD.search(text) and (_NOW.search(clause) or _AFTERWARDS.search(clause)))):
            label = "first payment" if _NOW.search(clause) else "second payment" if _AFTERWARDS.search(clause) else ""
        else:
            label = _named((first or later)[1]) if bool(first) != bool(later) else ""
        if not label or not (sums or percents):
            if first and later and (sums or percents):
                return []
            # A sum with a day of its own is more money to pay, whatever it comes to.
            if sums and ((_DAY.search(clause) and _PAY_WORD.search(clause)) or _AFTERWARDS.search(clause) or _THEN.search(clause)):
                return []
            others += sums
            continue
        if len(sums) > 1 or len(percents) > 1:
            return []
        days = set()
        for found in _DAY.finditer(clause):
            days.add(parse_due_date(found[1], as_of=received, day_first=day_first))
        parts.append((label, sums[0] if sums else None, int(percents[0]) if percents else None, days.pop() if len(days) == 1 else None))
    labels = [part[0] for part in parts]
    if not 2 <= len(parts) <= 4 or len(set(labels)) < len(labels) or len(totals) > 1:
        return []
    total = next(iter(totals), None)
    shares = [percent for _label, _sum, percent, _day in parts]
    if all(shares) and sum(shares) != 100:
        return []
    out = []
    for label, cents, percent, day in parts:
        if percent and total:
            share = round(total * percent / 100)
            if cents not in (None, share):
                return []
            cents = share
        if not cents:
            return []
        out.append((label, cents, day or ""))
    come_to = sum(cents for _label, cents, _day in out)
    # A total that isn't what the parts come to, or a sum beside them (carriage, say): which is owed can't be told.
    if (total and come_to != total) or any(other != come_to for other in others):
        return []
    return [(label, cents / 100, day) for label, cents, day in out]


def marked(fields: ExtractedFields, amount: float) -> ExtractedFields:
    """The fields with a sum that was added up here in the currency of the others, when they all have the same."""
    marks = {fields.currencies.get(f"{one:.2f}", "") for one in fields.amounts}
    if f"{amount:.2f}" in fields.currencies or len(marks) != 1 or not (mark := marks.pop()):
        return fields
    return replace(fields, currencies={**fields.currencies, f"{amount:.2f}": mark})


def whole(text: str, received: date) -> tuple[float | None, str, str] | None:
    """For a bill payable in parts: the whole sum (None when it can't be told), the first day a part is due (or ""), and
    what to say of it ("" when ``read`` tells the parts apart). None when the words ask for no payment in parts, or are
    ones that are no new bill (paid, a receipt, a statement, a quote)."""
    text = money.with_commas(text)
    if parts := read(text, received):
        days = [day for _name, _sum, day in parts if day]
        return round(sum(sum_ for _name, sum_, _day in parts), 2), min(days, default=""), ""
    said = re.sub(r"(?i)\bmonthly(?=\s+(?:instal?lments|payments|stages)\b)", "", text[:6000])
    every = [_cents(found) for found in _SUM.finditer(said)]
    if not every or not _PAY_WORD.search(said) or _NOT_TWO_BILLS.search(said) or _EITHER.search(said) or _ALREADY.search(said) or (_A_LATER_ONE.search(said) and not _ITS_START.search(said)):
        return None
    counted = _COUNT.search(said)
    count = (_COUNTS.get((counted[1] or counted[2]).lower()) or int(counted[1] or counted[2])) if counted else len({_named(found[0].split()[0]) for found in _ORDINAL.finditer(said)})
    with_sum = [clause for clause in _clauses(said) if _SUM.search(clause)]
    now_and_later = any(_NOW.search(clause) and not _AFTERWARDS.search(clause) for clause in with_sum) and any(_AFTERWARDS.search(clause) and not _NOW.search(clause) for clause in with_sum)
    if not (count > 1 or (_FIRST.search(said) and _LATER.search(said)) or now_and_later):
        return None
    totals = [_cents((None, found[1], found[2])) for pattern in (_TOTAL, _SHARE_OF) for found in pattern.finditer(said)]
    labelled: dict[str, int] = {}
    extra, shares = [], []
    for clause in _clauses(said):
        sums = _sums_in(clause)[0]
        if len(sums) != 1:
            continue
        label = _ORDINAL.search(clause) or _FIRST.search(clause) or _LATER.search(clause)
        percents = _PERCENT.findall(clause)
        if label or _NOW.search(clause) or (_AFTERWARDS.search(clause) and not _THEN.search(clause)):
            labelled[_named(label[0]) if label else clause] = sums[0]
            if len(percents) == 1 and int(percents[0]):
                shares.append(round(sums[0] * 100 / int(percents[0])))
        elif _THEN.search(clause) or _MORE.search(clause) or (_DAY.search(clause) and _PAY_WORD.search(clause)):
            if _THEN.search(clause) or _MORE.search(clause) or sums[0] not in labelled.values():
                extra.append(sums[0])
    come_to = sum(labelled.values()) + sum(extra)
    if counted and counted[3]:
        come_to = count * _cents((None, counted[3], counted[4]))
    elif count > 2 and len(every) == count:
        come_to = sum(every)
    elif count > 1 and len(every) == 1:
        come_to = every[0]
    if len({found[0][0] for found in _SUM.finditer(said)}) > 1:
        amount = None  # two currencies
    elif totals:
        amount = max(*totals, come_to, 0)
    else:
        amount = max([come_to, *shares]) or None
    if amount and any(_cents((None, found[1], found[2])) < amount for found in _DUE_SUM.finditer(said)):
        return None  # it says itself what is due
    day_first = reads_day_first(said, received)
    days = [day for found in _DAY.finditer(said) if (day := parse_due_date(found[1], as_of=received, day_first=day_first))]
    # "A payment is due now": the day it was asked for is the first, not the day of the part after it.
    if _part_due_now(said):
        days.append(received.isoformat())
    if not totals and count > 1 and amount is not None and max(every) > amount:
        # "$2,700 in three payments, the first of $900 is due": what is owed now is left as it was read.
        return None, "", MORE_THAN_THIS
    return None if amount is None else amount / 100, min(days, default=""), SEVERAL.format(n=count) if count > 2 else UNCLEAR
