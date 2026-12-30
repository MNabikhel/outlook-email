from __future__ import annotations

import calendar
import hashlib
import io
import re
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from html import unescape
from typing import Iterable

from dateutil import parser as date_parser

from controller_inbox import money
from controller_inbox.classify import reads_as_credit, strip_html_comments
from controller_inbox import bill_lines, file_kinds, long_scans, ocr, tables
from controller_inbox.documents import HIDDEN_TEXT, HIDDEN_TEXT_RE, TRACKED, _said_hidden, cap, decode_text, extract_document, markup_table_text, pdf_text, without_deletions
from controller_inbox.models import ExtractedFields
from controller_inbox.ocr import MAX_PIXELS, image_text
from controller_inbox.patterns import ordinary, plain_letters, when_used
from controller_inbox.totals import is_total_label, is_total_word


_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
# A further "-0457" segment belongs to the number ("INV-2024-0457"); a segment needs a digit, so
# "12345-due" stays "12345". A date after a "_" is the file's, not the number's ("Invoice_1042_2026-12-16.pdf").
_ID_TAIL = r"(?:(?!_(?:19|20)\d{2}(?:-\d{2}-\d{2}|[01]\d[0-3]\d)(?!\d))[-_](?=[A-Z0-9]*\d)[A-Z0-9]{1,30})*"
# "Invoice Number: 12345", "PO No. 4500123", "Invoice-No. 12345", "Invoice: No. 4711", "Invoice N. 4433": the label
# word is read whole, also after a separator, and the separators are no letters, so a number's own N or O stays
# ("NW-88001", "ON-7731", "NO-7788"). "No" is the label only before a space, a dot, a colon, a "#" or a digit.
_NUMBER_WORD = r"(?:[\s#:._-]*(?:number(?![^\W_])|num(?![^\W_])|(?:nr|no)(?=[\s.:#_]|\d)|n(?=\.)|ref(?:erence)?(?![^\W_]))\.?)?"
# Numbers with a slash: "2026/1187", "INV/2026/00412", "RE-2026/045", "12345/A". Only after a year or a word of
# letters, or before a single letter: "10482/10483" is two invoices, and "2026/12/18" a date.
_SLASHED = (
    r"(?:19|20)\d{2}/\d{2,8}(?![\d/])|[A-Z]{2,6}(?:/\d{2,8}){1,3}(?![\d/])"
    r"|[A-Z]{1,6}-(?:19|20)\d{2}(?:/\d{2,8}){1,2}(?![\d/])|(?!(?:19|20)\d{2}/)\d{3,30}/(?-i:[A-Z])(?![\w/-])"
    # A short part after the slash ("GC-118/2"), and a "#" after letters ("R#2026/045").
    r"|[A-Z]{1,6}-\d{2,8}/\d{1,2}(?![\w/.-])|[A-Z]{1,4}#(?:19|20)\d{2}[/-]\d{2,8}(?![\w/-])"
)
# Figures and letters mixed, as Stripe numbers its invoices: "8F2C41-0007".
_MIXED = r"(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{6,12}-\d{4}(?![\w-])"
# Short groups, as FedEx and a staffing firm number theirs: "8-441-20987", "55-20987". Not "12-2026", a month, nor
# "1-800-5550199", a phone.
_GROUPS = r"(?!1-8\d\d-)\d{1,2}-(?:\d{3}-\d{4,8}|(?!(?:19|20)\d{2}(?!\d))\d{4,10})(?![\w-])"
# Letters that end a number are part of it: "GC-1180R" (the retainage on GC-1180), "10482A", "GC-1180-RET". Not a unit, a
# currency or the next word run on to it ("5000LB", "10482DUE"). One corrected and sent again is often "55120-A".
# Corrected again, it is "55120-R-R".
_A_SUFFIX = r"-(?:RET|REV\d?|CORR|(?-i:[A-Z]))(?:-(?:REV\d?|(?-i:R))){0,2}(?![\w-])"
_ID_ENDING = (
    r"(?:" + _A_SUFFIX + r"|(?:RET|R)(?![\w-])|(?!(?:LBS?|KGS?|HRS?|PCS|EA|DUE|NET|DAY|USD|CAD|EUR|GBP|AM|PM|X|K|M)(?![A-Z0-9]))(?-i:[A-Z]{1,3})(?![\w-]))?"
)
_INVOICE_ID = r"(?:" + _SLASHED + "|" + _MIXED + "|" + _GROUPS + r"|(?:[A-Z]{1,6}[-_]?\d{2,30}(?!\d)|(?-i:[A-Z]{1,6}-[A-Z]{1,3}-)\d{3,30}(?!\d)|(?!(?:19|20)\d{2}/\d)\d{3,30}(?!\d))" + _ID_TAIL + _ID_ENDING + ")"
# A long number is read whole or not at all: cut short, two bills would have the same one.
# The word before a number, also in a file's name ("Invoice_0000214.pdf", "Cedar_Inv 55120.pdf"): "inv" is not the start
# of "invoice", nor of a number of its own ("INV-20551").
_INVOICE_WORD = r"(?<![^\W_])(?:invoice|inv(?!oice|[-_/]?\d)\.?|bill)"
INVOICE_RE = when_used(_INVOICE_WORD + _NUMBER_WORD + r"[\s#:._-]*(" + _INVOICE_ID + r")", re.IGNORECASE)
# "Invoices 55120, 55163 and 55170", "invoices #55120 ($2,310.00) & 55163": each number after the plural is one.
_INVOICES_RE = when_used(r"(?<![^\W_])(?:invoices|invs\.?)(?![^\W_])", re.IGNORECASE)
_LISTED_ID = when_used(r"[A-Z]{1,6}-\d{2,8}/\d{1,2}(?![\w/.-])|(?:[A-Z]{1,6}[-_/]?)?\d[A-Z0-9]*(?:[-_][A-Z0-9]*\d[A-Z0-9]*)*(?:" + _A_SUFFIX + r")?(?![\w%]|[.,]\d)", re.IGNORECASE)
_BETWEEN_LISTED = when_used(r"(?:\s{1,9}|\([^()\n]{0,60}\)|[$€£]\s?\d[\d,]*(?:\.\d\d)?|\d[\d,]*\.\d\d(?![\d.])|[,;&+#:/]|(?:and|or|nos?|numbers?)\b\.?|for(?=\s{1,3}(?:[$€£]|\d[\d,]*\.\d\d(?!\d))))", re.IGNORECASE)


def _listed_invoices(text: str) -> list[tuple[int, str]]:
    """The numbers after "invoices", each with where it stands. Not a year, a date, or what is counted ("invoices 120
    days past due")."""
    found = []
    for word in _INVOICES_RE.finditer(text):
        at, end = word.end(), min(len(text), word.end() + 400)
        while at < end:
            if between := _BETWEEN_LISTED.match(text, at, end):
                at = between.end()
                continue
            number = _LISTED_ID.match(text, at, end)
            if number is None or (_COUNTED.match(text, number.end()) and text[number.end() : number.end() + 1] != "/"):
                break
            written = number.group(0)
            if sum(ch.isdigit() for ch in written) < 3 or _NO_ID.fullmatch(written) or re.fullmatch(r"(?:19|20)\d\d", written):
                break
            found.append((at, _normalize_id(written)))
            at = number.end()
    return found


# After a label that says a number follows ("Invoice Number", "Invoice No.", "Invoice #", "Invoice ID"), the number is
# whatever stands there with a digit in it, whole: "17", "26-1187", "1YX4-KKQ1-4VJN", "SI/26/0118".
_LABELLED_ID = r"(?=[A-Z0-9#/.-]{0,40}\d)(?:[A-Z]{1,4}#)?[A-Z0-9]{1,30}(?:[/.-](?=[A-Z0-9/.-]{0,30}\d)[A-Z0-9]{1,30}){0,5}(?:" + _A_SUFFIX + r")?(?![A-Z0-9]|[.,/-]\d)"
# At most so many signs before the "#": each of a line of thousands could be the one.
_LABELLED_RE = when_used(
    _INVOICE_WORD + r"[\s#:._-]{0,200}(?:(?:reference|ref\.?)\s+)?(?:number(?![^\W_])|num(?![^\W_])|(?:nr|no)(?=[\s.:#_]|\d)|n(?=\.)|id\b|ref(?:erence)?\b|#)\.?[\s#:._-]*+(" + _LABELLED_ID + ")",
    re.IGNORECASE,
)
# What may stand after such a label and is no number of an invoice: a date, a phone number, an amount, "2 of 3", "4th".
_NO_ID = when_used(
    r"\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2})|\d{4}[/.-]\d{1,2}[/.-]\d{1,2}|\d{1,2}[/.-]?" + _MONTH + r"[/.-]?\d{2,4}|" + _MONTH + r"[/.-]?\d{1,4}(?:[/.-]\d{2,4})?|"
    r"(?:1-)?\d{3}[.-]\d{3}[.-]\d{4}|\d{1,2}/\d{1,2}|\d{1,5}\.\d{2}|\d{1,2}(?:st|nd|rd|th)|\d{1,2}(?:am|pm)|\d{1,3}x",
    re.IGNORECASE,
)
_COUNTED = when_used(r"[ \t]*(?:(?:of|/)[ \t]*\d|%|(?:pages?|copies|items?|lines?|days?|hours?|hrs?|weeks?|months?)\b)", re.IGNORECASE)
# A street under the title of an invoice: "1717 E Martin Luther King Blvd, Austin", "9801 Metric Blvd Suite 400".
_STREET = when_used(
    r"\d{1,6}[A-Z]?[ \t]+(?:[A-Z0-9][\w.'\u2019-]*,?[ \t]+){1,5}(?i:blvd|boulevard|st|street|ave?|avenue|rd|road|dr|drive|ln|lane|way|pkwy|parkway|hwy|highway|ct|court|"
    r"cir|circle|loop|plaza|pl|place|sq|square|trail|trl|ter|terrace|pike|row|close|crescent|estate)\b\.?"
    r"(?=[ \t]*(?:[,|\n]|$|(?i:suite|ste|unit|apt|floor|bldg|building|p\.?\s?o\.?\s+box)\b|#|[NSEW]{1,2}\b|[A-Z][A-Za-z]+,?[ \t]+[A-Z]{2}\b))"
)
# Alone on its line, or with only a date after it: what the line under a heading is when it is that heading's number.
_ALONE = when_used(r"[ \t]*[|,]?[ \t]*(?:\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}|\d{4}-\d{2}-\d{2}|" + _MONTH + r"\.?[ \t]+\d{1,2}\b[^\n]{0,8})?[ \t]*(?:\n|$)", re.IGNORECASE)
# A freight bill is known by its PRO number: "PRO Number: 071-448820", "PRO # 4418822071".
_PRO_RE = when_used(r"(?<![\w-])(?:PRO|Pro)[ \t]*(?:#|(?i:number|num|no)\b\.?)[\s#:.|-]*(?=(?:-?\d){7,12}(?![\w-]))([\d-]{7,14})")
# A credit memo's own number: "Credit memo CM-310 for invoice AF-2001", "Credit note no. 310", "CM-88.pdf".
CREDIT_RE = when_used(
    r"\bcredit\s+(?:memo(?:randum)?|note)" + _NUMBER_WORD + r"[\s#:.-]*(" + _INVOICE_ID + r")|(?<![\w-])(C[MN][-_]?\d{2,10}" + _ID_TAIL + r")(?![\w-])",
    re.IGNORECASE,
)
_ISO_DATE = when_used(r"\d{4}-\d{2}-\d{2}")


def _is_date(value: str) -> bool:
    """A real calendar date written year first ("2026-10-01"); "2025-47" and "4512-03" are invoice numbers."""
    if not _ISO_DATE.fullmatch(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True
INVOICE_BARE_RE = when_used(
    r"\b(INV(?:/\d{2,8}){1,3}|INV[-_]?\d{3,8}/\d{1,2}(?![\w/.-])|INV[-_]?(?:19|20)\d{2}(?:/\d{2,8}){1,2}(?![\d/])|(?:INV[-_]?\d{3,8}(?:[-_]\d{1,30})*|IN[-_]?\d{4,8}(?:[-_]\d{1,30})*)" + _ID_ENDING + r")\b", re.IGNORECASE
)
# A PO number runs on through its groups: contractors number theirs by the job ("24118-44", "24-1187", "24-118-031",
# "SC-24118-03"). Cut short, every PO on a job would be one PO.
_PO_RE = when_used(
    r"\b(?:purchase\s+order|p\.?o\.?)" + _NUMBER_WORD + r"[\s#:.-]*((?>(?:[A-Z]{1,4}-?)?\d{1,10}(?:-(?:[A-Z]{1,3}-?)?\d{1,8}){0,3}(?:[A-Z](?![\w-]))?))(?!\w|-\d)",
    re.IGNORECASE,
)
# What stands after "PO" and is no number of one: a day, a month, a phone number.
_NO_PO = when_used(
    r"\d{1,2}-\d{1,2}-(?:\d{4}|\d{2})|\d{4}-\d{1,2}-\d{1,2}|(?:0?[1-9]|1[0-2])-(?:19|20)\d{2}|\d{1,2}-?" + _MONTH + r"-?\d{2,4}|" + _MONTH + r"-?\d{1,4}(?:-\d{2,4})?|"
    r"(?:1-)?\d{3}-\d{3}-\d{4}",
    re.IGNORECASE,
)


def _po_numbers(text: str) -> list[str]:
    """The PO numbers a text names. "1001-1002" is a run of POs, by its first."""
    found = []
    for match in _PO_RE.finditer(text):
        value = match.group(1)
        if _NO_PO.fullmatch(value) or not re.search(r"\d{3}", value):
            continue
        run = re.fullmatch(r"(\d{4,10})-(\d{4,10})", value)
        if run and len(run.group(1)) == len(run.group(2)) and 0 < int(run.group(2)) - int(run.group(1)) < 100:
            value = run.group(1)
        found.append(_normalize_id(value))
    return _unique(found)


# An amount written European style ("4.210,50", "€48.000", "12,50"): thousands dots or decimal cents, so it
# reads the same with a currency mark or without.
# Every repeated group has a most: without one, a long run of figures and commas in a file took minutes to read.
_EU_FIGURE = r"[0-9]{1,3}(?:\.[0-9]{3}){1,8}(?:,[0-9]{2})?|[0-9]+,[0-9]{2}"
# India groups by lakhs: "1,20,000.00" is a hundred and twenty thousand, "12,34,567" twelve lakh and a bit. A list
# ("$25,50,100 gift cards", "pages 10,12,100") is written the same way, so it is one sum only with a rupee mark, INR,
# its cents or a total label, and never after "$", "€", "£", USD or EUR.
_LAKH_GROUPS = r"[0-9]{1,2}(?:,[0-9]{2}){1,6},[0-9]{3}"
_NOT_DOLLARS = r"(?<![$€£])(?<![$€£][\s(\-])(?<![$€£]\s\s)" + "".join(rf"(?<!{code})(?<!{code}\s)(?<!{code}\s\s)" for code in ("USD", "EUR", "GBP"))
_RUPEES_BEFORE = r"(?:(?<=₹)|(?<=₹\s)|(?<=₹\s\s)|(?<=Rs)|(?<=Rs[.\s])|(?<=Rs\.\s)|(?<=Rs\.\s\s)|(?<=INR)|(?<=INR\s)|(?<=INR\s\s))"
_LAKHS = (
    _RUPEES_BEFORE + _LAKH_GROUPS + r"(?:\.[0-9]{2})?|" + _NOT_DOLLARS + _LAKH_GROUPS + r"(?:\.[0-9]{2}|(?=[ \u00a0]?INR\b))"
)
# After a total label the cents may be left off.
_LAKHS_TOTAL = _NOT_DOLLARS + _LAKH_GROUPS + r"(?:\.[0-9]{2})?"
# Canadian dollars: "CA$1,200", "C$1,200", "CAD $1,200", "CDN$1,200". With no "$" the figure needs its thousands mark or
# cents, as "CAD 2024" is a drawing program.
# Mexican, Australian and New Zealand dollars and Swiss francs are written the same ways.
# Hong Kong, Singapore, Brazil and the rest too (money.SIGNS_OF, money.VAGUE).
_SIGN = r"(?<![A-Za-z])(?:HK|SG?|NT|R)\$|(?:JP|CN)?[¥￥]|[₹₩₪₺₱₫฿₦₽]|(?<![A-Za-z])(?-i:kr|zł|Kč|Rs\.?)"
# Rand and ringgit: "R 1,200.00", "RM450.00". Only before a figure with its cents, and not one like "R1.10" (a revision)
# or "RM 101" (a room). "R 1 200.00" is left alone rather than read as 1.
_RAND = (
    r"(?<![A-Za-z0-9.])(?-i:RM|R)(?=[ \u00a0]?(?:[0-9]{1,3}(?:,[0-9]{3}){1,8}\.[0-9]{2}|[0-9]{1,3}(?:\.[0-9]{3}){1,8},[0-9]{2}|"
    r"[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,8},[0-9]{2}|[0-9]{2,}\.[0-9]{2}|[0-9]+,[0-9]{2})(?![0-9]|[.,][0-9]))"
)
_OTHER_MARK = (
    r"(?:CA?|MX|AU?|NZ|(?:CAD|CDN|MXN|AUD|NZD|" + money.MORE_CODES + r")\s?)\$|" + _SIGN + r"|" + _RAND + r"|"
    r"(?:CAD|CDN|MXN|AUD|NZD|CHF)(?=\s*(?:[0-9]{1,3}(?:,[0-9]{3}){1,8}(?:\.[0-9]{2})?|[0-9]+\.[0-9]{2})(?![\w]|[.,]\d))|"
    # A code in capitals before a figure written as money: "DKK 4.500,00", "JPY 120,000". "try 1,000 times" is no lira.
    r"(?-i:" + money.MORE_CODES + r")(?=[ \u00a0]?(?:[0-9]{1,15}" + money.POINT + r"[0-9]{3}|" + _LAKH_GROUPS + r"(?:\.[0-9]{2})?|[0-9]{1,3}(?:[.,'][0-9]{3}){1,8}(?:[.,][0-9]{2})?|[0-9]+[.,][0-9]{2}|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,8},[0-9]{2})(?![\w]|[.,]\d))"
)
_KNOWN_CODE = r"USD|EUR(?:OS?)?|GBP|CAD|CDN|MXN|AUD|NZD|CHF"
_CODE = r"(?:" + _KNOWN_CODE + r"|(?-i:" + money.MORE_CODES + r"))"
# After a figure, codes that are also words or names are none before more capitals: "TRY OUR NEW PORTAL", "PHP Contracting".
_MORE_AFTER = r"(?-i:(?!(?:TRY|PHP|COP|AED|GHS|RON)\b[^\S\n]*[A-Z0-9])(?:" + money.MORE_CODES + r"))"
_CODE_AFTER = r"(?:" + _KNOWN_CODE + r"|" + _MORE_AFTER + r")"
# On the next line, a code belongs to the figure above only when it stands alone there: "HKD Trading Ltd" is a name.
_ALONE_BELOW = r"\s*(?=(?-i:" + money.MORE_CODES + r")[^\S\n]*(?:\n|\Z))"
# A sum in thousandths, as ``money.with_thousandths`` writes it.
_THOUSANDTHS = r"[0-9]{1,15}" + money.POINT + r"[0-9]{3}"
# "3 480,00": thousands apart by a space, read only with its cents.
_SPACED_FIGURE = r"[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3}){1,8},[0-9]{2}"
_MARK = r"(?:USD\s?\$|USD|US\$|" + _OTHER_MARK + r"|\$|EUR|€|GBP|£)"
# After a currency mark, cents are optional ("$48,000"). Not followed by a further digit group,
# so "$1,2345" is not read as $1.
AMOUNT_RE = when_used(
    r"(?<!\w)(?=[^\s\d|:,.()-])" + _MARK + r"\s*(" + _THOUSANDTHS + r"|" + _SPACED_FIGURE + r"|" + _LAKHS + r"|[0-9]{1,3}(?:,[0-9]{3}){1,8}(?:\.[0-9]{2})?|[0-9]+(?:\.[0-9]{2})?|"
    + _EU_FIGURE
    + r")(?![\w]|[.,]\d)"
)
# Without a currency mark a bare whole number ("total 3 items") is not an amount: it needs
# thousands separators or cents.
_BARE_FIGURE = _THOUSANDTHS + r"|" + _SPACED_FIGURE + r"|" + _LAKHS + r"|[0-9]{1,3}(?:,[0-9]{3}){1,8}(?:\.[0-9]{2})?|[0-9]+\.[0-9]{2}|" + _EU_FIGURE
_TOTAL_FIGURE = _LAKHS_TOTAL + r"|" + _BARE_FIGURE  # the same, after a total label
# The mark after the figure: "1.234,56 €", "845.50 USD", and in Quebec "1 240,50 $".
AMOUNT_AFTER_RE = when_used(r"(?<![\w.,/$€£-])(?=[0-9])(" + _BARE_FIGURE + r")(?:\s?(?:[€£円]|(?-i:kr|zł|Kč)(?!\w)|(?:" + _KNOWN_CODE + r")\b)|(?:[^\S\n]?|" + _ALONE_BELOW + r")" + _MORE_AFTER + r"\b|(?<=,\d\d)\s?\$(?!\s?\d))", re.IGNORECASE)
# A run of blanks keeps all it took ("*+") wherever two of them may stand side by side: else a label over a page of empty
# lines is tried with every way to share them out, which takes minutes. What comes next never starts with a blank.
AMOUNT_WORDS_RE = when_used(
    r"\b(?:amount(?:\s+(?:due|payable|owed|owing))?|total(?:\s+(?:amount|invoice))?(?:\s+(?:due|payable|amount))?|balance(?:\s+(?:due|owed|owing))?|grand\s+total|"
    r"net\s+(?:due|payable)|please\s+pay)\s*+(?:\(" + _CODE + r"\)\s*+)?[:\-]?\s*+" + _MARK + r"?\s*+"
    r"(" + _TOTAL_FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
# A table row read from a file ("Qty: Amount Due | Price: not listed | Ext: 250.00"): the label is one cell and
# its amount the next filled one, as the Page tab reads it.
AMOUNT_CELL_RE = when_used(
    r":\s*+((?:amount|total|balance)(?:\s+due)?|grand\s+total|net\s+due\s+this\s+(?:request|application|draw))\s*+(?:\|[^|:\n]*:\s*+not listed\s*+)*\|[^|:\n]*:\s*+" + _MARK + r"?\s*+"
    r"(" + _TOTAL_FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
# A workbook's own row for what is owed, "A10: Total Due | B10: not listed | D10: 510". Excel writes 510 and 4500.5
# without the cents, so here a whole figure counts: after one of these labels, and as the last thing on its row.
_SHEET_OWED_RE = when_used(
    r"\b[A-Z]{1,3}\d{1,7}(?: \([^)\n]{0,60}\))?:[ \t]*((?:total|amount|balance)[ \t]+due|net[ \t]+due[ \t]+this[ \t]+(?:request|application|draw)|invoice[ \t]+total|grand[ \t]+total|total[ \t]*\(?(?:£|€|\$|gbp\b)\)?)[ \t]*:?[ \t]*"
    r"(?:\|[^|:\n]*:[ \t]*not listed[ \t]*)*\|[^|:\n]*:[ \t]*" + _MARK + r"?[ \t]*"
    r"([0-9]{1,15}" + money.POINT + r"[0-9]{3}|" + _NOT_DOLLARS + _LAKH_GROUPS + r"(?:\.[0-9]{1,2})?|[0-9]{1,3}(?:,[0-9]{3}){1,8}(?:\.[0-9]{1,2})?|[0-9]{1,9}(?:\.[0-9]{1,2})?)(?=(?:[ \t]*\|[^|:\n]*:[ \t]*not listed)*[ \t]*$)",
    re.IGNORECASE | re.MULTILINE,
)
# A workbook's total of 372.5 is 372.50: after its label on the same row, with only empty cells between.
_SHEET_ONE_DECIMAL = when_used(
    r"(\b[A-Z]{1,3}\d{1,7}(?: \([^)\n]{0,60}\))?:[ \t]*(?:(?:grand|invoice)[ \t]+)?(?:total(?:[ \t]*\(?(?:£|€|\$|gbp\b)\)?)?|(?:amount|balance)[ \t]+due)[ \t]*:?[ \t]*"
    r"(?:\|[^|:\n]*:[ \t]*not listed[ \t]*)*\|[^|:\n]*:[ \t]*" + _MARK + r"?[ \t]*[0-9][0-9,]{0,11}\.[0-9])(?=[ \t]*(?:\||\(=|$))",
    re.IGNORECASE | re.MULTILINE,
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
# Or an hour of it: "by 5pm Monday", "by noon on Tuesday", "no later than 5:00 PM CST on January 15, 2027".
_HOUR = (
    r"(?:(?:\d{1,2}(?:[:.]\d{2})?[ \t]*(?:a\.?m\.?|p\.?m\.?)(?!\w)|\d{1,2}:\d{2}(?!\d)|noon|midday|midnight|lunch(?:time)?)"
    r"(?:[ \t]*\(?(?:[ECMP][SD]?T|GMT|UTC|BST|CET|(?:eastern|central|mountain|pacific)(?:[ \t]+time)?)\b\)?)?)"
)
_BEFORE_DAY = r"(?:(?:" + _DAY_END + "|" + _HOUR + r")[ \t]*,?[ \t]+(?:on[ \t]+|of[ \t]+)?)?" + _WEEKDAY_BEFORE
# A day named by its place in the month or the week: "the 5th", "the 1st of next month", "next Wednesday", "the end of the
# week". Only where the sentence goes on or ends after it: "the 5th floor", "the 2nd quarter", "month-end close" are no days.
_THEN = r"(?=[ \t]*(?:$|[\n.,;:!?)|]|(?:so|and|or|if|to|at|for|please|when|because|since|as|in|but|thanks|thank|with|via|by|on|unless|without|it|we|i|you|would|works|is)\b))"
_NTH_DAY = (
    r"(?:the[ \t]+)?(?:\d{1,2}(?:st|nd|rd|th)|first|last[ \t]+day)[ \t]+(?:day[ \t]+)?of[ \t]+(?:(?:the|this|next|each|every)[ \t]+month|" + _MONTH + r"(?:,?[ \t]+\d{4})?)" + _THEN + "|"
    r"the[ \t]+\d{1,2}(?:st|nd|rd|th)" + _THEN
)
_NAMED_DAY = (
    r"(?:this[ \t]+coming|this|next|coming)[ \t]+(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day\b|"
    r"(?:the[ \t]+)?end[ \t]+of[ \t]+(?:the[ \t]+|this[ \t]+|next[ \t]+|last[ \t]+(?=week|month|year))?(?:(?:week|month|year)|" + _MONTH + r")" + _THEN + r"|(?:month|year)[ \t-]?end" + _THEN + r"|(?:EOW|EOM|EOY)\b"
)
# "Due on October 12", "due on or before", "due date of", "due no later than" are all read as "due October 12".
_NO_LATER = r"(?:on\s+or\s+before|not?\s+later\s+than)"
_OWED_BY = (
    r"(?:payment\s+due|due)(?:\s+date|\s+in\s+full|\s+for\s+payment|\s+and\s+payable)?(?:\s+(?:is|was|of))?(?:\s+(?:" + _NO_LATER + r"|on|by|before|at(?=\s+(?:the\s+)?(?:end\s+of|(?:month|year)[ \t-]?end))))?|"
    r"(?:payable|to\s+be\s+paid)(?:\s+in\s+full)?\s+(?:" + _NO_LATER + r"|on|by|before|at(?=\s+(?:the\s+)?(?:end\s+of|(?:month|year)[ \t-]?end)))"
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
    + _NTH_DAY + "|" + _NAMED_DAY + "|"
    # "By COB on the 8th": the end of a day that is named, and never of the day it was sent.
    + _DAY_END + r"(?![ \t]*,?[ \t]*(?:on|of|the|next|this|in)\b)|(?<!days of )today|tomorrow|(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day|(?:Mon|Tues?|Wed|Thu(?:rs?)?|Fri)\b)"
)
# "Past due since October 15" counts only for the bill it is said of (_late_since), and is no day to do a task by.
DUE_RE = when_used(r"\b(?:(?P<owed>(?:past[ \t-]+due|overdue)\s+since|" + _OWED_BY + ")|" + _ASKED_BY + r"|before)\s*+[:\-]?\s*+" + _BEFORE_DAY + _DUE_DAY.replace("(", "(?P<day>", 1), re.IGNORECASE)
# What a sentence that asks says ("I need it before the 5th"), and what one that promises or expects does ("we will ship
# it by Friday", "expected to arrive by Dec 23"), which sets the reader no day.
_ASKING = when_used(r"(?i)\b(?:please|kindly|needs?|must|has\s+to|have\s+to|can\s+you|could\s+you|would\s+you|will\s+you|requires?|required|remember|make\s+sure|let\s+(?:me|us)\s+know|if|unless|deadline)\b")
_TO_DO = when_used(r"(?i)\b(?:due|pay|payable|return|send|submit|approve|respond|reply|sign|complete|get|remit)\b")
_NOT_YET = when_used(r"(?i)\b(?:not|never|nothing|don['\u2019]t|didn['\u2019]t|won['\u2019]t)\b")  # "do not pay before Friday" says when, not by when
_WAS_DUE = when_used(r"(?i)\b(?:past[ \t-]+due|overdue)\s+since\b|\b(?:was|were)\s+(?:due|payable)\b|\b(?:came|fell)\s+due\b|\bdue(?:\s+date)?\s+was\b")
# "It came due yesterday", "was due last Friday".
_FELL_DUE = when_used(r"(?i)\b(?:(?:was|were)\s+(?:due|payable)|(?:came|fell)\s+due)\s+(?:on\s+)?(yesterday|last\s+(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day)\b")
_PROMISED = when_used(
    r"(?i)\b(?:(?:we|i|they|he|she|it)(?:'ll|\u2019ll|\s+will|\s+(?:expect|plan|hope|aim)\s+to|\s+should)|(?:will|should|(?:is|are)\s+(?:expected|scheduled|estimated|due)\s+to|(?:expected|scheduled|estimated)\s+to)\s+"
    r"(?:be\s+)?(?:arriv\w*|ship\w*|deliver\w*|land|reach|there|ready|done|complete\w*|released|posted|sent|paid))\b"
)
# What a request says ("send it before Friday"), where "before" is a deadline too.
_ASKED_RE = when_used(r"\b(?:" + _OWED_BY + "|" + _ASKED_BY + r"|before)\s*+[:\-]?\s*+" + _BEFORE_DAY + _DUE_DAY.replace("(", "(?P<day>", 1), re.IGNORECASE)
# "Completed by December 4", "were shipped by Friday": when something was done. Not "must be received by", nor
# "needed by", which ask.
_WAS_DONE = when_used(r"(?i)\b(?:was|were|been)\s+(?:\w+ly\s+)?\w+\s*$")
_DONE = when_used(r"(?i)\b(?!need|require|request|expect|want|due)\w+(?:ed|en|wn|ilt)\s*$")
# "Pay within 10 days (Oct 1)": the day the terms come to, worked out by the sender.
_DAYS_WORKED_OUT = when_used(r"(?i)\b(?:within|in|net)\s+\d{1,3}(?:\s+(?:calendar\s+)?days?)?\s*\(\s*(?:(?:by|on|i\.?e\.?,?)\s+)?(" + _DUE_DAY[1:] + r"\s*\)")
_FOR_THE_BILL = when_used(r"(?i)\b(?:pay\w*|paid|due|net|terms|remit\w*)\b")
_NOT_FOR_THE_BILL = when_used(r"(?i)\b(?:disput\w*|return\w*|claims?|report\w*|notify|cancel\w*|deliver\w*|if|unless|discount|save)\b|%")
_DISCOUNT = when_used(r"(?i)\bdiscount\b|\d\s*%\s*off\b|\bto\s+save\b")

# What a figure on an invoice is called when it is what is to be paid. "Previous balance due" isn't.
_FIGURE = _MARK + r"\s*(?:" + _THOUSANDTHS + r"|" + _SPACED_FIGURE + r"|" + _LAKHS_TOTAL + r"|[0-9]{1,3}(?:,[0-9]{3}){1,8}(?:\.[0-9]{2})?|[0-9]+(?:\.[0-9]{2})?|" + _EU_FIGURE + r")|" + _TOTAL_FIGURE
_LABEL_END = (
    r"[ \t]*+(?:\([^()\n]{1,14}\)[ \t]*+)?(?:(?:is|of|now|today)\b[ \t]*+){0,2}"
    r"(?:(?:by|on|before)\b[^:$€£|\n]{4,28}?)?[:=\-\u2013]?\s*+"
)
OWED_RE = when_used(
    r"(?<![\w-])(?=[abcilmnoprt])(?P<not>(?:previous|prior|past|last|old|opening|original|minimum|min\.?)\s+(?:statement\s+)?)?"
    r"(?P<label>(?:(?:total|net|current|invoice|outstanding|remaining|new|account)\s+){0,3}"
    r"(?:(?:amount|balance|total|payment|premium)\s+(?:now\s+)?(?:due|payable|owing|owed|outstanding)(?:[ \t]+by[ \t]+you)?|(?:amount|total|balance)\s+to\s+(?:pay|be\s+paid)|net\s+(?:due|payable)(?:\s+this\s+(?:request|application|draw))?|(?:retainage|retention)\s+now\s+(?:due|payable)|now\s+(?:payable|to\s+pay))"
    r"|(?:please\s+)?pay\s+this\s+amount)" + _LABEL_END + r"(?P<figure>" + _FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
_ANY_DATE_SAID = r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|" + _MONTH + r"\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}[\s-]+" + _MONTH + r"\.?,?[\s-]+\d{2,4}"
# "Please remit $900.00 by October 1, 2026": the day that goes with the sum asked for.
_PLEASE_BY = when_used(r"(?:^|(?<=[.!|:]))[ \t]{0,20}please[ \t]+(?:pay|remit)[ \t]+(?P<figure>" + _FIGURE + r")[ \t]+by[ \t]+(?P<day>" + _ANY_DATE_SAID + r")[ \t]*\.?[ \t|]*$", re.IGNORECASE | re.MULTILINE)
# "Total due $412.87 on 2027-01-08": the sum that is due and, straight after it, the day.
_DUE_ON = when_used(r"(?:^|(?<=[.!|:]))[ \t]{0,20}(?:total|amount|balance)[ \t]+due[ \t]*+:?[ \t]*+(?P<figure>" + _FIGURE + r")[ \t]+(?:on|by)[ \t]+(?P<day>" + _ANY_DATE_SAID + r")[ \t]*\.?[ \t|]*$", re.IGNORECASE | re.MULTILINE)
# A row of a schedule that says it is paid: its day is nobody's to pay by.
_PAID_ROW = when_used(r"\(paid\)|\|[ \t]*(?:[^|:\n]{0,30}:[ \t]*)?paid(?:[ \t]+in[ \t]+full)?[ \t]*(?=\||$)", re.IGNORECASE)
# "TOTAL AMOUNT TO PAY | $212.50": the same label and its sum, in two cells of a row of their own.
_TO_PAY_ROW = when_used(r"^[ \t]*(?:(?:total[ \t]+)?amount[ \t]+to[ \t]+(?:pay|be[ \t]+paid)|(?:retainage|retention)[ \t]+now[ \t]+(?:due|payable))[ \t]*:?[ \t]*\|[ \t]*(?P<figure>" + _FIGURE + r")[ \t|]*$", re.IGNORECASE | re.MULTILINE)
# "PLEASE PAY   $787.92", "Please remit by 15 December 2026   $1,515.00": a sentence of its own, the sum at the end of its line.
# Not "For rush delivery please remit $40.00".
# After a dash too when the sum stands in the next box: "PREPAID & ADD - PLEASE PAY | USD 412.60".
_PLEASE_RE = when_used(
    r"(?:(?:^|(?<=[.!|:]))[ \t]{0,20}(?P<label>please\s+(?:pay|remit))\b|(?<= [-\u2013\u2014] )please\s+(?:pay|remit)\b(?=[ \t]*\|))[ \t]*+\|?"
    + _LABEL_END + r"(?P<figure>" + _FIGURE + r")(?=[ \t|]*$|[ \t]+by[ \t]+(?:" + _ANY_DATE_SAID + r")[ \t]*\.?[ \t|]*$)",
    re.IGNORECASE | re.MULTILINE,
)
_DAY_AND_MONTH = when_used(r"\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"|" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?", re.IGNORECASE)
# The total printed under a subtotal: what the lines, the discount and the tax come to.
_SUBTOTAL_RE = when_used(r"(?i)\bsub-?\s?total\b")
_TOTAL_RE = when_used(
    r"(?<![\w-])(?<!sub )(?P<label>(?:grand\s+|invoice\s+)?total(?:\s+amount)?(?:\s+\(?inc(?:l|luding|l\.|\.)?\s+(?:of\s+)?(?:vat|tax|gst)\)?)?)"
    + _LABEL_END + r"(?P<figure>" + _FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
# The figure a whole invoice comes to, by its own name, wherever it is printed: "Invoice Total", "Final amount".
_FINAL_RE = when_used(
    r"(?<![\w-])(?P<label>(?:invoice|bill|credit|final|grand)\s+total(?:\s+amount)?|final\s+amount|(?:total|net)\s+invoice(?:\s+(?:amount|value|total))?|"
    r"invoice\s+amount|total\s+(?:for\s+|of\s+)?this\s+invoice)" + _LABEL_END + r"(?P<figure>" + _FIGURE + r")(?![\w]|[.,]\d)",
    re.IGNORECASE,
)
_MORE_FIGURES = when_used(r"[ \t|]*(?:" + _MARK + r"?[ \t]*\d|(?:lbs?|kgs?|hrs?|hours?|units?|pcs|pieces|ea|miles?|cases|pallets|%)(?!\w))", re.IGNORECASE)
# The balance a statement or a card bill comes to, beside which "Minimum payment due" isn't what is owed. An insurance
# policy's balance is what its later instalments come to.
_WHOLE_BALANCE_RE = when_used(r"\b(?:new|statement|current|closing|ending|outstanding|total|account)\s+balance\b", re.IGNORECASE)
# "Purchases over $10,000 need two signatures": a limit, no amount of anything.
_LIMIT_RE = when_used(
    r"\b(?=[abdefgilmotu])(?:over|above|under|below|exceed(?:s|ing)?|(?:more|less|greater|fewer)\s+than|at\s+least|up\s+to|in\s+excess\s+of|threshold(?:\s+of)?|limit\s+of|discount\s+of)\s+(?=" + _MARK + r"?\s*\d)",
    re.IGNORECASE,
)
# Insurance cover, a deductible or a credit limit ("Each occurrence | $1,000,000"): how far someone is covered or may
# borrow, never a sum to pay. Left out of the amounts unless the same figure is also printed as something else.
_COVER_RE = when_used(
    r"\b(?=[cdeglmps])(?:each\s+(?:occurrence|accident|claim)|per\s+occurrence|general\s+aggregate|comp/op\s+agg|policy\s+limit|(?:coverage|liability)\s+limit|limits?\s+of\s+(?:liability|insurance)|"
    r"combined\s+single\s+limit|med(?:ical)?\s+exp(?:ense)?|damage\s+to\s+rented\s+premises|personal\s*(?:&|and)\s*adv(?:ertising)?\s+injury|sum\s+insured|credit\s+(?:limit|line))"
    r"\b(?:\s*\([^)\n]{0,30}\))?(?:\s*(?:limit|amount|of|is|[:|=\u2013-]))*\s*(?=" + _MARK + r"?\s*\d)|(?<!tax )(?<!tax-)\bdeductible\s*[:|]\s*(?=" + _MARK + r"?\s*\d)",
    re.IGNORECASE,
)
# Not tried from inside a run of figures that no comma, point or space breaks within three: what matches there matches
# from the run's start, and trying each place took minutes on a very long run.
_COVER_AFTER_RE = when_used(r"(?!(?<=[0-9])[0-9](?![0-9]{0,2}[ \u00a0\u202f,.]))(?P<figure>" + _FIGURE + r")\s*(?:each|per)\s+(?:occurrence|accident)\b", re.IGNORECASE)
# What each of its matches ends in, looked for first: it is tried at every figure, and nearly no text has one.
_SAYS_COVER = when_used(r"(?:each|per)\s+(?:occurrence|accident)\b", re.IGNORECASE)
# A certificate of insurance shows a contractor's cover and asks for nothing.
_CERTIFICATE_RE = when_used(r"^\W{0,9}(?:acord\W{1,4})?certificate\s+of\s+(?:(?:liability|property)\s+)?insurance\W*(?:\||$|date\b)", re.IGNORECASE | re.MULTILINE)
_BILLS_RE = when_used(r"\b(?:invoice|premium\s+due|amount\s+due|balance\s+due|total\s+due)\b", re.IGNORECASE)
# Figures that are not what is owed, however large, by what they are called.
_NOT_OWED_RE = when_used(
    r"\b(?=[abcdeijloprsty])(?:credit\s+(?:limit|line)|limit\s+of\s+liability|available\s+credit|(?:previous|prior|opening|last|policy)\s+(?:statement\s+)?balance|"
    r"balance\s+(?:brought\s+)?forward|payments?\s+received|last\s+payment|amount\s+paid|paid\s+to\s+date|deposits?\s+(?:received|paid)|"
    r"less:?\s+(?:deposits?|payments?|retainage|prepayments?)|year[\s-]+to[\s-]+date|ytd|"
    # What a job comes to, beside what this invoice asks for: "Contract price", "Completed to date", "Budget".
    r"(?:sub)?contract\s+(?:price|sum|amount|value|total|completed)|previously\s+(?:paid|billed)|(?:completed|earned|billed|invoiced|stored)\s+to\s+date|job[\s-]to[\s-]date|"
    r"(?:original|revised|total|approved|project)\s+(?:budget|estimate|contract)|retainage\s+(?:held|to\s+date))\b[^\d\n]{0,40}?(?=" + _MARK + r"?\s*\d)",
    re.IGNORECASE,
)

# A table's headings, then its one row, as a web page's table reads once its tags are gone: "Bill date Due date
# 12/05/2026 01/04/2027". Each heading is one of these, and what may stand under it.
_ANY_DATE = (
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|" + _MONTH + r"\.?\s+\d{1,2},?\s+\d{4}|"
    r"\d{1,2}[\s-]+" + _MONTH + r"\.?,?[\s-]+\d{2,4}"
)
# A bill's day said as when the money is taken or falls due: "will be collected on 1 March", "DD on 17 Dec 2026",
# "fall due on the March quarter day, 25 March 2027". Read only when no other day is given.
_FIXED_DAY = when_used(
    r"(?:\b(?:direct\s+debit|payment|amount)\b[^\n|.]{0,30}?\b(?:will|to)\s+be\s+(?:collected|taken|debited)\b[^\n|.]{0,30}?\bon|\b(?<!last )(?<!previous )DD\s+on|"
    r"\bfalls?\s+due\s+on(?:\s+the\s+[a-z]+\s+quarter\s+day,?)?)[\s:]*(?:\|[ \t]*(?:[^|:\n]{0,60}:[ \t]*)?)?(?P<day>" + _ANY_DATE + r")",
    re.IGNORECASE,
)
_DAY_CELL = when_used(_ANY_DATE, re.IGNORECASE)
_COLUMNS = (
    (r"(?:invoice|inv\.?|bill|pro)\s*(?:#|no\.?(?!\w)|number|id\b)", r"(?=[\w/.-]*\d)[\w/.-]+"),
    (r"(?:(?:customer|cust\.?|client|your)\s+)?p\.?o\.?(?:\s*(?:#|no\.?(?!\w)|number))?", r"(?=[\w/.-]*\d)[\w/.-]+"),
    (r"(?:customer|account|order|reference|ref\.?)\s*(?:#|no\.?(?!\w)|number|id\b)", r"[*\w/.-]+"),
    (r"(?:payment\s+|net\s+)?due\s+date|date\s+due|(?:(?:invoice|inv\.?|bill(?:ing)?|statement|issued?|order|ship(?:ping|ped)?|service|posting)\s+)?date|tax\s+point", _ANY_DATE + "|" + _MONTH_DAY + r"(?![ \t]*,?[ \t]*\d)"),
    (r"(?:(?:total|invoice)\s+)?(?:amount|balance)(?:\s+due)?|(?:grand\s+)?total(?:\s+amount)?(?:\s+due)?", _FIGURE),
    (r"(?:payment\s+)?terms", r"net\s*-?\s*\d+(?:\s+days)?|due\s+(?:up)?on\s+receipt|\d+/\d+,?\s+net\s+\d+"),
)
# Where a label can start: not in a word nor after "#", and at one of the letters they start with. Looked at first, as the
# labels themselves were tried at every letter of every text, which took half the time of reading its tables.
_LABEL_STARTS = r"\b(?=[abcdginoprsty])(?<!#)"
_COLUMN_LABELS = tuple(when_used(label, re.IGNORECASE) for label, _under in _COLUMNS)


def _value_patterns(before: str) -> tuple[re.Pattern[str], ...]:
    """A value of each column, after ``before``: made once, as every file and email is read with them."""
    return tuple(when_used(before + "(" + under + r")(?![\w/]|[.,]\d)", re.IGNORECASE) for _label, under in _COLUMNS)


_VALUE_NEXT = _value_patterns(r"[\s|]*")
_VALUE_IN_WORDS = _value_patterns(r"(?<![\w/.,-])")
_VALUE_NEXT_ALONE = _value_patterns(r"[\s|]*(?<![\w/.,-])")
_VALUE_FURTHER_ON = _value_patterns(r"[\s|]*[^\n]{0,40}?(?<![\w/.,-])")
_HEADING = when_used("|".join(f"(?P<c{n}>{label})" for n, (label, _under) in enumerate(_COLUMNS)), re.IGNORECASE)
# Headings of a row of boxes that name a day or a figure, whichever stands under them: "PAYMENT DUE" over "January 5, 2027".
_DUE_BOX = (r"(?:payment|net|now)\s+due|due(?:\s+(?:by|on))?|pay(?:able)?\s+by", _ANY_DATE)
_BOXES = tuple((when_used(label, re.IGNORECASE), when_used(under, re.IGNORECASE)) for label, under in (*_COLUMNS, _DUE_BOX))
# The rows that say what an invoice is: a number or a day it is due. Any other table is left alone.
_SAYS_WHICH = when_used(r"(?:invoice|inv\.?|bill|pro)\s*(?:#|no\.?|number|id)|.*\bdue\b.*|pay(?:able)?\s+by", re.IGNORECASE)
# The words of headings that aren't known, between those that are: "Invoice # Customer Invoice Date Due Date Amount".
_ONE_HEADING = when_used(_LABEL_STARTS + r"(?:" + "|".join(label for label, _under in _COLUMNS) + r")(?!\w)", re.IGNORECASE)
_HEADING_WORDS = when_used(r"(?:[\s|]+[A-Z][A-Za-z.&/#()'-]{0,20}(?!\w)){0,3}[\s|]+")
# A total's label alone in a cell, its figure in a later one: "(empty) | (empty) | Invoice Total | 4,862.13".
_TOTAL_CELL = when_used(
    r"(?:(?:invoice|bill|credit|final|grand|order)\s+)?total(?:\s+(?:amount|invoice|payable|due))*|final\s+amount|(?:invoice|total|net)\s+amount|(?:amount|balance|net)\s+(?:due|payable|owing)(?:\s+by\s+you)?|now\s+(?:payable|to\s+pay)|"
    r"total\s+(?:for\s+)?this\s+invoice|(?:please\s+)?pay\s+this\s+amount|please\s+(?:pay|remit)", re.IGNORECASE)
_MONEY_CELL = when_used(r"(?:" + _MARK + r"\s*)?-?(?:" + _FIGURE + r")(?:(?<=,\d\d)\s?\$)?", re.IGNORECASE)
# What may follow such a label in its cell: "Balance due by 12/28/2026", "Total in USD".
_LABEL_DAY = when_used(r"\s+(?:by|on|before)\s+(?:" + _ANY_DATE + r")$", re.IGNORECASE)
_HEADINGS = when_used(_LABEL_STARTS + r"(?:(?:" + "|".join(label for label, _under in _COLUMNS) + r")(?!\w)[:\s|]+){2,8}", re.IGNORECASE)
# A label and its value alone in a row, as a file's block of them reads: "Balance payable | $2,118.40". The cells may be
# named after the worksheet's ("A3: Due date | B3: 2027-01-08") or the block's first row ("Ref #: Pay by | KP-1: 11/15/2026").
_PAIR = when_used(r"^(?:[^|:\n]{1,60}:[ \t]*)?([A-Za-z][A-Za-z.# /-]{2,40}?)[ \t]*:?[ \t]*\|[ \t]*(?:[^|:\n]{1,60}:[ \t]*)?([^|\n:]{1,60})$", re.MULTILINE)
_PAIR_LABEL = when_used(
    r"(?:invoice|inv\.?|bill|(?:(?:customer|cust\.?|client|your)\s+)?p\.?o\.?|purchase\s+order|credit\s+(?:memo|note))\s*(?:#|no\.?|num\.?|number)?|(?:invoice|inv\.?)\s+ref(?:erence)?\.?|"
    r"(?:(?:invoice|inv\.?|bill(?:ing)?|issue)\s+)?date|(?:payment\s+)?due(?:\s+(?:date|by|on))?|date\s+due|"
    r"(?:pay(?:ment)?|remit|respond)\s+by|(?:sub-?\s?|grand\s+|invoice\s+)?total(?:\s+(?:amount\s+)?(?:due|payable))?|"
    r"(?:(?:total|net|current|outstanding)\s+)?(?:amount|balance)\s+(?:now\s+)?(?:due|payable|owing|owed|outstanding)(?:\s+by\s+you)?|balance\s+to\s+pay|now\s+(?:payable|to\s+pay)|pay\s+this\s+amount|"
    r"final\s+amount|(?:credit|final)\s+total|(?:invoice|total)\s+amount|net\s+(?:due|payable)|total\s+(?:for\s+)?this\s+invoice|"
    r"credit\s+limit|previous\s+balance|(?:total\s+)?policy\s+balance|minimum\s+(?:amount|payment)\s+due|payments?\s+received|deposits?\s+received|year[\s-]to[\s-]date",
    re.IGNORECASE,
)
_MONEY_LABEL = when_used(r"(?i)total|amount|balance|limit|received|year|net\s|minimum")
# A worksheet's label in one cell and its value in the next, with more cells after: "A1: Invoice number | B1: SF-11802 | …".
_LABEL_CELL = when_used(
    r"(?:^|\|)[ \t]*[A-Z]{1,3}\d{1,6}:[ \t]*(inv(?:oice|\.)?[ \t]*(?:number|no\.?|num\.?|#|ref(?:erence)?\b\.?)|(?:payment[ \t]+)?due[ \t]+date|date[ \t]+due|p\.?o\.?[ \t]*(?:number|no\.?|#))"
    r"[ \t]*:?[ \t]*\|[ \t]*[A-Z]{1,3}\d{1,6}:[ \t]*([^|\n]{1,60})",
    re.IGNORECASE | re.MULTILINE,
)
# An account number has digits in it (at least four); "account statement" and "account manager" are words.
_ACCOUNT_NUMBER = r"(?=(?:[A-Z]*\d){4})[A-Z0-9]{6,34}\b"
ACCOUNT_RE = when_used(
    r"\b(?:account(?:\s+(?:number|no\.?))?|acct\.?(?:\s+(?:number|no\.?))?|a/c|iban)[\s#:]*(" + _ACCOUNT_NUMBER + ")",
    re.IGNORECASE,
)
ROUTING_RE = when_used(
    r"\b(?:routing(?:\s+number)?|aba|sort\s+code)[\s#:]*(\d{6,9})\b",
    re.IGNORECASE,
)
VENDOR_RE = when_used(
    r"\b(?:from|vendor|supplier|bill\s+from|sold\s+by|remit\s+to)\s*[:\-]\s*([A-Z][A-Za-z0-9&.,' \-]{2,60})",
)
ATTACHMENT_MENTION_RE = when_used(
    # Not what is kept elsewhere: "the finished document is attached to your account", "to the envelope", "to the transaction".
    r"\b(attached(?!\s+(?:to|on|in)\s+(?:your|the|its)\s+(?:[\w-]+\s+){0,2}?(?:account|profile|envelope|transaction|portal|case|ticket|record)\b)|attachment|enclosed|"
    r"please\s+see\s+attached|see\s+the\s+attached)\b",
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
BANK_SECRET_RE = when_used(
    r"\b(?=[acdimrsv])(?:"
    r"\b(?P<routing>(?:routing|aba)(?:\s+(?:number|no\.?|#))?|sort\s+code)" + _SECRET_LABEL_END
    + r"(?:\d{6,9}\b|\d{3}[ -]\d{3}[ -]\d{3}(?![\d-])|\d{2}[ -]\d{2}[ -]\d{2}(?![\d-]))|"
    r"\b(?P<account>(?:account|acct\.?|a/c)(?:\s+(?:number|no\.?|#))?)" + _SECRET_LABEL_END
    + r"(?:" + _ACCOUNT_NUMBER + "|" + _grouped(6) + r"|[A-Z]{2}\d{2}(?:[ -][A-Z0-9]{4}){2,7}(?:[ -][A-Z0-9]{1,3})?\b)|"
    r"\b(?P<iban>iban)" + _SECRET_LABEL_END
    + r"[A-Z]{2}\d{2}(?:[A-Z0-9]{10,30}\b|(?:[ -][A-Z0-9]{4}){2,7}(?:[ -][A-Z0-9]{1,3})?\b)|"
    r"\b(?P<card>(?:(?:credit|debit)\s+)?card|visa|mastercard|amex)(?:\s+(?:number|no\.?|#))?" + _SECRET_LABEL_END
    + r"(?:\d{12,19}\b|" + _grouped(12) + r"))",
    re.IGNORECASE,
)


_ONES = {word: n for n, word in enumerate("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), 1)}
_TENS = {word: 10 * n for n, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_A_NUMBER_WORD = r"(?:" + "|".join(sorted([*_ONES, *_TENS], key=len, reverse=True)) + r")"
_SCALES = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_NUMBER_WORDS = r"(?:(?:a|an)\s+(?:hundred|thousand|million|billion)|" + _A_NUMBER_WORD + r")(?:(?:[\s-]+(?:and[\s-]+)?)(?:" + _A_NUMBER_WORD + r"|hundred|thousand|million|billion)){0,40}"  # no figure has more
# Before the words, so they are only the end of a figure: "a few hundred and fifty", "half a million", "one point two million".
_MORE_BEFORE = when_used(r"(?i)(?:\b(?:half|point|hundred|thousand|million|billion)(?:\s+and)?|\d)[\s-]*$")
_BETWEEN_WORDS = when_used(r"[\s-]+")
_SUM_IN_WORDS = when_used(r"(?i)\b(?<![\w-])(?P<whole>" + _NUMBER_WORDS + r")\s+(?P<unit>dollars|pounds)\b(?:\s+and\s+(?P<cents>" + _NUMBER_WORDS + r")\s+(?:cents|pence)\b)?")
_ORDINALS = dict(zip("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth thirtieth".split(), [*range(1, 21), 30]))
_DAY_IN_WORDS = when_used(r"(?i)\b(?:(?P<tens>twenty|thirty)[\s-]?)?(?<![a-z])(?P<nth>" + "|".join(_ORDINALS) + r")(?=\s+(?:of\s+)?(?P<month>january|february|march|april|may|june|july|august|september|october|november|december)\b)\s+(?:of\s+)?")


def _counted(words: str) -> int | None:
    """What the words come to, or None when they are more than one figure: "one thousand and two thousand"."""
    total = part = 0
    last = 0
    for word in re.findall(r"[a-z]+", plain_letters(words)):
        if word == "hundred":
            part = (part or 1) * 100
        elif scale := _SCALES.get(word):
            if last and scale >= last:
                return None
            total, part, last = total + (part or 1) * scale, 0, scale
        else:
            part += _ONES.get(word, _TENS.get(word, 0))
    return total + part


def in_figures(text: str) -> str:
    """The text with a sum or a day written in words put in figures: "eleven hundred and forty dollars" is "$1,140",
    "the eighth of January" is "the 8 January"."""

    def money(found: re.Match[str]) -> str:
        cents = _counted(found["cents"]) if found["cents"] else None
        whole = _counted(found["whole"])
        if len(_BETWEEN_WORDS.split(found["whole"])) > 40:
            return found[0]  # the end of a longer row of such words, which is no figure
        if whole is None or _MORE_BEFORE.search(found.string, max(0, found.start() - 20), found.start()):
            return found[0]
        mark = "$" if plain_letters(found["unit"]) == "dollars" else "\u00a3"
        return f"{mark}{whole:,}" + (f".{cents:02d}" if cents is not None else "")

    def day(found: re.Match[str]) -> str:
        return f"{_TENS.get(plain_letters(found['tens'] or ''), 0) + _ORDINALS[plain_letters(found['nth'])]} "

    low = (text or "").lower()
    if "dollar" in low or "pound" in low:
        text = _SUM_IN_WORDS.sub(money, text)
    if any(word in low for word in ("st of ", "nd of ", "rd of ", "th of ", "first ", "second ", "third ", "th ")):
        text = _DAY_IN_WORDS.sub(day, text)
    return re.sub(r"(?i)\b(by|before|on) the (?=\d{1,2} (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))", r"\1 ", text) if text else text


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Tags inside a line of text. A browser shows no space for them, so "b<span></span>ank" reads "bank".
_INLINE_TAG_RE = when_used(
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


# Between two cells of a row while a page is turned into text; a tab in the end, which reads as a space does.
_CELL = "\x1f"
_TABLE_TAG = when_used(r"<(/?)(table|tr|td|th)\b[^<>]*>", re.IGNORECASE)
_DEEPEST_TABLE = 40  # tables inside tables past this are read as the text they hold


def _rows_in_lines(html: str) -> str:
    """The text with each row of a table on a line of its own and its cells set apart. A page laid out in a table (a
    newsletter's columns, a cell with paragraphs in it) keeps the lines its cells have."""
    if "<t" not in html and "<T" not in html:
        return html
    rows: list[dict] = []  # the rows being read, one for each table inside another
    out: list[str] = []
    depth = at = 0

    def add(text: str) -> None:
        (rows[-1]["text"] if rows else out).append(text)

    def end_cell() -> None:
        row = rows[-1]
        row["cells"].append("".join(row["text"]))
        row["text"] = []

    def end_row() -> None:
        end_cell()
        cells = [cell.strip() for cell in rows.pop()["cells"] if unescape(cell).strip()]
        plain = all(len(cell) <= 160 and _CELL not in cell for cell in cells)
        if len(cells) > 1 and plain:
            add("\n" + f" {_CELL} ".join(re.sub(r"\s+", " ", cell) for cell in cells))
        else:
            add("\n" + "\n".join(cells))

    for tag in _TABLE_TAG.finditer(html):
        between = depth and (not rows or rows[-1]["depth"] < depth)  # two rows: the page's own line breaks don't show
        if not between or html[at : tag.start()].strip():
            add(html[at : tag.start()])
        at = tag.end()
        closes, name = bool(tag.group(1)), tag.group(2).lower()
        if name == "table":
            if closes:
                while rows and rows[-1]["depth"] >= depth:
                    end_row()
                depth = max(0, depth - 1)
            else:
                depth += 1
            add("\n")
        elif depth > _DEEPEST_TABLE:
            add(" ")
        elif name == "tr":
            if rows and rows[-1]["depth"] == depth:
                end_row()
            if not closes:
                rows.append({"depth": depth, "cells": [], "text": []})
        elif rows and rows[-1]["depth"] == depth:
            end_cell()
        else:
            add(" ")
    add(html[at:])
    while rows:
        end_row()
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
    # A list's items and a heading each stand on a line of their own, as the reader sees them.
    text = re.sub(r"(?i)</li>|</?(?:h[1-6]|[uo]l)(?:\s[^<>]*)?>", "\n", text)
    text = _INLINE_TAG_RE.sub("", strip_html_comments(text))
    # "[^<>]": a stray "<" ends the tag it is in, so a long run of them is read once, not once per "<".
    text = re.sub(r"<(?!/?(?:table|tr|td|th)\b)[^<>]+>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^<>]+>", " ", _rows_in_lines(text.replace(_CELL, " ")))
    # Every entity, named or numbered: "&#8203;" is a zero-width space, not five characters of text.
    text = unescape(text)
    return re.sub(rf" ?{_CELL} ?", " \t", collapse_ws(text))


def collapse_ws(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# "GL account 615020", "code to account 615020": a ledger account, shown as written and matched to the cost codes.
_LEDGER_BEFORE = when_used(r"(?i)\b(?:g/?l|(?:general\s+)?ledger|cod(?:e|ed|ing)(?:\s+(?:it|this|these|them|that))?\s+to(?:\s+the)?)(?:\s+expense)?\s*[:#-]?\s*$")
_BANK_WORD = when_used(r"(?i)\b(?:bank\w*|routing|aba|wir(?:e|es|ed|ing)|ach|iban|swift|bic|sort\s+code|deposit\w*|remit\w*|beneficiary)\b")


def is_ledger_account(match: re.Match[str]) -> bool:
    """Whether the number a pattern found after "account" is one of the books, not of a bank: named so just before
    ("GL account 615020", "code to account 615020") or written as an account with its sub-account ("6150-20"), in a
    sentence that says nothing of a bank."""
    # 1,000 characters either side at most: a text with no full stop would be gone through whole for every number in it.
    text = match.string[max(0, match.start() - 1_000) : match.end() + 1_000]
    start = min(match.start(), 1_000)
    end = start + match.end() - match.start()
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


def _storable(text: str) -> str:
    """Text with no half of a character pair left alone in it (a PDF's font map can give one): nothing can store that."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", errors="replace")


def extract_text_from_bytes(filename: str, content_type: str, data: bytes) -> str:
    return _storable(_read_bytes(filename, content_type, data))


def _read_bytes(filename: str, content_type: str, data: bytes) -> str:
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    if not data:
        return ""
    try:
        # A picture or an Office file under another kind's name is read as what it is.
        if (real := file_kinds.true_name(filename or "", data)) != (filename or ""):
            name, ctype, filename, content_type = real.lower(), "", real, ""
        # A PDF under another kind's name is read as the PDF it is.
        if re.match(rb"%PDF-\d\.\d\s", data) and b" obj" in data[:4096] and not name.endswith(".pdf"):
            return cap(pdf_text(data))
        structured = extract_document(filename, content_type, data)
        if structured:
            return structured
        if name.endswith((".txt", ".md")) or ctype.startswith("text/plain"):
            return cap(decode_text(data))
        if name.endswith((".ics", ".vcs")) or "calendar" in ctype:
            # An invitation is kept whole: its meetings are read again from it overnight, after an update and when
            # a hold is cleared, and a sample cut short of its END:VEVENT holds no meeting.
            # Of a private meeting in somebody's calendar, only its time.
            from controller_inbox.calendar_events import without_private

            return decode_text(without_private(data))[:400_000]
        if name.endswith(".rtf") or "rtf" in ctype:
            return cap(_rtf_text(data, hidden_words="marked"))
        if "html" in ctype or name.endswith((".html", ".htm")):
            return cap(html_to_text(decode_text(data)))
        if name.endswith(".xml") or ctype in ("text/xml", "application/xml"):
            return cap(_xml_named_text(data, filename))
        if name.endswith((".json", ".log")):
            return cap(decode_text(data))
        if ctype.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".jfif", ".heic", ".heif")):
            if ocr.engine_name() and not file_kinds.is_heif(data) and long_scans.over(0):  # an email of many: read later
                return long_scans.all_waiting(ocr.picture_pages(data))
            # An iPhone photo can't be opened here, whatever its name.
            if file_kinds.is_heif(data):
                return image_text(data) or file_kinds.cant_read(".heic")
            return image_text(data) or _no_picture_text(name, data)
        if name.endswith(".zip") or "zip" in ctype:
            if name.endswith(".zip") and not zipfile.is_zipfile(io.BytesIO(data)):
                raise ValueError("not a whole zip file")
            return zip_text(data)
        if note := file_kinds.cant_read(file_kinds.ending(name)):
            return note
    except Exception as exc:  # extraction should never fail the pipeline
        return f"{EXTRACTION_ERROR} {exc}]"
    # Last resort: if its start looks like text, it is read as text. The sample is cut on a character boundary, so a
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
                return cap(decode_text(data))
        except UnicodeDecodeError:
            return ""
    return ""


_PICTURES = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".jfif", ".gif")
TOO_LARGE = "[CloseDesk didn't open this file: the picture is too large to read. Open it to see what it says.]"


def _no_picture_text(name: str, data: bytes) -> str:
    """For a picture that gave no text: "" when it is sound and has none, a note when it is too large to open. A damaged
    one raises."""
    if not name.endswith(_PICTURES):
        return ""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.width * image.height > MAX_PIXELS:
                return TOO_LARGE
            image.load()
    except Image.DecompressionBombError:
        return TOO_LARGE
    return ""


_RTF_TOKEN = when_used(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z'])|([{}])|([^\\{}\r\n]+)|[\r\n]+")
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


def _xml_named_text(data: bytes, filename: str) -> str:
    """An .xml file: an Excel or Word document saved as XML as what it is, a web page as its text, any other as its
    fields, one a line."""
    text = decode_text(data)
    start = text[:4096]
    if "urn:schemas-microsoft-com:office:spreadsheet" in start:
        return markup_table_text(data, filename)
    if "<w:wordDocument" in start or "<pkg:package" in start:
        return file_kinds.word_xml_text(text)
    if file_kinds.is_page(start):
        return html_to_text(text)
    return file_kinds.xml_text(text) or text


def _rtf_text(data: bytes, *, accepted: bool = False, hidden_words: str = "shown") -> str:
    """The text of an RTF document. Characters written as codes (\\'a3 for £, \\u8364 for €) are decoded in
    the document's code page; font and colour tables, pictures and other hidden groups are left out. What a tracked
    change deleted is marked "[deleted: …]", as in a .docx, or left out when ``accepted``. Words marked hidden (\\v)
    are ``hidden_words``: "shown" as they are, "marked" as "[hidden text: …]" as in a .docx, or "left out"."""
    raw = data.decode("latin-1")
    page = re.search(r"\\ansicpg(\d+)", raw[:4096])
    encoding = f"cp{page.group(1)}" if page else "cp1252"
    try:
        b"".decode(encoding)
    except LookupError:
        encoding = "cp1252"
    out: list[str] = []
    coded = bytearray()  # \'hh bytes, decoded together so a two-byte character stays whole
    groups: list[tuple[bool, int, bool, bool]] = []
    gone: list[tuple[int, int]] = []  # the pieces of ``out`` a tracked change deleted, first and past the last
    deleted, since = False, 0
    hidden, fallback, drop = False, 1, 0  # after \uN, the next ``fallback`` characters repeat it for old readers
    unseen = False  # \v: words the document holds and doesn't show

    def say(words: str) -> None:
        if unseen and hidden_words != "shown" and words.strip():
            words = f"\ue000{words}\ue001" if hidden_words == "marked" else ""
        out.append(words)

    for match in _RTF_TOKEN.finditer(raw):
        word, number, code, symbol, brace, text = match.groups()
        if coded and code is None:
            say(coded.decode(encoding, errors="replace"))
            coded.clear()
        if brace == "{":
            groups.append((hidden, fallback, deleted, unseen))
        elif brace == "}":
            before = deleted
            hidden, fallback, deleted, unseen = groups.pop() if groups else (hidden, fallback, deleted, unseen)
            if before and not deleted:
                gone.append((since, len(out)))
            elif deleted and not before:
                since = len(out)
            drop = 0
        elif symbol == "*" or word in _RTF_HIDDEN:
            hidden = True
        elif hidden:
            continue
        elif word == "v":
            unseen = number != "0"
        elif word == "plain" and not deleted:
            unseen = False
        elif word == "deleted" or (word == "plain" and deleted):
            if word == "plain":
                unseen = False
            on = word == "deleted" and number != "0"
            if on and not deleted:
                since = len(out)
            elif deleted and not on:
                gone.append((since, len(out)))
            deleted = on
        elif code:
            if drop:
                drop -= 1
            else:
                coded.append(int(code, 16))
        elif word == "uc":
            fallback = int(number or 1)
        elif word == "u" and number:
            say(chr(int(number) % 65536))
            drop = fallback
        elif word:
            if word in _RTF_BREAKS:
                out.append(_RTF_BREAKS[word])
            else:
                say(_RTF_MARKS.get(word, ""))
        elif symbol:
            out.append({"~": " ", "_": "-", "\r": "\n", "\n": "\n"}.get(symbol, symbol if symbol in "\\{}" else ""))
        elif text:
            if drop:
                text, drop = text[drop:], max(0, drop - len(text))
            say(text)
    if coded:
        say(coded.decode(encoding, errors="replace"))
    if deleted:
        gone.append((since, len(out)))
    marked = False
    for first, last in gone:
        lines = "".join(out[first:last]).replace("[", "(").replace("]", ")").split("\n")
        out[first:last] = [""] * (last - first)
        if last > first and not accepted:
            out[first] = "\n".join(f"[deleted: {line}]" if line.strip() else line for line in lines)
            marked = marked or any(line.strip() for line in lines)
    if marked:
        out.insert(0, TRACKED + "\n")
    text = "".join(out).encode("utf-16", "surrogatepass").decode("utf-16", errors="replace")
    if hidden_words == "marked":
        text = _said_hidden(text)
    return collapse_ws(re.sub(r"(?: \| )+(?=\n|$)", "", text))


MAX_ZIP_DEPTH = 3  # a zip in a zip in a zip
MAX_ZIP_FILES = 40


class _Room:
    """How much is still unpacked from one zip and the zips inside it, together."""

    def __init__(self, files: int = MAX_ZIP_FILES) -> None:
        self.limit = self.files = files
        self.bytes = MAX_UNZIPPED
        self.read = 0  # how many files were unpacked, the zips among them left out


def explode_archives(items: list, *, limit: int = MAX_ZIP_FILES) -> list:
    """Unpack zip attachments into the files inside, so a zipped workbook is still classified, and the zips among those
    too. A zip with files that weren't unpacked (too many, too large, password-protected, too deep) is kept too: its
    text says which they are."""
    exploded: list = []
    for item in items:
        if not _is_zip(item):
            exploded.append(item)
            continue
        inner, skipped = _unpack(item, _Room(limit))
        exploded.extend(inner + ([item] if skipped else []) if inner else [item])
    return exploded


def _is_zip(item) -> bool:
    """Whether an attachment is a zip to unpack: by its name, or by its type when its name doesn't say it is something
    else (a workbook is a zip inside, and some mail programs send it as one)."""
    name = (item.filename or "").lower()
    if name.endswith(".zip"):
        return True
    return "zip" in (item.content_type or "").lower() and not name.endswith((".xlsx", ".xlsm", ".docx", ".docm", ".pptx", ".pptm", ".odt", ".ods", ".odp"))


def _unpack(item, room: _Room, depth: int = 1) -> tuple[list, list[tuple[str, str]]]:
    """The files in a zip, in the zips inside it and on the emails inside it, and the files left packed, each with the
    zips it is in before its name and why. ([], []) for one that can't be opened, which is kept as it came."""
    skipped: list[tuple[str, str]] = []
    out = []
    for part in _read_mail_files(item, _unzip(item, room, skipped)):
        if not _is_zip(part):
            out.append(part)
            continue
        if depth >= MAX_ZIP_DEPTH:
            skipped.append((part.filename, "too many zips inside one another"))
            continue
        inner, left = _unpack(part, room, depth + 1)
        skipped += [(f"{part.filename} › {name}", why) for name, why in left]
        out += inner if inner or left else [part]
    return out, skipped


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


def _zip_plan(infos: list, room: _Room) -> tuple[list, list[tuple[str, str]]]:
    """The entries of a zip to unpack, taken off ``room``, and the files left packed with the reason why."""
    chosen, skipped = [], []
    for info in infos:
        filename = _basename(_entry_name(info))
        if info.is_dir() or info.filename.startswith("__MACOSX") or not filename or filename.startswith("."):
            continue
        nested = filename.lower().endswith(".zip")  # not a file to read itself: the files in it count
        if room.files <= 0:
            skipped.append((filename, f"past the first {room.limit} files"))
        elif info.file_size > 30_000_000:
            skipped.append((filename, "over 30 MB"))
        # zipfile stops reading an entry at its stated size, so the stated sizes bound what is unpacked.
        elif info.file_size > room.bytes or (info.file_size > 1_000_000 and info.file_size > MAX_ZIP_RATIO * info.compress_size):
            skipped.append((filename, "unpacks to too much"))
        elif info.flag_bits & 0x1:
            skipped.append((filename, "password-protected"))
        else:
            chosen.append(info)
            room.files -= not nested
            room.read += not nested
            room.bytes -= info.file_size
    return chosen, skipped


def _unzip(item, room: _Room, skipped: list) -> list:
    """The files in a zip, one level; those left packed are added to ``skipped``."""
    import zipfile

    from controller_inbox.models import RawAttachment

    if not item.content:
        return []
    try:
        archive = zipfile.ZipFile(io.BytesIO(item.content))
    except Exception:  # damaged in ways zipfile reports differently (bad name encoding, unknown version): kept as is
        return []
    chosen, left = _zip_plan(archive.infolist(), room)
    skipped += left
    out = []
    for info in chosen:
        filename = _basename(_entry_name(info))
        try:
            payload = archive.read(info)
        except Exception:
            skipped.append((filename, "damaged"))
            room.read -= 1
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
    return out


def zip_text(data: bytes) -> str:
    """A zip's own text: which of its files CloseDesk didn't unpack, and why. The files it did unpack are read
    as attachments of their own."""
    from controller_inbox.models import RawAttachment

    room = _Room()
    _parts, skipped = _unpack(RawAttachment(id="zip", filename="", content_type="application/zip", size_bytes=len(data), content=data), room)
    if not skipped:
        return ""
    shown = [f"- {name} ({why})" for name, why in skipped[:60]]
    if len(skipped) > 60:
        shown.append(f"- … and {len(skipped) - 60} more")
    return (
        f"[Zip file with {room.read + len(skipped)} files. CloseDesk read {room.read} of them separately and did not "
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


_MARK_BEFORE = when_used(r"(?i)((?:US|CA?|MX|AU?|NZ|(?:CAD|CDN|MXN|AUD|NZD|" + money.MORE_CODES + r")\s?)\$|" + _SIGN + r"|(?<![A-Za-z0-9.])(?-i:RM|R)|\$|" + _CODE + r"|[€£])\s*$")
# "$1,200.00 (NZD)" are New Zealand dollars. "$1,200.00 (HKD 9,360.00)" are not Hong Kong's: the code goes with the figure after it.
_MARK_AFTER = when_used(
    r"(?i)(?:[^\S\n]*|\s*\((?=" + _CODE + r"\s*\))|\s*(?=(?:" + _KNOWN_CODE + r")\b(?!\s*[$€£]?\s?\d)|[€£])|" + _ALONE_BELOW + r")"
    r"(?:(?-i:kr)\s*(?=[A-Z]{3}\b))?(" + _CODE_AFTER + r"\b|[€£円]|(?-i:kr|zł|Kč)(?!\w))")
# The currency each mark says. A "$" alone is some dollar: the code after it, or what the document says of all its
# amounts, tells which.
_CURRENCY_OF = {
    "€": "EUR", "EUR": "EUR", "EURO": "EUR", "EUROS": "EUR", "£": "GBP", "GBP": "GBP", "$": "$", "USD": "USD", "US": "USD", "CAD": "CAD", "CDN": "CAD", "CA": "CAD", "C": "CAD",
    "MXN": "MXN", "MX": "MXN", "AUD": "AUD", "AU": "AUD", "A": "AUD", "NZD": "NZD", "NZ": "NZD", "CHF": "CHF",
    **{code: code for code in money.MORE_CODES.split("|")}, "RMB": "CNY",
    **{sign.upper(): code for sign, code in money.SIGNS_OF.items()}, "￥": "¥", "¥": "¥", "KR": "kr", "RS": "Rs", "RS.": "Rs", "R": "ZAR", "RM": "MYR",
}
# Those written with a "$": said of a whole document, a "$" alone in it is one of these.
_DOLLARS = {"CAD", "MXN", "AUD", "NZD", "HKD", "SGD", "TWD", "ARS", "CLP", "COP", "UYU", "JMD", "TTD", "BSD", "FJD"}
# What stands after a code that is one: the line's end, a mark, or how a sentence goes on. "$1,200.00 HKD Trading Ltd" is a name.
_CODE_ENDS = when_used(r"(?i)[^\S\n]*(?:\n|\Z|[^\w\s]|(?:due|by|on|is|are|was|for|and|or|to|from|in|as|at|per|plus|net|total|payable|before|within|with|incl\w*|excl\w*)\b)")
_MORE = set(money.MORE_CODES.split("|"))
# "R" and "RM" are also a letter before a reference ("Tax code R 45.00"), so any other mark on the same sum wins.
_RAND_CODES = {"ZAR", "MYR"}
_WITH_THOUSANDS = when_used(r"\d[,. \u00a0\u202f]\d{3}")
# Those that write thousands with a point, "$" or not: "$120.000 CLP" is a hundred and twenty thousand.
_COMMA_DOLLARS = {"ARS", "CLP", "COP", "UYU"}
# "All amounts are in Canadian dollars", "Currency: EUR", "Amount (GBP)".
_STATED_CURRENCY = when_used(
    r"\b(?:amounts?|prices?|figures|values|totals?|invoiced|payable)\b[^.;\n]{0,30}?\bin\s+(" + _CODE + r"|(?:canadian|australian|new\s+zealand|us|hong\s+kong|singapore)\s+dollars|(?:danish|norwegian)\s+(?:kroner?|krone)|swedish\s+kron(?:or|a)|japanese\s+yen|mexican\s+pesos|swiss\s+francs|euros?|pounds\s+sterling)\b"
    r"|\bcurrency\s*[:\-]?\s*(" + _CODE + r")\b"
    r"|\b(?:amount|total|price|balance)(?:\s+due)?\s*\((" + _CODE + r")\)",
    re.IGNORECASE,
)
_CURRENCY_WORDS = {
    "CANADIAN DOLLARS": "CAD", "AUSTRALIAN DOLLARS": "AUD", "NEW ZEALAND DOLLARS": "NZD", "US DOLLARS": "USD", "MEXICAN PESOS": "MXN",
    "SWISS FRANCS": "CHF", "HONG KONG DOLLARS": "HKD", "SINGAPORE DOLLARS": "SGD", "DANISH KRONER": "DKK", "DANISH KRONE": "DKK", "NORWEGIAN KRONER": "NOK",
    "NORWEGIAN KRONE": "NOK", "SWEDISH KRONOR": "SEK", "SWEDISH KRONA": "SEK", "JAPANESE YEN": "JPY", "RMB": "CNY", "EURO": "EUR", "EUROS": "EUR", "POUNDS STERLING": "GBP", "CDN": "CAD",
}


def _currency(match: re.Match, group: int) -> str:
    """The currency a figure is marked with: "EUR", "GBP", "CAD", "USD" and so on, "$" for a dollar sign alone, "" for
    no mark. A code after the figure says which dollars ("$18,400.00 MXN")."""
    before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
    after = _MARK_AFTER.match(match.string, match.end(group))
    mark = re.sub(r"\s", "", plain_letters(before.group(1))).upper() if before else ""
    found = _CURRENCY_OF.get(mark) or _CURRENCY_OF.get(mark.removesuffix("$") or mark, "")
    if after:
        named = _CURRENCY_OF[plain_letters(after.group(1)).upper()]
        # After a "$", only a code of dollars or one long known: "$1,200.00 PHP development", "$450.00 CRC Brakleen".
        if not found or mark in {"R", "RM"} or (found == "$" and (named not in _MORE or (named in _DOLLARS and _CODE_ENDS.match(match.string, after.end())))) or named in money.VAGUE.get(found, ()):
            return named
    return found


def _currencies(marked: list[tuple[float, str]], text: str, firm: set[str]) -> dict[str, str]:
    """The figures that aren't in dollars, each with its currency (``ExtractedFields.currencies``), from every figure
    read and its mark. One with no mark is in what the document says of all its amounts, or in the one currency its
    other figures are marked with; a "$" alone is Canadian (or Mexican, Australian) only when the document says so."""
    stated = {_CURRENCY_WORDS.get(re.sub(r"\s+", " ", plain_letters(word)).upper(), plain_letters(word).upper()) for m in _STATED_CURRENCY.finditer(text) for word in m.groups() if word}
    said = stated.pop() if len(stated) == 1 else ""
    # A sum with no mark is in rand or ringgit only when one of those is under a total label.
    marks = {mark for _amount, mark in marked if mark and (mark not in _RAND_CODES or mark in firm)}
    otherwise = {f"{amount:.2f}" for amount, mark in marked if mark and mark not in _RAND_CODES}
    unmarked = said or (marks.pop() if len(marks) == 1 else "")
    out: dict[str, str] = {}
    for amount, mark in marked:
        if mark == "$":
            currency = said if said in _DOLLARS else ""
        elif mark in _RAND_CODES:
            currency = said or mark
        else:
            currency = said if said in money.VAGUE.get(mark, ()) else mark or unmarked
        if currency in _RAND_CODES and f"{amount:.2f}" in otherwise:
            continue
        if currency in money.SYMBOLS:
            out.setdefault(f"{amount:.2f}", currency)
    return out


def _marked(match: re.Match, group: int) -> str:
    """The figure a pattern matched with the currency mark printed just before it ("$3.459") or the code just after
    it ("12.500 USD"): the mark says whether "3.459" is three and a bit (dollars) or three thousand (euros)."""
    before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
    after = _MARK_AFTER.match(match.string, match.end(group))
    mark = before.group(1) if before else ""
    mark_is = re.sub(r"\s", "", plain_letters(mark)).upper()
    if mark_is in {"R", "RM"} or mark_is.removesuffix("$") in _COMMA_DOLLARS or (mark_is == "$" and after and plain_letters(after.group(1)).upper() in _COMMA_DOLLARS):
        mark = ""
    elif (_CURRENCY_OF.get(mark_is) or _CURRENCY_OF.get(mark_is.removesuffix("$"))) in (_DOLLARS - _COMMA_DOLLARS) | {"CHF", "CNY", "INR", "JPY", "¥"}:
        mark = "CAD "  # printed with a point, as dollars are, whichever they are and however they are written
    return mark + match.group(group) + (" " + after.group(1) if after and not before else "")


# The largest figure taken for an amount: more than that beside a currency mark is a number of another kind.
MAX_AMOUNT = 1_000_000_000


def _figure_start(match: re.Match, group: int) -> int:
    """Where a figure starts with the currency mark before it, as ``_NOT_OWED_RE`` stops at it."""
    before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
    return before.start(1) if before else match.start(group)


def labelled_figures(text: str) -> set[int]:
    """Where each figure that stands right after a total or amount label starts, its currency mark included."""
    found = {_figure_start(m, 1) for m in AMOUNT_WORDS_RE.finditer(text)}
    return found | {m.start("figure") for pattern in (OWED_RE, _TOTAL_RE, _FINAL_RE, _PLEASE_RE) for m in pattern.finditer(text)}


def prints_a_sum(text: str) -> bool:
    """Whether a figure with a currency mark stands in the text. "R12.01" is a release, unless a total label names it."""
    text, labelled = money.with_thousandths(text), None
    for match in AMOUNT_RE.finditer(text):
        before = _MARK_BEFORE.search(text, match.start(), match.start(1))
        if not before or before.group(1) not in {"R", "RM"} or _WITH_THOUSANDS.search(match.group(1)):
            return True
        labelled = labelled_figures(text) if labelled is None else labelled
        if _figure_start(match, 1) in labelled:
            return True
    return bool(AMOUNT_AFTER_RE.search(text))


def parse_amount(raw: str) -> float | None:
    """An amount as ExtractedFields keeps it: a float, to the cent, or to the thousandth in a currency that has
    them (see ``money.parse_amount``)."""
    amount = money.parse_amount(raw)
    return None if amount is None else round(float(amount), 3 if money.POINT in money.with_thousandths(raw) else 2)


def _month_day(year: int, month: int, day: int) -> date | None:
    """The day in that month (13 is next January, 0 last December); None when the month hasn't so many."""
    year, month = year + (month - 1) // 12, (month - 1) % 12 + 1
    return date(year, month, day) if 1 <= day <= calendar.monthrange(year, month)[1] else None


def _year_of_month(month: int, as_of: date, *, past: bool) -> int:
    """The year meant by a month named without one: "January" written in December is next January, "the end of
    December" written in January is last month's, and so is one that is said to have been."""
    away = (date(as_of.year, month, 1) - as_of).days
    ended = _month_day(as_of.year - 1, month + 1, 1)
    # Only one that has just been, unless it is said to have been: "by the end of December", said in February, is the next.
    if away > 31 if past else (as_of - ended).days <= 31 and away > 120:
        return as_of.year - 1
    return as_of.year + (1 if not past and away < -120 else 0)


def _named_day(low: str, *, as_of: date, past: bool = False) -> date | None:
    """A day named by its place in the week or the month: "next wednesday" (the one of the week after), "this friday",
    "the 5th" (the next there is; with ``past``, the last), "the 1st of next month", "the end of january" ."""
    monday = as_of - timedelta(days=as_of.weekday())
    if found := re.fullmatch(r"(this coming|this|next|coming) (\w+)day", low):
        day = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun").index(found.group(2))
        return monday + timedelta(days=7 + day) if found.group(1) == "next" else as_of + timedelta(days=(day - as_of.weekday()) % 7)
    if found := re.fullmatch(r"(?:the )?end of (the |this |next |last )?(week|month|year)|(month|year)[ -]?end|eo([wmy])", low):
        after = {"next ": 1, "last ": -1}.get(found.group(1), 0)
        what = found.group(2) or found.group(3) or {"w": "week", "m": "month", "y": "year"}[found.group(4)]
        if what == "week":  # a working week ends on Friday; said at the weekend, it is the one to come
            return monday + timedelta(days=4 + 7 * after + (7 if as_of.weekday() > 4 and not after else 0))
        if what == "year":
            end = date(as_of.year + after, 12, 31)
            return date(end.year - 1, 12, 31) if past and not after and end > as_of else end
        end = _month_day(as_of.year, as_of.month + after + 1, 1) - timedelta(days=1)
        # "Was due at month end", said on the 4th: the month just gone.
        return as_of.replace(day=1) - timedelta(days=1) if past and not after and end > as_of else end
    if found := re.fullmatch(r"(?:the )?end of (\w+)", low):
        first = date_parser.parse(f"{found.group(1)} 1", default=datetime(as_of.year, 1, 1)).date()
        first = first.replace(year=_year_of_month(first.month, as_of, past=past))
        return _month_day(first.year, first.month + 1, 1) - timedelta(days=1)
    found = re.fullmatch(r"(?:the )?(?:(\d{1,2})(?:st|nd|rd|th)|(first)|(last day))(?: day)?(?: of (?:(the|this|next|each|every) month|(\w+?)(?:,? (\d{4}))?))?", low)
    if found is None:
        return None
    if found.group(5):
        month = date_parser.parse(f"{found.group(5)} 1", default=datetime(as_of.year, 1, 1)).month
        year = int(found.group(6) or _year_of_month(month, as_of, past=past))
        months = [(year, month)]
    else:
        ahead = (1,) if found.group(4) == "next" else (0,) if found.group(4) == "this" else (0, -1) if past else (0, 1, 2)
        months = [(as_of.year, as_of.month + n) for n in ahead]
    for year, month in months:
        if found.group(3):
            day = _month_day(year, month + 1, 1) - timedelta(days=1)
        else:
            day = _month_day(year, month, int(found.group(1) or 1))
        if day and (len(months) == 1 or (day <= as_of if past else day >= as_of)):
            return day
    return None


# A weekday, "today" or "tomorrow" that the words round it count from: "the first Friday in January", "Friday week",
# "the day after tomorrow". The coming one would be a wrong day, so these give none, but for a weekday of next week.
_A_WEEKDAY_SAID = when_used(r"(?i)(?:(?:this\s+coming|this|next|coming)\s+)?(?:(?:mon|tues|wednes|thurs|fri|satur|sun)day|mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)")
_NEXT_WEEK_AFTER = when_used(r"(?i),?[ \t]+(?:of[ \t]+)?next[ \t]+week\b")
_NEXT_WEEK_BEFORE = when_used(r"(?i)\bnext\s+week(?:,|\s+on)?\s+$")
_ON_FROM_IT = when_used(r"(?i),?[ \t]+(?:week\b(?![ \t-]*(?:end|of\b|\d|['\u2019]))|fortnight\b|after[ \t]+next\b|(?:of[ \t]+)?(?:the[ \t]+)?following[ \t]+week\b|(?:of[ \t]+)?the[ \t]+week[ \t]+after\b)")
_COUNTED_TO_IT = when_used(r"(?i)(?:\b(?:first|second|third|fourth|fifth|last|[1-5](?:st|nd|rd|th))|\b(?:weeks?|fortnight)\s+(?:from|after)|\bday\s+(?:after|before))\s+$")
_BY_A_HOLIDAY = when_used(r"(?i),?\s+(after|following|before)\s+(?:the\s+)?(christmas|new\s+year|holidays?)\b")


_HOUR_AFTER = when_used(r"(?i)\s*(?:,\s*)?(?:(?:at|by|before)\s+)?(?:" + _HOUR + "|" + _DAY_END + r")(?!\w)")
_HOUR_BEFORE = when_used(r"(?i)\b(?:" + _HOUR + "|" + _DAY_END + r")\s*,?\s*(?:(?:on|of)\s+)?$")


def meant_day(day: str, said: str, before: str, after: str, *, as_of: date) -> str | None:
    """``day``, read from the words ``said``, as the words ``before`` and ``after`` them have it; None when they count
    from it to another day."""
    if said.lower() in ("today", "tomorrow"):
        return None if re.search(r"(?i)\b(?:a\s+(?:week|fortnight)|day\s+(?:after|before))\s+$", before) else day
    if not _A_WEEKDAY_SAID.fullmatch(said):
        return day
    found = date.fromisoformat(day)
    # "By Thursday noon", written on a Thursday: an hour of the day it is, not of the one a week on.
    if (found - as_of).days == 7 and not re.search(r"(?i)\bnext\b", f"{before[-8:]}{said}") and (_HOUR_AFTER.match(after) or _HOUR_BEFORE.search(before)):
        return as_of.isoformat()
    if _NEXT_WEEK_AFTER.match(after) or _NEXT_WEEK_BEFORE.search(before):
        return (as_of + timedelta(days=7 - as_of.weekday() + found.weekday())).isoformat()
    if _ON_FROM_IT.match(after) or _COUNTED_TO_IT.search(before):
        return None
    if near := _BY_A_HOLIDAY.match(after):
        if near[1].lower() != "before" and near[2].lower() == "holidays":
            return None  # "Monday after the holidays": which Monday that is isn't said
        # "The Friday before Christmas" isn't Christmas Day, nor "Monday after New Year" the one before it.
        year = as_of.year - (as_of.month == 1)  # said in January, it is the holiday just gone
        eve = date(year, 12, 31) if near[2].lower().startswith("new") else date(year, 12, 25)
        if (found >= eve) if near[1].lower() == "before" else (found <= eve + timedelta(days=near[2].lower().startswith("new"))):
            return None
    return day


def parse_due_date(raw: str, *, as_of: date, day_first: bool = False, past: bool = False) -> str | None:
    """The day a text names, as it was meant on ``as_of``, the day it was written. ``day_first``: 09/01 in it is the 9th
    of January. ``past``: it says the day has been ("was due the 5th")."""
    token = ordinary(raw.strip())
    low = re.sub(r"\s+", " ", token.lower())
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
        if past:  # "it was due Friday", written on a Tuesday: the Friday gone by
            return (as_of - timedelta(days=(as_of.weekday() - day) % 7 or 7)).isoformat()
        delta = (day - as_of.weekday()) % 7
        if delta == 0:
            delta = 7
        return date.fromordinal(as_of.toordinal() + delta).isoformat()
    if named := _named_day(low, as_of=as_of, past=past):
        return named.isoformat()
    if re.match(r"(?:the|this|next|end|coming)\b", low):
        return None
    has_year = len(re.findall(r"\d+", token)) >= 2 and not re.fullmatch(r"\d{1,2}/\d{1,2}", token)
    day_first = bool(re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", token)) or (day_first and bool(re.fullmatch(r"\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?", token)))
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
    if not has_year and past:
        shift = -1 if (parsed - as_of).days > 31 else 0  # "was due August 10", in December: this August
    elif not has_year and (as_of - parsed).days > 90:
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


_I_WILL = when_used(r"(?i)\b(?:i|we|he|she|they)(?:['\u2019]ll|\s+will)\s+(?!need\b|want\b|have\s+to\b|be\s+(?:looking|expecting|needing)\b|expect\b|look\b|require\b)(?:[\w'\u2019]+\s+){1,6}$")
# "Return it within 30 days of the date of this letter", "respond within 48 hours", "file it within 7 days of service".
_WITHIN_DAYS = when_used(
    r"(?i)\b(?:within|in(?=\s+(?:\d{1,2}|two|three|four|five|seven|ten)\s+days?\s*\?))\s+(?:the\s+next\s+)?(?:(?P<word>[a-z]+(?:[\s-](?:two|four|five|eight))?)[\s-]+)?(?:\(?(?P<count>\d{1,3})\)?[\s-]*)?(?P<kind>(?:calendar|business|working)\s+)?(?P<unit>days?|hours|hrs?|weeks?)\b"
    r"(?P<from>\s+(?:of|from|after|following)\s+(?:(?:the\s+)?date\s+of\s+)?(?:receipt|receiving|service|being\s+served|today|(?:this|the)\s+(?:date\s+of\s+(?:this\s+)?)?(?:letter|notice|e-?mail|message|request|date))\b)?(?P<after>[^.;\n]{0,12})")
_DAY_COUNTS = {"three": 3, "five": 5, "seven": 7, "ten": 10, "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30, "forty-five": 45, "sixty": 60, "two": 2, "four": 4, "one": 1, "a": 1}
# What the reader is told to do, before it; and what else has so many days: a refund, a reply of theirs, a dispute, a rule.
_TOLD_TO = when_used(r"(?i)\b(?:complete|approve|return|file|respond|reply|answer|correct|resubmit|submit|provide|send|sign|notify|confirm|contact\s+us|report|appeal|request|we\s+(?:further\s+)?require|need\s+(?:a|your)\s+(?:response|reply)|cure|remedy|post|upload|deliver|mail|pay|remit)\b")
_THEIR_DAYS = when_used(
    r"(?i)\b(?:if|unless|should\s+you|we(?:['\u2019]ll|\s+will|\s+aim|\s+try|\s+can)|i(?:['\u2019]ll|\s+will)|(?:will|should|can|may)\s+(?:be\s+)?(?:arrive|receive|hear|ship|reply|respond|refund\w*|process\w*|deliver\w*|get)|disput\w*|return(?:s|ed)|refund\w*|exchange\w*|"
    r"discount|shortages?|damag\w*|was|were|usually|typically|normally|invoices|policy|disagree|appeal)\b|%")


# "So we can get it reviewed in good time, could you send it in 3 days?": why it is asked, not a day of theirs.
_SO_THAT_WE_CAN = when_used(r"(?i)\bso\s+(?:that\s+)?(?:we|i)\s+can\b[^,.\n]*,")


_FOR_LESS = when_used(r"(?i)\bdiscount\b|\d\s*%|\bsave\b")  # "pay within 10 days to take the discount": the bill has longer


# "You have 10 days from the date of this notice to file": the same as "file within 10 days of the date of this notice".
_YOU_HAVE_DAYS = when_used(
    r"(?i)\byou\s+have\s+(?P<span>(?:\d{1,3}|ten|fourteen|fifteen|thirty|sixty)\s+(?:(?:calendar|business|working)\s+)?days)"
    r"(?P<from>\s+(?:of|from|after)\s+(?:(?:the\s+)?date\s+of\s+)?(?:receipt|today|(?:this|the)\s+(?:letter|notice|e-?mail|message)))?\s+to\s+(?P<do>file|respond|reply|pay|return|submit|appeal|send|provide)\b"
)


_FROM_A_DATE = when_used(r"\s+(?:of|from|after)\s+(" + _ANY_DATE + ")", re.IGNORECASE)


def within_days(sentence: str, *, as_of: date, written: date | None = None) -> str | None:
    """The last of the days a sentence gives the reader to do something in: "Correct and resubmit within 7 calendar days of
    this message". They count from the day the email came, or from the letter's own date (``written``) where it says so."""
    sentence = _YOU_HAVE_DAYS.sub(lambda said: f"{said['do']} within {said['span']}{said['from'] or ''},", sentence[:1500])
    for match in _WITHIN_DAYS.finditer(sentence):
        before = re.split(r"[;\n]|\.\s", sentence[max(0, match.start() - 200) : match.start()])[-1]
        before = _SO_THAT_WE_CAN.sub(" ", before)
        count = int(match.group("count") or _DAY_COUNTS.get(" ".join(plain_letters(match.group("word") or "").split()).replace(" ", "-"), 0))
        told = _TOLD_TO.search(before) or "today" in (match.group("from") or "").lower()  # "payment within ten days of today"
        if not count or not told or _THEIR_DAYS.search(before) or _FOR_LESS.search(sentence[match.end("unit") : match.end("unit") + 80]):
            continue
        # "within 30 days of March 10, 2027": counted from the day named, which is not itself the day to act by.
        named = _FROM_A_DATE.match(sentence, match.end("unit"))
        since = parse_due_date(named.group(1), as_of=as_of, past=True) if named else None
        if not since and not match.group("from") and re.match(r"(?i)\s+(?:of|from|after|following|before|prior|past|late)\b", match.group("after")):
            continue  # "within three business days of the start date"
        unit = match.group("unit").lower()
        start = written if written and re.search(r"(?i)\b(?:letter|notice|date|service|served)\b", match.group("from") or "") else as_of
        start = date.fromisoformat(since) if since else start
        if (match.group("kind") or "").strip().lower() in ("business", "working"):
            day = start
            while count:
                day += timedelta(days=1)
                count -= day.weekday() < 5
        else:
            day = start + (timedelta(days=(count + 23) // 24) if unit.startswith("h") else timedelta(days=count * (7 if unit.startswith("w") else 1)))
        return day.isoformat() if day >= as_of else None
    return None


_WRITTEN_ON = when_used(r"(?im)^[ \t]*(?:(?:letter|notice|mailing|mail)[ \t]+)?(?:date[ \t]*:?[ \t]*)?(" + _ANY_DATE + r")[ \t]*$|\bserved\b[^.\n]{0,25}?\s(" + _ANY_DATE + ")")


def written_on(text: str, *, as_of: date) -> date | None:
    """The date a letter gives as its own at its top ("Date: September 17, 2026"), or that it was served on; None when it
    gives none, or two."""
    days = {parse_due_date(match.group(1) or match.group(2), as_of=as_of, past=True) for match in _WRITTEN_ON.finditer(text[:6000])} - {None}
    day = date.fromisoformat(days.pop()) if len(days) == 1 else None
    return day if day and 0 <= (as_of - day).days <= 60 else None


_NAMED_EVE = when_used(r"(?i)\b(by|before)\s+(christmas|new\s+year['\u2019]?s)\s+eve\b")


_BANK_HOLIDAY = when_used(r"(?i)\b(?:by|before)\s+(?:the\s+)?(?:(?P<which>easter|good\s+friday|new\s+year(?:['\u2019]?s)?|spring|summer|(?:early|late)\s+may|may|august|christmas)\s+)?(?:bank\s+holiday(?:s|\s+weekend)?|(?<=easter\s)(?:break|weekend|holidays?))\b")


def _easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    h = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    m = (32 + 2 * (b % 4) + 2 * (c // 4) - h - c % 4) % 7
    n = h + m - 7 * ((a + 11 * h + 22 * m) // 451) + 114
    return date(year, n // 31, n % 31 + 1)


def _bank_holidays(year: int) -> dict[date, str]:
    """England and Wales: each day the banks are shut, with the name it is called by."""
    monday = lambda month, last: date(year, month, last) - timedelta(days=date(year, month, last).weekday())
    easter = _easter(year)
    days = {easter - timedelta(days=2): "easter", easter + timedelta(days=1): "easter", monday(5, 7): "may", monday(5, 31): "may", monday(8, 31): "august"}
    for month, first, name in ((1, 1, "new year"), (12, 25, "christmas"), (12, 26, "christmas")):
        day = date(year, month, first)
        while day.weekday() > 4 or day in days:
            day += timedelta(days=1)
        days[day] = name
    return days


def _before_the_holiday(which: str, as_of: date) -> date | None:
    """The last working day before the next bank holiday (or the one named). None when there is none within three weeks
    and none is named: elsewhere "the bank holiday" is some other day, and none is made up."""
    shut = _bank_holidays(as_of.year) | _bank_holidays(as_of.year + 1)
    which = " ".join(which.lower().split())
    which = {"good friday": "easter", "summer": "august", "spring": "late may"}.get(which, "new year" if which.startswith("new year") else which)
    name_of, late = which.split()[-1] if which.endswith("may") else which, which.startswith("late")
    holiday = next((day for day, name in sorted(shut.items()) if day > as_of and (not which or (name == name_of and (not late or day.day > 20)))), None)
    if holiday is None or (holiday - as_of).days > (60 if which else 21):
        return None
    day = holiday - timedelta(days=1)
    while day.weekday() > 4 or day in shut:
        day -= timedelta(days=1)
    return day if day >= as_of else None


# "We paid them before the bank holiday": what was done, not a day to do it by.
_DID_IT = when_used(r"(?i)\b(?:i|we|they|he|she|it|money|payment)(?:'ve|\s+have|\s+has)?\s+(?:already\s+|just\s+)?(?:paid|sent|posted|filed|submitted|processed|went|got|received|did|left|came|ran)\b[^.?!;,]{0,40}$")


def bank_holiday(sentence: str, as_of: date) -> tuple[str, int, int] | None:
    """The day "before the bank holiday" comes to, with where those words start and end, or None."""
    if not (holiday := _BANK_HOLIDAY.search(sentence)) or _DID_IT.search(sentence[: holiday.start()]):
        return None
    day = _before_the_holiday(holiday["which"] or "", as_of)
    return (day.isoformat(), holiday.start(), holiday.end()) if day else None


def asked_by(sentence: str, *, as_of: date, alone: bool = True) -> str | None:
    """The day a sentence asks for something by ("can you send it by EOD Wednesday"), or None. ``alone``: also "today" or
    "tomorrow" with no "by" ("please reply today")."""
    for match in _ASKED_RE.finditer(sentence or ""):
        if re.search(r"\b(?:was|were)\s+$", sentence[max(0, match.start() - 12) : match.start()], re.IGNORECASE):
            continue  # "it was due the 21st" names the day that has been
        if _I_WILL.search(sentence[max(0, match.start() - 80) : match.start()]):
            continue  # "I'll drop it by today"
        if not _when_done(match, as_of) and (day := parse_due_date(match.group("day"), as_of=as_of)):
            if day := meant_day(day, match.group("day"), sentence[: match.start("day")][-40:], sentence[match.end() : match.end() + 40], as_of=as_of):
                return day
    if day := within_days(sentence or "", as_of=as_of):
        return day
    if holiday := bank_holiday(sentence or "", as_of):
        return holiday[0]
    if eve := _NAMED_EVE.search(sentence or ""):  # "with us before Christmas Eve"
        named = date(as_of.year, 12, 24 if eve[2].lower().startswith("christmas") else 31)
        named -= timedelta(days=eve[1].lower() == "before")
        if named >= as_of:
            return named.isoformat()
    return _today_or_tomorrow((sentence or "")[:600], as_of) if alone else None


# "Reply today", "can you send it tomorrow morning?": a day with no "by" before it, for something asked of the reader.
_ASK_VERB = when_used(
    r"(?i)\b(?:reply|respond|answer|(?<!to )ask|get\s+back|call|phone|ring|send|resend|forward|confirm|check|review|look|approve|sign|pay|release|process|post|enter|update|fix|correct|"
    r"finish|complete|submit|upload|book|order|ship|deliver|void|cancel|reconcile|run|print|file|bring|let\s+(?:me|us)\s+know|needs?|get|do|have|"
    r"(?<=please )(?:bank|deposit)(?!\s+on\b)|(?<=you )(?:bank|deposit)(?!\s+on\b))\b"
)
# A day written after "EOD" or "COB": "EOD on the 31st", "COB Thursday", "EOD Dec 31". It is that day's end.
_DAY_AFTER_HOUR = (
    r"(?:(?:this\s+|next\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|the\s+\d{1,2}(?:st|nd|rd|th)\b|"
    + _MONTH + r"\.?\s+\d{1,2}\b|\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"\b|\d{1,2}/\d{1,2}\b)"
)
_DAY_ALONE = when_used(
    r"(?i)\b(?:(?:(?:by|before)\s+)?(?P<today>(?<!days of )today|tonight|this\s+(?:morning|afternoon|evening)|(?P<hour>eod|cob))|(?P<tomorrow>tomorrow)|(?P<week>this\s+week))\b(?(hour)(?:\s*,?\s*(?:(?:on|of)\s+)?(?P<then>" + _DAY_AFTER_HOUR + r"))?)(?!['\u2019]s|\s+(?:is|was|are|were|will)\b)"
)
# "The invoice I sent today", "the payment received today", "the call today": the day of something else.
_ANOTHERS_DAY = when_used(
    r"(?i)\b(?:i|we|they|he|she|you(?!\s+to\b)|that|which|who)\s|"
    r"\b(?:for|from|of|in|on|as\s+of|since|until|till|after|at|not|is|are|was|were|came|sent|went|ran|paid|done|made|got|gave|left|due|meetings?|calls?|visits?|lunch|deliver(?:y|ies)|appointments?|\w+ed)\s*$"
)
_NOT_ASKED = when_used(r"(?i)\b(?:not|never|no)\b|n['\u2019]t\b|\b(?:i|we|they|he|she)(?:['\u2019]ll|\s+(?:will|can|just|already|plan|did|have|had))\b")


def _today_or_tomorrow(sentence: str, as_of: date) -> str | None:
    """The day a request names with no "by" ("please check the line and reply today"), or None. Of "today or tomorrow",
    the later."""
    found = None
    for match in _DAY_ALONE.finditer(sentence):
        if found is None or not re.fullmatch(r"\s*(?:or|,)\s*", sentence[found.end() : match.start()]):
            before = sentence[: match.start()]
            verb = next((one for one in _ASK_VERB.finditer(before)), None)
            if verb is None or _NOT_ASKED.search(before) or _ANOTHERS_DAY.search(before[verb.end() :]):
                continue
        found = match
    if found is None:
        return None
    if then := found.group("then"):
        return parse_due_date(then.replace(".", ""), as_of=as_of)
    if found.group("week"):  # "could you cut that check this week?": by its Friday
        return parse_due_date("end of the week", as_of=as_of)
    day = (as_of + timedelta(days=1 if found.group("tomorrow") else 0)).isoformat()
    said = "tomorrow" if found.group("tomorrow") else "today"
    return meant_day(day, said, sentence[: found.start(said) if found.group(said) else found.start()][-40:], "", as_of=as_of)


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


_FIGURE_DATE = when_used(r"(?<![\w/.-])(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})(?![\w/-])")
_BRITISH = when_used(r"£|\bGBP\b|\bVAT\b|\btax\s+point\b", re.IGNORECASE)
_EUROS = when_used(r"€|\bEUR\b", re.IGNORECASE)
_IN_DOLLARS = when_used(r"\b(?:USD|CAD|CDN|dollars)\b", re.IGNORECASE)


def _nearer_day_first(dates: set[tuple[int, int, int]], as_of: date) -> bool:
    """Whether dates that can be read both ways lie nearer to ``as_of`` read day first."""
    def away(day_first: bool) -> int:
        return sum(abs((date(year, b if day_first else a, a if day_first else b) - as_of).days) for a, b, year in dates)

    try:
        return away(True) <= away(False)
    except ValueError:  # a 0, or the year 0000
        return False


def reads_day_first(text: str, as_of: date | None = None) -> bool:
    """Whether 09/01/2027 in this text is the 9th of January. Only when the text shows it: another of its dates can be
    read no other way ("14/12/2026") and none is written month first, or none says either way and its money is in
    pounds or it charges VAT, with no dollar sign anywhere. In euros, which a supplier here may bill in too, the reading
    nearer to ``as_of``, the day the text came, counts."""
    dates = {(int(a), int(b), int(year) + 2000 * (len(year) == 2)) for a, b, year in _FIGURE_DATE.findall(text)}
    if any(b > 12 for _a, b, _year in dates):
        return False
    if any(a > 12 for a, _b, _year in dates):
        return True
    if not dates or "$" in text:
        return False
    if _BRITISH.search(text):
        return True
    return _EUROS.search(text) is not None and not _IN_DOLLARS.search(text) and (as_of is None or _nearer_day_first(dates, as_of))


# The day this invoice says it was made: labelled as its own, or a plain "Date:" line. Not a contract's or an order's.
_BILLS_OWN_DATE = when_used(
    r"(?im)(?:^|\|)[ \t]*(?:(?:invoice|bill|statement)[ \t]+date|date)[ \t]*[:|]?[ \t]*"
    r"([a-z]{3,9}\.?[ \t]+\d{1,2},?[ \t]+\d{4}|\d{1,2}[ \t]+[a-z]{3,9}\.?[ \t]+\d{4}|\d{4}-\d\d-\d\d|\d{1,2}/\d{1,2}/\d{2,4})(?=[ \t]*(?:\||$))"
)
# Said of the bill in hand, not as a rule about late accounts.
_IS_LATE = when_used(r"(?i)(?:\b(?:is|now)\s+(?:\d+\s+days?\s+)?(?:past[ \t-]+due|overdue)\b|^\W{0,200}(?:past[ \t-]+due|overdue)\W*$)", re.MULTILINE)


def _this_bills_day(day: str, raw: str, text: str, *, as_of: date, day_first: bool) -> str:
    """A day printed with no year was read as the next such day. On a bill that prints its own date it is the first one
    on or after that; on one said to be past due it is never still to come."""
    if len(re.findall(r"\d+", raw)) >= 2 and not re.fullmatch(r"\s*\d{1,2}/\d{1,2}\s*", raw):
        return day
    found = date.fromisoformat(day)
    if found <= as_of:
        return day
    dated = {parse_due_date(match.group(1), as_of=as_of, day_first=day_first, past=True) for match in _BILLS_OWN_DATE.finditer(text[:6000])} - {None}
    if len(dated) == 1:
        since = date.fromisoformat(dated.pop())
    elif any(not re.search(r"(?i)\b(?:if|once|when|unless|whether|nothing|none)\b|\bno\s+(?:(?:invoice|bill|account|payment|balance|item)s?\b|$)", re.split(r"[\n.;]", text[: match.start()])[-1]) for match in _IS_LATE.finditer(text)):
        since = None
    else:
        return day
    try:
        earlier = found.replace(year=found.year - 1)
    except ValueError:
        return day
    if since is None:
        # What is past due may be another bill: a day in the next two months is taken as this one's, still to come.
        return day if found - as_of <= timedelta(days=62) else earlier.isoformat()
    return earlier.isoformat() if earlier >= since else day


# Something else that follows, arrives or is collected by a day, and what would make the day the money's after all.
_OTHER_THINGS_DAY = when_used(r"\b(?:will\s+(?:follow|arrive|ship|be\s+(?:sent|delivered|emailed))|to\s+follow|due\s+(?:for|to\s+be)\s+(?:collect\w*|deliver\w*|install\w*|inspect\w*|servic\w*))\b", re.IGNORECASE)
_FOR_THE_MONEY = when_used(r"\b(?:pay\w*|paid|remit\w*|settl\w+|money|cheques?|checks?|transfer|funds?)\b", re.IGNORECASE)


_SINCE = when_used(r"(?i)\bsince\b")
_OTHER_DAY_TO_PAY = when_used(r"(?i)\bnet[ \t-]*\d{1,3}\b|\bdue\s+(?:date|on|by|upon)\b|(?<!amount )(?<!balance )(?<!total )\bdue\s*:|\b(?:is|are|falls|was)\s+(?:due|payable)\b|\bpay(?:able|ment)?\s+(?:by|within)\b")
_NOT_THIS_ONE = when_used(r"(?i)n't\b|\?|\b(?:other|others|another|account|accounts|nothing|none|no|not|never|previous|prior|earlier|last|if|when|any|balance|statement)\b|[$€£]\s?0(?:\.00)?(?![\d.])")
_CALLED = when_used(r"(?i)\b(?:invoice|inv|bill)\b\.?[ \t]*+(?:number|no\b\.?|num\b\.?|#)?[ \t]*+[:#]?[ \t]*+([a-z]{0,6}-?\d[\w-]*)")


def _late_since(text: str, match: re.Match[str]) -> bool:
    """Whether "past due since October 15" is said of this very bill: its sentence names the only invoice the text names,
    says nothing of another or of an account, and the text gives no other day or terms to pay by. A bill given another
    one's old day would leave the total."""
    began = max(text.rfind("\n", 0, match.start()), *(found.start() for found in re.finditer(r"[.!?;]\s", text[: match.start()])), -1) + 1
    ended = re.search(r"[!?;\n]|\.(?:\s|$)", text[match.end() :])
    sentence = text[began : match.end() + (ended.end() if ended else len(text))]
    named = {found.upper() for found in _CALLED.findall(text)}
    here = {found.upper() for found in _CALLED.findall(sentence)}
    return len(named) == 1 and here == named and not _NOT_THIS_ONE.search(sentence) and not _OTHER_DAY_TO_PAY.search(text)


def _due_dates(text: str, *, as_of: date, billed: bool) -> list[str]:
    """The days the text names as due, in the order it does. On a bill (``billed``) the day it says it is due comes
    before any other day it asks for something by ("let me know by Tuesday if the PO is right"). The last day of an
    early-payment discount isn't the due date, nor is the day something was done."""
    owed: list[str] = []
    asked: list[str] = []
    every: list[str] = []
    day_first = reads_day_first(text, as_of)
    for match in DUE_RE.finditer(text):
        if _SINCE.search(match.group(0)) and not _late_since(text, match):
            continue
        day = parse_due_date(match.group("day"), as_of=as_of, day_first=day_first, past=_WAS_DUE.search(text[max(0, match.start() - 12) : match.end()]) is not None)
        if day:
            day = meant_day(day, match.group("day"), text[max(0, match.start("day") - 40) : match.start("day")], text[match.end() : match.end() + 40], as_of=as_of)
        if day:
            day = _this_bills_day(day, match.group("day"), text, as_of=as_of, day_first=day_first)
        if not day:
            continue
        if "\n" in match.group(0) and re.search(r"[|\t]", text[text.rfind("\n", 0, match.start()) + 1 : match.start()]):
            continue  # the last of a row of headings: the next line starts with the first one's value
        row = text[text.rfind("\n", 0, match.start()) + 1 :].split("\n", 1)[0]
        if "|" in row and _PAID_ROW.search(row):
            continue
        if not match.group("owed"):
            clause = re.split(r"[;\n]|\.\s", text[max(0, match.start() - 80) : match.start()])[-1]
            if _PROMISED.search(clause) and not _ASKING.search(clause):
                continue
            if match.group(0)[:6].lower() == "before" and (_NOT_YET.search(clause) or not (_ASKING.search(clause) or _TO_DO.search(clause))):
                continue
            clause += re.split(r"[;\n]|\.(?:\s|$)", text[match.end() : match.end() + 80])[0]
            if _DISCOUNT.search(clause) or _when_done(match, as_of):
                continue
            if _OTHER_THINGS_DAY.search(clause) and not _FOR_THE_MONEY.search(clause):
                continue  # "the statement will follow by Friday", "due for collection on Friday"
        (owed if match.group("owed") else asked).append(day)
        every.append(day)
    for match in _FELL_DUE.finditer(text):
        words = match.group(1).lower().split()
        gone = (as_of - timedelta(days=1)).isoformat() if words == ["yesterday"] else parse_due_date(words[-1], as_of=as_of, past=True)
        owed.append(gone)
        every.append(gone)
    for match in _DAYS_WORKED_OUT.finditer(text):
        clause = re.split(r"[;\n]|\.\s", text[max(0, match.start() - 80) : match.end()])[-1] + re.split(r"[;\n]|\.(?:\s|$)", text[match.end() : match.end() + 80])[0]
        if _FOR_THE_BILL.search(clause) and not _NOT_FOR_THE_BILL.search(clause) and (day := parse_due_date(match.group(1), as_of=as_of, day_first=day_first)):
            day = _this_bills_day(day, match.group(1), text, as_of=as_of, day_first=day_first)
            owed.append(day)
            every.append(day)
    if day := _due_in_its_column(text, as_of=as_of, day_first=day_first):
        owed.append(day)
        every.append(day)
    days = _unique(owed + asked if billed else every)
    if billed and not days:
        fixed = _unique(parse_due_date(m.group("day"), as_of=as_of, day_first=day_first) for m in _FIXED_DAY.finditer(text))
        days = [fixed[0]] if len(fixed) == 1 and fixed[0] else []
    return days


_DUE_HEADING = when_used(r"(?:payment[ \t]+|net[ \t]+)?due(?:[ \t]+(?:date|on|by))?|date[ \t]+due|pay(?:able)?[ \t]+by", re.IGNORECASE)
_A_DUE_CELL = when_used(_ANY_DATE + "|" + _MONTH_DAY + r"|\d{1,2}/\d{1,2}", re.IGNORECASE)


def _in_columns(line: str) -> list[str]:
    """A line's cells, set apart by bars, tabs or gaps of spaces."""
    line = line.strip()
    return [cell.strip() for cell in (line.strip("|").split("|") if "|" in line else re.split(r"\t+|[ \t]{2,}", line))] if len(line) < 400 else []


def _due_in_its_column(text: str, *, as_of: date, day_first: bool) -> str | None:
    """The day under a "Due" heading of a small table typed in an email ("Invoice | Ship date | Due | Open"), whatever its
    other headings are. None when its rows name several days: that is a list."""
    days = due_days_listed(text, as_of=as_of, day_first=day_first)
    return days[0] if len(set(days)) == 1 else None


_SETTLED_CELL = when_used(r"(?:paid(?:\s+in\s+full)?|closed|void(?:ed)?|credit(?:ed)?)", re.IGNORECASE)
_LEFT_HEADING = when_used(r"(?:open|balance|remaining|outstanding|amount\s+due|open\s+(?:amount|balance)|balance\s+due)", re.IGNORECASE)
_NOTHING_LEFT = when_used(r"[$€£]?\s*0?[.,]00|[$€£]?\s*0|-")
_TAKEN_OFF = when_used(r"\(\s*[$€£]?\s*[\d,]+\.\d\d\s*\)|-\s?[$€£]?\s?[\d,]+\.\d\d|[$€£]\s?-[\d,]+\.\d\d|[$€£]?[\d,]+\.\d\d\s?(?:-|CR)", re.IGNORECASE)


def _nothing_owed(heads: list[str], cells: list[str]) -> bool:
    """Whether a statement's row is paid, or a payment or credit: its day is nobody's to pay by."""
    return any(
        _SETTLED_CELL.fullmatch(cell) or _TAKEN_OFF.fullmatch(cell) or (_LEFT_HEADING.fullmatch(head.rstrip(" :")) and _NOTHING_LEFT.fullmatch(cell))
        for head, cell in zip(heads, cells, strict=True)
    )


def due_days_listed(text: str, *, as_of: date, day_first: bool = False) -> list[str | None]:
    """The day in each row of the first such table that has any, None for a row that names none. Rows with nothing left to
    pay are left out."""
    lines = text.split("\n")
    for n, line in enumerate(lines[:400]):
        if "due" not in line.lower() and "pay" not in line.lower():
            continue
        heads = _in_columns(line)
        at = [place for place, head in enumerate(heads) if _DUE_HEADING.fullmatch(head.rstrip(" :"))]
        if len(heads) < 3 or len(at) != 1 or any(re.search(r"\d", head) for head in heads):
            continue
        found = []
        for row in lines[n + 1 : n + 40]:
            if re.fullmatch(r"[\s|=+:_-]*", row):
                continue
            cells = _in_columns(row)
            if len(cells) != len(heads):
                break
            if _nothing_owed(heads, cells):
                continue
            found.append(parse_due_date(cells[at[0]], as_of=as_of, day_first=day_first, past=True) if _A_DUE_CELL.fullmatch(cells[at[0]]) else None)
        if any(found):
            return found
    return []


def _cells(line: str) -> list[tuple[str, str]]:
    """A row of a table read from a file, each cell with the heading the reader put before it ("Due Date: 13/01/2027"),
    or, on a worksheet, its column ("B5 (Terms): Net 30")."""
    cells = [(name.strip(), value.strip()) for name, _colon, value in (cell.strip().rpartition(": ") for cell in line.replace("\t", "|").split("|"))]
    return [(place.group(1), value) if (place := _SHEET_CELL.fullmatch(name)) else (name, value) for name, value in cells]


_SHEET_CELL = when_used(r"([A-Z]{1,3})\d{1,7}(?: \([^\n]*\))?")
# A label beside its value in a row of several: "Invoice Number | LS-88214 | Invoice Date | 12/18/2026".
_BESIDE = tuple((when_used(label, re.IGNORECASE), when_used(under, re.IGNORECASE)) for label, under in (
    (r"(?:customer|cust\.?|client|your)\s+p\.?o\.?(?:\s*(?:#|no\.?|number))?|p\.?o\.?\s*(?:#|no\.?|number)", r"(?=[\w/.-]*\d)[\w/.-]+"),
    (r"(?:invoice|inv\.?|bill|pro)\s*(?:#|no\.?|number|id)", r"(?=[\w/.-]*\d)[\w/.-]+"),
    (r"(?:payment\s+|net\s+)?due\s+date|date\s+due|(?:invoice|inv\.?|bill(?:ing)?|issue)\s+date", _ANY_DATE),
))


_BESIDE_STARTS = frozenset("cCyYpPiI\u0130\u0131bBnNdD")


def _labels_beside(row: list[str]) -> list[str]:
    """The labels of a row with their values in the next cell, as pairs."""
    # First by the letter a label starts with ("\u0130" and "\u0131" are an "i" to a pattern): most cells hold no label.
    pairs = ((label.rstrip(" :"), value) for label, value in zip(row, row[1:]) if label[:1] in _BESIDE_STARTS)
    return [f"{label}: {value}" for label, value in pairs if any(known.fullmatch(label) and kind.fullmatch(value) for known, kind in _BESIDE)]


def _boxes_read(heads: list[tuple[str, str]], under: list[tuple[str, str]], more: list[tuple[str, str]]) -> list[str]:
    """A row of headings and the row of boxes under it, as pairs: "Invoice No: 220418", "Due Date: 01/10/27". ``more``
    is the row after them: with another number or day in the same place it is a list, which names no one invoice."""
    if len(heads) != len(under) or len(heads) < 2 or any(a[0] != b[0] for a, b in zip(heads, under)):
        return []
    if not any(_SAYS_WHICH.fullmatch(label.rstrip(" :").partition(":")[0]) or label.rstrip(" :").lower().endswith((" due", "by", "on")) for _name, label in heads):
        return []  # nothing in it can say which invoice it is (the last lines here)
    out, whole = [], []  # ``whole``: where a sum without cents was put
    for n, ((_name, label), (_same, value)) in enumerate(zip(heads, under)):
        label = label.rstrip(" :")
        kinds = [pattern for heading, pattern in _BOXES if heading.fullmatch(label)]
        kind = next((pattern for pattern in kinds if pattern.fullmatch(value)), None)
        if kind is None and _OWED_HEADING.fullmatch(label) and _WHOLE_SUM.fullmatch(value):
            kind, value = _WHOLE_SUM, f"{value}.00"
            whole.append(len(out))
        if kind is None or (n + 1 < len(heads) and kind.fullmatch(heads[n + 1][1])):
            continue  # no such value under it, or the value is beside it
        if len(more) == len(heads) and more[n][0] == heads[n][0] and more[n][1] != value and kind.fullmatch(more[n][1]):
            return []
        out.append(f"{'Due date' if label.lower().endswith((' due', 'by', 'on')) and _DAY_CELL.fullmatch(value) else label}: {value}")
    # A sum without cents counts only where the row says which invoice it is, or when it is due.
    which = [n for n, pair in enumerate(out) if _SAYS_WHICH.fullmatch(pair.partition(":")[0]) and n not in whole]
    return out if which else []


# A heading that names money to pay, so a figure without cents under it is a sum: not "Total", which may count things.
_OWED_HEADING = when_used(r"(?:(?:total|net)\s+)?(?:amount|balance)\s+due|total\s+due|(?:invoice|grand)\s+total|(?:invoice|total)\s+amount", re.IGNORECASE)
_WHOLE_SUM = when_used(r"(?:[$€£]\s?)?(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{0,6})")


# A column of tax in a table: its total row has net, tax and gross side by side.
_TAX_HEADING = when_used(r"(?:sales\s+)?(?:tax|vat|gst|hst)(?:\s+amount)?(?:\s*[(@]?\s*[\d.]+\s*%\)?)?", re.IGNORECASE)


def _gross(figures: list[str]) -> str | None:
    """The one of a total row's net, tax and gross that is the other two added up."""
    values = [parse_amount(figure) for figure in figures]
    if len(values) != 3 or None in values:
        return None
    big = max(range(3), key=values.__getitem__)
    rest = sum(value for n, value in enumerate(values) if n != big)
    return figures[big] if min(values) > 0 and abs(values[big] - rest) < 0.005 else None


# One of these is in every label of a total (``_TOTAL_CELL``), and in every heading of a tax column.
_TOTAL_WORD = when_used(r"total|amount|balance|net|now|pay|remit", re.IGNORECASE)
_TAX_WORD = when_used(r"tax|vat|gst|hst", re.IGNORECASE)
_CODE_AT_END = when_used(r"(?:\s+in)?\s*\(?\b(" + _CODE + r")\)?$", re.IGNORECASE)


def _total_read(row: list[tuple[str, str]], *, taxed: bool = False) -> list[str]:
    """The total a row of a table ends in, when it is the only figure after its label: "Invoice Total: 4,862.13". In a
    table with a tax column, the gross of net, tax and gross."""
    for n, (_name, label) in enumerate(row):
        label = label.rstrip(" :")
        if len(label) > 80 or not _TOTAL_WORD.search(label):  # no label, and slow to search
            continue
        label = _LABEL_DAY.sub("", label)
        code = _CODE_AT_END.search(label)
        label = label[: code.start()] if code else label
        if len(label) > 40 or not _TOTAL_CELL.fullmatch(label):
            continue
        cells = [value for _name, value in row[n + 1 :] if _MONEY_CELL.fullmatch(value)]
        figures = set(cells)
        # A workbook writes 300 and not 300.00, so under a tax heading a whole figure counts too.
        gross = _gross([value for _name, value in row[n + 1 :] if _MONEY_CELL.fullmatch(value) or _WHOLE_SUM.fullmatch(value)]) if taxed else None
        if gross and not _MONEY_CELL.fullmatch(gross):
            gross += ".00"
        if len(figures) == 1 or gross:
            figure = gross or figures.pop()
            if code and re.search(r",\d\d$", figure):
                return [f"{label}: {figure} {code.group(1).upper()}"]  # "2 622,00 CAD"
            return [f"{label}: {code.group(1).upper() + ' ' if code else ''}{figure}"]
    return []


def _table_rows(text: str) -> str:
    """The text with what its tables' rows say put after them in words: the number and the day in a row of boxes under
    their headings, and a total on the row of its label."""
    if "|" not in text and "\t" not in text:
        return text
    lines = text.split("\n")
    rows = [_cells(line) if ("|" in line or "\t" in line.strip()) and len(line) < 4000 else [] for line in lines]
    out = []
    taxed = False  # a column of tax has been headed in this table
    above = 0  # the row over this one, with nothing between them but the mark of a table that starts
    for n, line in enumerate(lines):
        out.append(line)
        if rows[n]:
            out += _boxes_read(rows[above], rows[n], rows[n + 1] if n + 1 < len(rows) else []) if n and rows[above] else []
            taxed = taxed or _TAX_WORD.search(line) is not None and any(_TAX_HEADING.fullmatch(cell.rstrip(" :")) for pair in rows[n] for cell in pair)
            out += _total_read(rows[n], taxed=taxed)
            beside = _labels_beside([value for _name, value in rows[n]])
            if not (n and rows[n - 1] and [name for name, _value in rows[n - 1]] == [name for name, _value in rows[n]]):
                beside += _labels_beside([name for name, _value in rows[n]])  # its first row, taken for headings
            out += beside
        if line.strip() not in ("", "[table]"):
            above = n
            taxed = taxed and bool(rows[n])
    return "\n".join(out)


def _spread_headings(text: str) -> str:
    """The same for a web page's table with headings that aren't known between those that are, as it reads once its tags
    are gone: "Invoice # Customer Due Date Amount 20551 Northfield 01/12/2027 $465.48". A value is taken only where it
    can be no other column's: right after the one before it, or the only one of its kind before the next."""
    heads = [(m, next(n for n, label in enumerate(_COLUMN_LABELS) if label.fullmatch(m.group(0)))) for m in _ONE_HEADING.finditer(text)]
    pieces, done, n = [], 0, 0
    while n < len(heads):
        group = [heads[n]]
        while n + len(group) < len(heads) and _HEADING_WORDS.fullmatch(text, group[-1][0].end(), heads[n + len(group)][0].start()):
            group.append(heads[n + len(group)])
        n += len(group)
        if len(group) < 2 or not any(_SAYS_WHICH.fullmatch(m.group(0)) for m, _kind in group):
            continue
        read = _values_under(text, group)
        if read is None or _values_under(text, group, read[0]) is not None:  # a second row: a list
            continue
        pieces += [text[done : read[0]], "\n", "\n".join(read[1]), "\n"]
        done = read[0]
    return "".join(pieces) + text[done:]


def _values_under(text: str, group: list[tuple[re.Match[str], int]], start: int = 0) -> tuple[int, list[str]] | None:
    """The values under a run of headings, as pairs, and where they end; None when they don't line up."""
    first = (_VALUE_FURTHER_ON if start else _VALUE_NEXT)[group[0][1]]
    at = start or group[-1][0].end()
    found = first.match(text, at)
    while found is None and not start:  # headings after the last known one
        word = re.compile(r"[\s|]*[A-Z][A-Za-z.&/#()'-]{0,20}(?!\w)").match(text, at)
        if word is None or word.end() - group[-1][0].end() > 60:
            return None
        at = word.end()
        found = first.match(text, at)
    if found is None:
        return None
    out, at = [f"{group[0][0].group(0)}: {found.group(1)}"], found.end()
    read = True  # whether the heading before was given its value
    for n, ((before, _kind), (head, kind)) in enumerate(zip(group, group[1:]), start=1):
        beside = read and re.fullmatch(r"[\s|]*", text[before.end() : head.start()]) is not None
        window = text[at : at + 80]
        found = _VALUE_NEXT_ALONE[kind].match(window) if beside else _VALUE_IN_WORDS[kind].search(window)
        if found is None and beside and kind == 1:
            read = False  # a PO that wasn't given
            continue
        if found is None:
            return None
        another = _VALUE_NEXT_ALONE[kind].match(window, found.end()) is not None
        theirs = n + 1 < len(group) and group[n + 1][1] == kind and not text[head.end() : group[n + 1][0].start()].strip(" \t\n|")
        if not beside and (kind not in (3, 4) or (another and not theirs)):
            read = False
            continue  # what could as well be the value of the heading before it
        read = True
        out.append(f"{head.group(0)}: {found.group(1)}")
        at += found.end()
    return at, out


_DATE_LABEL = r"(?:(?:payment[ \t]+)?due(?:[ \t]+(?:date|by))?|(?:invoice|bill|issue|notice)[ \t]+date|date|tax[ \t]+point)"
# "Facility | Due date | NOTICE: Dec 15, 2026": the label in one cell, its day in the next behind that column's heading.
_LABEL_THEN_HEADED = when_used(r"(?:^|\|)[ \t]*(?:[^|:\n]{0,80}:[ \t]*)?(" + _DATE_LABEL + r")[ \t]*\|[ \t]*(?:[^|:\n]{1,60}:[ \t]*)?(" + _ANY_DATE + r")[ \t]*(?=\||$)", re.IGNORECASE | re.MULTILINE)
# "Vendor Co: 12 Mill Rd | INVOICE: Date 11/13/2026": label and day in one cell, behind the heading.
_HEADED_PAIR = when_used(r"\|[ \t]*[^|:\n]{1,60}:[ \t]*(" + _DATE_LABEL + r")[ \t]+(" + _ANY_DATE + r")[ \t]*(?=\||$)", re.IGNORECASE | re.MULTILINE)
# "DUE BY" as a heading of its own, with the reader's marker between it and the day.
_LABEL_OVER_MARKER = when_used(r"^[ \t]*(due[ \t]+(?:by|date|on))[ \t]*\n(?:[ \t]*\n)*[ \t]*\[(?:notes|heading|table|facts)\][ \t]*\n[ \t]*(" + _ANY_DATE + r")[ \t]*$", re.IGNORECASE | re.MULTILINE)
# "PRO number | BH-5510" behind another column's cell, and two numbers' labels stacked over their two values.
_STACKED_NUMBERS = when_used(r"\b(?:account|policy|customer)[ \t]+(?:number|no\.?)[ \t]+(?:invoice|bill)[ \t]+(?:number|no\.?)[ \t]*\|[ \t]*(?:[^|:\n]{1,60}:[ \t]*)?(?=[A-Z-]*\d)[\w/.-]+[ \t]+((?=[A-Z-]*\d)[\w/.-]+)[ \t]*(?=\||$)", re.IGNORECASE | re.MULTILINE)
_PRO_NUMBER = when_used(r"(?:^|[|:])[ \t]*PRO[ \t]+(?:number|no\.?|#)[ \t]*\|[ \t]*(?:[^|:\n]{1,60}:[ \t]*)?((?=[A-Z-]*\d)[\w-]{5,30})[ \t]*(?=\||$)", re.IGNORECASE | re.MULTILINE)
# A column named as a program names it: "B2 (invoice_date): 2026-12-01".
_UNDERSCORED = when_used(r"(?<![^\W_])(invoice|bill|issue|due)_(date|number)(?![^\W_])", re.IGNORECASE)


# A sheet's columns of dates, when every row has the same one: "C2 (due date): 2026-12-31".
_SHEET_DAYS = {label: when_used(rf"(?i)(?<![\w])[A-Z]{{1,3}}\d{{1,7}} \({label}\):[ \t]*(\d{{4}}-\d{{2}}-\d{{2}})[ \t]*(?=\||$)", re.MULTILINE) for label in ("invoice date", "due date")}
_NOTICE_DATE = when_used(r"(?i)^notice[ \t]+date")


def _said_as_pairs(text: str) -> list[str]:
    """Lines of "label: value" for what a file's reader set apart from its label."""
    # Each pattern only where the mark it needs is in the text at all: most emails have none of them.
    cells, marked, named = "|" in text, "[" in text, "):" in text
    found = [f"{m.group(1)}: {m.group(2)}" for pattern, there in ((_LABEL_THEN_HEADED, cells), (_HEADED_PAIR, cells), (_LABEL_OVER_MARKER, marked)) if there
             for m in pattern.finditer(text)]
    for label, pattern in _SHEET_DAYS.items() if named else ():
        days = {m.group(1) for m in pattern.finditer(text)}
        if len(days) == 1:
            found.append(f"{label.capitalize()}: {days.pop()}")
    found += [f"Invoice number: {m.group(1)}" for pattern in (_STACKED_NUMBERS, _PRO_NUMBER) if cells for m in pattern.finditer(text)]
    # "Notice date" is the date of the notice that asks, which is its own.
    return [_NOTICE_DATE.sub("Date", line) for line in dict.fromkeys(found)]


# A bill's text is asked for this way again and again while the bill is worked out: a few are kept.
@lru_cache(maxsize=4)
def _one_row_tables(text: str) -> str:
    """The text with a run of headings and the one row under it written as pairs ("Bill date: 12/05/2026 / Due date:
    01/04/2027"), and a worksheet's label and value cells likewise, so each date and number is read as what it is."""

    def pairs(run: re.Match[str]) -> tuple[int, str] | None:
        columns = [(m.group(0), next(n for n in range(len(_COLUMNS)) if m.group(f"c{n}"))) for m in _HEADING.finditer(run.group(0))]
        at, out = run.end(), []
        for label, n in columns:
            under = _VALUE_NEXT[n].match(text, at)
            if under is None:
                return None
            out.append(f"{label}: {under.group(1)}")
            at = under.end()
        return at, "\n".join(out)

    if "_" in text:
        text = _UNDERSCORED.sub(r"\1 \2", text)
    apart = _said_as_pairs(text)
    pieces, done = [], 0
    for run in _HEADINGS.finditer(text):
        if run.start() >= done and (read := pairs(run)):
            pieces += [text[done : run.start()], "\n", read[1], "\n"]
            done = read[0]
    text = _table_rows(_spread_headings("".join(pieces) + text[done:]))

    def pair(row: re.Match[str]) -> str:
        label, value = row.group(1).strip(), row.group(2).strip()
        if not _PAIR_LABEL.fullmatch(label):
            return row.group(0)
        if _MONEY_LABEL.search(label) and re.fullmatch(r"\d{1,9}(?:\.\d+)?", value):
            value = f"{float(value):,.2f}"  # a worksheet's figure as it is kept: "4800", "4800.5"
        return f"{label}: {value}"

    if "|" not in text:
        return "\n".join([text, *apart])
    text = _PAIR.sub(pair, text)
    cells = [f"{m.group(1)}: {m.group(2).strip()}" for m in _LABEL_CELL.finditer(text)]
    return "\n".join([text, *cells, *apart])


def _figure(match: re.Match[str]) -> float | None:
    """The figure after a label, read by the mark before it or the code after it: "Total: 12.500 USD" is 12.50."""
    after = _MARK_AFTER.match(match.string, match.end("figure"))
    raw = match.group("figure")
    if after and plain_letters(after.group(1)).upper() in _COMMA_DOLLARS:
        raw = raw.lstrip("$ ")  # "$120.000 CLP": thousands, whatever the "$"
    return parse_amount(f"{raw} {after.group(1)}" if after and raw[0].isdigit() else raw)


# What a payment advice says went to the bank, after retainage, discounts and backcharges are off.
_REMITTANCE = when_used(r"(?i)\b(?:remittance|payment)\s+(?:advice|notice|detail|summary)|\bpayment\s+remittance\b")
_SENT_RE = when_used(
    r"(?i)\b(?P<label>(?:total\s+)?net\s+(?:amount\s+)?(?:paid|payment)|(?:total\s+)?(?:ach|check|cheque|eft|wire|deposit)\s+(?:amount|total)|(?:total\s+)?(?:payment\s+amount|amount\s+paid)|total\s+paid|"
    r"(?:check|cheque|ach|eft|wire)\s{1,8}(?:(?:no\.?|number|#)\s{0,8})?[\w-]{0,20}\s{0,8}(?:for|of|in\s+the\s+amount\s+of))\s{0,8}(?:[:|-]\s{0,8})?" + _MARK + r"?\s{0,8}(?P<amount>\d[\d,]{0,15}\.\d{2})(?!\d)"
)


def _sent(text: str) -> float | None:
    """The amount a payment advice says was paid ("Net paid", "ACH amount", "Check no. 4471 for"); None for another
    text, or when it names two such amounts and no total."""
    if not _REMITTANCE.search(text[:400]):
        return None
    found = [(m.group("label").lower(), parse_amount(m.group("amount"))) for m in _SENT_RE.finditer(text)]
    amounts = {amount for _label, amount in found if amount}
    totals = {amount for label, amount in found if amount and "total" in label}
    for some in (amounts, totals):
        if len(some) == 1:
            return some.pop()
    return None


def _next_part(text: str, printed: set[float], as_of: date) -> tuple[str, float] | None:
    """The day and sum of the part of a bill to be paid next (bill_lines.next_part)."""
    def day(raw: str) -> str | None:
        raw = raw.strip()
        return parse_due_date(raw, as_of=as_of) if _DAY_CELL.fullmatch(raw) or _DAY_AND_MONTH.fullmatch(raw) else None

    return bill_lines.next_part(text, printed, day, as_of.isoformat())


# A total on a line of its own, and whether it is printed as a credit ("Total due 757.00 CR").
_TOTAL_LINE = when_used(
    r"(?im)(?:^|\|)[ \t]*(?:(?:invoice|grand)[ \t]+total|total(?:[ \t]+(?:amount[ \t]+)?due)?|balance(?:[ \t]+due)?|amount[ \t]+due)\b[ \t:|]*[$€£]?[ \t]?[\d,]+\.\d\d([ \t]?CR\b(?!\.?[ \t]{0,3}cards?\b))?"
)


# A paper that calls itself a credit note on a line of its own.
_CREDIT_PAPER = when_used(r"(?im)^[ \t]*credit[ \t]+(?:memo(?:randum)?|note)(?:[ \t]*(?:no\.?|number|#)?[ \t]*:?[ \t]*[\w-]{0,12}\d[\w-]{0,12})?[ \t]*$")


def calls_itself_credit(text: str) -> bool:
    return _CREDIT_PAPER.search(text[:1000]) is not None


def ends_in_credit(text: str) -> bool:
    """Whether no sum is to be read from this paper, because the last total printed is a credit. Not where that is a plain
    "Total" or "Balance" (a column of credits, unused credit on the account) under an amount due that asks for another
    sum, unless the paper calls itself a credit note: no sum is better than a wrong one.

    Not the same question as ``invoices.reads_as_credit_total``, which asks whether one given sum is itself a credit."""
    last = due = None
    for last in _TOTAL_LINE.finditer(text):
        if "due" in last.group(0).lower() and last.group(1) is None:
            due = last
    if last is None or last.group(1) is None:
        return False
    if due is None or calls_itself_credit(text) or not re.match(r"(?i)\W*(?:total(?!\s+(?:amount\s+)?due)|balance(?!\s+due))", last.group(0)):
        return True
    asked, credit = (float(re.search(r"[\d,]+\.\d\d", one.group(0))[0].replace(",", "")) for one in (due, last))
    return asked in (0, credit)


# A line that says money was already paid, and the plain "Balance" under it: what is left to pay.
_PAID_PART = when_used(r"(?im)^(?>[^\n]*?\b(?:deposit|down[ \t-]?payment|amount[ \t]+paid|paid[ \t]+to[ \t]+date|payments?[ \t]+received)\b)[^\n]*?\d\.\d\d")  # each line gone over once
_BALANCE_LINE = when_used(r"(?im)^[ \t]*balance[ \t]*[:|]?[ \t]*[$€£]?[ \t]?([\d,]+\.\d\d)[ \t]*$")


# A later page headed as a statement of the account, sent along in the same PDF.
_STATEMENT_PAGE = when_used(r"(?m)^\[page (?:[2-9]|\d\d+)\]\n(?:.*\n){0,3}?[ \t]*(?i:(?:account[ \t]+statement|statement(?:[ \t]+of[ \t]+account)?))[ \t]*$")


def _before_statement(text: str) -> str:
    """An invoice's own pages, when a statement follows them that would give its balance as this invoice's total."""
    page = _STATEMENT_PAGE.search(text)
    if page is None:
        return text
    own = text[: page.start()]
    return own if re.search(r"(?i)\binvoice\b", own) and (OWED_RE.search(own) or _TOTAL_RE.search(own)) else text


# A table's rows of what it comes to, what was paid and what is left: "A4: Total | B4: 3,150", "Please pay | $445.00".
_SUM_ROW = when_used(
    r"^(?:[A-Z]{1,3}\d{1,7}: )?(?P<label>(?:invoice )?total|paid|deposit|balance|please pay)(?: \||:) (?:[A-Z]{1,3}\d{1,7}: )?\$?(?P<figure>[\d,]+(?:\.\d\d?)?)$",
    re.IGNORECASE | re.MULTILINE,
)
_SUM_ROWS = {"total": "total", "invoice total": "total", "paid": "paid", "deposit": "paid", "balance": "left", "please pay": "left"}


def _left_in_table(text: str) -> list[tuple[str, float]]:
    """A table's "Balance" or "Please pay" row, when it is its total less what was paid: what is left to pay."""
    rows = {_SUM_ROWS[plain_letters(m.group("label"))]: parse_amount(m.group("figure")) for m in _SUM_ROW.finditer(text)}
    total, paid, left = (rows.get(name) for name in ("total", "paid", "left"))
    if total and paid and left and abs(total - paid - left) < 0.005:
        return [("balance", left)]
    return []


# A part of the total said to be paid already, on a line of its own: "Less deposit (2,500.00)", "Amount paid 2,500.00",
# "Less: deposit paid -2,500.00". Not "Deposit required", nor "Less deposit due now".
_PAID_LINE = when_used(
    r"(?im)^[ \t]*(?P<less>less\b[ \t:]*)?(?P<what>deposits?|down[ \t-]?payment|retainer|amount[ \t]+paid|paid[ \t]+to[ \t]+date|payments?)"
    r"(?P<paid>[ \t]+(?:paid|received))?(?:[ \t]+(?:on[ \t]+)?\d{1,2}/\d{1,2}/\d{2,4})?[ \t:|]*"
    r"(?P<minus>[-(\u2212][ \t]?)?[$€£]?[ \t]?(?P<minus2>-)?(?P<sum>\d[\d,]*\.\d\d)[ \t]?\)?[ \t|]*$"
)
_STRUCK_BALANCE = when_used(r"(?i)\b(?:balance|amount[ \t]+(?:now[ \t]+)?due|pay[ \t]+this[ \t]+amount)\b[^\n]*?\d\.\d\d")
_WHOLE_TOTAL = when_used(r"(?im)(?:^|\|)[ \t]*(?:(?:invoice|grand)[ \t]+)?total\b[^\n]*?(?<![\d,.])(\d[\d,]*\.\d\d)[ \t|]*$")


def paid_off(text: str, as_of: date) -> bool:
    """Whether what was taken off under a bill's "Total" comes to all of it, so nothing is left to pay."""
    if _PAID_LINE.search(text) is None:
        return False
    total = _owed(text, [], as_of)[0]
    return total is not None and _less_paid(text, total) is None


def _less_paid(text: str, total: float | None) -> float | None:
    """What is left of a "Total" with money taken off under it and no balance line: the total less what was paid. None
    when more was paid than the total, or all of it: there is no sum to ask for."""
    if total is None or _STRUCK_BALANCE.search(text):
        return total
    at = next((m.end() for m in _WHOLE_TOTAL.finditer(text) if parse_amount(m.group(1)) == total), None)
    if at is None:
        return total
    paid = Decimal(0)
    for line in _PAID_LINE.finditer(text, at):
        what = line.group("what").lower()
        taken = line.group("less") or line.group("paid") or line.group("minus") or line.group("minus2")
        if taken or "paid" in what:
            paid += Decimal(line.group("sum").replace(",", ""))
    if not paid:
        return total
    left = Decimal(str(total)) - paid
    return float(left) if left > 0 else None


def says_left_to_pay(text: str, amount: float, total: float) -> bool:
    """Whether a file says itself that ``amount`` is what is left to pay: printed as the amount or balance due, or what
    ``total`` comes to once the money taken off under it is taken off."""
    text = _DUE_ON_THIS.sub(r"\1", on_show(without_long_blanks(text)))  # "Net due this invoice"
    text = money.with_commas(without_deletions(in_english(text)))
    due = [_figure(m) for m in OWED_RE.finditer(text) if not m.group("not")]
    due += [parse_amount(m.group(2)) for m in AMOUNT_CELL_RE.finditer(text) if re.search(r"(?i)\bdue$", m.group(1).strip())]
    due += [left for _label, left in _left_in_table(text)]
    if (paid := _PAID_PART.search(text)) is not None:
        due += [parse_amount(m.group(1)) for m in _BALANCE_LINE.finditer(text, paid.end())]
    return amount in due or _less_paid(text, total) == amount


# Where a file gives its own number or due date: a label of its own at the start of a line or cell, and the value ending
# there. "This replaces invoice 4400" and "Discount due date: ..." only mention one.
_FIELD_START = r"(?im)(?:^|\||[ \t]{2})[ \t]*(?:[A-Z]{1,3}\d{1,7}: )?"
_FIELD_END = r"(?=[ \t.]{0,4}(?:$|\|)|[ \t]{2}|[ \t]+[A-Za-z][A-Za-z ]{0,20}:)"
_NUMBER_FIELD = when_used(
    _FIELD_START + r"(?:(?:tax|sales|commercial|vat)[ \t]+)?(?:invoice|inv\.?|bill)"
    r"(?:[ \t]{0,4}(?:(?:number|num|no|id)\b\.?|#|\u2116)[ \t:#|]{0,8}|[ \t]{0,4}[:#|][ \t:#|]{0,8})(?:[A-Z]{1,3}\d{1,7}: )?"
    r"(?P<id>[A-Za-z0-9#][\w\-/.]{0,30}?)" + _FIELD_END
)
_DUE_FIELD = when_used(
    _FIELD_START + r"(?:(?:payment|invoice|balance)[ \t]+(?:is[ \t]+)?)?(?:due(?:[ \t]+(?:date|by|on))?|date[ \t]+due|(?:please[ \t]+)?pay(?:able)?[ \t]+(?:by|on|before))"
    r"[ \t:|\-]{0,8}(?:[A-Z]{1,3}\d{1,7}: )?(?P<day>[A-Za-z0-9][A-Za-z0-9 ,./\-]{4,24}?)" + _FIELD_END
)


def own_numbers(text: str) -> list[str]:
    """The numbers a file gives as its invoice's own ("Invoice Number: HP-301"), not ones it only mentions."""
    return [_normalize_id(m.group("id")) for m in _NUMBER_FIELD.finditer(in_english(on_show(without_long_blanks(text))))]


def own_due_days(text: str, *, as_of: date) -> list[str]:
    """The days a file gives as its own due date ("Due Date: ..."), not ones it only mentions."""
    text = in_english(on_show(without_long_blanks(text)))
    return [day for m in _DUE_FIELD.finditer(text) if (day := parse_due_date(m.group("day"), as_of=as_of))]


def says_an_amount_is_due(text: str) -> bool:
    """Whether the words ask for a sum: "Amount due: $500.00"."""
    return any(not m.group("not") for m in OWED_RE.finditer(money.with_commas(without_long_blanks(text))))


def names_the_amount_due(label: str) -> bool:
    """Whether a label says the figure after it is what is to be paid ("Amount due"), not only a total."""
    return OWED_RE.search(f"{label.rstrip(' :')}: $1.00") is not None


# "This invoice | $9,000.00" under the fee and what was billed before: a consultant's or an architect's sum to pay. Not
# where tax or expenses are added under it.
_THIS_INVOICE = when_used(
    r"(?:^|\|)[ \t]*(?:amount[ \t]+)?this[ \t]+(?:invoice|bill(?:ing)?)(?:[ \t]+(?:amount|total))?[ \t]*[:|]?[ \t]*(?P<figure>" + _FIGURE + r")[ \t]*$",
    re.IGNORECASE | re.MULTILINE,
)
_BILLED_BEFORE = when_used(r"(?i)\b(?:previously|prior)\s+(?:billed|invoiced|billings?)\b|\bbilled\s+to\s+date\b")
_ADDED_UNDER = when_used(r"(?i)\b(?:tax|vat|gst|hst|expenses?|reimbursabl\w*|shipping|freight|fees?)\b")


def _this_invoice(text: str) -> float | None:
    if not _BILLED_BEFORE.search(text):
        return None
    said = [match for match in _THIS_INVOICE.finditer(text) if not _ADDED_UNDER.search(text, match.end())]
    amounts = {_figure(match) for match in said} - {None, 0.0}
    return amounts.pop() if len(amounts) == 1 else None


# A total's row under columns of net, tax and gross: what is owed is the gross, where the three add up.
_GROSS_ROW = when_used(
    r"^(?:[^|:\n]{0,30}:[ \t]*)?(?:(?:grand|invoice)[ \t]+)?total(?:[ \t]+(?:amount[ \t]+)?(?:due|payable))?[ \t]*"
    r"\|[ \t]*net[^|:\n]{0,8}:[ \t]*[$€£]?([\d,]+\.\d\d)[ \t]*\|[ \t]*(?:vat|tax|gst)[^|:\n]{0,8}:[ \t]*[$€£]?([\d,]+\.\d\d)[ \t]*"
    r"\|[ \t]*(?:gross|total)[^|:\n]{0,8}:[ \t]*[$€£]?([\d,]+\.\d\d)[ \t|]*$",
    re.IGNORECASE | re.MULTILINE,
)


def _gross_total(text: str) -> tuple[float | None, set[float]]:
    """The gross of the last total row laid out as net, tax and gross, and the row's other two figures."""
    gross, parts = None, set()
    for row in _GROSS_ROW.finditer(text):
        net, tax, whole = (parse_amount(figure) or 0.0 for figure in row.groups())
        if tax and abs(net + tax - whole) < 0.005:
            gross, parts = whole, {net, tax}
    return gross, parts


def _owed(text: str, figures: list[tuple[int, float]], as_of: date) -> tuple[float | None, list[float]]:
    """What the text says is to be paid, and the figures it names as something else. ``figures`` is every amount read,
    with where it starts.

    What is owed is the figure labelled so ("Balance due", "Amount due", "Pay this amount"): the last such label, as
    a balance is struck after the deposit is taken off. A column headed "Amount due" with a figure on each row says
    what each row's is, so it isn't one. With no such label, it is the total printed under a subtotal, or the one figure
    named as the invoice's ("Invoice Total"), or as "Total"."""
    text = _before_statement(text)
    named = {m.end() for pattern in (_NOT_OWED_RE, _LIMIT_RE) for m in pattern.finditer(text)}
    other = {amount for at, amount in figures if at in named}
    not_owed = [amount for amount in _unique(amount for _at, amount in figures) if amount in other and all(at in named for at, value in figures if value == amount)]
    if (sent := _sent(text)) is not None:
        return sent, not_owed
    found: list[tuple[str, float]] = []
    least: list[tuple[str, float]] = []  # an instalment's "Minimum amount due", when nothing else says what is owed
    columns: dict[str, set[float]] = {}
    for match in OWED_RE.finditer(text):
        amount = _figure(match)
        if amount is None or match.group("not"):
            if amount and match.group("not").lower().startswith("min"):
                least.append(("minimum", amount))
            continue
        label = re.sub(r"\s+", " ", match.group("label").lower())
        line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
        after = text[match.end() : match.end() + 3]
        if line.rstrip().endswith("|") or (after.lstrip(" ").startswith("|") and ":" in match.group(0)):
            columns.setdefault(label, set()).add(amount)
        found.append((label, amount))
    found = [(label, amount) for label, amount in found if len(columns.get(label, ())) < 2]
    for match in AMOUNT_CELL_RE.finditer(text):
        if re.search(r"(?i)\bdue(?:\s+this\s+(?:request|application|draw))?$", match.group(1).strip()):
            found.append((match.group(1).lower(), parse_amount(match.group(2)) or 0.0))
    if not found:
        found = [("to pay", amount) for match in _TO_PAY_ROW.finditer(text) if (amount := _figure(match))]
    if not found and least and not _WHOLE_BALANCE_RE.search(text):
        found = least
    if ends_in_credit(text):
        return None, not_owed  # what is owed is owed to you
    gross, parts = _gross_total(text)
    found = [(label, amount) for label, amount in found if amount not in parts]
    if not found:
        found = _left_in_table(text)
    if found:
        last = found[-1][0]
        owed = max(amount for label, amount in found if label == last)
        return (owed if owed >= 0.01 else None), not_owed
    if (this := _this_invoice(text)) is not None:
        return this, not_owed
    if (paid := _PAID_PART.search(text)) is not None:
        left = [parse_amount(m.group(1)) for m in _BALANCE_LINE.finditer(text, paid.end())]
        if left and left[-1]:
            return left[-1], not_owed
    if (part := _next_part(text, {amount for _at, amount in figures}, as_of)) is not None:
        return part[1], not_owed
    if gross is not None:
        return gross, not_owed
    under = [m.end() for m in _SUBTOTAL_RE.finditer(text)]
    if under:
        totals = [_figure(m) for m in _TOTAL_RE.finditer(text, under[-1])]
        totals += [parse_amount(m.group(2)) for m in AMOUNT_CELL_RE.finditer(text, under[-1]) if is_total_word(m.group(1), due=False)]
        totals = [amount for amount in totals if amount]
        if totals:
            return totals[-1], not_owed
    finals = {_figure(m) for m in _FINAL_RE.finditer(text)} - {None, 0.0}
    if len(finals) == 1:
        return finals.pop(), not_owed
    please = {_figure(m) for m in _PLEASE_RE.finditer(text) if not text[max(0, m.start() - 9) : m.start()].rstrip().endswith(",")} - {None, 0.0}
    if len(please) == 1:
        return please.pop(), not_owed
    # The word "Total" alone: the last, when no other comes to more. Not "Total 40.00 $1,200.00" (hours, then money).
    plain = [_figure(m) for m in _TOTAL_RE.finditer(text) if not _MORE_FIGURES.match(text, m.end())]
    plain = [amount for amount in plain if amount]
    return (plain[-1] if plain and plain[-1] == max(plain) else None), not_owed


# What a statement comes to, by the lines that say so. At nothing, the sums listed above it are not owed.
_STATEMENT_HEAD = when_used(r"(?i)\bstatement\b(?!\s+of\s+work)")
_BALANCE_SAID = when_used(
    r"(?im)\b(?:(?:balance|amount|total)\s+(?:now\s+)?due|(?:closing|current|ending|outstanding|account|new|total)\s+balance(?:\s+due)?)\s*+[:=|]?\s*+" + _MARK + r"?\s*+(?P<figure>\d[\d,]*\.\d\d)(?![\d.])"
)

_PAID_IN = when_used(r"(?i)\b(?:payments?|paid|credits?)\b[^\n\d]{0,40}\d")
_DUE_ON_A_DAY = when_used(r"(?i)\bdue\b[^\n$]{0,12}?(?:\d{1,2}[/-]\d|\d{4}-\d|\b(?:jan|feb|mar|apr|may|june?|july?|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d)")


def _settled_statement(text: str) -> bool:
    """A statement whose last balance is 0.00. It says what it is before its first sum: a bill that mentions a statement
    further down is none, nor is one with a day to pay by. And it lists what was paid, or nothing shows why none is left."""
    if not _STATEMENT_HEAD.search(text[:400]):
        return False
    first = AMOUNT_RE.search(text)
    if not _STATEMENT_HEAD.search(text[: min(400, first.start() if first else 400)]) or _DUE_ON_A_DAY.search(text) or not _PAID_IN.search(text):
        return False
    said = [match.group("figure") for match in _BALANCE_SAID.finditer(text)]
    return bool(said) and parse_amount(said[-1]) == 0


# A German, French, Spanish or Italian supplier's invoice, by its own word for one. Its labels and months are put in
# English before the text is read, so its number, total and due date are found as an English one's are.
# "Total TTC" (with all taxes), "Net à payer" and "Gesamtbetrag" say which language it is on their own.
_FOREIGN_INVOICE = when_used(r"\b(?:rechnung|facture|factura|fattura|factuur|(?:total|montant)\s+ttc\b|net\s+[àa]\s+payer\b|gesamtbetrag\b|gesamtsumme\b|bruttobetrag\b|zahlbetrag\b|zu\s+zahlende[rn]?\s)", re.IGNORECASE)
_NUMBER_SIGN = r"(?:\s*+[-:]?\s*+(?:nr\.?|nummer|n\.?[°ºo]\.?|num[ée]ro|n[úu]m(?:ero)?\.?|numero))?"
_NOT_IN_FULL = when_used(r"\d\s?%|skonto|escompte|descuento|sconto|rabais|remise|(?<!ohne )abzug|acompte|anzahlung|anticipo|acconto", re.IGNORECASE)
_NO_DISCOUNT = when_used(r"(?:pas\s+d['\u2019]|aucun\s+|sans\s+|kein\s+|sin\s+|senza\s+|nessuno\s+)(?:escompte|skonto|descuento|sconto|rabais|remise)", re.IGNORECASE)


def _for_less(match: re.Match) -> bool:
    """Whether the days a foreign invoice gives are for paying less, or a part: its line says so, or the line it runs on to."""
    text = match.string
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    line = text[max(start, match.start() - 100) : len(text) if end < 0 else end][:250]
    if end >= 0 and not line.rstrip().endswith((".", ";")):
        after = text[end + 1 : end + 100].split("\n")[0].lstrip()
        if after[:1].islower() or after[:1].isdigit():
            line = f"{line} {after}"
    return bool(_NOT_IN_FULL.search(_NO_DISCOUNT.sub("", line)))


_FOREIGN_WORDS = (
    # The invoice's own date, which its days to pay count from: without it they would count from the day it came.
    (when_used(r"\b(?:rechnungsdatum|date\s+(?:de\s+(?:la\s+)?facture|de\s+facturation|d['\u2019][ée]mission)|fecha\s+(?:de\s+(?:la\s+)?(?:factura|emisi[óo]n))|data\s+(?:fattura|di\s+emissione))\b", re.IGNORECASE), "invoice date"),
    (when_used(r"(?<![^\n|])[ \t]{0,20}\b(?:datum|fecha|data)(?=[ \t]{0,20}[:|][ \t]{0,20}\d)", re.IGNORECASE), "date"),
    # "Facture d'acompte 26-1147", "Factura de exportación E N.º 0002-31": the kind of invoice, and its letter, before its number.
    (when_used(r"\b(?:rechnungs?|(?:facture|factura|fattura)(?:\s{1,9}(?:d['\u2019]\s?|de\s{1,3}|di\s{1,3})[^\W\d_]{3,14}(?![^\W_]))?(?:\s{1,9}[A-E](?=\s{1,9}n))?)" + _NUMBER_SIGN + r"\s*+:?\s*+(?!\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2})(?=[A-Z]{0,6}[-/]?\d)", re.IGNORECASE), "invoice no. "),
    (when_used(r"\b(?:rechnungs|facture|factura|fattura)" + _NUMBER_SIGN[:-1] + r"\s*+:?\s*+(?=\|)", re.IGNORECASE), "invoice no. "),  # alone in its cell
    (when_used(r"\b(?:(?:acompte|solde|montant|reste|somme|net|total)(?:[ \t]{1,9}(?:\d{1,3}[ \t]?%|ttc|d[ûu]))?[ \t]{1,9}(?:[àa][ \t]{1,9}(?:payer|r[ée]gler)(?![ \t]{1,9}avant)|d[ûu])(?!\w)|"
                r"saldo\s+(?:pendiente|a\s+pagar)|importe\s+a\s+pagar)", re.IGNORECASE), "total due"),
    # "Règlement à 30 jours", "Zahlbar innerhalb von 14 Tagen", "Pago a 30 días". The days of a discount have another word before them.
    # Not beside a discount or a part paid ahead: those days aren't when the whole is due.
    (when_used(r"\b(?:r[èe]glement|paiement|payable|zahlbar|zahlungsziel|zahlung|pago|pagamento|pagadero|pagabile)\b(?:[ \t]{1,9}(?:net|[àa]|sous|dans|les|innerhalb|binnen|von|in|en|entro)){0,4}[ \t:]{1,9}(\d{1,3})[ \t]{1,9}(?:jours|tagen?|d[íi]as|giorni)\b", re.IGNORECASE), lambda m: m.group(0) if _for_less(m) else f"net {m.group(1)} days"),
    (when_used(r"(?<=days, )soit[ \t]{1,9}(?:le|au)[ \t]{1,9}(?=\d)", re.IGNORECASE), "due "),
    (when_used(r"\b(?:rechnungsbetrag|gesamtbetrag|endbetrag|zahlbetrag|zu\s+zahlen(?:der\s+betrag)?|gesamtsumme|bruttobetrag|montant\s+total|montant\s+ttc|total\s+ttc|(?:total|net)\s+[àa]\s+payer|"
                r"total\s+a\s+pagar|importe\s+total|totale\s+(?:da\s+pagare|fattura))\b", re.IGNORECASE), "total due"),
    (when_used(r"(?<!\w)(?:f[äa]llig(?:keit(?:sdatum)?)?(?:\s+(?:am|bis))?|zahlbar\s+bis(?:\s+zum)?|bis\s+(?:sp[äa]testens\s+)?zum|[àa]\s+(?:r[ée]gler|payer)\s+avant\s+le|"
                r"(?:date\s+d['’]\s?)?[ée]ch[ée]ance(?:\s+le)?|(?:con\s+|fecha\s+de\s+)?vencimiento(?:\s+el)?|vence\s+el|(?:data\s+di\s+)?scadenza)\s*:?\s*(?=[\d|])", re.IGNORECASE), "due "),
    (when_used(r"\bfactuurdatum\b", re.IGNORECASE), "invoice date"),
    (when_used(r"\bfactuur(?:[ \t]{0,3}(?:nummer|nr\.?))[ \t]*+:?[ \t]*+(?=\|?[ \t]*+[A-Z]{0,6}[-/]?\d)", re.IGNORECASE), "invoice no. "),
    (when_used(r"\b(?:vervaldatum|uiterste[ \t]{1,9}betaaldatum)\b[ \t]*:?[ \t]*(?=[\d|])", re.IGNORECASE), "due "),
    (when_used(r"\b(?:totaal[ \t]{1,9})?te[ \t]{1,9}(?:voldoen|betalen)\b(?=[ \t]*[:|]?[ \t]*(?:€|EUR|\d))", re.IGNORECASE), "total due"),
)
_FOREIGN_MONTHS = (
    "january januari janvier januar jänner enero gennaio", "february februari février fevrier februar febrero febbraio", "march maart mars märz maerz marzo",
    "april avril abril aprile", "may mei mai mayo maggio", "june juin juni junio giugno", "july juillet juli julio luglio",
    "august augustus août aout agosto", "september septembre septiembre setiembre settembre", "october octobre oktober octubre ottobre",
    "november novembre noviembre", "december décembre decembre dezember diciembre dicembre",
)
_IN_ENGLISH = {word: names.split()[0].title() for names in _FOREIGN_MONTHS for word in names.split()}
_FOREIGN_DAY = when_used(r"\b(\d{1,2})\.?(?:er)?\s+(?:de\s+)?(" + "|".join(sorted(_IN_ENGLISH, key=len, reverse=True)) + r")(?:\s+(?:de\s+)?(\d{4}))?\b", re.IGNORECASE)


def in_english(text: str) -> str:
    """The text with a German, French, Spanish or Italian invoice's labels and months in English, for reading its
    fields. Any other text comes back as it is."""
    if not _FOREIGN_INVOICE.search(text or ""):
        return text
    for pattern, word in _FOREIGN_WORDS:
        text = pattern.sub(word, text)
    return _FOREIGN_DAY.sub(lambda m: f"{m.group(1)} {_IN_ENGLISH[plain_letters(m.group(2))]}" + (f" {m.group(3)}" if m.group(3) else ""), text)


# A file named by a number alone ("9003318821.pdf", "KP-88121.pdf"), and what else such a number can be.
_NAMED_BY_NUMBER = when_used(r"((?!PO|SO|WO|RFQ|CHK|ACH|IMG|DSC|SKM|SCAN|DOC|FAX)[A-Z]{0,5}[-_]?\d{5,12})\.pdf\n", re.IGNORECASE)
_OTHER_NUMBER = r"(?:purchase|order|p\.?o\b|customer|account|acct|client|statement|check|cheque|quote|contract|policy|phone|tel|fax|vat|tax\s+id|delivery|sold\s+to|payer)"


def _number_of_file(text: str, pos: list[str]) -> list[str]:
    """The number an invoice's file is named by, when the invoice prints it and says of no number what it is: many
    systems save an invoice under its number alone. One it calls an order's, a customer's or an account's isn't it."""
    name = _NAMED_BY_NUMBER.match(text)
    if name is None or _normalize_id(name.group(1)) in pos or not re.search(r"\binvoice\b", text, re.IGNORECASE):
        return []
    printed = [m.start() for m in re.finditer(r"(?<![\w.,/-])" + re.escape(name.group(1)) + r"(?![\w-]|[.,/]\d)", text) if m.start() >= name.end()]
    called = re.compile(_OTHER_NUMBER + r"[^|\n\d]{0,24}$", re.IGNORECASE)
    if not printed or any(called.search(text[max(0, at - 50) : at]) for at in printed):
        return []
    return [_normalize_id(name.group(1))]


# "No.   QT-5521" on a line of its own, where the paper's heading only says "Revised invoice".
_JUST_NO = when_used(r"^[ \t]{0,20}(?:no|nr|number)\b\.?[ \t]{0,20}[:|#]?[ \t]{0,20}(" + _LABELLED_ID + r")[ \t]{0,20}(?:\||$)", re.IGNORECASE | re.MULTILINE)
_HEADED_INVOICE = when_used(r"^(?:[^\n]{0,80}(?:\||[ \t]{3}))?[ \t]{0,20}(?:(?:tax|sales|commercial|service|freight|final|revised|corrected|pro ?forma)[ \t]{1,3}){0,2}invoice[ \t]*(?:\||$)", re.IGNORECASE | re.MULTILINE)
# A fee or a toll is known by the number of its notice, which goes on the check: "Notice no. 2026-3381", "Notice No. 7740 2281 953".
_NOTICE_RE = when_used(r"\bnotice[ \t]{1,9}(?:(?:number|no|nr)(?![^\W_])|\#)[.:# \t|]{1,20}(\d{3,4}(?:[ ]\d{3,4}){1,3}(?![\w-]|[.,/]\d)|" + _LABELLED_ID + ")", re.IGNORECASE)


def _number_beside_no(text: str) -> list[str]:
    """The number after a mere "No." at the top of a paper that is headed as an invoice, when there is one."""
    top = text[:3000]
    found = {_normalize_id(m.group(1)) for m in _JUST_NO.finditer(top) if not _NO_ID.fullmatch(m.group(1))} if _HEADED_INVOICE.search(top) else set()
    return list(found) if len(found) == 1 else []


def _notice_number(text: str) -> list[str]:
    """The number of the notice that asks for a fee; not that of a kind of letter ("Notice CP504"), which many have alike."""
    found = {_normalize_id(m.group(1)) for m in _NOTICE_RE.finditer(text[:6000]) if not _NO_ID.fullmatch(m.group(1)) and sum(ch.isdigit() for ch in m.group(1)) >= 5}
    return list(found) if len(found) == 1 else []


# A direct debit's words for the sum owed and its day: "Amount to be collected £60.00", "collected by Direct Debit on or after".
_TO_BE_COLLECTED = when_used(r"\bamount[ \t]+to[ \t]+be[ \t]+(?:collected|debited)\b(?![ \t]+(?:on|by|from)\b)[ \t]*:?[ \t]*", re.IGNORECASE)
_BY_DEBIT_DAY = when_used(r"\b(?:direct[ \t]+debit[ \t]+date[ \t]*:?|(?:collected|debited|taken)[ \t]+by[ \t]+direct[ \t]+debit[ \t]+on(?:[ \t]+or[ \t]+(?:after|around|about))?)[ \t]*(?=\d)", re.IGNORECASE)

# A rent or service charge demand has no invoice number: its reference is one, when it carries the month it is for.
_DEMAND_HEADING = when_used(r"^[ \t]*(?:ground[ \t]+rent|rent|service[ \t]+charge)[ \t]+demand[ \t]*$", re.IGNORECASE | re.MULTILINE)
_DEMAND_REFERENCE = when_used(r"^[ \t]*(?:our[ \t]+)?ref(?:erence)?\.?[ \t]*[:|][ \t]*([A-Z0-9]{1,8}(?:[/-][A-Z0-9]{1,8}){1,4})[ \t]*$", re.IGNORECASE | re.MULTILINE)
_A_PRINTED_DAY = when_used(_ANY_DATE, re.IGNORECASE)


def _demand_number(text: str, *, as_of: date) -> list[str]:
    """A demand's reference, when its last part is the month of a day it prints ("CE/7/1226"). One that stays the same
    month after month is the tenant's, and would make each month's demand look like the last one sent again."""
    reference = _DEMAND_REFERENCE.search(text[:3000]) if _DEMAND_HEADING.search(text[:3000]) else None
    if reference is None:
        return []
    day_first = reads_day_first(text, as_of)
    days = {parse_due_date(m.group(0), as_of=as_of, day_first=day_first, past=True) for m in _A_PRINTED_DAY.finditer(text[:6000])} - {None}
    months = {form for day in days for form in (day[5:7] + day[2:4], day[5:7] + day[:4], day[2:4] + day[5:7], day[:4] + day[5:7])}
    return [_normalize_id(reference.group(1))] if re.split(r"[/-]", reference.group(1))[-1] in months else []


_FILE_NAME = when_used(r"[^\n|]{1,200}\.(?:pdf|xlsx?|xlsm|csv|docx?|tiff?|jpe?g|png|html?|txt)(?=\n)", re.IGNORECASE)
_IN_BRACKETS = when_used(r"(" + _MARK + r"?[ \t]*)\([ \t]*((?:" + _MARK + r"[ \t]*)?(?:" + _BARE_FIGURE + r"))[ \t]*\)")


# A card's number by its first digits and length (Visa, Mastercard, American Express, Discover).
_CARD_SHAPE = when_used(r"4\d{15}|5[1-5]\d{14}|3[47]\d{13}|6011\d{12}")


def _card_or_account(value: str, *, named: bool, secrets: list[str]) -> bool:
    """A long number that is the account or card number the text names elsewhere or, with no "number" or "#" before
    it, a card's (its check digit adds up)."""
    if len(value) < 13 or not value.isdigit():
        return False
    if any(value in secret for secret in secrets):
        return True
    luhn = sum(sum(divmod(int(digit) * (1 + at % 2), 10)) for at, digit in enumerate(reversed(value)))
    return not named and bool(_CARD_SHAPE.fullmatch(value)) and luhn % 10 == 0


def _invoice_numbers(text: str, *, as_of: date) -> list[str]:
    """The invoice numbers a text names, in the order it does; those less sure (alone on the line under the word, or
    a year or a day as it could be, "Invoice 2026") after the others.

    After a label that says a number follows, it is the whole of what stands there. The word "invoice" alone is a
    looser label: the number is on its line, or alone on the next one, and never a street number, a phone number, an
    amount or a count. A file's name (the first line of its text) says it only when the file doesn't print one."""
    sure: list[str] = []
    less: list[str] = []
    printed: set[str] = set()
    in_name: list[str] = []
    name = _FILE_NAME.match(text)
    secrets = [re.sub(r"\D", "", match.group(0)) for match in BANK_SECRET_RE.finditer(text)]
    labelled: dict[int, re.Match[str]] = {m.start(): m for m in _LABELLED_RE.finditer(text)}
    for match in sorted([*labelled.values(), *(m for m in INVOICE_RE.finditer(text) if m.start() not in labelled)], key=lambda m: m.start()):
        value, at, end = match.group(1), match.start(1), match.end(1)
        named = match.start() in labelled
        if named and re.fullmatch(r"(\d{3,30})/\d{3,30}", value) and not re.match(r"(?:19|20)\d{2}/", value):
            value = value.split("/")[0]  # "Invoice No. 10482/10483": two invoices, the first of them
        if _is_date(value) or _NO_ID.fullmatch(value) or (value.isdigit() and len(value) < 4 and _COUNTED.match(text, end)):
            continue
        if _card_or_account(value, named=named, secrets=secrets):
            continue
        if re.match(_MONTH + r"[-_]?(?:19|20)\d{2}(?!\d)", value, re.IGNORECASE):  # "Bill_Dec2026_5512098.pdf"
            continue
        below = "\n" in text[match.start() : at]
        if below and _STREET.match(text, at):
            continue
        if below and named:
            line = text[text.rfind("\n", 0, match.start()) + 1 : match.start()]
            if re.search(r"\w", re.sub(r"^\s*\[[^\]\n]*\]", "", line)) and not _ALONE.match(text, end):
                continue  # the last of a row of headings: what starts the next line belongs to the first of them
        if not named:
            if _STREET.match(text, at) or re.match(r"[.,]\d", text[end : end + 2]):
                continue
            if below and "#" not in text[match.start() : at] and not _ALONE.match(text, end) and not re.match(r"[A-Z]", value, re.IGNORECASE):
                continue
        when = re.fullmatch(r"(20\d{2})(?:[-_]?(?:0[1-9]|1[0-2])(?:[-_]?(?:0[1-9]|[12]\d|3[01]))?)?", value)
        doubtful = not named and (below or bool(when and abs(int(when.group(1)) - as_of.year) < 3))
        (less if doubtful else sure).append(_normalize_id(value))
        if name and at < name.end():
            in_name.append(_normalize_id(value))
        elif named:
            printed.add(_normalize_id(value))
    sure += [value for _at, value in _listed_invoices(text) if value not in sure and value not in less]
    return [value for value in _unique([*sure, *less]) if not printed or value in printed or value not in in_name]


_CELL_FIGURE = when_used(r"-?" + _MARK + r"?\s?-?(" + _LAKHS + r"|\d{1,3}(?:,\d{3}){1,8}(?:\.\d+)?|\d+(?:\.\d+)?)(?: \(.*\))?")


_QUARTER = when_used(r"(?i)(?:q[1-4]|[1-4]q|(?:1st|2nd|3rd|4th)\s+q(?:uarter|tr))(?:\W{0,2}(?:fy)?\s?(?:20)?\d\d)?")


def _by_period(line: str) -> list[Decimal]:
    """The figures of a table's total row that stand under months, quarters or years ("Oct: 65,645 | Nov: 62,150.5"),
    when they differ: none of them is the total. [] for any other line."""
    if line.count(" | ") < 2 or not re.search(r"(?i)\btotal\b", line):
        return []
    cells = [re.sub(r"^[A-Z]{1,3}\d{1,7}(?: \((.*)\))?$", r"\1", head) + f"\n{value.strip()}" for head, _sep, value in (cell.strip().partition(": ") for cell in line.split(" | "))]
    pairs = [tuple(cell.split("\n", 1)) for cell in cells]
    if not any(is_total_word(value, due=False) for _head, value in pairs[:2]):
        return []
    found = [Decimal(figure.group(1).replace(",", "")) for head, value in pairs if (tables.is_period(head) or _QUARTER.fullmatch(head)) and (figure := _CELL_FIGURE.fullmatch(value))]
    return found if len(set(found)) > 1 else []


def _without_periods(text: str, amounts: list[float], placed: list[tuple[int, float]]) -> list[float]:
    """The amounts, without those of a table by month whose total row has one total for each: only the column that is
    the others' sum is the table's total, and with no such column no figure of it is the amount."""
    if " | " not in text:
        return amounts
    for line in text.splitlines():
        if not (found := _by_period(line)):
            continue
        whole = [figure for figure in found if len(found) > 2 and abs(sum(found) - 2 * figure) < 1]
        if len(whole) == 1:
            return [float(whole[0]), *(amount for amount in amounts if amount != float(whole[0]) and Decimal(str(amount)) not in found)]
        apart = {amount for at, amount in placed if text[text.rfind("\n", 0, at) + 1 : text.find("\n", at) % (len(text) + 1)].count(" | ") < 2}
        return [amount for amount in amounts if amount in apart]
    return amounts


# "Net amount due this invoice: $45,000.00", after the gross billing and the retainage: what is owed, as "Amount due" is.
_DUE_ON_THIS = when_used(r"\b(due|payable|owed|owing)\s+(?:(?:on|for)\s+)?this\s+(?:invoice|bill(?:ing)?|period|application|draw|month)\b(?=[ \t]*(?:[:|=$€£\d\n-]|$))", re.IGNORECASE)
_HIDDEN_SHEET = when_used(r'^\[sheet "[^\n]* hidden\]\n(?:(?!\[sheet ")[^\n]*(?:\n|\Z))*', re.MULTILINE)


def on_show(text: str) -> str:
    """A file's text without a workbook's hidden sheets or a document's hidden words: last year's invoice or a price
    list, hidden and not gone, isn't what the invoice says."""
    if HIDDEN_TEXT in text:
        text = HIDDEN_TEXT_RE.sub("", text)
    return _HIDDEN_SHEET.sub("", text) if " hidden]\n" in text else text


# A line padded out with blanks, or a page of empty lines: each label's pattern would go over them again from every place.
_LONG_BLANK = when_used(r"([^\S\n]{40})[^\S\n]+|(\n{8})\n+")
# The same for empty lines that hold a space or two, as an email's page writes them ("<div>&nbsp;</div>").
_BLANK_LINES = when_used(r"\n(?:[^\S\n]*+\n){8,}+")


def without_long_blanks(text: str) -> str:
    """The text with at most 40 spaces, or 8 line ends, one after another, whether or not those lines hold spaces."""
    return _BLANK_LINES.sub("\n" * 8, _LONG_BLANK.sub(r"\1\2", text))


# "Qty 3 500,00 €" is three at 500,00, not three thousand five hundred: neither is read.
_QUANTITY_BEFORE = when_used(
    r"(?i)(?<![^\W\d_])(?:(?:qty|qt[ée]|qte|quantit(?:y|ies)|quantit[ée]|menge|anzahl)s?\.?(?:[ \t]+(?:ordered|shipped|billed|factur[ée]e?s?|command[ée]e?s?|livr[ée]e?s?))?[ \t]*[:=]?"
    r"|(?:st[üu]ck(?:zahl)?|units?|heures|stunden|hours)[ \t]*[:=])[ \t]*(?:" + _MARK + r"[ \t]*)?$"
)
# A heading over lines of goods, with a column for how many: under it "Conseil 3 500,00 €" may be three at 500,00.
_QUANTITY_HEADING = when_used(r"(?i)^(?=[^\d\n]{1,120}(?<![.?! ])[ \t]*$)(?=.*\b(?:qty|qt[ée]s?|qte|quantity|quantit[ée]s?|menge|anzahl)(?![^\W\d_])).*(?:price|amount|prix|montant|preis|betrag|gesamt|total)")
# The words that name a sum: a figure after one is read whole, table above it or not.
_NAMES_A_SUM = when_used(r"(?i)total|montant|solde|\bnet\b|payer|\bttc\b|\bht\b|\btva\b|mwst|ust\b|betrag|summe|gesamt|netto|brutto|zahl|r[ée]gler|\bsomme\b|importe|importo|saldo|amount|balance|\bdue\b|\bsum\b")


def _counted_first(match: re.Match[str], group: int) -> bool:
    """Whether a figure with a space in it may start with a quantity: by the word before it, or as the first figure
    of a line of goods under a heading with a quantity column."""
    if not re.search(r"\d\s\d", match.group(group)):
        return False
    text, start = match.string, match.start(group)
    if _QUANTITY_BEFORE.search(text[max(0, start - 40) : start]) is not None:
        return True
    line_start = text.rfind("\n", 0, start) + 1
    before = text[line_start : match.start()] + text[match.start() : start]
    if "|" in before or re.search(r"\d", before) or _NAMES_A_SUM.search(before):
        return False  # a cell of its own, the quantity already printed, or a sum by its name
    millions = re.match(r"\d{1,3}(?:[ \u00a0\u202f]\d{3}){2}", match.group(group))
    above = [line for line in text[max(0, line_start - 1500) : line_start].split("\n") if line.strip()]
    if above and not re.search(r"[^\W\d_]{2}", re.sub(_CODE, "", before)) and _NAMES_A_SUM.search(above[-1]) and not _QUANTITY_HEADING.search(above[-1]):
        return False  # "Total TTC" on the line over its figure
    if millions and not re.search(r"(?i)\bpay", before):
        return True  # "2 100 200,00" may be 2 at 100 200,00, and nothing says it is one sum
    for line in reversed(above[-15:]):
        if _QUANTITY_HEADING.search(line):
            return True
        if line.rstrip().endswith((".", "?", "!")):
            return False  # a sentence ends the table
    return False


# "Total TTC : 3 500 €": thousands apart by a space and no cents, a sum only after a total's name and before its currency.
_WHOLE_TOTAL_SPACED = when_used(
    r"(?im)((?:(?<![\w-])(?:total(?:[ \t]+(?:t\.?t\.?c\.?|due|amount|payable|invoice|[àa][ \t]+payer))*|montant[ \t]+(?:total|t\.?t\.?c\.?|d[ûu]|[àa][ \t]+payer)(?:[ \t]+t\.?t\.?c\.?)?|net[ \t]+[àa][ \t]+payer|(?:amount|balance)[ \t]+(?:due|payable))"
    r"(?:[ \t]*[:|\-][ \t]*|[ \t]+)|^[ \t]*(?:total(?:[ \t]+ttc)?|montant[ \t]+total|net[ \t]+[àa][ \t]+payer|amount[ \t]+due)[ \t]*:?[ \t]*\n[ \t]*)"
    r"\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?=[ \u00a0\u202f]?(?:€|(?:EUR|CHF)\b))"
)


def _laid_out(text: str) -> tuple[str, str]:
    """A text as its fields are read from it, and what else of it only names bank numbers."""
    text = without_long_blanks(text)
    hidden = as_typed = ""
    if " hidden]\n" in text:
        hidden = _one_row_tables("\n".join(_HIDDEN_SHEET.findall(text)))  # only its bank numbers count
    if HIDDEN_TEXT in text:
        as_typed = HIDDEN_TEXT_RE.sub(r"\1", text)  # a bank number's label may be shown and its digits not
    text = on_show(text)
    text = _DUE_ON_THIS.sub(r"\1", text)
    text = _BY_DEBIT_DAY.sub("Due date: ", _TO_BE_COLLECTED.sub("Amount due: ", text))
    text = money.with_commas(without_deletions(in_english(text)))  # a figure struck out under Track Changes isn't the invoice's
    text = _WHOLE_TOTAL_SPACED.sub(r"\1,00", text)
    if reads_as_credit(text):
        text = _IN_BRACKETS.sub(r"\1\2", text)  # a credit memo's figures are taken off: "Credit Total (405.94)"
    text = _SHEET_ONE_DECIMAL.sub(r"\g<1>0", _one_row_tables(text))
    return text, f"\n{hidden}\n{as_typed}"


def _bank_numbers(whole: str) -> tuple[list[str], bool]:
    """The last four digits of the bank numbers in a text laid out, and whether it names any."""
    last4: list[str] = []
    mentions_account = False
    numbers = [m.group(1) for m in list(ACCOUNT_RE.finditer(whole)) + list(ROUTING_RE.finditer(whole)) if not is_ledger_account(m)]
    # The bank numbers that are masked are bank numbers here too: an IBAN or account number written in groups
    # ("DE89 3704 0044 0532 0130 00"), or after a dash. Its label holds no digits, so the match's digits are the number's.
    numbers += [m.group(0) for m in BANK_SECRET_RE.finditer(whole) if not m.group("card") and not (m.group("account") and is_ledger_account(m))]
    for number in numbers:
        mentions_account = True
        digits = re.sub(r"\D", "", number)
        if len(digits) >= 4:
            last4.append(digits[-4:])
    return _unique(last4)[:6], mentions_account


def bank_numbers(text: str) -> tuple[list[str], bool]:
    """``extract_fields``' ``account_last4`` and ``mentions_routing_or_account`` alone."""
    text, besides = _laid_out(text)
    return _bank_numbers(f"{text}{besides}")


def extract_fields(text: str, *, as_of: date, extra_vendor: str | None = None) -> ExtractedFields:
    text, besides = _laid_out(text)
    invoices = _invoice_numbers(text, as_of=as_of)
    invoices += [v for v in _unique(_normalize_id(m.group(1)) for m in INVOICE_BARE_RE.finditer(text)) if v not in invoices]
    invoices = invoices or _unique(_normalize_id(m.group(1)) for m in _PRO_RE.finditer(text))
    # A credit memo is known by its own number, not by that of the invoice it is for.
    credit = ""
    if reads_as_credit(text):
        credit = next((_normalize_id(m.group(1) or m.group(2)) for m in CREDIT_RE.finditer(text) if not _is_date(m.group(1) or m.group(2))), "")
        if credit:
            invoices = [credit, *(number for number in invoices if number != credit)]
    pos = _po_numbers(text)
    invoices = invoices or _number_of_file(text, pos) or _number_beside_no(text) or _demand_number(text, as_of=as_of)
    marked: list[tuple[float, str]] = []  # every figure read, with the currency it is marked with
    in_cells = [*AMOUNT_CELL_RE.finditer(text), *_SHEET_OWED_RE.finditer(text)]
    cells = [(m.group(1), _marked(m, 2)) for m in in_cells]
    named = list(AMOUNT_WORDS_RE.finditer(text))
    figures = [(m, 1) for found in (AMOUNT_RE.finditer(text), named, AMOUNT_AFTER_RE.finditer(text)) for m in found] + [(m, 2) for m in in_cells]
    placed: list[tuple[int, float]] = []
    read = []
    for match, group in figures:
        if _counted_first(match, group):
            continue
        amount = parse_amount(_marked(match, group))
        if amount is not None and 0.01 <= amount <= MAX_AMOUNT:
            read.append((match, group, amount, _currency(match, group)))
    # A lone "R" or "RM" figure with no thousands mark is money only right after a total or amount label: elsewhere it is
    # a revision, a section or a room ("Version R12.01").
    firm: set[str] = set()
    stray: set[int] = set()
    if any(mark in _RAND_CODES for *_found, mark in read):
        labelled = labelled_figures(text) | {_figure_start(m, 2) for m in in_cells}
        for match, group, _amount, mark in read:
            if mark not in _RAND_CODES:
                continue
            before = _MARK_BEFORE.search(match.string, match.start(), match.start(group))
            sign = before.group(1) if before else ""  # "ZAR" and "MYR" written out are never a reference
            at = _figure_start(match, group)
            if sign not in {"R", "RM"} or at in labelled:
                firm.add(mark)
            elif not _WITH_THOUSANDS.search(match.group(group)):  # "Unit R 1,250.00" counts, but for itself alone
                stray.add(at)
    for match, group, amount, mark in read:
        if _figure_start(match, group) not in stray:
            marked.append((amount, mark))
            placed.append((_figure_start(match, group), amount))
    # "Legal invoices over $10,000": a limit, and no amount of the email's when that is all it is.
    limits = {m.end() for pattern in (_LIMIT_RE, _COVER_RE) for m in pattern.finditer(text)}
    if _SAYS_COVER.search(text):
        limits |= {m.start("figure") for m in _COVER_AFTER_RE.finditer(text)}
    held = {amount for at, amount in placed if at not in limits}
    amounts = _unique(amount for amount, _mark in marked if amount in held)
    # A long schedule (an aging, a statement) prints its grand total after the first eight amounts kept: the
    # largest amount labelled as a total is kept too, so the schedule's amount is its total, not its first row's.
    # Only a label that says "Total" counts here, not "Amount due" or "Balance due" (``due=False``).
    totals = [
        parse_amount(_marked(m, 1)) for m in named if is_total_label(text[m.start() : m.start(1)], due=False)
    ]
    totals += [parse_amount(raw) for label, raw in cells if is_total_label(label, due=False)]
    total = max((amount for amount in totals if amount is not None and 0.01 <= amount <= MAX_AMOUNT), default=None)
    if total is not None and total not in amounts[:8]:
        amounts = [total, *[amount for amount in amounts if amount != total]]
    payable, not_owed = _owed(text, placed, as_of)
    whole_total, payable = payable, _less_paid(text, payable)
    if payable is not None and payable != whole_total:
        marked.append((payable, next((mark for amount, mark in marked if amount == whole_total), "")))
    if not invoices and payable is not None:
        invoices = _notice_number(text)
    if payable is not None and payable not in amounts[:8]:
        amounts = [payable, *[amount for amount in amounts if amount != payable]]
    cut = money.cut_sums(text)
    if cut and (payable is None or payable in cut):
        # "Total: 24 960.00": a count and a sum, or one sum. Neither part is shown as what it comes to.
        payable, amounts = None, _unique([*amounts[: 8 - len(cut)], *sorted(cut)])
    if payable is None:
        amounts = _without_periods(text, amounts, placed)
    if payable is None and _CERTIFICATE_RE.search(text) and not _BILLS_RE.search(text):
        amounts = []
    if payable is None and _settled_statement(text):
        amounts = []
    due_dates = _due_dates(text, as_of=as_of, billed=bool(invoices or amounts))
    part = _next_part(text, {amount for _at, amount in placed}, as_of)
    if part and part[1] == payable:
        # The part's own day goes with its sum, not the day of the whole or of the last part.
        due_dates = [part[0], *[day for day in due_dates if day != part[0]]]
    for asked in (*_PLEASE_BY.finditer(text), *_DUE_ON.finditer(text)):
        if payable is not None and parse_amount(asked.group("figure")) == payable:
            if day := parse_due_date(asked.group("day"), as_of=as_of, day_first=reads_day_first(text, as_of), past=True):
                due_dates = [day, *[one for one in due_dates if one != day]]
            break
    vendors = _unique(m.group(1).strip(" \t-,.") for m in VENDOR_RE.finditer(text))
    if extra_vendor:
        vendors = _unique([extra_vendor, *vendors])
    last4, mentions_account = _bank_numbers(f"{text}{besides}")
    return ExtractedFields(
        invoice_numbers=invoices[:8],
        po_numbers=pos[:8],
        amounts=amounts[:8],
        payable=payable,
        amount_unsure=payable is None and bool(cut) and cut.issuperset(amounts),
        not_owed=[amount for amount in not_owed if amount in amounts[:8]],
        credit_number=credit,
        currencies={key: code for key, code in _currencies(marked, text, firm).items() if key in {f"{amount:.2f}" for amount in amounts[:8]}},
        due_dates=due_dates[:6],
        vendor_candidates=vendors[:6],
        account_last4=last4,
        mentions_routing_or_account=mentions_account,
        mentions_attachment=bool(ATTACHMENT_MENTION_RE.search(text)),
    )


def currencies_in(text: str) -> dict[str, str]:
    """The amounts of a text that aren't in dollars, each with its currency, as ``extract_fields`` reads them. Cheap
    for the text that names no other currency, which is nearly all of it."""
    if not re.search(
        r"[€£¥￥₹₩₪₺₱₫฿₦₽円]|(?-i:(?<![A-Za-z])(?:kr|Rs)(?![A-Za-z])|zł|Kč|(?<![A-Za-z0-9.])RM?(?=[ \u00a0]?[0-9]))|\b(?:C(?:A|DN)?|MX|AU?|NZ|HK|SG?|NT|R)\$|(?<![A-Za-z])(?:EUR|GBP|CAD|CDN|MXN|AUD|NZD|CHF)(?![A-Za-z])|(?-i:(?<![A-Za-z])(?:" + money.MORE_CODES + r")(?![A-Za-z]))"
        r"|(?:canadian|australian|zealand|kong|singapore)\s+dollars|\beuros?\b|pesos|francs|pounds\s+sterling|kron|\byen\b", text, re.I):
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
