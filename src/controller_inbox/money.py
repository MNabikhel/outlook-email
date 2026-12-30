"""Amounts of money: reading one as printed, and writing one for the page and messages.

An amount is read the way an invoice or a statement prints it: US style (1,234.56) or European (1.234,56), with
its currency mark ($, €, £, or a code such as USD), and a credit written any of the usual ways: a minus in front
or behind ("450.00-"), brackets ("(450.00)"), or "CR" after it. "DR" after an amount says it's a debit, which is
what an amount is anyway.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from controller_inbox.patterns import when_used

# The other currencies an amount can name by its code. Codes that are also words on an invoice (PEN, ALL, TOP) are left out.
MORE_CODES = (
    "HKD|SGD|JPY|CNY|RMB|INR|DKK|SEK|NOK|ISK|PLN|CZK|HUF|RON|BGN|UAH|RUB|TRY|ZAR|NGN|KES|GHS|EGP|BRL|ARS|CLP|COP|UYU|DOP|GTQ|CRC|JMD|TTD|BSD|"
    "KRW|TWD|THB|PHP|VND|IDR|MYR|PKR|LKR|BDT|ILS|AED|SAR|QAR|KWD|BHD|OMR|JOD|FJD|XAF|XOF"
)
# Signs that say their currency, written before the figure, and the two after it.
SIGNS_OF = {
    "HK$": "HKD", "SG$": "SGD", "S$": "SGD", "NT$": "TWD", "R$": "BRL", "JP¥": "JPY", "CN¥": "CNY", "₹": "INR", "₩": "KRW", "₪": "ILS",
    "₺": "TRY", "₱": "PHP", "₫": "VND", "฿": "THB", "₦": "NGN", "₽": "RUB", "zł": "PLN", "Kč": "CZK", "円": "JPY",
}
# Marks that several currencies share: an amount keeps the mark as its currency unless the mail says which it is.
VAGUE = {"¥": {"JPY", "CNY"}, "kr": {"DKK", "SEK", "NOK", "ISK"}, "Rs": {"INR", "PKR", "LKR"}}
_CURRENCY = (
    r"(?:(?:US|CA?|MX|AU?|NZ|HK|SG?|NT|R)\$|(?:JP|CN)?¥|[$€£￥₹₩₪₺₱₫฿₦₽円]|(?-i:kr|zł|Kč|Rs\.?)|USD|EUR(?:OS?)?|GBP|CAD|CDN|MXN|AUD|NZD|CHF|"
    r"(?:" + MORE_CODES + r"))"
)
# A minus: the hyphen, or the minus sign a spreadsheet or a PDF prints (U+2212).
_MINUS = "-\N{MINUS SIGN}"
_SIGNS = r"\-\u2212"
# What may stand round the figure: brackets, signs, a currency mark; then "CR" or "DR".
_SHAPE = when_used(
    r"(?i)^\s*(?P<lead>(?:[(+" + _SIGNS + r"\s]|" + _CURRENCY + r")*?)"
    r"(?P<figure>[.,]?\d(?:[\d.,]*\d)?)"
    r"(?P<tail>(?:[)" + _SIGNS + r"\s]|" + _CURRENCY + r")*?)"
    r"(?:(?P<side>CR|DR)\.?)?\s*$"
)
# A figure with its thousands mark (group 1) and, after it, the other mark for the decimals: 1,234.56 or 1.234,56.
# A figure with one mark and three figures after it ("1,234", "1.234") is in thousands.
_GROUPED = when_used(r"\d{1,3}(?:([.,])\d{3})+(?:(?!\1)[.,](\d+))?")
# India groups by lakhs: the last three figures, then twos ("1,20,000.00").
_LAKHS = when_used(r"\d{1,2}(?:,\d{2}){1,6},\d{3}(?:\.\d+)?")
# Never a lakh figure beside these: "$10,12,100" is a list.
_NO_LAKHS = when_used(r"[$€£]|USD|EUR|GBP")
_PLAIN = when_used(r"\d*(?:[.,](\d+))?")
# Currencies printed with a decimal point: there "3.459" is three and a bit, not three thousand.
_POINT_CURRENCY = when_used(r"(?i)(?<!R)\$|USD|CAD|CDN|MXN|AUD|NZD|CHF|£|GBP|HKD|SGD|CNY|JPY|INR|¥")
# Thousands apart by a space, as in France and the Nordics: "3 480,00". Only with its cents, so "2 500 pcs" isn't one.
_SPACED = when_used(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?=,\d{2}(?!\d))")
# Thousands apart by an apostrophe, as in Switzerland: "12'480.00", "CHF 12'480", "12'480.-". Only with its cents or its
# currency (or "$", "€" or "£" before it), so feet and inches are none.
_APOSTROPHES = when_used(
    r"(?<![\w.,'\u2019])\d{1,3}(?:['\u2019]\d{3})+(?=\.(?:\d{2}(?!\d)|[-\u2013\u2014])|\s?CHF\b)|(?:(?<=CHF)|(?<=CHF[ \u00a0])|(?<=Fr\.\s)|(?<=[$€£])|(?<=[$€£][ \u00a0]))\d{1,3}(?:['\u2019]\d{3})+(?![\d'\u2019])"
)


# "Fr. 12'480.00", "SFr. 3'500.-": francs by their old short name. Only before thousands with an apostrophe or a dash
# for the cents, as "Fr. 25.12." is a Friday.
_FRANCS = when_used(r"(?<![\w.])S?Fr\.[ \t\u00a0]{0,3}(?=\d{1,3}(?:(?:['\u2019]\d{3})+\.(?:\d\d(?!\d)|[-\u2013\u2014])|\.[-\u2013\u2014]))")


# "$3 200", "CHF 4 500.00": a currency mark and thousands apart by a space. Only where the figure ends there: at the line's
# end, a mark of punctuation, its cents, or a word that goes on about the money. Before any other word ("$3 200 pcs",
# "$450 101 Elm Street") the second number counts something else, and the text is left as it is.
_SPACE_APART = when_used(
    r"(?<![A-Za-z])(?P<mark>" + _CURRENCY + r")(?P<gap>[ \u00a0]?)(?P<figure>[1-9]\d{0,2}(?:,\d{3}){0,3}(?:[ \u00a0\u2009\u202f]\d{3}){1,4})"
    # With its cents the figure is one sum, unless another sum follows ("$3 200.00 $600.00" is a price, a count and a total).
    r"(?:(?P<cents>[.,]\d\d)(?!\d|[.,]\d|[ \t]{0,3}(?:[$\u20ac\u00a3]|\d))|(?!\d|[.,]\d)"
    r"(?=[ \t]{0,3}(?:$|\n|\r|[.,;:!?()\]|*\u2013\u2014]|-(?!\d)|(?i:USD|CHF|EUR|GBP|CAD|due|by|is|was|are|on|for|and|or|to|from|per|before|within|upon|in\s+full|"
    r"payable|please|pls|now|today|total|net|owed|owing|outstanding|remains|has|will|if|when|thank|thanks|asap|soon|plus|incl\w*|with|no\s+later)\b)))",
    re.MULTILINE,
)
# What names the figure after it as a sum of money. "Flyers $3 200" may be 200 at $3.
_NAMED_A_SUM = when_used(
    r"(?i)(?:=|\b(?:total(?:\s+for\s+\w{1,15})?|amount|balance|due|owed?|owes|owing|owe\s+(?:us|me)|pay|send|remit|payment|fee|cost|bill|invoice|sum|rent|premium|deposit|for|is|of|comes\s+to))"
    r"(?:[ \t]{0,3}\([^()\n]{1,12}\))?\s{0,3}[:=|\-\u2013]?\s{0,3}$"
)
# What names a figure that has its cents and a space in it: "Total $3 200.00". Not "for" or "is" by itself, as in "2 visits
# for $75 150.00", where 75 is the price and 150.00 the total.
_NAMED_DIRECTLY = when_used(
    r"(?i)(?:=|\b(?:total(?:\s+for\s+\w{1,15})?|amount|balance|due|owed?|owes|owing|owe\s+(?:us|me)|pay|send|remit|payment|fee|cost|bill|invoice|sum|rent|premium|deposit|comes\s+to))"
    r"(?:[ \t]{1,3}(?:is|of|due|now|us|me)\b){0,2}(?:[ \t]{0,3}\([^()\n]{1,12}\))?\s{0,3}[:=|\-\u2013]?\s{0,3}$"
)
# After a figure nothing names: "$12 500.00 is due" is one sum or nothing that can be told.
_SAID_OWED = when_used(r"(?i)[ \t]{0,3}(?:(?:is|are|now|still)[ \t]{1,3}){0,2}(?:due|owed|owing|outstanding|payable)\b")
# "$1, 200.00", a space beside the thousands mark; "$5k", "$2 million": read as printed, each gives only its first figures.
_CUT_SHORT = when_used(
    r"(?<![A-Za-z])(?:" + _CURRENCY + r")[ \u00a0]?\d{1,3}(?:(?:, \d{3}\.\d\d| ,\d{3}(?:\.\d\d)?)(?!\d)|(?:\.\d{1,2})?(?:(?:[kKmM]|bn|mn)\b|[ \t]?(?i:thousand|million|billion)\b))"
)
# "Amount due: 1 250.00", "Total: 12 500.00", "You owe 4 500.00 CHF": no mark before the figure, but words that say it is one
# sum. "Total 3 200.00" with no colon may be a count of 3 and a total of 200.00, and is left as it is.
_NAMED_SPACED = when_used(
    r"(?i)(?P<name>\b(?:(?:(?:amount|balance|total)[ \t]+(?:due|payable)|you[ \t]+owe(?:[ \t]+(?:us|me))?)[ \t]{0,3}:?|(?:total|balance)[ \t]{0,3}:)[ \t]{0,3}(?:R[ \u00a0]?)?)"
    r"(?P<figure>[1-9]\d{0,2}(?:[ \u00a0\u202f]\d{3}){1,4}\.\d\d)(?!\d|[.,]\d)"
)
# "Total: 8 680.00" with no currency: 8,680.00, or 8 of something and a total of 680.00.
_BARE_TOTAL = when_used(r"(?i)total[ \t]{0,3}:[ \t]{0,3}")
_CURRENCY_NEXT = when_used(r"(?i)[ \t\u00a0]?" + _CURRENCY)
UNREAD = "[sum not clear]"  # stands where a figure can't be read whole, so that no part of it is taken for the sum


def _spaced_sum(found: re.Match[str]) -> str:
    """A figure with spaces in it, written with commas; or ``UNREAD`` where nothing says it is one sum."""
    mark, figure, cents = found.group("mark"), found.group("figure"), found.group("cents") or ""
    if cents.startswith(",") and not mark.endswith("$"):
        return found.group(0)  # "€3 480,00" is read as it stands
    before = found.string[max(0, found.start() - 60) : found.start()]
    if "," in figure:  # "$1,200 000"
        return UNREAD
    # A figure that is all there is, as in a table's cell, is one sum.
    alone = not (found.string[: found.start()].strip(" \t(+-\u2212") or found.string[found.end() :].strip(" \t)-\u2212"))
    if not cents:
        if not _NAMED_A_SUM.search(before):
            return UNREAD
    elif not (alone or _NAMED_DIRECTLY.search(before)):
        # "Cleaning visit $75 150.00" is a rate and a total, and stays as written. "$3 200.00" may well be one sum, so its
        # "3" is not to be taken for it.
        if len(re.split(r"\s", figure)[0]) == 1 or _SAID_OWED.match(found.string, found.end()):
            return UNREAD
        return found.group(0)
    apart = " " if found.string[found.end() : found.end() + 1].isalpha() else ""  # "$3 200USD"
    return mark + found.group("gap") + re.sub(r"\s", ",", figure) + cents.replace(",", ".") + apart


def _named_sum(found: re.Match[str]) -> str:
    """A figure with spaces and no currency mark before it, after words that name it, written with commas."""
    name, figure = found.group("name"), found.group("figure")
    if _BARE_TOTAL.fullmatch(name) and len(re.split(r"\s", figure)[0]) == 1 and not _CURRENCY_NEXT.match(found.string, found.end()):
        return name + UNREAD  # nor is the 680.00 to be taken for it
    return name + re.sub(r"\s", ",", figure)


def with_commas(text: str) -> str:
    """The text with each sum's thousands written with commas, so that it is read whole: "12'480.00" is 12,480.00, not
    480.00, and "Total $3 200" is 3,200, not 3. A sum that can't be read whole for certain is taken out."""
    text = _APOSTROPHES.sub(lambda figure: re.sub(r"['\u2019]", ",", figure.group(0)), _FRANCS.sub("CHF ", text))
    text = _NAMED_SPACED.sub(_named_sum, text)
    return _CUT_SHORT.sub(UNREAD, _SPACE_APART.sub(_spaced_sum, text))


def parse_amount(text: str | None, *, decimal: str | None = None) -> Decimal | None:
    """The amount ``text`` prints, signed (a credit is negative), or None when it isn't one amount.

    ``decimal`` is the decimal mark when the caller knows it ("." for figures read as US style): the other mark
    then only groups the figures, wherever it stands ("1,23,456" is 123456), and "1.234" is one and a bit."""
    text = _SPACED.sub(lambda spaced: re.sub(r"\s", "", spaced.group(0)), with_commas(text or ""))
    shape = _SHAPE.match(text.strip())  # its \s* would try each way of sharing out a long run of spaces
    if not shape:
        return None
    lead, figure, tail = shape.group("lead"), shape.group("figure"), shape.group("tail")
    if decimal is not None:
        grouping = "," if decimal == "." else "."
        figure = figure.replace(grouping, "")
        if figure.count(decimal) > 1:
            return None
        figure = figure.replace(decimal, ".")
    elif _LAKHS.fullmatch(figure) and not _NO_LAKHS.search(lead + tail):
        figure = figure.replace(",", "")
    elif (grouped := _GROUPED.fullmatch(figure)) and not _decimals_only(figure, grouped, lead + tail):
        figure = figure.replace(grouped.group(1), "").replace(",", ".")
    elif _PLAIN.fullmatch(figure):
        figure = figure.replace(",", ".")
    else:
        return None
    try:
        amount = Decimal(figure)
    except InvalidOperation:
        return None
    credit = any(mark in lead + tail for mark in _MINUS)
    credit = credit or ("(" in lead and ")" in tail) or (shape.group("side") or "").upper() == "CR"
    return -amount if credit else amount


def _decimals_only(figure: str, grouped: re.Match, marks: str) -> bool:
    """Whether a figure that could be in thousands ("1.234", "0,125") is a decimal fraction: one that starts with 0
    (no figure is grouped after a lone 0), or one point and three figures in a currency printed with a point."""
    if grouped.group(2) is not None or figure.count(grouped.group(1)) > 1:
        return False
    return figure.startswith("0") or (grouped.group(1) == "." and bool(_POINT_CURRENCY.search(marks)))


# How an amount in a currency other than US dollars is written: "€1,200.00", "CA$1,200.00".
SYMBOLS = {
    "EUR": "€", "GBP": "£", "CAD": "CA$", "MXN": "MX$", "AUD": "A$", "NZD": "NZ$", "CHF": "CHF ", "HKD": "HK$", "SGD": "S$", "BRL": "R$",
    "¥": "¥", "kr": "kr ", "Rs": "Rs ", **{code: f"{code} " for code in MORE_CODES.split("|") if code not in ("HKD", "SGD", "BRL", "RMB")},
}


def symbol_for(currency: str) -> str:
    """The mark of a currency by its code; "$" for dollars, and where the mail didn't say."""
    return "$" if currency in ("", "USD") else SYMBOLS.get(currency, f"{currency} ")


# Money with no smaller part in use: yen, won, dong, Chilean pesos, Icelandic kronur. "¥" may be yuan, so a figure with
# cents keeps them.
_NO_CENTS = {"¥", "JPY ", "KRW ", "VND ", "CLP ", "ISK "}


def fmt_money(value: float | Decimal | int | None, *, symbol: str = "$") -> str:
    """An amount as the page and messages show it: "$4,210.00", a credit "-$450.00"; nothing for no amount."""
    if value is None:
        return ""
    places = 0 if symbol in _NO_CENTS and value == int(value) else 2
    return f"-{symbol}{-value:,.{places}f}" if value < 0 else f"{symbol}{value:,.{places}f}"
