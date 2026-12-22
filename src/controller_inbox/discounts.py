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

# No more than this much of what is owed is believed to come off for paying early.
_MOST_OFF = Decimal("0.10")
_PCT = r"(?<![\d.,])(?P<pct>\d(?:\.\d{1,2})?|10)\s?(?:%|percent\b)"
_DAY = r"(?P<day>" + invoices._A_DAY_SAID + r")"
_MONEY = r"(?:[$€£]|(?:CA|AU|US|C|A)\$)\s?(?P<money>\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d+(?:\.\d\d)?)(?![\d%])"
_OFF_WORDS = r"(?:discount|off|save|saves|saving|less|deduct)"

# "2% 10, net 30", "2/10 n/30": the form of the terms themselves.
_TERMS = re.compile(
    r"(?<![\d.,/])(?P<pct>\d(?:\.\d{1,2})?)\s?(?:%\s?/?\s?|/)(?P<days>\d{1,2})\s*(?:days?\s*)?[,;]?\s*(?:net\b|n\s?/)\s?/?\s?\d{1,3}(?![\d%])", re.I)
# "2% 10th prox", "2% 10th of the following month": a day of the month after the invoice's.
_PROX = re.compile(_PCT + r"\s?/?\s?(?P<nth>\d{1,2})(?:st|nd|rd|th)\s+" + invoices._NEXT_MONTH, re.I)
# "2% 10 EOM": which month's end it counts from isn't the same everywhere, so no day is given.
_EOM = re.compile(_PCT + r"\s?/?\s?\d{1,2}(?:\s*days?)?\s*(?:EOM\b|(?:from\s+)?(?:the\s+)?end\s+of\s+(?:the\s+)?month)", re.I)
# "2% discount if paid within 10 days".
_IN_DAYS = re.compile(r"\bwithin\s+(?P<days>\d{1,2})\s+(?:calendar\s+)?days?\b(?P<from>\s+(?:of|from|after)\s+(?:the\s+)?(?P<what>[a-z ]{0,20}))?", re.I)
# "... if paid by December 26", "pay by Dec 26 and ...", "before 12/26".
_BY = re.compile(r"\b(?P<word>by|before|until|through|no\s+later\s+than)\s+(?:the\s+)?" + _DAY, re.I)
_DISCOUNT_DATE = re.compile(r"\bdiscount\s+(?:date|deadline|due\s+date)\b[\s:|]{0,6}" + _DAY, re.I)
_DISCOUNT_SUM = re.compile(r"\bdiscount(?:\s+(?:amount|available|offered))\b[\s:|]{0,6}" + _MONEY, re.I)
_SAID_OFF = re.compile(
    r"(?:\btake\b|\bsave\b|\bdeduct\b|\bsubtract\b|\bdiscount\s+of\b|\bless\b)[^.;\n$€£]{0,20}?" + _MONEY
    + r"|" + _MONEY.replace("money", "money2") + r"\s+(?:early[- ]?pay(?:ment)?\s+)?discount\b", re.I)
_PAY_THIS = re.compile(r"\b(?:pay|remit|amount\s+(?:due|payable))\s+(?:only\s+)?" + _MONEY.replace("money", "early") + r"(?=[^.;\n]{0,30}\b(?:if\s+(?:paid|received)|by|before)\b)", re.I)
_PAYS = re.compile(r"\b(?:pay\w*|paid|remit\w*|settle\w*)\b", re.I)
_OFF = re.compile(r"\b" + _OFF_WORDS + r"\b", re.I)
# What has a percentage, a day and "pay" in it and is no offer to you.
_NOT_AN_OFFER = re.compile(
    r"\b(?:late\b|interest|finance\s+charge|penalt\w*|surcharge|per\s+(?:month|annum|year)|retain\w*|sales\s+tax|vat\b|"
    r"next\s+(?:order|purchase|visit)|regist\w*|early\s+bird|membership|subscri\w*|coupon|promo\w*|"
    r"no\s+(?:(?:cash|early[- ]?pay(?:ment)?)\s+)?discount|discount\s+(?:is\s+)?(?:not|no\s+longer)|not\s+(?:\w+\s+)?(?:allowed|available|offered|earned|eligible)|"
    r"wasn['’]t|unearned|taken|took|deducted|applied|expired|lapsed|missed|lost|ended)\b", re.I)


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


def _money(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ""))


def _clauses(text: str) -> list[str]:
    """The text a sentence or a line at a time, with its spaces made single. A full stop inside "Dec." or "1.5" doesn't
    end one."""
    found = []
    for line in text.split("\n"):
        for part in re.split(r"(?<=[^.\s][a-z0-9%)])[.!?](?=\s+[A-Z(])|;(?!\s*(?:net\b|n\s?/))", line):
            if part := " ".join(part.split()).rstrip("."):
                found.append(part)
    return found


def _counted_from(dated: date | None, days: int) -> tuple[date | None, str]:
    if dated is None:
        return None, "no last day: the invoice's own date couldn't be read"
    return dated + timedelta(days=days), f"{days} days from {dated:%b} {dated.day}, the date on the invoice"


def _in_clause(clause: str, received: date, dated: date | None, day_first: bool) -> _Found | None:
    low = clause.lower()
    if not ("%" in low or "discount" in low or "percent" in low or "/" in low or "$" in low or "€" in low or "£" in low):
        return None
    if _NOT_AN_OFFER.search(clause):
        return None

    def day_of(raw: str) -> date | None:
        read = parse_due_date(raw, as_of=received, day_first=day_first)
        found = date.fromisoformat(read) if read else None
        return found if found and -31 <= (found - received).days <= 92 else None

    pct = counted = printed = off = pay = None
    how = ""
    if match := _PROX.search(clause):
        pct = Decimal(match["pct"])
        nth = int(match["nth"])
        if dated is not None and 1 <= nth <= 31:
            year, month = dated.year + dated.month // 12, dated.month % 12 + 1
            counted = date(year, month, min(nth, calendar.monthrange(year, month)[1]))
            how = f"day {nth} of the month after the invoice's date, {dated:%b} {dated.day}"
        else:
            how = "no last day: the invoice's own date couldn't be read"
    elif match := _EOM.search(clause):
        pct, how = Decimal(match["pct"]), "no last day: they count from the end of a month, so check the bill"
    elif match := _TERMS.search(clause):
        pct = Decimal(match["pct"])
        counted, how = _counted_from(dated, int(match["days"]))
    said_pct = re.search(_PCT, clause, re.I)
    if said_pct and pct is None and _OFF.search(clause) and _PAYS.search(clause):
        pct = Decimal(said_pct["pct"])
    if pct is not None and counted is None and not how and (within := _IN_DAYS.search(clause)):
        days, what = int(within["days"]), (within["what"] or "").strip().lower()
        if re.match(r"(?:receipt|receiving)", what):
            counted, how = received + timedelta(days=days), f"{days} days from {received:%b} {received.day}, the day it came"
        elif what and not re.match(r"(?:(?:the\s+)?(?:invoice|billing|date))", what):
            how = f"no last day: they count the {days} days from {what}"
        else:
            counted, how = _counted_from(dated, days)
    if match := _SAID_OFF.search(clause):
        off = _money(match["money"] or match["money2"])
    if match := _PAY_THIS.search(clause):
        pay = _money(match["early"])
    if (pct is not None or off is not None or pay is not None) and _PAYS.search(clause):
        if match := _BY.search(clause):
            if printed := day_of(match["day"]):
                # "before December 27": the last day is the one before.
                if match["word"].lower() == "before":
                    printed -= timedelta(days=1)
    if pct is None and off is None and pay is None:
        return None
    if pct is None and printed is None:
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
        found.append(_Found(" ".join(match.group(0).split()), off=_money(match["money"])))
    return found


# One of these is in any text with an offer. Most bills have none, and are read no further.
WORDS = ("discount", "%", "percent", "deduct", "subtract", "save", " off", "if paid", "/5", "/7", "/10", "/15")


def mentions(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in WORDS)


def read(text: str, *, received: date, dated: date | None, total: float | None) -> Offer | None:
    """The early-payment offer a bill's words make, or None: none, or two that differ. ``dated``: the invoice's own date
    where it prints one; ``total``: what it comes to."""
    if not mentions(text):
        return None
    day_first = reads_day_first(text, received)
    found = [one for clause in _clauses(text) if (one := _in_clause(clause, received, dated, day_first))]
    labelled = _labelled(text, received, day_first)
    if any(one.off is not None for one in labelled) or any(one.pct is not None for one in found):
        found += labelled
    if not found:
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
    if pct is not None and len({Decimal(match["pct"]) for one in found for match in re.finditer(_PCT, one.quote, re.I)} - {pct}) > 0:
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
    how = f"the bill says by {printed:%b} {printed.day}" if printed else next((one.how for one in found if one.how), "no last day is printed")
    quote = next((one.quote for one in found if one.pct is not None), found[0].quote)
    return Offer(
        pct=float(pct) if pct is not None else None, day=printed or counted, printed=printed is not None,
        saving=float(saving) if saving is not None else None, up_to=up_to, how=how, quote=quote[:200],
    )
