"""What a bill says you may take off for paying early ("2% 10, net 30", "pay by Dec 26 and take $84 off"), and by
when. A day is given only where the bill prints one, or prints the date its days count from; a figure worked out from a
percentage is "up to", as tax or freight may not count. Two offers that differ are not guessed between."""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal

from controller_inbox import invoices
from controller_inbox.extract import parse_due_date, reads_day_first
from controller_inbox.patterns import when_used

# No more than this much of what is owed is believed to come off for paying early.
_MOST_OFF = Decimal("0.10")
_PCT = r"(?<![\d.,])(?P<pct>\d(?:[.,]\d{1,2})?|10)\s?(?:%|percent\b)"
_MONTHS = r"(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]{0,6}\.?"
# "December 26", "12/26/2026", "26th December 2026", with its weekday or without.
_DAY = (
    r"(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?P<day>\d{1,2}(?:st|nd|rd|th)\s+" + _MONTHS + r"(?:,?\s+\d{4})?|"
    + invoices._A_DAY_SAID + r")"
)
_SUM = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d{1,3}(?:\.\d{3})+,\d\d|\d+,\d\d|\d+(?:\.\d\d)?)(?![\d%]|[.,]\d)"
_SIGN = r"(?:(?:CA|AU|US|C|A)\$|[$€£]|\b(?:USD|EUR|GBP|CAD|AUD)\b)\s?"
_SIGN_AFTER = r"\s?(?:€|£|(?:EUR|USD|GBP|CAD|AUD)\b)"


def _sum_of(name: str) -> str:
    """A figure with its currency before it or after it, in the groups ``name`` and ``name_2``."""
    return r"(?:" + _SIGN + r"(?P<" + name + r">" + _SUM + r")|(?<![\d.,])(?P<" + name + r"_2>" + _SUM + r")" + _SIGN_AFTER + r")"


_OFF_WORDS = r"(?:discount|off|save|saves|saving|less|deduct)"

# "2% 10, net 30", "2/10 n/30": the form of the terms themselves.
_TERMS = when_used(
    r"(?<![\d.,/])(?P<pct>\d(?:[.,]\d{1,2})?)\s?(?:(?P<sign>%)\s?[-–/]?\s?|/)(?P<days>\d{1,2})\s*(?:days?\s*)?[,;]?\s*"
    r"(?P<net>net(?![a-z])|n\s?/)\s?/?\s?\d{1,3}(?![\d%])", re.I)
# Another step beside the one read: "3/10 2/15 net 30".
_STEP = when_used(r"(?<![\d/.,])\d(?:\.\d)?\s?%?\s?/\s?\d{1,2}(?![\d/])")
# What the days count from, when it isn't the invoice's date.
_OTHER_START = when_used(
    r"\bROG\b|\bEOM\b|\bdays?\s+counted\b|\b(?:from|after|of)\b[^.;]{0,25}\b(?:receipt\s+of\s+(?:the\s+)?goods|deliver\w*|ship\w*|end\s+of|month[\s-]end)", re.I)
# "2% 10th prox", "2% 10th of the following month": a day of the month after the invoice's.
_PROX = when_used(_PCT + r"\s?/?\s?(?P<nth>\d{1,2})(?:st|nd|rd|th)\s+" + invoices._NEXT_MONTH, re.I)
# "2% 10 EOM": which month's end it counts from isn't the same everywhere, so no day is given.
_EOM = when_used(_PCT + r"\s?/?\s?\d{1,2}(?:\s*days?)?\s*(?:EOM\b|(?:from\s+)?(?:the\s+)?end\s+of\s+(?:the\s+)?month)", re.I)
# "2% discount if paid within 10 days", "within ten (10) days".
_IN_DAYS = when_used(
    r"\bwithin\s+(?:[a-z-]+\s*\()?(?P<days>\d{1,2})\)?\s+(?:calendar\s+)?days?\b"
    r"(?P<from>\s+(?:of|from|after)\s+(?:the\s+)?(?P<what>[a-z ]{0,20}))?", re.I)
# "... if paid by December 26", "pay on or before 12/26", "expires 12/26".
_BY = when_used(r"\b(?P<word>on\s+or\s+before|by|before|until|through|no\s+later\s+than|expires?(?:\s+on)?|expiring(?:\s+on)?)\s+(?:the\s+)?" + _DAY, re.I)
_DISCOUNT_DATE = when_used(r"\bdisc(?:ount|\.)\s*(?:date|deadline|due\s+date)\b[\s:|]{0,6}" + _DAY, re.I)
_DISCOUNT_SUM = when_used(r"\bdisc(?:ount|\.)(?:\s*(?:amount|amt\.?|available|offered))\b[\s:|]{0,6}" + _sum_of("money"), re.I)
_SAID_OFF = when_used(
    r"(?:\btake\b|\bsave\b|\bdeduct\b|\bsubtract\b|\bdiscount\s+of\b|\bdiscount\s*[:\-–]|\bless\b)[^.;\n$€£0-9]{0,20}?" + _sum_of("money")
    + r"|" + _sum_of("named") + r"\s+(?:early[- ]?pay(?:ment)?\s+)?discount\b", re.I)
_PAY_THIS = when_used(
    r"\b(?:pay|remit|amount\s+(?:due|payable))\s+(?:only\s+)?" + _sum_of("early") + r"(?=[^.;\n]{0,30}\b(?:if\s+(?:paid|received)|by|before)\b)", re.I)
_PAY_IF = when_used(r"\bamount\s+(?:due\s+)?if\s+paid\s+(?:on\s+or\s+before|by|before)\s+[^:|\n]{3,30}[:|]\s*" + _sum_of("early"), re.I)
_PAYS = when_used(r"\b(?:pay\w*|paid|remit\w*|settle\w*|received)\b", re.I)
_OFF = when_used(r"\b" + _OFF_WORDS + r"\b", re.I)
# A sentence of its own saying when the offer above ends: "Offer expires 12/20", "This discount is valid until Dec 20".
_ENDS = when_used(
    r"^(?:(?:this|the|our)\s+)?(?:early[- ]pay(?:ment)?\s+)?(?:discount(?:\s+offer)?|offer)\s+"
    r"(?:expires(?:\s+on)?|(?:is\s+)?(?:valid|good)\s+(?:until|through))\s+(?:the\s+)?" + _DAY, re.I)
# What has a percentage, a day and "pay" in it and is no offer to you.
_NOT_AN_OFFER = when_used(
    r"\b(?:late\b|interest|finance\s+charge|penalt\w*|surcharge|per\s+(?:month|annum|year)|retain\w*|sales\s+tax|vat\b|"
    r"fees?\b|plan\b|quot(?:e|ation)\b|estimate\b|deposit\b|credit\b(?!\s+card)|remaining\s+balance|markup|margin|"
    r"next\s+(?:order|purchase|visit)|regist\w*|early\s+bird|membership|subscri\w*|coupon|promo\w*|"
    r"no\s+(?:(?:cash|early[- ]?pay(?:ment)?)\s+)?discount|no\s+longer|previously|used\s+to|may\s+not|"
    r"(?:does|do|will)\s+not\s+apply|(?:doesn|don|won)['’]t\s+apply|not\s+applicable|discount\s+(?:is\s+)?not|"
    r"not\s+(?:\w+\s+)?(?:allowed|available|offered|earned|eligible)|wasn['’]t|unearned|discontinu\w*|former\w*|previous|you\s+took|we\s+(?:took|deducted)|"
    r"(?:was|were|been|already|you|we)\s+(?:\w+\s+)?(?:taken|deducted|applied)|expired|lapsed|missed|lost|ended)\b", re.I)
# An offer has a percentage, terms written with a bar, or a sum with its currency: looked for first, as most of a bill's
# lines have none and the patterns above take far longer. And the words one of which ``_SAID_OFF`` has.
_MAY_BE_AN_OFFER = when_used(r"[%/$€£]|percent|USD|EUR|GBP|CAD|AUD", re.I)
_SAID_OFF_WORD = when_used(r"take|save|deduct|subtract|discount|less", re.I)
# A discount that is already off what the bill comes to: "Less 2% discount -$40.00", "Discount ($40.00)".
_ALREADY_OFF = when_used(
    r"^(?>.*?\bdiscount\b).*(?:(?<![\w.])-\s?[$€£]\s?\d|\(\s?[$€£]\s?\d[\d,.]*\s?\))|^\s*less\b(?>.*?\bdiscount\b).*[$€£]\s?\d[\d,.]*\s*$", re.I | re.M)


@dataclass(frozen=True)
class Offer:
    """One early-payment offer, as far as a bill says it."""

    pct: float | None
    day: date | None
    # Whether the day is one the bill prints, rather than counted from a date.
    printed: bool
    saving: float | None
    # A figure worked out from the percentage: less may come off.
    up_to: bool
    # How the day was come to, or why there is none.
    how: str
    # The bill's own words.
    quote: str


@dataclass(frozen=True)
class _Found:
    quote: str
    pct: Decimal | None = None
    printed: date | None = None
    counted: date | None = None
    how: str = ""
    off: Decimal | None = None
    pay: Decimal | None = None
    # Steps of which only one could be read: nothing is said of the bill.
    steps: bool = False


def _money(raw: str) -> Decimal:
    if re.search(r",\d\d$", raw):  # 1.234,50
        return Decimal(raw.replace(".", "").replace(",", "."))
    return Decimal(raw.replace(",", ""))


def _figure(match: re.Match[str], *names: str) -> Decimal | None:
    for name in names:
        for group in (name, f"{name}_2"):
            if group in match.re.groupindex and match[group]:
                return _money(match[group])
    return None


def _percent(raw: str) -> Decimal:
    return Decimal(raw.replace(",", "."))


# A PDF and a mail program break a long sentence over two lines: the first stops at a word or a mark that can't end one, at
# a month with its day still to come, or the second goes on in small letters.
_GOES_ON = when_used(r"(?:\b(?:by|before|until|through|if|paid|applies|of|on|within|than|the|a|and|not)|,)\s*$", re.I)
_MONTH_LAST = when_used(r"\b" + _MONTHS + r"\s*$", re.I)


def _lines(text: str) -> list[str]:
    """The text's lines, with a sentence broken over several put back on one. A table's rows stay as they are."""
    found: list[str] = []
    for line in text.split("\n"):
        line = line.strip()
        before = found[-1] if found else ""
        if line and before and "|" not in before + line and len(before) < 1000 and before[-1] not in ".!?:;" and (
            line[0].islower() or _GOES_ON.search(before) or (line[0].isdigit() and _MONTH_LAST.search(before))
        ):
            found[-1] = f"{before} {line}"
        else:
            found.append(line)
    return found


def _clauses(text: str) -> list[str]:
    """The text a sentence or a line at a time, with its spaces made single. A full stop inside "Dec." or "1.5" doesn't
    end one."""
    found = []
    for line in _lines(text):
        for part in re.split(r"(?<=[^.\s][a-z0-9%)])[.!?](?=\s+[A-Z(])|;(?!\s*(?:net\b|n\s?/))", line):
            if part := " ".join(part.split()).rstrip("."):
                found.append(part)
    return found


def _counted_from(dated: date | None, days: int) -> tuple[date | None, str]:
    if dated is None:
        return None, "no last day: the invoice's own date couldn't be read"
    return dated + timedelta(days=days), f"{days} days from {dated:%b} {dated.day}, the date on the invoice"


def _in_clause(clause: str, received: date, dated: date | None, day_first: bool) -> _Found | None:
    if not _MAY_BE_AN_OFFER.search(clause) or _NOT_AN_OFFER.search(clause):
        return None

    def day_of(raw: str) -> date | None:
        read = parse_due_date(raw, as_of=received, day_first=day_first)
        found = date.fromisoformat(read) if read else None
        return found if found and -31 <= (found - received).days <= 92 else None

    pct = counted = printed = off = pay = None
    how = ""
    if match := _PROX.search(clause):
        pct = _percent(match["pct"])
        nth = int(match["nth"])
        if dated is not None and 1 <= nth <= 31:
            year, month = dated.year + dated.month // 12, dated.month % 12 + 1
            counted = date(year, month, min(nth, calendar.monthrange(year, month)[1]))
            how = f"day {nth} of the month after the invoice's date, {dated:%b} {dated.day}"
        else:
            how = "no last day: the invoice's own date couldn't be read"
    elif match := _EOM.search(clause):
        pct, how = _percent(match["pct"]), "no last day: they count from the end of a month, so check the bill"
    elif match := _TERMS.search(clause):
        # "Page 1/10 net 30" is no terms: a bare 2/10 stands first, or is called terms, or is written n/30.
        if match["sign"] or "/" in match["net"] or not clause[: match.start()].strip() or re.search(r"(?i)\bterms?\b", clause):
            pct = _percent(match["pct"])
            if _STEP.search(f"{clause[: match.start()]} {clause[match.end() :]}"):
                return _Found(clause, steps=True)
            if _OTHER_START.search(clause):
                how = "no last day: the days count from something other than the invoice's date, so check the bill"
            else:
                counted, how = _counted_from(dated, int(match["days"]))
    said_pct = re.search(_PCT, clause, re.I)
    if said_pct and pct is None and _OFF.search(clause) and _PAYS.search(clause):
        pct = _percent(said_pct["pct"])
    if _SAID_OFF_WORD.search(clause) and (match := _SAID_OFF.search(clause)):
        off = _figure(match, "money", "named")
    if match := _PAY_IF.search(clause) or _PAY_THIS.search(clause):
        pay = _figure(match, "early")
    if counted is None and not how and (pct is not None or off is not None) and _PAYS.search(clause) and (within := _IN_DAYS.search(clause)):
        days, what = int(within["days"]), (within["what"] or "").strip().lower()
        if _OTHER_START.search(clause):
            how = "no last day: the days count from something other than the invoice's date, so check the bill"
        elif re.match(r"(?:receipt|receiving)", what):
            counted, how = received + timedelta(days=days), f"{days} days from {received:%b} {received.day}, the day it came"
        elif what and not re.match(r"(?:(?:the\s+)?(?:invoice|billing|date))", what):
            how = f"no last day: they count the {days} days from {what}"
        else:
            counted, how = _counted_from(dated, days)
    if (pct is not None or off is not None or pay is not None) and (_PAYS.search(clause) or (pct is not None and re.search(r"(?i)\bdiscount\b", clause))):
        if match := _BY.search(clause):
            if printed := day_of(re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", match["day"])):
                # "before December 27": the last day is the one before.
                if match["word"].lower() == "before":
                    printed -= timedelta(days=1)
    if pct is None and off is None and pay is None:
        return None
    if pct is None and printed is None and counted is None:
        return None
    if pct is not None and printed is None and counted is None and not how:
        return None
    return _Found(clause, pct, printed, counted, how, off, pay)


def _labelled(text: str, received: date, day_first: bool) -> list[_Found]:
    """"Discount date: 12/30" and "Discount amount: $24.00", each on a line of its own or in a table."""
    found = []
    for match in _DISCOUNT_DATE.finditer(text):
        if read := parse_due_date(match["day"], as_of=received, day_first=day_first):
            found.append(_Found(" ".join(match.group(0).split()), printed=date.fromisoformat(read)))
    for match in _DISCOUNT_SUM.finditer(text):
        found.append(_Found(" ".join(match.group(0).split()), off=_figure(match, "money")))
    return found


# One of these is in any text with an offer. Most bills have none, and are read no further.
WORDS = ("discount", "%", "percent", "deduct", "subtract", "save", " off", "if paid", "disc.", "/5", "/7", "/10", "/15")


def mentions(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in WORDS)


def could_offer(text: str, received: date) -> bool:
    """Whether ``read`` could find an offer in ``text``, or in anything longer that has these lines: far cheaper than
    working out the bills. Says yes when in doubt: both orders of day and month are tried, and no day or total is asked."""
    if not mentions(text):
        return False
    clauses = _clauses(text)
    for day_first in (False, True):
        if any(_in_clause(clause, received, received, day_first) for clause in clauses):
            return True
        if any(one.off is not None for one in _labelled(text, received, day_first)):
            return True
    return False


def read(text: str, *, received: date, dated: date | None, total: float | None) -> Offer | None:
    """The early-payment offer a bill's words make, or None: none, or two that differ. ``dated``: the invoice's own date
    where it prints one; ``total``: what it comes to."""
    if not mentions(text) or _ALREADY_OFF.search(text):
        return None
    day_first = reads_day_first(text, received)
    found = [one for clause in _clauses(text) if (one := _in_clause(clause, received, dated, day_first))]
    labelled = _labelled(text, received, day_first)
    if any(one.off is not None for one in labelled) or any(one.pct is not None for one in found):
        found += labelled
    if not found or any(one.steps for one in found):
        return None

    def one_of(values: list) -> tuple[bool, object]:
        different = list(dict.fromkeys(value for value in values if value is not None))
        return len(different) <= 1, different[0] if different else None

    agreed, values = True, {}
    for name in ("pct", "printed", "off", "pay"):
        same, values[name] = one_of([getattr(one, name) for one in found])
        agreed = agreed and same
    printed, pct, off, pay = values["printed"], values["pct"], values["off"], values["pay"]
    # "3% 10, 2% 20, net 30": two steps, of which only one may have been read.
    if pct is not None and len({_percent(match["pct"]) for one in found for match in re.finditer(_PCT, one.quote, re.I)} - {pct}) > 0:
        agreed = False
    same, counted = one_of([one.counted for one in found])
    if not agreed or (printed is None and not same):
        return None
    owed = Decimal(str(total)) if total else None
    saving, up_to = off, False
    if saving is None and pay is not None and owed is not None:
        saving = owed - pay
    if saving is None and pct is not None and owed is not None:
        saving, up_to = (owed * pct / 100).quantize(Decimal("0.01"), ROUND_DOWN), True
    if saving is not None and (saving <= 0 or (owed is not None and saving > owed * _MOST_OFF)):
        return None
    if pct is not None and not 0 < pct <= 10:
        return None
    last = printed or counted
    ends = [date.fromisoformat(said) for clause in _clauses(text) if (match := _ENDS.search(clause)) and (said := parse_due_date(match["day"], as_of=received, day_first=day_first))]
    if ends and (last is None or min(ends) < last) and -31 <= (min(ends) - received).days <= 92:
        printed = min(ends)
    how = "the last day is the one the bill prints" if printed else next((one.how for one in found if one.how), "no last day is printed")
    quote = next((one.quote for one in found if one.pct is not None), found[0].quote)
    return Offer(
        pct=float(pct) if pct is not None else None, day=printed or counted, printed=printed is not None,
        saving=float(saving) if saving is not None else None, up_to=up_to, how=how, quote=quote[:200],
    )
