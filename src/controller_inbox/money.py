"""Amounts of money: reading one as printed, and writing one for the page and messages.

An amount is read the way an invoice or a statement prints it: US style (1,234.56) or European (1.234,56), with
its currency mark ($, €, £, or a code such as USD), and a credit written any of the usual ways: a minus in front
or behind ("450.00-"), brackets ("(450.00)"), or "CR" after it. "DR" after an amount says it's a debit, which is
what an amount is anyway.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation

from controller_inbox.patterns import plain_letters, when_used

# The other currencies an amount can name by its code. Codes that are also words on an invoice (PEN, ALL, TOP) are left out.
MORE_CODES = (
    "HKD|SGD|JPY|CNY|RMB|INR|DKK|SEK|NOK|ISK|PLN|CZK|HUF|RON|BGN|UAH|RUB|TRY|ZAR|NGN|KES|GHS|EGP|BRL|ARS|CLP|COP|UYU|DOP|GTQ|CRC|JMD|TTD|BSD|"
    "KRW|TWD|THB|PHP|VND|IDR|MYR|PKR|LKR|BDT|ILS|AED|SAR|QAR|KWD|BHD|OMR|JOD|TND|LYD|IQD|FJD|XAF|XOF"
)
# Those of them counted in thousandths, and so printed with three decimals: "KWD 10.125" is ten dinars and a bit. An
# Iraqi dinar is too, but its bills are in whole dinars: "IQD 250.000" is two hundred fifty thousand.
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

# "Amount due: USD 1 250.00": with its cents too, where what stands before it is one sum's name or asks for one, or where a
# currency other than "$" stands between a total's name and the figure. Not before another sum: those are a table's columns.
# "$1, 250.00" is the same with a comma. A bare "Total: 24 960.00" may be 24 hours: see ``cut_sums``.
_ITS_MARK = r"(?:(?:" + _CURRENCY + r"|(?-i:RM?))[ \t\u00a0]{0,2})"
_ONE_SUMS_NAME = (
    r"(?:(?:amount|total|balance|sum|payment)[ \t]{1,3}(?:(?:now|still|amount)[ \t]{1,3})?(?:due|owed|owing|payable|outstanding|to[ \t]pay)(?:[ \t]{1,3}(?:is|now|of))?|you[ \t](?:still[ \t])?owe(?:[ \t](?:us|me))?|"
    r"(?:please|kindly)[ \t](?:pay|remit|send)(?:[ \t](?:us|me))?|(?:payment|balance|amount|sum)[ \t]of|(?:amount|balance|invoice[ \t]total|total[ \t]amount|net[ \t]due)[ \t]{0,3}(?=[:|])|"
    r"(?:total|balance|amount|invoice|bill)[ \t](?:(?:now[ \t])?is(?:[ \t]now)?|comes[ \t]to)|"
    r"(?:total|balance|amount)[ \t](?:\([A-Z]{3}\)|(?:" + _CURRENCY + r")[ \t]{0,3}(?=:)))"
)
_NAME_ENDS = r"(?:[ \t]{0,3}\([A-Z]{3}\))?[ \t]{0,20}[:|]?[ \t]{0,20}"
_GROUPS_OF_ONE = r"[1-9]\d{0,2}(?:(?:[ \u00a0\u202f]\d{3}){1,3}|,[ \u00a0]\d{3})\.\d\d"
_ENDS_THERE = r"(?!\d|[.,]\d|\s?%|[ \t|]{1,20}" + _ITS_MARK + r"?\d[\d, ]{0,14}\.\d\d)"
_NAMED_WITH_CENTS = when_used(
    r"(?i)(?<![\w-])(" + _ONE_SUMS_NAME + _NAME_ENDS + _ITS_MARK + r"?|"
    r"(?:(?:grand|invoice)[ \t])?total(?:[ \t]amount)?[ \t]{0,20}[:|]?[ \t]{0,20}(?!(?:US)?\$)" + _ITS_MARK + r"|"
    r"\b(?:invoice|bill)(?:[ \t][\w/-]{1,24})?[ \t](?:is[ \t])?for[ \t]" + _ITS_MARK + r")"
    r"(" + _GROUPS_OF_ONE + r")" + _ENDS_THERE
)
# The name alone on its line, and the sum alone under it, as a page's cells come.
_NAMED_OVER_IT = when_used(
    r"(?im)^([ \t]{0,20}(?:amount|total|balance)[ \t]{1,3}(?:due|owed|owing|payable|outstanding)[ \t]{0,3}:?[ \t]{0,3}\n[ \t]{0,20}" + _ITS_MARK + r"?)(" + _GROUPS_OF_ONE + r")(?=[ \t]{0,20}$)"
)
# "Balance due USD 1 250": with no cents, beside its currency, where a name that is one sum's stands before it.
_NAMED_WHOLE = when_used(
    r"(?i)(?<![\w-])((?:amount|total|balance)[ \t]{1,3}(?:due|owed|owing|payable|outstanding)[ \t]{0,3}:?[ \t]{0,3}" + _ITS_MARK + r")"
    r"([1-9]\d{0,2}(?:[ \u00a0\u202f]\d{3}){1,3})(?=[ \t]{0,20}(?:$|\n))"
)
_A_SPACED_FIGURE = when_used(r"\d,?[ \u00a0\u202f]\d{3}(?!\d)")
# Lines that end in a count and a sum: "Total due 5 300.00" under "Item  Qty  Amount" is five of them and 300.00.
_COUNT_THEN_SUM = when_used(r"(?im)\b(?:qty|quantity|hours|hrs|units|pcs|pieces|cases|days|nights|items)\b[ \t|]{1,20}(?:line[ \t])?(?:amount|total|sum|cost|price)\b(?:[ \t]?\([A-Z$]{1,3}\))?[ \t|]{0,20}$")
# The same after a total's bare name, where it may be a count and a sum ("Total: 24 960.00").
_CUT = when_used(
    r"(?i)(?<![\w-])(?:(?:(?:grand|invoice)[ \t])?total|amount|balance|net)(?:[ \t](?:amount|due|owed|payable))?[ \t]{0,20}[:|]?[ \t]{0,20}" + _ITS_MARK + r"?"
    r"(?P<first>[1-9]\d{0,2})(?P<rest>(?:,?[ \u00a0\u202f]\d{3}){1,3}\.\d\d)(?!\d|[.,]\d)"
)
# And with no cents, where one sum's sign stands before it: "$1" is no part to show for "Total: $1 250".
_CUT_WHOLE = when_used(
    r"(?im)(?<![\w-])(?:total|amount|balance)(?:[ \t](?:amount|due|owed|payable))?[ \t]{0,3}:[ \t]{0,20}" + _ITS_MARK + r"(?P<first>[1-9]\d{0,2})(?P<rest>(?:[ \u00a0\u202f]\d{3}){1,3})(?=[ \t]{0,20}$)"
)
# The tax is no total: "Tax: 250.00 / Total: 1 250.00".
_TAX_LINE = when_used(r"(?im)^[^\n]{0,40}\b(?:tax|vat|gst|hst)\b[^\n]*$")


# The decimal mark of an amount with three decimals, once ``with_thousandths`` has read it: a sign no mail prints, so that
# "10.125" is never taken for ten thousand further on.
POINT = "\N{DECIMAL SEPARATOR KEY SYMBOL}"
_COUNTED = "|".join(THREE_DECIMALS)
_NAMES_ONE = when_used(r"(?<![A-Za-z])(?:" + _COUNTED + r")(?![A-Za-z])|(?i:\b(?:dinars?|omani\s+rials?)\b)")
_IN_FULL = when_used(r"(?i)\b(kuwaiti|bahraini|jordanian|tunisian|libyan|iraqi|omani)\s+(?:dinars?|rials?)\b")
DINARS = ("KWD", "BHD", "JOD", "TND", "LYD", "IQD")  # what "dinars" with no country may be
_CODE_OF = {"kuwaiti": "KWD", "bahraini": "BHD", "omani": "OMR", "jordanian": "JOD", "tunisian": "TND", "libyan": "LYD", "iraqi": "IQD"}
# "1,250.500", "1.250,500", "1 250,500", "1250.500", and those with one mark that may stand for thousands ("250.000", "10,125",
# "1.250.000"), which ``_as_meant`` tells apart. "2 125.500" is a count and a sum beside it.
_NOT_JOINED = r"(?<![\w.,/$€£-])"
_NOT_GOING_ON = r"(?![\w/-]|[.,][0-9]|\s?%)"
_THOUSANDTHS = (
    r"(?P<sum>[0-9]{1,3}(?:,[0-9]{3}){1,4}\.[0-9]{3}|[0-9]{1,3}(?:\.[0-9]{3}){1,4},[0-9]{3}|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,4},[0-9]{3}|"
    r"[0-9]{4,12}[.,][0-9]{3}|[0-9]{1,3}(?:\.[0-9]{3}){1,5}|[0-9]{1,3}(?:,[0-9]{3}){1,5})" + _NOT_GOING_ON
)
_ITS_CODE = r"(?P<code>(?<![A-Za-z])(?P<name>" + _COUNTED + r")\)?[ \t\u00a0]{0,3}[:|=]?[ \t\u00a0]{0,3}[(\-\u2212]?[ \t]?)"
_AFTER_ITS_CODE = when_used(_ITS_CODE + _THOUSANDTHS)
# "EUR 1.234 KWD 500.000": there the code goes with the figure after it.
_THEN_ITS_CODE = r"(?=\)?[ \t\u00a0]{0,3}\(?(?P<name>" + _COUNTED + r")(?![A-Za-z]|[ \t\u00a0]{0,3}[0-9]))"
_BEFORE_ITS_CODE = when_used(_NOT_JOINED + _THOUSANDTHS.replace(r"(?![\w/-]", r"(?![\d/-]") + _THEN_ITS_CODE)
_ANY_THOUSANDTHS = when_used(_NOT_JOINED + _THOUSANDTHS)
# Iraqi bills print no smaller part, so "250 000 IQD" is one sum there; in the others it may be a count and a price.
_IQD_SPACED = when_used(
    r"(?<![\w.,/$€£-])(?P<before>IQD[ \t\u00a0]{0,3}:?[ \t\u00a0]{0,3})?(?P<sum>[1-9][0-9]{0,2}(?:[ \u00a0\u202f][0-9]{3}){1,4})(?![\w/-]|[ .,][0-9]|\s?%)(?(before)|(?=[ \t\u00a0]{0,3}IQD(?![A-Za-z])))"
)
# A sum with two decimals beside its code says which mark stands before the decimals: "TND 85,50".
_CENTS_SAY = when_used(
    r"(?<![A-Za-z])(?:" + _COUNTED + r")[ \t\u00a0]{0,3}[:|=]?[ \t\u00a0]{0,3}[0-9][0-9.,]{0,18}?([.,])[0-9]{2}(?![0-9]|[.,][0-9])|"
    r"(?<![\w.,/-])[0-9]{1,12}(?:[.,][0-9]{3}){0,4}([.,])[0-9]{2}(?=[ \t\u00a0]{0,3}(?:" + _COUNTED + r")(?![A-Za-z]))"
)
# Where "250.000" and "250,000" are each written both for two hundred fifty and for two hundred fifty thousand.
_EITHER_WAY = ("TND", "LYD")
# The code says what the sums are in: beside a figure, in brackets over a column, or in a sentence of its own.
_SAYS_CURRENCY = when_used(
    r"(?<![A-Za-z])(?:" + _COUNTED + r")\)?[\s:|=(-]{0,4}[0-9]|[0-9]\)?\s{0,3}\(?(?:" + _COUNTED + r")(?![A-Za-z])|\((?:" + _COUNTED + r")\)|(?i:\b(?:in|currency)\b)[\s:|-]{1,4}(?:" + _COUNTED + r")(?![A-Za-z])"
)
_ANOTHER_CURRENCY = when_used(
    r"[$€£¥￥₹₩₪₺₱₫฿₦₽円]|(?<![A-Za-z])(?:USD|EUR|GBP|CAD|CDN|MXN|AUD|NZD|CHF|" + "|".join(code for code in MORE_CODES.split("|") if code not in THREE_DECIMALS) + r")(?![A-Za-z])"
)


def _marks_say(text: str) -> tuple[set[str], set[str]]:
    """The marks that stand before the decimals somewhere in the text for certain, and those that stand between thousands:
    "1.250,500" says both, "1.250.000" and "85,50" one of them. Beside another currency, only what stands by its code."""
    found = [*_AFTER_ITS_CODE.finditer(text), *_BEFORE_ITS_CODE.finditer(text)]
    if not _ANOTHER_CURRENCY.search(text):
        found += _ANY_THOUSANDTHS.finditer(text)
    decimal, thousands = {one.group(1) or one.group(2) for one in _CENTS_SAY.finditer(text)}, set()
    for figure in (one.group("sum") for one in found):
        marks, first = re.findall(r"[.,]", figure), re.split(r"[.,]", figure)[0]
        if len(marks) > 1:
            thousands.add(marks[0])
        if len(set(marks)) > 1 or len(first) > 3 or first == "0":
            decimal.add(marks[-1])
    return decimal, thousands


def _is_decimal(figure: str, code: str, says: tuple[set[str], set[str]]) -> bool | None:
    """Whether the last three figures of "250.000" are its decimals: as the other sums of the mail are written. None when
    they don't say."""
    marks, first = re.findall(r"[.,]", figure), re.split(r"[.,]", figure)[0]
    if len(set(marks)) > 1 or len(first) > 3 or first == "0":
        return True
    if len(marks) > 1 or code == "IQD":  # fils are hardly ever used in Iraq, and no bill there is for 250 dinars
        return False
    decimal, thousands = says
    mark, other = marks[0], "," if marks[0] == "." else "."
    if (mark in decimal) != (mark in thousands):
        return mark in decimal
    if mark not in decimal and (other in decimal) != (other in thousands):
        return other in thousands
    return None


def _may_name_one(text: str) -> bool:
    """Whether a text has a piece of what ``_NAMES_ONE`` finds: every text is read through here, nearly none names such a
    currency, and the pattern is tried at each of its letters. "nar" and "oman" are the parts of "dinar" and "Omani rial"
    that a small letter is told by in every alphabet ("D\u0130NAR")."""
    if any(code in text for code in THREE_DECIMALS):
        return True
    small = text.lower()
    return "nar" in small or "oman" in small


def with_thousandths(text: str) -> str:
    """The text with the sums that have three decimals written with ``POINT``, where their currency is one counted in
    thousandths: beside its code, and everywhere in a text that names no other currency. Where the mail's other sums don't
    say what the mark of "250.000" stands for, it is 250 dinars, and "250,000" thousands; an Iraqi one is
    thousands both ways."""
    if not _may_name_one(text) or not _NAMES_ONE.search(text):
        return text
    text = by_code(text)
    says = _marks_say(text)
    only_iraqi = "IQD" in text and not any(code in text for code in THREE_DECIMALS if code != "IQD")

    def written(sum_: re.Match[str]) -> str:
        parts, figure = sum_.groupdict(), sum_.group("sum")
        code = parts.get("name") or ("IQD" if only_iraqi else "")
        decimals = _is_decimal(figure, code, says)
        if decimals is None:
            decimals = "." in figure
        if not decimals and not code:
            return sum_.group(0)  # thousands, as they are read anyway
        digits = re.sub("[^0-9]", "", figure)
        return f"{parts.get('code') or ''}{digits[:-3] if decimals else digits}{POINT}{digits[-3:] if decimals else '000'}"

    text = _IQD_SPACED.sub(lambda sum_: f"{sum_.group('before') or ''}{re.sub('[^0-9]', '', sum_.group('sum'))}{POINT}000", text)
    text = _BEFORE_ITS_CODE.sub(written, _AFTER_ITS_CODE.sub(written, text))
    return _ANY_THOUSANDTHS.sub(written, text) if _SAYS_CURRENCY.search(text) and not _ANOTHER_CURRENCY.search(text) else text


def by_code(text: str) -> str:
    """The text with "Kuwaiti dinars" and the like written as their codes."""
    return _IN_FULL.sub(lambda named: _CODE_OF[plain_letters(named.group(1))], text)


def read_the_other_way(text: str, amount: float | None, currency: str) -> Decimal | None:
    """What a Tunisian or Libyan sum would be if its mark stood for the other thing (250,000 for "250.000"), when nothing
    in the mail says which it is; else None."""
    if amount is None or currency not in _EITHER_WAY:
        return None
    text = by_code(text)
    says, whole = _marks_say(text), Decimal(str(amount))
    for sum_ in _ANY_THOUSANDTHS.finditer(text):
        figure = sum_.group("sum")
        if _is_decimal(figure, currency, says) is None:
            digits = Decimal(re.sub("[^0-9]", "", figure))
            if whole in (digits, digits / 1000):
                return digits / 1000 if whole == digits else digits
    return None


_WRITTEN = when_used(r"(?:(?:" + _COUNTED + r")[ \t\u00a0]?)?([0-9]{1,15})" + POINT + r"([0-9]{2})[0-9](?:[ \t\u00a0]?(?:" + _COUNTED + r")(?![A-Za-z]))?")


def to_the_cent(text: str) -> str:
    """The text with its sums in thousandths cut to two decimals and without their code ("Balance due: 0.00"), for what
    only looks at whether a sum is nothing, or money taken off."""
    text = with_thousandths(text)
    return _WRITTEN.sub(lambda sum_: f"{int(sum_.group(1)):,}.{sum_.group(2)}", text) if POINT in text else text


def with_commas(text: str) -> str:
    """The text with a sum's apostrophes or spaces written as commas, where it is one sum for certain: "12'480.00" is
    12,480.00, not 480.00, and "Total $3 200 due" is 3,200, not 3. Sums in thousandths are written as such too."""
    text = with_thousandths(text)  # first: "KWD 1 250,500" is one sum as it stands
    # Each only where the sign it needs is there at all: nearly no text has the last two, and every figure is read through here.
    if "$" in text:
        text = _NAMED_SPACED.sub(lambda found: found.group(1) + re.sub(r"\s", ",", found.group(2)), text)
    if _A_SPACED_FIGURE.search(text) and not _COUNT_THEN_SUM.search(text):
        for named in (_NAMED_WITH_CENTS, _NAMED_OVER_IT, _NAMED_WHOLE):
            text = named.sub(lambda found: found.group(1) + re.sub(r",?\s", ",", found.group(2)), text)
    if "Fr." in text:
        text = _FRANCS.sub("CHF ", text)
    if "'" in text or "\u2019" in text:
        text = _APOSTROPHES.sub(lambda figure: re.sub(r"['\u2019]", ",", figure.group(0)), text)
    return text


def cut_sums(text: str) -> set[float]:
    """The sums that may be only a part of one: 24.00 and 960.00 for "Total: 24 960.00", which is 24 hours and 960.00 or
    one sum of 24,960.00. ``text`` as ``with_commas`` gives it. Not a sum the text prints somewhere else too, but for its tax."""
    found = [*_CUT.finditer(text), *_CUT_WHOLE.finditer(text)] if _A_SPACED_FIGURE.search(text) else []
    parts = {part if "." in part else f"{part}.00" for one in found for part in (one.group("first"), re.split(r"\s", one.group("rest"))[-1])}
    if not parts:
        return set()
    if _COUNT_THEN_SUM.search(text):
        parts &= {f"{one.group('first')}.00" for one in found}  # the sum is one, and the count before it none
    left = _TAX_LINE.sub(" ", _CUT_WHOLE.sub(" ", _CUT.sub(" ", text)))
    elsewhere = {figure.rstrip(".,") for figure in re.findall(r"(?<![\d.,])(?<!\d[ \u00a0\u202f])\d[\d.,]*", left)}
    return {float(part) for part in parts - elsewhere}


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


# Money with no smaller part in use: yen, won, dong, Chilean pesos, Icelandic kronur, Iraqi dinars. "¥" may be yuan, so a figure with
# cents keeps them.
NO_CENTS = {"¥", "JPY ", "KRW ", "VND ", "CLP ", "ISK ", "IQD "}
IN_THOUSANDTHS = {f"{code} " for code in THREE_DECIMALS}


def sums_said(sums: Mapping[str, Decimal]) -> list[str]:
    """The sum in each currency, as the pages show them: "$4,210.00", "€980.00"."""
    return [fmt_money(sums[currency], symbol=symbol_for(currency)) for currency in sorted(sums)]


def fmt_money(value: float | Decimal | int | None, *, symbol: str = "$") -> str:
    """An amount as the page and messages show it: "$4,210.00", a credit "-$450.00"; nothing for no amount."""
    if value is None:
        return ""
    places = 0 if symbol in NO_CENTS and value == int(value) else 3 if symbol in IN_THOUSANDTHS else 2
    return f"-{symbol}{-value:,.{places}f}" if value < 0 else f"{symbol}{value:,.{places}f}"


def so_many(n: int, noun: str) -> str:
    """"1 bill", "2 bills"."""
    return f"{n} {noun}{'' if n == 1 else 's'}"


def in_figures(value: float | Decimal, currency: str = "") -> str:
    """An amount as a spreadsheet takes it, with no mark: "4210.00", and "10.125" in a currency counted in thousandths."""
    whole_dinars = currency == "IQD" and value == int(value)
    return f"{value:.{3 if currency in THREE_DECIMALS and not whole_dinars else 2}f}"
