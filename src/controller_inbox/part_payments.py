"""A bill that is only words and is payable in parts: a deposit now and the balance later, two instalments.

``read`` gives each part its own name, sum and day, so none of them is lost in one task. It gives nothing when the words
can't be told apart safely: a part with no sum, a sum that is neither a part nor what the parts come to, or words that
say something is paid already, or is only quoted."""

from __future__ import annotations

import re
from datetime import date

from controller_inbox.extract import _MONTH, parse_due_date, reads_day_first
from controller_inbox.patterns import when_used

_NOT_TWO_BILLS = when_used(
    r"\breceived\b|\breceipt\b|(?<!\bbe )\bpaid\b|\bsettled\b|\btaken\b|\bdirect debit\b|\bdebited\b|\bcollected\b|\bthank(?:s| you) for (?:your |the )?(?:payment|deposit)\b|\brefund\w*|\bstatement\b|"
    r"\bon your account\b|\baccount balance\b|\bquot(?:e|es|ed|ation)\b|\bestimate\b|\bproposal\b|\bon acceptance\b|"
    r"\bif you (?:accept|wish|would like|want|go ahead|proceed)\b|\bto (?:accept|go ahead)\b|\bcredit note\b|\boverdue\b|\bcancel\w*|\bmonthly\b",
    re.I,
)
_SUM = when_used(r"[$\u20ac\u00a3]\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d\d)?(?![\dkm]|[.,]\d)", re.I)
_PERCENT = when_used(r"(?<![\d.])(\d{1,2})\s?%", re.I)
_TOTAL = when_used(r"\b(?:total\w*|order value|price|comes to|confirmed (?:at|for))\b[^\u00a3$\u20ac.\n]{0,20}" + _SUM.pattern, re.I)
_CLAUSES = when_used(
    r"(?<=[.!?:;])\s+|\n+|,?\s+(?:and|then|with)\s+(?=(?:(?:the|a)\s+)?(?:balance|remain|second|final|rest\b|\d{1,2}\s?%|[$\u20ac\u00a3]))",
    re.I,
)
_FIRST = when_used(r"\b(deposit|(?:first|1st)\s+(?:instal?lment|payment|half))\b", re.I)
_LATER = when_used(r"\b(balance|remainder|remaining|the rest|(?:second|2nd|final)\s+(?:instal?lment|payment|half))\b", re.I)
_NOW = when_used(r"\b(?:now|up\s?front|with (?:the )?order)\b", re.I)
_AFTERWARDS = when_used(r"\b(?:on|before|after|upon) (?:delivery|completion|installation|collection)\b", re.I)
# A third part and on, or money kept back for later: more than the two named here, so which is owed when can't be told.
_MORE = when_used(r"\b(?:third|3rd|fourth|4th|fifth|5th|sixth|6th)\s+(?:instal?lment|payment)\b|\b(?:another|further)\s+[$\u20ac\u00a3]|\bretention\b|\bretainage\b", re.I)
_PAY_WORD = when_used(r"\b(?:due|payable|pay)\b", re.I)
_THEN = when_used(r"\bthen\b", re.I)
_DATE = r"(?:\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"\.?(?:\s+\d{4})?|" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)"
_WEEKDAY = r"(?:mon|tues|wednes|thurs|fri|satur|sun)day"
_DAY = when_used(r"\b(?:by|on|due|before|no later than)\s+(?:the\s+)?(?:" + _WEEKDAY + r",?\s+(?=\d))?(" + _DATE + r"|(?:(?:this|next)\s+)?" + _WEEKDAY + r"|tomorrow|today)\b", re.I)


def _cents(found) -> int:
    return round(float(found[1].replace(",", "") + (found[2] or "")) * 100)


def _named(label: str) -> str:
    words = " ".join(label.lower().split()).replace("installment", "instalment").replace("1st", "first").replace("2nd", "second").replace("half", "payment")
    return "balance" if words in ("balance", "remainder", "remaining", "the rest") else words


def read(text: str, received: date) -> list[tuple[str, float, str]]:
    """The parts a bill is payable in, as (what it is called, its sum, the day it is due or ""); [] unless there are two
    or more that are told apart for certain."""
    if _NOT_TWO_BILLS.search(text) or _MORE.search(text) or len({found[0][0] for found in _SUM.finditer(text)}) > 1:
        return []
    day_first = reads_day_first(text, received)
    totals = {_cents((None, found[1], found[2])) for found in _TOTAL.finditer(text)}
    parts, others = [], []
    for clause in _CLAUSES.split(text[:6000]):
        first, later = _FIRST.search(clause), _LATER.search(clause)
        percents = _PERCENT.findall(clause)
        sums = [_cents(found) for found in _SUM.finditer(clause) if not _TOTAL.search(clause[: found.end()])]
        others += [_cents(found) for found in _SUM.finditer(clause) if _TOTAL.search(clause[: found.end()])]
        if len(percents) == 1 and not (first or later):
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
