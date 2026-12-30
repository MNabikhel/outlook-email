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


# "Total $3 200 due", "Balance: $12 500": thousands apart by a space, after a word that names one sum, and only where the
# sentence goes on or ends there: at a line's end it may be two columns of a table ("Total $450 300"). Never with cents ("Total: $24 960.00" may be 24 hours and 960.00), nor before a word that may be counted
# ("$3 200 pcs"): those are left as they are.
_NAMED_SPACED = when_used(
    r"(?i)(?<![\w-])((?:total|balance|amount|you owe(?: us| me)?)(?: due| owed| payable)?(?: is| of)?[ \t]{0,3}:?[ \t]{0,3}\$[ \u00a0]?)"
    r"([1-9]\d{0,2}(?:[ \u00a0\u202f]\d{3}){1,3})(?=[ \t]{0,3}(?:[.,;!](?!\d)|(?:is )?(?:due|owed|payable|by|USD|CAD)\b))"
)


def with_commas(text: str) -> str:
    """The text with a sum's apostrophes or spaces written as commas, where it is one sum for certain: "12'480.00" is
    12,480.00, not 480.00, and "Total $3 200 due" is 3,200, not 3."""
    # Each only where the sign it needs is there at all: nearly no text has the last two, and every figure is read through here.
    if "$" in text:
        text = _NAMED_SPACED.sub(lambda found: found.group(1) + re.sub(r"\s", ",", found.group(2)), text)
    if "Fr." in text:
        text = _FRANCS.sub("CHF ", text)
    if "'" in text or "\u2019" in text:
        text = _APOSTROPHES.sub(lambda figure: re.sub(r"['\u2019]", ",", figure.group(0)), text)
    return text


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
