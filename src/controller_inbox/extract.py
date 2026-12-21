from __future__ import annotations

import calendar
import hashlib
import io
import re
from datetime import date, datetime
from html import unescape
from typing import Iterable

from dateutil import parser as date_parser

from controller_inbox import money
from controller_inbox.classify import reads_as_credit, strip_html_comments
from controller_inbox.documents import decode_text, extract_document, without_deletions
from controller_inbox.models import ExtractedFields
from controller_inbox.ocr import image_text
from controller_inbox.totals import is_total_label, is_total_word


# A further "-0457" segment belongs to the number ("INV-2024-0457"); a segment needs a digit, so
# "12345-due" stays "12345".
_ID_TAIL = r"(?:[-_](?=[A-Z0-9]*\d)[A-Z0-9]{1,12})*"
# "Invoice Number: 12345", "PO No. 4500123", "Invoice-No. 12345", "Invoice: No. 4711", "Invoice N. 4433": the label
# word is read whole, also after a separator, and the separators are no letters, so a number's own N or O stays
# ("NW-88001", "ON-7731", "NO-7788"). "No" is the label only before a space, a dot, a colon, a "#" or a digit.
_NUMBER_WORD = r"(?:[\s#:.-]*(?:number\b|num\b|(?:nr|no)(?=[\s.:#]|\d)|n(?=\.))\.?)?"
# Numbers with a slash: "2026/1187", "INV/2026/00412". Only after a year or a word of letters: "10482/10483" is two
# invoices, and "2026/12/18" a date.
_SLASHED = r"(?:19|20)\d{2}/\d{2,8}(?![\d/])|[A-Z]{2,6}(?:/\d{2,8}){1,3}(?![\d/])"
# Figures and letters mixed, as Stripe numbers its invoices: "8F2C41-0007".
_MIXED = r"(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{6,12}-\d{4}(?![\w-])"
_INVOICE_ID = r"(?:" + _SLASHED + "|" + _MIXED + r"|(?:[A-Z]{1,6}[-_]?\d{2,12}|(?!(?:19|20)\d{2}/\d)\d{3,12})" + _ID_TAIL + ")"
INVOICE_RE = re.compile(
    r"\b(?:invoice|inv(?![-_/]?\d)\.?|bill)" + _NUMBER_WORD + r"[\s#:.-]*(" + _INVOICE_ID + r")",
    re.IGNORECASE,
)
# A credit memo's own number: "Credit memo CM-310 for invoice AF-2001", "Credit note no. 310", "CM-88.pdf".
CREDIT_RE = re.compile(
    r"\bcredit\s+(?:memo(?:randum)?|note)" + _NUMBER_WORD + r"[\s#:.-]*(" + _INVOICE_ID + r")|(?<![\w-])(C[MN][-_]?\d{2,10}" + _ID_TAIL + r")(?![\w-])",
    re.IGNORECASE,
)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _is_date(value: str) -> bool:
    """A real calendar date written year first ("2026-10-01"); "2025-47" and "4512-03" are invoice numbers."""
    if not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
INVOICE_BARE_RE = re.compile(r"\b(INV(?:/\d{2,8}){1,3}|INV[-_]?\d{3,8}(?:[-_]\d{1,8})*|IN[-_]?\d{4,8}(?:[-_]\d{1,8})*)\b", re.IGNORECASE)
PO_RE = re.compile(
    r"\b(?:purchase\s+order|p\.?o\.?)" + _NUMBER_WORD + r"[\s#:.-]*([A-Z]{1,4}-?(?:19|20)\d{2}(?:-\d{2,8})+|[A-Z]{0,4}-?\d{3,10})\b",
    re.IGNORECASE,
)
# An amount written European style ("4.210,50", "€48.000", "12,50"): thousands dots or decimal cents, so it
# reads the same with a currency mark or without.
_EU_FIGURE = r"[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]{2})?|[0-9]+,[0-9]{2}"
# Canadian dollars: "CA$1,200", "C$1,200", "CAD $1,200", "CDN$1,200". With no "$" the figure needs its thousands mark or
# cents, as "CAD 2024" is a drawing program.
# Mexican, Australian and New Zealand dollars and Swiss francs are written the same ways.
_OTHER_MARK = (
    r"(?:CA?|MX|AU?|NZ|(?:CAD|CDN|MXN|AUD|NZD)\s?)\$|"
    r"(?:CAD|CDN|MXN|AUD|NZD|CHF)(?=\s*(?:[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?|[0-9]+\.[0-9]{2})(?![\w]|[.,]\d))"
)
_CODE = r"(?:USD|EUR|GBP|CAD|CDN|MXN|AUD|NZD|CHF)"
# "3 480,00": thousands apart by a space, read only with its cents.
_SPACED_FIGURE = r"[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+,[0-9]{2}"
_MARK = r"(?:USD|US\$|\$|EUR|€|GBP|£|" + _OTHER_MARK + ")"
# After a currency mark, cents are optional ("$48,000"). Not followed by a further digit group,
# so "$1,2345" is not read as $1.
AMOUNT_RE = re.compile(
    r"(?<!\w)" + _MARK + r"\s*(" + _SPACED_FIGURE + r"|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?|[0-9]+(?:\.[0-9]{2})?|"
    + _EU_FIGURE
    + r")(?![\w]|[.,]\d)"
)
# Without a currency mark a bare whole number ("total 3 items") is not an amount: it needs
# thousands separators or cents.
_BARE_FIGURE = _SPACED_FIGURE + r"|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?|[0-9]+\.[0-9]{2}|" + _EU_FIGURE
# The mark after the figure: "1.234,56 €", "845.50 USD".
AMOUNT_AFTER_RE = re.compile(r"(?<![\w.,/$€£-])(" + _BARE_FIGURE + r")\s?(?:[€£]|" + _CODE + r"\b)", re.IGNORECASE)
AMOUNT_WORDS_RE = re.compile(
    r"\b(?:amount(?:\s+due)?|total(?:\s+due)?|balance(?:\s+due)?|grand\s+total)\s*(?:\(" + _CODE + r"\)\s*)?[:\-]?\s*" + _MARK + r"?\s*"
    r"(" + _BARE_FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
# A table row read from a file ("Qty: Amount Due | Price: not listed | Ext: 250.00"): the label is one cell and
# its amount the next filled one, as the Page tab reads it.
AMOUNT_CELL_RE = re.compile(
    r":\s*((?:amount|total|balance)(?:\s+due)?|grand\s+total)\s*(?:\|[^|:\n]*:\s*not listed\s*)*\|[^|:\n]*:\s*" + _MARK + r"?\s*"
    r"(" + _BARE_FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# "October 15" with no year: read against the date the mail was sent (see parse_due_date).
_MONTH_DAY = _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?!\d)"
# The year after "Oct 15,": four digits, or two not followed by a time or a word, so "Oct 15, 12pm",
# "Oct 15, 10:00 AM" and "Oct 30, 30 days net" are not read as 2012, 2010 and 2030.
YEAR_AFTER_DAY = r"(?:\d{4}|\d{2}(?!\s*(?:[:.]\d|[a-z])))(?!\d)"
# A weekday before a date names the date's day ("Friday, October 16"): the date is read, not the next Friday.
_WEEKDAY_BEFORE = r"(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?,?\s+)?"
# "By EOD", and before a day ("by EOD Wednesday", "by close of business on Dec 23"), where the day is the date. On one
# line: "by EOD" at the end of a line says nothing of the "Thursday" the next one starts with.
_DAY_END = r"(?:EOD|COB|end\s+of\s+(?:the\s+)?day|close\s+of\s+business)"
_BEFORE_DAY = r"(?:" + _DAY_END + r"[ \t]*,?[ \t]+(?:on[ \t]+)?)?" + _WEEKDAY_BEFORE
# "Due on October 12", "due on or before", "due date of", "due no later than" are all read as "due October 12".
_NO_LATER = r"(?:on\s+or\s+before|not?\s+later\s+than)"
_OWED_BY = (
    r"(?:payment\s+due|due)(?:\s+date)?(?:\s+(?:is|was|of))?(?:\s+(?:" + _NO_LATER + r"|on|by|before))?|"
    r"payable\s+(?:" + _NO_LATER + r"|on|by|before)"
)
_ASKED_BY = (
    r"remit\s+by|pay\s+by|respond\s+by|needed\s+by|please\s+(?:complete|provide|respond|approve)\s+by|"
    r"deadline(?:\s+(?:is|of))?|" + _NO_LATER + r"|by"
)
_DUE_DAY = (
    r"([A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+" + YEAR_AFTER_DAY + "|" + _MONTH_DAY + r"|"
    # Day first, as UK and EU suppliers write it: "15 October 2026", "15-Oct-26", "15 October". A two-digit year
    # only follows directly ("15 Oct 26"): in "due 15 October, 10% late fee" and "by 2 June, 12 cases" the
    # figure is not a year, nor in "by 2 June 12 cases short".
    r"\d{1,2}(?:st|nd|rd|th)?[\s-]+" + _MONTH + r"\b\.?(?:,?[\s-]+\d{4}|[\s-]\d{2}(?!\s*[a-z]))?(?![\d%])|"
    # "14.01.2027" is written day first. "12/23" is this year's, or next January's.
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}(?!\d)|"
    r"(?:0?[1-9]|1[0-2])/(?:0?[1-9]|[12]\d|3[01])(?![\d/])|"
    + _DAY_END + r"|today|tomorrow|(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day|(?:Mon|Tues?|Wed|Thu(?:rs?)?|Fri)\b)"
)
DUE_RE = re.compile(r"\b(?:(?P<owed>" + _OWED_BY + ")|" + _ASKED_BY + r")\s*[:\-]?\s*" + _BEFORE_DAY + _DUE_DAY.replace("(", "(?P<day>", 1), re.IGNORECASE)
# What a request says ("send it before Friday"), where "before" is a deadline too.
_ASKED_RE = re.compile(r"\b(?:" + _OWED_BY + "|" + _ASKED_BY + r"|before)\s*[:\-]?\s*" + _BEFORE_DAY + _DUE_DAY.replace("(", "(?P<day>", 1), re.IGNORECASE)
# "Completed by December 4", "were shipped by Friday": when something was done. Not "must be received by", nor
# "needed by", which ask.
_WAS_DONE = re.compile(r"(?i)\b(?:was|were|been)\s+(?:\w+ly\s+)?\w+\s*$")
_DONE = re.compile(r"(?i)\b(?!need|require|request|expect|want|due)\w+(?:ed|en|wn|ilt)\s*$")
_DISCOUNT = re.compile(r"(?i)\bdiscount\b|\d\s*%\s*off\b|\bto\s+save\b")

# What a figure on an invoice is called when it is what is to be paid. "Previous balance due" isn't.
_FIGURE = _MARK + r"\s*(?:" + _SPACED_FIGURE + r"|[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]{2})?|[0-9]+(?:\.[0-9]{2})?|" + _EU_FIGURE + r")|" + _BARE_FIGURE
_LABEL_END = (
    r"[ \t]*(?:\([^()\n]{1,14}\)[ \t]*)?(?:(?:is|of|now|today)\b[ \t]*){0,2}"
    r"(?:(?:by|on|before)\b[^:$€£|\n]{4,28}?)?[:=\-\u2013]?\s*"
)
OWED_RE = re.compile(
    r"(?<![\w-])(?P<not>(?:previous|prior|past|last|old|opening|original|minimum|min\.?)\s+(?:statement\s+)?)?"
    r"(?P<label>(?:(?:total|net|current|invoice|outstanding|remaining|new|account)\s+){0,3}"
    r"(?:(?:amount|balance|total|payment)\s+(?:now\s+)?(?:due|payable|owing|owed|outstanding)|(?:amount|total)\s+to\s+(?:pay|be\s+paid))"
    r"|(?:please\s+)?pay\s+this\s+amount)" + _LABEL_END + r"(?P<figure>" + _FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
# The total printed under a subtotal: what the lines, the discount and the tax come to.
_SUBTOTAL_RE = re.compile(r"(?i)\bsub-?\s?total\b")
_TOTAL_RE = re.compile(
    r"(?<![\w-])(?<!sub )(?P<label>(?:grand\s+|invoice\s+)?total(?:\s+amount)?(?:\s+\(?inc(?:l|luding|l\.|\.)?\s+(?:of\s+)?(?:vat|tax|gst)\)?)?)"
    + _LABEL_END + r"(?P<figure>" + _FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
# Figures that are not what is owed, however large, by what they are called.
_NOT_OWED_RE = re.compile(
    r"\b(?:credit\s+(?:limit|line)|limit\s+of\s+liability|available\s+credit|(?:previous|prior|opening|last)\s+(?:statement\s+)?balance|"
    r"balance\s+(?:brought\s+)?forward|payments?\s+received|last\s+payment|amount\s+paid|paid\s+to\s+date|deposits?\s+(?:received|paid)|"
    r"less:?\s+(?:deposits?|payments?|retainage|prepayments?)|year[\s-]+to[\s-]+date|ytd)\b[^\d\n]{0,40}?(?=" + _MARK + r"?\s*\d)",
    re.IGNORECASE,
)

# A table's headings, then its one row, as a web page's table reads once its tags are gone: "Bill date Due date
# 12/05/2026 01/04/2027". Each heading is one of these, and what may stand under it.
_ANY_DATE = (
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|" + _MONTH + r"\.?\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}[\s-]+" + _MONTH + r"\.?,?[\s-]+\d{2,4}"
)
_COLUMNS = (
    (r"(?:invoice|bill)\s*(?:#|no\.?(?!\w)|number|id\b)", r"(?=[\w/.-]*\d)[\w/.-]+"),
    (r"p\.?o\.?\s*(?:#|no\.?(?!\w)|number)", r"(?=[\w/.-]*\d)[\w/.-]+"),
    (r"(?:customer|account|order|reference|ref\.?)\s*(?:#|no\.?(?!\w)|number|id\b)", r"[*\w/.-]+"),
    (r"(?:payment\s+)?due\s+date|date\s+due|(?:(?:invoice|bill(?:ing)?|statement|issued?|order|ship(?:ping|ped)?|service|posting)\s+)?date", _ANY_DATE),
    (r"(?:(?:total|invoice)\s+)?(?:amount|balance)(?:\s+due)?|(?:grand\s+)?total(?:\s+(?:amount\s+)?due)?", _FIGURE),
    (r"(?:payment\s+)?terms", r"net\s*-?\s*\d+(?:\s+days)?|due\s+(?:up)?on\s+receipt|\d+/\d+,?\s+net\s+\d+"),
)
_HEADING = re.compile("|".join(f"(?P<c{n}>{label})" for n, (label, _under) in enumerate(_COLUMNS)), re.IGNORECASE)
_HEADINGS = re.compile(r"(?<![\w#])(?:(?:" + "|".join(label for label, _under in _COLUMNS) + r")(?!\w)[:\s|]+){2,8}", re.IGNORECASE)
# A label and its value alone in a row, as a file's block of them reads: "Balance payable | $2,118.40". The cells may be
# named after the worksheet's ("A3: Due date | B3: 2027-01-08") or the block's first row ("Ref #: Pay by | KP-1: 11/15/2026").
_PAIR = re.compile(r"^(?:[^|:\n]{1,60}:[ \t]*)?([A-Za-z][A-Za-z.# /-]{2,40}?)[ \t]*:?[ \t]*\|[ \t]*(?:[^|:\n]{1,60}:[ \t]*)?([^|\n:]{1,60})$", re.MULTILINE)
_PAIR_LABEL = re.compile(
    r"(?:invoice|bill|p\.?o\.?|purchase\s+order|credit\s+(?:memo|note))\s*(?:#|no\.?|num\.?|number)?|(?:payment\s+)?due(?:\s+date)?|date\s+due|"
    r"(?:pay(?:ment)?|remit|respond)\s+by|(?:sub-?\s?|grand\s+|invoice\s+)?total(?:\s+(?:amount\s+)?(?:due|payable))?|"
    r"(?:(?:total|net|current|outstanding)\s+)?(?:amount|balance)\s+(?:due|payable|owing|owed|outstanding)|pay\s+this\s+amount|"
    r"credit\s+limit|previous\s+balance|payments?\s+received|deposits?\s+received|year[\s-]to[\s-]date",
    re.IGNORECASE,
)
_MONEY_LABEL = re.compile(r"(?i)total|amount|balance|limit|received|year")
# A worksheet's label in one cell and its value in the next, with more cells after: "A1: Invoice number | B1: SF-11802 | …".
_LABEL_CELL = re.compile(
    r"(?:^|\|)[ \t]*[A-Z]{1,3}\d{1,6}:[ \t]*(invoice[ \t]*(?:number|no\.?|num\.?|#)|(?:payment[ \t]+)?due[ \t]+date|date[ \t]+due|p\.?o\.?[ \t]*(?:number|no\.?|#))"
    r"[ \t]*:?[ \t]*\|[ \t]*[A-Z]{1,3}\d{1,6}:[ \t]*([^|\n]{1,60})",
    re.IGNORECASE | re.MULTILINE,
)
# An account number has digits in it (at least four); "account statement" and "account manager" are words.
_ACCOUNT_NUMBER = r"(?=(?:[A-Z]*\d){4})[A-Z0-9]{6,34}\b"
ACCOUNT_RE = re.compile(
    r"\b(?:account(?:\s+(?:number|no\.?))?|acct\.?(?:\s+(?:number|no\.?))?|a/c|iban)[\s#:]*(" + _ACCOUNT_NUMBER + ")",
    re.IGNORECASE,
)
ROUTING_RE = re.compile(
    r"\b(?:routing(?:\s+number)?|aba|sort\s+code)[\s#:]*(\d{6,9})\b",
    re.IGNORECASE,
)
VENDOR_RE = re.compile(
    r"\b(?:from|vendor|supplier|bill\s+from|sold\s+by|remit\s+to)\s*[:\-]\s*([A-Z][A-Za-z0-9&.,' \-]{2,60})",
)
ATTACHMENT_MENTION_RE = re.compile(
    r"\b(attached|attachment|enclosed|please\s+see\s+attached|see\s+the\s+attached)\b",
    re.IGNORECASE,
)


def _grouped(least: int) -> str:
    """A number written in groups of digits ("1234 5678 9012", "1234-5678-9012"), with at least ``least`` digits
    in all; a date (2026-09-30, 10-15-2026) is not one."""
    not_a_date = r"(?!\d{4}-\d{2}-\d{2}\b|\d{1,2}[ -]\d{1,2}[ -](?:19|20)\d{2}(?![\d-]))"
    return not_a_date + r"(?=(?:[ -]?\d){" + str(least) + r"})\d{2,}(?:[ -]\d{2,}){1,7}(?![\d-])"


# After its label a number may follow "is", a colon, a dash or "#": "Account Number - 12345678", "A/C No: 12345678".
# A short note in brackets may come between: "Account Number (IBAN): DE89 …".
_SECRET_LABEL_END = r"(?:\s*\([^()\n]{1,20}\))?(?:\s+is\b)?[\s#:\-\u2013]*"
# Masked to the last four digits wherever text is stored or shown: bank account, routing and sort-code numbers,
# IBANs, and card numbers, written whole or in groups as statements and remittance letters print them
# ("IBAN GB29 NWBK 6016 1331 9268 19"). Only a number beside its label is masked, so invoice and PO numbers,
# phone numbers, dates and amounts stay as written.
BANK_SECRET_RE = re.compile(
    r"\b(?P<routing>(?:routing|aba)(?:\s+(?:number|no\.?|#))?|sort\s+code)" + _SECRET_LABEL_END
    + r"(?:\d{6,9}\b|\d{3}[ -]\d{3}[ -]\d{3}(?![\d-])|\d{2}[ -]\d{2}[ -]\d{2}(?![\d-]))|"
    r"\b(?P<account>(?:account|acct\.?|a/c)(?:\s+(?:number|no\.?|#))?)" + _SECRET_LABEL_END
    + r"(?:" + _ACCOUNT_NUMBER + "|" + _grouped(6) + r"|[A-Z]{2}\d{2}(?:[ -][A-Z0-9]{4}){2,7}(?:[ -][A-Z0-9]{1,3})?\b)|"
    r"\b(?P<iban>iban)" + _SECRET_LABEL_END
    + r"[A-Z]{2}\d{2}(?:[A-Z0-9]{10,30}\b|(?:[ -][A-Z0-9]{4}){2,7}(?:[ -][A-Z0-9]{1,3})?\b)|"
    r"\b(?P<card>(?:(?:credit|debit)\s+)?card|visa|mastercard|amex)(?:\s+(?:number|no\.?|#))?" + _SECRET_LABEL_END
    + r"(?:\d{12,19}\b|" + _grouped(12) + r")",
    re.IGNORECASE,
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Tags inside a line of text. A browser shows no space for them, so "b<span></span>ank" reads "bank".
_INLINE_TAG_RE = re.compile(
    r"(?i)</?(?:a|abbr|b|bdi|bdo|big|cite|code|del|dfn|em|font|i|ins|kbd|mark|nobr|o:p|q|s|samp|small|"
    r"span|strike|strong|sub|sup|time|tt|u|var|wbr)(?:\s[^<>]*)?/?>"
)


def _drop_scripts(html: str) -> str:
    """Replace each <script>…</script> and <style>…</style> block with a space, in one pass over the text.

    Once no closing tag of a kind follows, no later block of that kind can close either, so the search
    stops instead of reading to the end of the text again from every "<script".
    """
    low = html.lower()
    out: list[str] = []
    pos = 0
    kinds = ["script", "style"]
    while kinds:
        opener = re.compile("<(" + "|".join(kinds) + ")").search(low, pos)
        if opener is None:
            break
        end_of_tag = low.find(">", opener.end())
        if end_of_tag < 0:
            break
        close = low.find(f"</{opener.group(1)}>", end_of_tag + 1)
        if close < 0:
            kinds.remove(opener.group(1))
            continue
        out.append(html[pos : opener.start()] + " ")
        pos = close + len(opener.group(1)) + 3
    out.append(html[pos:])
    return "".join(out)


def html_to_text(html: str) -> str:
    text = strip_html_comments(_drop_scripts(html))
    # What the reader is never shown (display:none, visibility:hidden, font-size:0, Outlook's mso-hide:all) is
    # dropped with all it holds: "Our bank <span style="display:none">zz</span>details" reads "Our bank details".
    # Each hidden element ends at its own closing tag; one that is never closed hides only its tag.
    # The style value runs to its own closing quote: Word writes style='font-family:"Calibri";display:none'.
    hides = r"(?:display\s*:\s*none|visibility\s*:\s*hidden|mso-hide\s*:\s*all|font-size\s*:\s*0(?![.\d]*[1-9]))"
    hidden = re.compile(
        r"<([a-z][a-z0-9]*)\b[^<>]*?\bstyle\s*=\s*(?:\"[^\"<>]*?" + hides + r"|'[^'<>]*?" + hides + r")[^<>]*>",
        re.I,
    )
    if hidden.search(text):
        pieces: list[str] = []
        pos = 0
        unclosed: set[str] = set()
        while (opener := hidden.search(text, pos)) is not None:
            name, end = opener.group(1).lower(), opener.end()
            void = name in {"img", "br", "hr", "input", "meta", "link", "wbr"} or opener.group(0).endswith("/>")
            if not void and name not in unclosed:
                depth = 1
                for tag in re.compile(rf"<(/?){name}\b[^<>]*>", re.I).finditer(text, end):
                    if not tag.group(0).endswith("/>"):
                        depth += -1 if tag.group(1) else 1
                    if depth == 0:
                        end = tag.end()
                        break
                else:
                    # Not closed by the end of the text: later ones of that name hide only their tag, so a long
                    # run of unclosed tags is read once, not once each.
                    unclosed.add(name)
            pieces.append(text[pos : opener.start()])
            pos = end
        text = "".join(pieces) + text[pos:]
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</p>", "\n", text)
    text = re.sub(r"(?i)</div>", "\n", text)
    text = _INLINE_TAG_RE.sub("", strip_html_comments(text))
    # "[^<>]": a stray "<" ends the tag it is in, so a long run of them is read once, not once per "<".
    text = re.sub(r"<[^<>]+>", " ", text)
    # Every entity, named or numbered: "&#8203;" is a zero-width space, not five characters of text.
    text = unescape(text)
    return collapse_ws(text)


def collapse_ws(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# "GL account 615020", "code to account 615020": a ledger account, shown as written and matched to the cost codes.
_LEDGER_BEFORE = re.compile(r"(?i)\b(?:g/?l|(?:general\s+)?ledger|cod(?:e|ed|ing)(?:\s+(?:it|this|these|them|that))?\s+to(?:\s+the)?)(?:\s+expense)?\s*[:#-]?\s*$")
_BANK_WORD = re.compile(r"(?i)\b(?:bank\w*|routing|aba|wir(?:e|es|ed|ing)|ach|iban|swift|bic|sort\s+code|deposit\w*|remit\w*|beneficiary)\b")


def is_ledger_account(match: re.Match[str]) -> bool:
    """Whether the number a pattern found after "account" is one of the books, not of a bank: named so just before
    ("GL account 615020", "code to account 615020") or written as an account with its sub-account ("6150-20"), in a
    sentence that says nothing of a bank."""
    text, start, end = match.string, match.start(), match.end()
    begins = max(text.rfind(mark, 0, start) for mark in ("\n", ". ", "! ", "? "))
    stops = [at for mark in ("\n", ". ", "! ", "? ") if (at := text.find(mark, end)) >= 0]
    if _BANK_WORD.search(text[begins + 1 : min(stops, default=len(text))]):
        return False
    number = re.search(r"\d[\d -]*$", match.group(0))
    if re.search(r"(?i)\b(?:number|no)\b|#", match.group(0)):
        return False
    figure = number.group(0).strip() if number else ""
    if re.fullmatch(r"\d{4}-\d{2}", figure):
        return True
    return 4 <= len(re.sub(r"\D", "", figure)) <= 8 and bool(_LEDGER_BEFORE.search(text[max(0, start - 40) : start]))


def redact_financial_secrets(text: str) -> str:
    def _mask(match: re.Match[str]) -> str:
        raw = match.group(0)
        if match.group("account") and is_ledger_account(match):
            return raw
        digits = re.sub(r"\D", "", raw)
        last4 = digits[-4:] if len(digits) >= 4 else "****"
        if match.group("routing"):
            return f"routing ****{last4}"
        if match.group("iban"):
            return f"IBAN ****{last4}"
        if match.group("card"):
            return f"card ****{last4}"
        return f"account ****{last4}"

    return BANK_SECRET_RE.sub(_mask, text)


EXTRACTION_ERROR = "[extraction error:"


def extraction_failed(text: str) -> bool:
    """The file could not be read at all (a damaged or cut-off file): its text is only the error."""
    return (text or "").lstrip().startswith(EXTRACTION_ERROR)


def extract_text_from_bytes(filename: str, content_type: str, data: bytes) -> str:
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    if not data:
        return ""
    try:
        structured = extract_document(filename, content_type, data)
        if structured:
            return structured
        if name.endswith((".txt", ".md")) or ctype.startswith("text/plain"):
            return decode_text(data)[:400_000]
        if name.endswith((".ics", ".vcs")) or "calendar" in ctype:
            # An invitation is kept whole: its meetings are read again from it overnight, after an update and when
            # a hold is cleared, and a sample cut short of its END:VEVENT holds no meeting.
            return decode_text(data)[:400_000]
        if name.endswith(".rtf") or "rtf" in ctype:
            return _rtf_text(data)
        if "html" in ctype or name.endswith((".html", ".htm")):
            return html_to_text(decode_text(data))
        if ctype.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")):
            return image_text(data)
        if name.endswith(".zip") or "zip" in ctype:
            return zip_text(data)
    except Exception as exc:  # extraction should never fail the pipeline
        return f"{EXTRACTION_ERROR} {exc}]"
    # Last resort: if it looks like text, keep a sample. Cut on a character boundary, so a
    # UTF-8 character split at byte 2000 does not make a whole text file look binary.
    cut = min(len(data), 2000)
    back = 0
    while cut < len(data) and back < 3 and (data[cut - back] & 0xC0) == 0x80:
        back += 1
    sample = data[: cut - back]
    if b"\x00" not in sample:
        try:
            decoded = sample.decode("utf-8")
            if decoded.isprintable() or "\n" in decoded:
                return decoded
        except UnicodeDecodeError:
            return ""
    return ""


_RTF_TOKEN = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z'])|([{}])|([^\\{}\r\n]+)|[\r\n]+")
# Groups that hold no document text: tables of fonts, colours and styles, document properties, pictures,
# embedded objects and the instructions of a field (its result is the text shown).
_RTF_HIDDEN = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "fldinst", "themedata", "colorschememapping",
    "datastore", "latentstyles", "listtable", "listoverridetable", "rsidtbl", "generator", "xmlnstbl", "filetbl",
}
_RTF_BREAKS = {"par": "\n", "line": "\n", "sect": "\n", "page": "\n", "row": "\n", "tab": "\t", "cell": " | "}
_RTF_MARKS = {
    "emdash": "—", "endash": "–", "bullet": "•", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
    "emspace": " ", "enspace": " ", "qmspace": " ",
}


def _rtf_text(data: bytes) -> str:
    """The text of an RTF document. Characters written as codes (\\'a3 for £, \\u8364 for €) are decoded in
    the document's code page; font and colour tables, pictures and other hidden groups are left out."""
    raw = data.decode("latin-1")
    page = re.search(r"\\ansicpg(\d+)", raw[:4096])
    encoding = f"cp{page.group(1)}" if page else "cp1252"
    try:
        b"".decode(encoding)
    except LookupError:
        encoding = "cp1252"
    out: list[str] = []
    coded = bytearray()  # \'hh bytes, decoded together so a two-byte character stays whole
    groups: list[tuple[bool, int]] = []
    hidden, fallback, drop = False, 1, 0  # after \uN, the next ``fallback`` characters repeat it for old readers
    for match in _RTF_TOKEN.finditer(raw):
        word, number, code, symbol, brace, text = match.groups()
        if coded and code is None:
            out.append(coded.decode(encoding, errors="replace"))
            coded.clear()
        if brace == "{":
            groups.append((hidden, fallback))
        elif brace == "}":
            hidden, fallback = groups.pop() if groups else (hidden, fallback)
            drop = 0
        elif symbol == "*" or word in _RTF_HIDDEN:
            hidden = True
        elif hidden:
            continue
        elif code:
            if drop:
                drop -= 1
            else:
                coded.append(int(code, 16))
        elif word == "uc":
            fallback = int(number or 1)
        elif word == "u" and number:
            out.append(chr(int(number) % 65536))
            drop = fallback
        elif word:
            out.append(_RTF_BREAKS.get(word) or _RTF_MARKS.get(word, ""))
        elif symbol:
            out.append({"~": " ", "_": "-", "\r": "\n", "\n": "\n"}.get(symbol, symbol if symbol in "\\{}" else ""))
        elif text:
            if drop:
                text, drop = text[drop:], max(0, drop - len(text))
            out.append(text)
    if coded:
        out.append(coded.decode(encoding, errors="replace"))
    text = "".join(out).encode("utf-16", "surrogatepass").decode("utf-16", errors="replace")
    return collapse_ws(re.sub(r"(?: \| )+(?=\n|$)", "", text))


def explode_archives(items: list, *, limit: int = 40) -> list:
    """Unpack zip attachments into the files inside, so a zipped workbook is still classified. A zip with files
    that weren't unpacked (too many, too large, password-protected) is kept too: its text says which they are."""
    from controller_inbox.models import RawAttachment

    exploded: list[RawAttachment] = []
    for item in items:
        name = (item.filename or "").lower()
        if not name.endswith(".zip") and "zip" not in (item.content_type or "").lower():
            exploded.append(item)
            continue
        skipped: list[tuple[str, str]] = []
        inner = _unzip(item, limit=limit, skipped=skipped)
        exploded.extend(_read_mail_files(item, inner) + ([item] if skipped else []) if inner else [item])
    return exploded


def _read_mail_files(item, parts: list) -> list:
    """Emails saved as files in a zip (.msg, .eml) are read as forwarded emails, as when attached to a message:
    their text, then the files they carried."""
    # Imported here: folder_mail reads mail and imports this module.
    from controller_inbox.folder_mail import mail_file_attachments

    out = []
    for part in parts:
        is_mail = part.filename.lower().endswith((".msg", ".eml"))
        mail = mail_file_attachments(part.filename, "", part.content or b"") if is_mail else None
        for att in mail or []:
            att.id = f"{item.id}:{att.filename}"
        out.extend(mail if mail is not None else [part])
    return out


# A zip bomb is a small file that unpacks to gigabytes: zipped zeros shrink a thousandfold, documents
# a few times. Unpack at most this much in all, and skip a large entry packed tighter than this.
MAX_UNZIPPED = 100_000_000
MAX_ZIP_RATIO = 100


def _zip_plan(infos: list, limit: int) -> tuple[list, list[tuple[str, str]]]:
    """The entries of a zip to unpack, and the files left packed with the reason why."""
    chosen, skipped = [], []
    total = 0
    for info in infos:
        filename = _basename(_entry_name(info))
        if info.is_dir() or info.filename.startswith("__MACOSX") or not filename or filename.startswith("."):
            continue
        if len(chosen) >= limit:
            skipped.append((filename, f"past the first {limit} files"))
        elif info.file_size > 30_000_000:
            skipped.append((filename, "over 30 MB"))
        # zipfile stops reading an entry at its stated size, so the stated sizes bound what is unpacked.
        elif total + info.file_size > MAX_UNZIPPED or (
            info.file_size > 1_000_000 and info.file_size > MAX_ZIP_RATIO * info.compress_size
        ):
            skipped.append((filename, "unpacks to too much"))
        elif info.flag_bits & 0x1:
            skipped.append((filename, "password-protected"))
        else:
            chosen.append(info)
            total += info.file_size
    return chosen, skipped


def _unzip(item, *, limit: int, skipped: list | None = None) -> list:
    import zipfile

    from controller_inbox.models import RawAttachment

    if not item.content:
        return []
    try:
        archive = zipfile.ZipFile(io.BytesIO(item.content))
    except Exception:  # damaged in ways zipfile reports differently (bad name encoding, unknown version): kept as is
        return []
    chosen, left = _zip_plan(archive.infolist(), limit)
    out = []
    for info in chosen:
        filename = _basename(_entry_name(info))
        try:
            payload = archive.read(info)
        except Exception:
            left.append((filename, "damaged"))
            continue
        out.append(
            RawAttachment(
                id=f"{item.id}:{filename}",
                filename=filename,
                content_type="application/octet-stream",
                size_bytes=len(payload),
                content=payload,
            )
        )
    if skipped is not None:
        skipped.extend(left)
    return out


def zip_text(data: bytes) -> str:
    """A zip's own text: which of its files CloseDesk didn't unpack, and why. The files it did unpack are read
    as attachments of their own."""
    import zipfile

    try:
        infos = zipfile.ZipFile(io.BytesIO(data)).infolist()
    except Exception:
        return ""
    chosen, skipped = _zip_plan(infos, 40)
    if not skipped:
        return ""
    shown = [f"- {name} ({why})" for name, why in skipped[:60]]
    if len(skipped) > 60:
        shown.append(f"- … and {len(skipped) - 60} more")
    return (
        f"[Zip file with {len(chosen) + len(skipped)} files. CloseDesk read {len(chosen)} of them separately and did not "
        f"unpack these; open the zip to see them:]\n" + "\n".join(shown)
    )


def _entry_name(info) -> str:
    """A zip entry's name. Without the UTF-8 flag zipfile reads the name as cp437, but many zippers (macOS Archive
    Utility among them) write UTF-8 there anyway: a name that is valid UTF-8 is read as UTF-8."""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return info.filename.encode("cp437").decode("utf-8")
    except UnicodeError:
        return info.filename


def _basename(filename: str) -> str:
    return filename.replace("\\", "/").split("/")[-1]


_MARK_BEFORE = re.compile(r"(?i)((?:US|CA?|MX|AU?|NZ|(?:CAD|CDN|MXN|AUD|NZD)\s?)\$|\$|" + _CODE + r"|[€£])\s*$")
_MARK_AFTER = re.compile(r"(?i)\s*(" + _CODE + r"\b|[€£])")
# The currency each mark says. A "$" alone is some dollar: the code after it, or what the document says of all its
# amounts, tells which.
_CURRENCY_OF = {
    "€": "EUR", "EUR": "EUR", "£": "GBP", "GBP": "GBP", "$": "$", "USD": "USD", "US": "USD", "CAD": "CAD", "CDN": "CAD", "CA": "CAD", "C": "CAD",
    "MXN": "MXN", "MX": "MXN", "AUD": "AUD", "AU": "AUD", "A": "AUD", "NZD": "NZD", "NZ": "NZD", "CHF": "CHF",
}
# Those written with a "$": said of a whole document, a "$" alone in it is one of these.
_DOLLARS = {"CAD", "MXN", "AUD", "NZD"}
# "All amounts are in Canadian dollars", "Currency: EUR", "Amount (GBP)".
_STATED_CURRENCY = re.compile(
    r"\b(?:amounts?|prices?|figures|values|totals?|invoiced|payable)\b[^.;\n]{0,30}?\bin\s+(" + _CODE + r"|(?:canadian|australian|new\s+zealand|us)\s+dollars|mexican\s+pesos|swiss\s+francs|euros?|pounds\s+sterling)\b"
    r"|\bcurrency\s*[:\-]?\s*(" + _CODE + r")\b"
    r"|\b(?:amount|total|price|balance)(?:\s+due)?\s*\((" + _CODE + r")\)",
    re.IGNORECASE,
)
_CURRENCY_WORDS = {
    "CANADIAN DOLLARS": "CAD", "AUSTRALIAN DOLLARS": "AUD", "NEW ZEALAND DOLLARS": "NZD", "US DOLLARS": "USD", "MEXICAN PESOS": "MXN",
    "SWISS FRANCS": "CHF", "EURO": "EUR", "EUROS": "EUR", "POUNDS STERLING": "GBP", "CDN": "CAD",
}


def _currency(match: re.Match, group: int) -> str:
    """The currency a figure is marked with: "EUR", "GBP", "CAD", "USD" and so on, "$" for a dollar sign alone, "" for
    no mark. A code after the figure says which dollars ("$18,400.00 MXN")."""
    before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
    after = _MARK_AFTER.match(match.string, match.end(group))
    mark = re.sub(r"\s", "", before.group(1)).upper() if before else ""
    found = _CURRENCY_OF.get(mark.removesuffix("$") or mark, "")
    if found in ("", "$") and after:
        return _CURRENCY_OF[after.group(1).upper()]
    return found


def _currencies(marked: list[tuple[float, str]], text: str) -> dict[str, str]:
    """The figures that aren't in dollars, each with its currency (``ExtractedFields.currencies``), from every figure
    read and its mark. One with no mark is in what the document says of all its amounts, or in the one currency its
    other figures are marked with; a "$" alone is Canadian (or Mexican, Australian) only when the document says so."""
    stated = {_CURRENCY_WORDS.get(re.sub(r"\s+", " ", word).upper(), word.upper()) for m in _STATED_CURRENCY.finditer(text) for word in m.groups() if word}
    said = stated.pop() if len(stated) == 1 else ""
    marks = {mark for _amount, mark in marked if mark}
    unmarked = said or (marks.pop() if len(marks) == 1 else "")
    out: dict[str, str] = {}
    for amount, mark in marked:
        currency = (said if said in _DOLLARS else "") if mark == "$" else (mark or unmarked)
        if currency in money.SYMBOLS:
            out.setdefault(f"{amount:.2f}", currency)
    return out


def _marked(match: re.Match, group: int) -> str:
    """The figure a pattern matched with the currency mark printed just before it ("$3.459") or the code just after
    it ("12.500 USD"): the mark says whether "3.459" is three and a bit (dollars) or three thousand (euros)."""
    before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
    after = _MARK_AFTER.match(match.string, match.end(group))
    mark = before.group(1) if before else ""
    if _CURRENCY_OF.get(re.sub(r"\s", "", mark).upper().removesuffix("$")) in _DOLLARS | {"CHF"}:
        mark = "CAD "  # printed with a point, as dollars are, whichever they are and however they are written
    return mark + match.group(group) + (" " + after.group(1) if after and not before else "")


# The largest figure taken for an amount: more than that beside a currency mark is a number of another kind.
MAX_AMOUNT = 1_000_000_000


def _figure_start(match: re.Match, group: int) -> int:
    """Where a figure starts with the currency mark before it, as ``_NOT_OWED_RE`` stops at it."""
    before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
    return before.start(1) if before else match.start(group)


def parse_amount(raw: str) -> float | None:
    """An amount as ExtractedFields keeps it: a float, to the cent (see ``money.parse_amount``)."""
    amount = money.parse_amount(raw)
    return None if amount is None else round(float(amount), 2)


def parse_due_date(raw: str, *, as_of: date) -> str | None:
    token = raw.strip()
    low = token.lower()
    if low == "today" or re.fullmatch(_DAY_END, token, re.IGNORECASE):
        return as_of.isoformat()
    if low == "tomorrow":
        return date.fromordinal(as_of.toordinal() + 1).isoformat()
    weekdays = {
        "monday": 0,
        "tuesday": 1,
        "wednesday": 2,
        "thursday": 3,
        "friday": 4,
        "saturday": 5,
        "sunday": 6,
    }
    day = next((n for name, n in weekdays.items() if len(low) >= 3 and name.startswith(low)), None)
    if day is not None:
        delta = (day - as_of.weekday()) % 7
        if delta == 0:
            delta = 7
        return date.fromordinal(as_of.toordinal() + delta).isoformat()
    has_year = len(re.findall(r"\d+", token)) >= 2 and not re.fullmatch(r"\d{1,2}/\d{1,2}", token)
    day_first = bool(re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", token))
    year = as_of.year
    while True:
        try:
            parsed = date_parser.parse(token, default=datetime(year, as_of.month, 1), fuzzy=False, dayfirst=day_first).date()
            break
        except (ValueError, OverflowError, TypeError):
            # "February 29" with no year, written in a common year, is the next leap year's.
            if has_year or calendar.isleap(year):
                return None
            year += 1
            while not calendar.isleap(year):
                year += 1
    shift = 0
    if not has_year and (as_of - parsed).days > 90:
        # "January 5" written in late December is next January, not eleven months ago.
        shift = 1
    elif not has_year and (parsed - as_of).days > 270:
        # "December 28" written on January 3 is last December, not eleven months ahead.
        shift = -1
    if shift:
        try:
            parsed = parsed.replace(year=parsed.year + shift)
        except ValueError:
            return None
    return parsed.isoformat()


def asked_by(sentence: str, *, as_of: date) -> str | None:
    """The day a sentence asks for something by ("can you send it by EOD Wednesday"), or None."""
    for match in _ASKED_RE.finditer(sentence or ""):
        if not _when_done(match, as_of) and (day := parse_due_date(match.group("day"), as_of=as_of)):
            return day
    return None


def _when_done(match: re.Match[str], as_of: date) -> bool:
    """Whether "by <date>" says when something was done ("the work was completed by December 4") or by how much
    ("cut it by 1/2"), not a deadline."""
    if match.group(0)[:2].lower() != "by":
        return False
    if re.fullmatch(r"1/[234]|[23]/[34]", match.group("day")):
        return True
    before = match.string[max(0, match.start() - 60) : match.start()]
    if _WAS_DONE.search(before):
        return True
    return bool(_DONE.search(before)) and (parse_due_date(match.group("day"), as_of=as_of) or "9999") < as_of.isoformat()


def _due_dates(text: str, *, as_of: date, billed: bool) -> list[str]:
    """The days the text names as due, in the order it does. On a bill (``billed``) the day it says it is due comes
    before any other day it asks for something by ("let me know by Tuesday if the PO is right"). The last day of an
    early-payment discount isn't the due date, nor is the day something was done."""
    owed: list[str] = []
    asked: list[str] = []
    every: list[str] = []
    for match in DUE_RE.finditer(text):
        day = parse_due_date(match.group("day"), as_of=as_of)
        if not day:
            continue
        if not match.group("owed"):
            clause = re.split(r"[;\n]|\.\s", text[max(0, match.start() - 80) : match.start()])[-1]
            clause += re.split(r"[;\n]|\.(?:\s|$)", text[match.end() : match.end() + 80])[0]
            if _DISCOUNT.search(clause) or _when_done(match, as_of):
                continue
        (owed if match.group("owed") else asked).append(day)
        every.append(day)
    return _unique(owed + asked if billed else every)


def _one_row_tables(text: str) -> str:
    """The text with a run of headings and the one row under it written as pairs ("Bill date: 12/05/2026 / Due date:
    01/04/2027"), and a worksheet's label and value cells likewise, so each date and number is read as what it is."""

    def pairs(run: re.Match[str]) -> tuple[int, str] | None:
        columns = [(m.group(0), next(n for n in range(len(_COLUMNS)) if m.group(f"c{n}"))) for m in _HEADING.finditer(run.group(0))]
        at, out = run.end(), []
        for label, n in columns:
            under = re.compile(r"[\s|]*(" + _COLUMNS[n][1] + r")(?![\w/])", re.IGNORECASE).match(text, at)
            if under is None:
                return None
            out.append(f"{label}: {under.group(1)}")
            at = under.end()
        return at, "\n".join(out)

    pieces, done = [], 0
    for run in _HEADINGS.finditer(text):
        if run.start() >= done and (read := pairs(run)):
            pieces += [text[done : run.start()], "\n", read[1], "\n"]
            done = read[0]
    text = "".join(pieces) + text[done:]

    def pair(row: re.Match[str]) -> str:
        label, value = row.group(1).strip(), row.group(2).strip()
        if not _PAIR_LABEL.fullmatch(label):
            return row.group(0)
        if _MONEY_LABEL.search(label) and re.fullmatch(r"\d{1,9}(?:\.\d+)?", value):
            value = f"{float(value):,.2f}"  # a worksheet's figure as it is kept: "4800", "4800.5"
        return f"{label}: {value}"

    text = _PAIR.sub(pair, text)
    cells = [f"{m.group(1)}: {m.group(2).strip()}" for m in _LABEL_CELL.finditer(text)]
    return "\n".join([text, *cells])


def _owed(text: str, figures: list[tuple[int, float]]) -> tuple[float | None, list[float]]:
    """What the text says is to be paid, and the figures it names as something else. ``figures`` is every amount read,
    with where it starts.

    What is owed is the figure labelled so ("Balance due", "Amount due", "Pay this amount"): the last such label, as
    a balance is struck after the deposit is taken off. A column headed "Amount due" with a figure on each row says
    what each row's is, so it isn't one. With no such label, it is the total printed under a subtotal."""
    named = {m.end() for m in _NOT_OWED_RE.finditer(text)}
    other = {amount for at, amount in figures if at in named}
    not_owed = [amount for amount in _unique(amount for _at, amount in figures) if amount in other and all(at in named for at, value in figures if value == amount)]
    found: list[tuple[str, float]] = []
    columns: dict[str, set[float]] = {}
    for match in OWED_RE.finditer(text):
        amount = parse_amount(match.group("figure"))
        if amount is None or match.group("not"):
            continue
        label = re.sub(r"\s+", " ", match.group("label").lower())
        line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
        after = text[match.end() : match.end() + 3]
        if line.rstrip().endswith("|") or (after.lstrip(" ").startswith("|") and ":" in match.group(0)):
            columns.setdefault(label, set()).add(amount)
        found.append((label, amount))
    found = [(label, amount) for label, amount in found if len(columns.get(label, ())) < 2]
    for match in AMOUNT_CELL_RE.finditer(text):
        if is_total_word(match.group(1)) and not is_total_word(match.group(1), due=False):
            found.append((match.group(1).lower(), parse_amount(match.group(2)) or 0.0))
    if found:
        last = found[-1][0]
        owed = max(amount for label, amount in found if label == last)
        return (owed if owed >= 0.01 else None), not_owed
    under = [m.end() for m in _SUBTOTAL_RE.finditer(text)]
    if under:
        totals = [parse_amount(m.group("figure")) for m in _TOTAL_RE.finditer(text, under[-1])]
        totals += [parse_amount(m.group(2)) for m in AMOUNT_CELL_RE.finditer(text, under[-1]) if is_total_word(m.group(1), due=False)]
        totals = [amount for amount in totals if amount]
        if totals:
            return totals[-1], not_owed
    return None, not_owed


# A German, French, Spanish or Italian supplier's invoice, by its own word for one. Its labels and months are put in
# English before the text is read, so its number, total and due date are found as an English one's are.
_FOREIGN_INVOICE = re.compile(r"\b(?:rechnung|facture|factura|fattura)", re.IGNORECASE)
_NUMBER_SIGN = r"(?:\s*[-:]?\s*(?:nr\.?|nummer|n[°ºo]\.?|num[ée]ro|n[úu]m(?:ero)?\.?|numero))?"
_FOREIGN_WORDS = (
    (re.compile(r"\b(?:rechnungs?|facture|factura|fattura)" + _NUMBER_SIGN + r"\s*:?\s*(?=[A-Z]{0,6}[-/]?\d)", re.IGNORECASE), "invoice no. "),
    (re.compile(r"\b(?:rechnungsbetrag|gesamtbetrag|endbetrag|zahlbetrag|zu\s+zahlen(?:der\s+betrag)?|montant\s+total|total\s+ttc|(?:total|net)\s+[àa]\s+payer|"
                r"total\s+a\s+pagar|importe\s+total|totale\s+(?:da\s+pagare|fattura))\b", re.IGNORECASE), "total due"),
    (re.compile(r"(?<!\w)(?:f[äa]llig(?:keit(?:sdatum)?)?(?:\s+(?:am|bis))?|zahlbar\s+bis(?:\s+zum)?|bis\s+(?:sp[äa]testens\s+)?zum|[àa]\s+(?:r[ée]gler|payer)\s+avant\s+le|"
                r"(?:date\s+d['’]\s?)?[ée]ch[ée]ance(?:\s+le)?|(?:con\s+|fecha\s+de\s+)?vencimiento(?:\s+el)?|vence\s+el|(?:data\s+di\s+)?scadenza)\s*:?\s*(?=\d)", re.IGNORECASE), "due "),
)
_FOREIGN_MONTHS = (
    "january janvier januar jänner enero gennaio", "february février fevrier februar febrero febbraio", "march mars märz maerz marzo",
    "april avril abril aprile", "may mai mayo maggio", "june juin juni junio giugno", "july juillet juli julio luglio",
    "august août aout agosto", "september septembre septiembre setiembre settembre", "october octobre oktober octubre ottobre",
    "november novembre noviembre", "december décembre decembre dezember diciembre dicembre",
)
_IN_ENGLISH = {word: names.split()[0].title() for names in _FOREIGN_MONTHS for word in names.split()}
_FOREIGN_DAY = re.compile(r"\b(\d{1,2})\.?(?:er)?\s+(?:de\s+)?(" + "|".join(sorted(_IN_ENGLISH, key=len, reverse=True)) + r")(?:\s+(?:de\s+)?(\d{4}))?\b", re.IGNORECASE)


def in_english(text: str) -> str:
    """The text with a German, French, Spanish or Italian invoice's labels and months in English, for reading its
    fields. Any other text comes back as it is."""
    if not _FOREIGN_INVOICE.search(text or ""):
        return text
    for pattern, word in _FOREIGN_WORDS:
        text = pattern.sub(word, text)
    return _FOREIGN_DAY.sub(lambda m: f"{m.group(1)} {_IN_ENGLISH[m.group(2).lower()]}" + (f" {m.group(3)}" if m.group(3) else ""), text)


def extract_fields(text: str, *, as_of: date, extra_vendor: str | None = None) -> ExtractedFields:
    text = _one_row_tables(without_deletions(in_english(text)))  # a figure struck out under Track Changes isn't the invoice's
    # "Your Adobe invoice - 2026-10-01": a date after the word is the billing date, not the invoice's number.
    invoices = _unique(_normalize_id(m.group(1)) for m in INVOICE_RE.finditer(text) if not _is_date(m.group(1)))
    invoices += [v for v in _unique(_normalize_id(m.group(1)) for m in INVOICE_BARE_RE.finditer(text)) if v not in invoices]
    # A credit memo is known by its own number, not by that of the invoice it is for.
    credit = ""
    if reads_as_credit(text):
        credit = next((_normalize_id(m.group(1) or m.group(2)) for m in CREDIT_RE.finditer(text) if not _is_date(m.group(1) or m.group(2))), "")
        if credit:
            invoices = [credit, *(number for number in invoices if number != credit)]
    pos = _unique(_normalize_id(m.group(1)) for m in PO_RE.finditer(text))
    marked: list[tuple[float, str]] = []  # every figure read, with the currency it is marked with
    in_cells = list(AMOUNT_CELL_RE.finditer(text))
    cells = [(m.group(1), _marked(m, 2)) for m in in_cells]
    figures = [(m, 1) for pattern in (AMOUNT_RE, AMOUNT_WORDS_RE, AMOUNT_AFTER_RE) for m in pattern.finditer(text)] + [(m, 2) for m in in_cells]
    placed: list[tuple[int, float]] = []
    for match, group in figures:
        amount = parse_amount(_marked(match, group))
        if amount is not None and 0.01 <= amount <= MAX_AMOUNT:
            marked.append((amount, _currency(match, group)))
            placed.append((_figure_start(match, group), amount))
    amounts = _unique(amount for amount, _mark in marked)
    # A long schedule (an aging, a statement) prints its grand total after the first eight amounts kept: the
    # largest amount labelled as a total is kept too, so the schedule's amount is its total, not its first row's.
    # Only a label that says "Total" counts here, not "Amount due" or "Balance due" (``due=False``).
    totals = [
        parse_amount(_marked(m, 1)) for m in AMOUNT_WORDS_RE.finditer(text) if is_total_label(text[m.start() : m.start(1)], due=False)
    ]
    totals += [parse_amount(raw) for label, raw in cells if is_total_label(label, due=False)]
    total = max((amount for amount in totals if amount is not None and 0.01 <= amount <= MAX_AMOUNT), default=None)
    if total is not None and total not in amounts[:8]:
        amounts = [total, *[amount for amount in amounts if amount != total]]
    payable, not_owed = _owed(text, placed)
    if payable is not None and payable not in amounts[:8]:
        amounts = [payable, *[amount for amount in amounts if amount != payable]]
    due_dates = _due_dates(text, as_of=as_of, billed=bool(invoices or amounts))
    vendors = _unique(m.group(1).strip(" \t-,.") for m in VENDOR_RE.finditer(text))
    if extra_vendor:
        vendors = _unique([extra_vendor, *vendors])
    last4: list[str] = []
    mentions_account = False
    numbers = [m.group(1) for m in list(ACCOUNT_RE.finditer(text)) + list(ROUTING_RE.finditer(text)) if not is_ledger_account(m)]
    # The bank numbers that are masked are bank numbers here too: an IBAN or account number written in groups
    # ("DE89 3704 0044 0532 0130 00"), or after a dash. Its label holds no digits, so the match's digits are the number's.
    numbers += [m.group(0) for m in BANK_SECRET_RE.finditer(text) if not m.group("card") and not (m.group("account") and is_ledger_account(m))]
    for number in numbers:
        mentions_account = True
        digits = re.sub(r"\D", "", number)
        if len(digits) >= 4:
            last4.append(digits[-4:])
    return ExtractedFields(
        invoice_numbers=invoices[:8],
        po_numbers=pos[:8],
        amounts=amounts[:8],
        payable=payable,
        not_owed=[amount for amount in not_owed if amount in amounts[:8]],
        credit_number=credit,
        currencies={key: code for key, code in _currencies(marked, text).items() if key in {f"{amount:.2f}" for amount in amounts[:8]}},
        due_dates=due_dates[:6],
        vendor_candidates=vendors[:6],
        account_last4=_unique(last4)[:6],
        mentions_routing_or_account=mentions_account,
        mentions_attachment=bool(ATTACHMENT_MENTION_RE.search(text)),
    )


def currencies_in(text: str) -> dict[str, str]:
    """The amounts of a text that aren't in dollars, each with its currency, as ``extract_fields`` reads them. Cheap
    for the text that names no other currency, which is nearly all of it."""
    if not re.search(r"[€£]|\b(?:C(?:A|DN)?|MX|AU?|NZ)\$|\b(?:EUR|GBP|CAD|CDN|MXN|AUD|NZD|CHF)\b|(?:canadian|australian|zealand)\s+dollars|\beuros?\b|pesos|francs|pounds\s+sterling", text, re.I):
        return {}
    return extract_fields(text, as_of=date.today()).currencies


def _normalize_id(value: str) -> str:
    return re.sub(r"\s+", "", value).strip(".,;:").upper()


def _unique(items: Iterable) -> list:
    seen: set[str] = set()
    out = []
    for item in items:
        if item is None or item == "":
            continue
        key = str(item)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out
