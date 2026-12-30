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
    "KRW|TWD|THB|PHP|VND|IDR|MYR|PKR|LKR|BDT|ILS|AED|SAR|QAR|KWD|BHD|OMR|JOD|TND|LYD|IQD|FJD|XAF|XOF"
)
# Those of them counted in thousandths, and so printed with three decimals: "KWD 10.125" is ten dinars and a bit.
THREE_DECIMALS = ("KWD", "BHD", "OMR", "JOD", "TND", "LYD", "IQD")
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
    r"(?P<figure>[.,]?\d(?:[\d.,\u2396]*\d)?)"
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


# The decimal mark of an amount with three decimals, once ``with_thousandths`` has read it: a sign no mail prints, so that
# "10.125" is never taken for ten thousand further on.
POINT = "\N{DECIMAL SEPARATOR KEY SYMBOL}"
_COUNTED = "|".join(THREE_DECIMALS)
_NAMES_ONE = when_used(r"(?<![A-Za-z])(?:" + _COUNTED + r")(?![A-Za-z])|(?i:\b(?:dinars?|omani\s+rials?)\b)")
_IN_FULL = when_used(r"(?i)\b(kuwaiti|bahraini|jordanian|tunisian|libyan|iraqi|omani)\s+(?:dinars?|rials?)\b")
_CODE_OF = {"kuwaiti": "KWD", "bahraini": "BHD", "omani": "OMR", "jordanian": "JOD", "tunisian": "TND", "libyan": "LYD", "iraqi": "IQD"}
# "1,250.500", "1.250,500", "1 250,500", "1250.500"; "2 125.500" is a count and a sum beside it. One comma and three figures ("10,125") may be thousands, and is left so.
_THOUSANDTHS = (
    r"(?<![\w.,/$€£-])(?P<whole>[0-9]{1,3}(?:,[0-9]{3}){1,4}(?=\.)|[0-9]{1,3}(?:\.[0-9]{3}){1,4}(?=,)|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,4}(?=,)|"
    r"[0-9]{4,12}(?=[.,])|[0-9]{1,3}(?=\.))[.,](?P<part>[0-9]{3})(?![\w/-]|[.,][0-9]|\s?%)"
)
_AFTER_ITS_CODE = when_used(
    r"(?P<code>(?<![A-Za-z])(?:" + _COUNTED + r")\)?[ \t\u00a0]{0,3}[:|=]?[ \t\u00a0]{0,3}[(\-\u2212]?[ \t]?)" + _THOUSANDTHS.removeprefix(r"(?<![\w.,/$€£-])")
)
# "EUR 1.234 KWD 500.000": there the code goes with the figure after it.
_BEFORE_ITS_CODE = when_used(_THOUSANDTHS.replace(r"(?![\w/-]", r"(?![\d/-]") + r"(?=\)?[ \t\u00a0]{0,3}\(?(?:" + _COUNTED + r")(?![A-Za-z]|[ \t\u00a0]{0,3}[0-9]))")
_ANY_THOUSANDTHS = when_used(_THOUSANDTHS)
# The code says what the sums are in: beside a figure, in brackets over a column, or in a sentence of its own.
_SAYS_CURRENCY = when_used(
    r"(?<![A-Za-z])(?:" + _COUNTED + r")\)?[\s:|=(-]{0,4}[0-9]|[0-9]\)?\s{0,3}\(?(?:" + _COUNTED + r")(?![A-Za-z])|\((?:" + _COUNTED + r")\)|(?i:\b(?:in|currency)\b)[\s:|-]{1,4}(?:" + _COUNTED + r")(?![A-Za-z])"
)
_ANOTHER_CURRENCY = when_used(
    r"[$€£¥￥₹₩₪₺₱₫฿₦₽円]|(?<![A-Za-z])(?:USD|EUR|GBP|CAD|CDN|MXN|AUD|NZD|CHF|" + "|".join(code for code in MORE_CODES.split("|") if code not in THREE_DECIMALS) + r")(?![A-Za-z])"
)


def with_thousandths(text: str) -> str:
    """The text with the sums that have three decimals written with ``POINT``, where their currency is one counted in
    thousandths: beside its code, and everywhere in a text that names no other currency."""
    if not _NAMES_ONE.search(text):
        return text
    text = _IN_FULL.sub(lambda named: _CODE_OF[named.group(1).lower()], text)

    def written(sum_: re.Match[str]) -> str:
        return f"{sum_.groupdict().get('code') or ''}{re.sub('[^0-9]', '', sum_.group('whole'))}{POINT}{sum_.group('part')}"

    text = _BEFORE_ITS_CODE.sub(written, _AFTER_ITS_CODE.sub(written, text))
    return _ANY_THOUSANDTHS.sub(written, text) if _SAYS_CURRENCY.search(text) and not _ANOTHER_CURRENCY.search(text) else text


_WRITTEN = when_used(r"(?:(?:" + _COUNTED + r")[ \t\u00a0]?)?([0-9]{1,15})" + POINT + r"([0-9]{2})[0-9](?:[ \t\u00a0]?(?:" + _COUNTED + r")(?![A-Za-z]))?")


def to_the_cent(text: str) -> str:
    """The text with its sums in thousandths cut to two decimals and without their code ("Balance due: 0.00"), for what
    only looks at whether a sum is nothing, or money taken off."""
    text = with_thousandths(text)
    return _WRITTEN.sub(lambda sum_: f"{int(sum_.group(1)):,}.{sum_.group(2)}", text) if POINT in text else text


def with_commas(text: str) -> str:
    """The text with a sum's apostrophes or spaces written as commas, where it is one sum for certain: "12'480.00" is
    12,480.00, not 480.00, and "Total $3 200 due" is 3,200, not 3. Sums in thousandths are written as such too."""
    text = with_thousandths(text)
    text = _NAMED_SPACED.sub(lambda found: found.group(1) + re.sub(r"\s", ",", found.group(2)), text)
    return _APOSTROPHES.sub(lambda figure: re.sub(r"['\u2019]", ",", figure.group(0)), _FRANCS.sub("CHF ", text))


def parse_amount(text: str | None, *, decimal: str | None = None) -> Decimal | None:
    """The amount ``text`` prints, signed (a credit is negative), or None when it isn't one amount.

    ``decimal`` is the decimal mark when the caller knows it ("." for figures read as US style): the other mark
    then only groups the figures, wherever it stands ("1,23,456" is 123456), and "1.234" is one and a bit."""
    text = _SPACED.sub(lambda spaced: re.sub(r"\s", "", spaced.group(0)), with_commas(text or ""))
    shape = _SHAPE.match(text.strip())  # its \s* would try each way of sharing out a long run of spaces
    if not shape:
        return None
    lead, figure, tail = shape.group("lead"), shape.group("figure"), shape.group("tail")
    if POINT in figure:
        figure = figure.replace(",", "").replace(POINT, ".")
    elif decimal is not None:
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
_IN_THOUSANDTHS = {f"{code} " for code in THREE_DECIMALS}


def fmt_money(value: float | Decimal | int | None, *, symbol: str = "$") -> str:
    """An amount as the page and messages show it: "$4,210.00", a credit "-$450.00"; nothing for no amount."""
    if value is None:
        return ""
    places = 0 if symbol in _NO_CENTS and value == int(value) else 3 if symbol in _IN_THOUSANDTHS else 2
    return f"-{symbol}{-value:,.{places}f}" if value < 0 else f"{symbol}{value:,.{places}f}"


def in_figures(value: float | Decimal, currency: str = "") -> str:
    """An amount as a spreadsheet takes it, with no mark: "4210.00", and "10.125" in a currency counted in thousandths."""
    return f"{value:.{3 if currency in THREE_DECIMALS else 2}f}"
