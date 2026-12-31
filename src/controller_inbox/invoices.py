"""The invoices an email brings, each with its own number, amount and day due, and the vendor's name on it.

One email can bring several: a file each, or one PDF with a page (or more) each. ``of`` tells them apart, for the
tasks written when the email is read (actions.py), its summary (reading.py) and Bills to pay (bills.py), so the three
agree. ``sum_up`` gives the email what they come to together.

What an invoice comes to is what it prints as its total. When it labels none, its largest figure is taken only when
the invoice bears it out (``own_amount``); otherwise no amount is given: a contract price or a figure of another file
on a list of bills to pay is worse than none.

An invoice that prints no due date but does print its terms ("Net 30", "due within 30 days of the invoice date") is
given the day they come to, said as such ("Net 30 from Dec 14").
"""

from __future__ import annotations

import calendar
import hashlib
import re
import unicodedata
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from functools import lru_cache
from itertools import islice

from controller_inbox import bill_lines, bills_in_blocks, memo, money, part_payments, plain_bills, who_owes
from controller_inbox.clock import day_words
from controller_inbox.extract import _ANY_DATE, _MONTH, _one_row_tables, due_days_listed, ends_in_credit, extract_fields, in_english, on_show, parse_due_date, reads_day_first
from controller_inbox.models import AttachmentRecord, DocumentType, EmailRecord, ExtractedFields
from controller_inbox.patterns import when_used
from controller_inbox.store import invoice_key

WHOLE_EMAIL = "email"  # the key of an invoice written in the email itself, with no file of its own

Files = list[tuple[AttachmentRecord, DocumentType]]


@dataclass(frozen=True)
class Invoice:
    """One invoice of an email."""

    # What it is remembered by when it is marked done or not a bill: its file's contents, with its number when the
    # file holds several.
    key: str
    file: AttachmentRecord | None
    # Its own fields: its file's (or its pages'), or the email's when it is the only one.
    fields: ExtractedFields
    text: str
    number: str = ""
    amount: float | None = None
    due: str = ""
    # How the day was worked out, when none is printed ("Net 30 from Dec 14").
    due_note: str = ""
    # The email's other files that look like invoices and couldn't be read as one.
    unread: tuple[str, ...] = ()
    # An invoice that came with a pay application of another amount: which one ("pay app 4"). Most likely a supplier's
    # bill sent to back it up, so it is listed and not added up.
    came_with: str = ""
    # The credit memos that came in the same email: (its number, the invoice it is for, its amount as printed).
    credits: tuple[tuple[str, str, str], ...] = ()
    # The account it is for, when one notice lists several. No number of a bill: it comes again next month.
    account: str = ""
    # Which part of a bill payable in parts it is ("deposit", "balance"): part_payments.py.
    part: str = ""
    # Another total that another of the email's files gives for this invoice number.
    other_total: float | None = None
    # For one bill payable in parts that couldn't be told apart: what is said of it (part_payments.whole).
    unclear: str = ""
    # That the email, or the file, names more invoices than are listed from it: which ones.
    more: str = ""
    # That its file seems to hold several invoices that couldn't be told apart: it has no amount then.
    holds: str = ""
    # Its words couldn't be gone through again (bills.py: ``as_it_came``): it is known by what was read of it when it came.
    not_again: bool = False

    @property
    def pay_app(self) -> dict:
        """The pay application it is (payapp.py), or empty."""
        return self.file.extracted_fields.pay_app if self.file is not None else {}

    @property
    def amount_text(self) -> str:
        return self.fields.amount_text(self.amount)

    @property
    def reading_note(self) -> str:
        """What to check on it when it is a scan that was read two ways (``ExtractedFields.reading_note``)."""
        return (self.file.extracted_fields if self.file is not None else self.fields).reading_note

    @property
    def file_name(self) -> str:
        """The file's own name, without the zip or email it came in."""
        return self.file.filename.rsplit(" › ", 1)[-1] if self.file is not None else ""


def mark_of(marked: dict[str, dict[str, str]], key: str) -> dict[str, str]:
    """What its email's marks (``Store.bill_marks``) say of one bill: its own mark, else the one on the whole email."""
    return marked.get(key) or marked.get(WHOLE_EMAIL) or {}


# --- What an invoice comes to ------------------------------------------------------------------------------------


def own_amount(fields: ExtractedFields, text: str, *, plain: bool = False) -> float | None:
    """What an invoice comes to: the total you showed on it, or the one it prints as such. With no total labelled, its
    largest figure when that is its only one, or is printed again, or is what the others (or two of them, a subtotal
    and its tax) add up to; or the last figure its lines come to. None when it can't be told, as for several invoices that
    couldn't be told apart (``_mixed``)."""
    if not fields.taught.get("total") and not fields.pay_app and len(set(fields.invoice_numbers)) > 1 and _mixed(text):
        return None
    if not fields.taught.get("total") and not fields.pay_app and ends_in_credit(text):
        return None
    if fields.taught.get("total") or fields.payable is not None or fields.pay_app:
        # A pay application whose payment due couldn't be read has none: its largest figure is the contract.
        return fields.primary_amount if fields.taught.get("total") else fields.payable
    cut = money.cut_sums(money.with_commas(text))
    if len(cut) > 1:
        return None  # its total is printed so that it can't be told: no other figure stands for it
    figures = [amount for amount in fields.amounts if amount not in fields.not_owed and amount not in cut]
    if not figures:
        return plain_bills.amount_owed(text) if plain else _added_up(fields, text)
    top = max(figures)
    others = [round(amount * 100) for amount in figures if amount != top]
    cents = round(top * 100)
    if not others or sum(others) == cents or any(cents - one in others and (cents - one != one) for one in others):
        return top
    printed = re.findall(rf"(?<![\d.,]){re.escape(f'{top:,.2f}')}(?!\d)", text)
    if len(printed) > 1:
        return top
    # ``plain``, a bill with no number and no word of an invoice's (plain_bills.py): the sum it calls owed, or its column comes to.
    return plain_bills.amount_owed(text) if plain else _added_up(fields, text)


def _added_up(fields: ExtractedFields, text: str) -> float | None:
    """What the lines of an invoice that labels no total come to, where it prints that sum under them."""
    if not fields.invoice_numbers:
        return None
    return bill_lines.added_up(text)


def of_words(fields: ExtractedFields, subject: str, said: str, received: date | None = None) -> ExtractedFields:
    """The fields of an invoice that is only an email's words, with several sums in them: the one it calls owed, or its total.
    When it can't be told which one it is, none is given, and not the largest."""
    from controller_inbox import mail_asks
    from controller_inbox.classify import own_words

    if not fields.taught and not fields.payable_in_file and (apart := _apart(said if mail_asks.handed_on(subject, said) else own_words(said), received or date.today())):
        # Several, each with its own sum: they are told apart again from the same words (``_of``).
        fields, one_currency = _marked_total(fields, [amount for _number, amount, _day in apart])
        if not one_currency:
            return replace(fields, several=len(apart), payable=None, amount_unsure=True, invoice_numbers=[number for number, _amount, _day in apart])
        days = sorted(day for _number, _amount, day in apart if day)
        return replace(fields, several=len(apart), payable=round(sum(amount for _number, amount, _day in apart), 3), amount_unsure=False,
                       invoice_numbers=[number for number, _amount, _day in apart], due_dates=days or fields.due_dates)
    if not fields.taught and not fields.payable_in_file and not fields.several:
        fields = _with_its_number(fields, said if mail_asks.handed_on(subject, said) else own_words(said), received or date.today())
    if fields.payable is not None or fields.several or fields.taught.get("total"):
        return fields
    text = said if mail_asks.handed_on(subject, said) else own_words(said)
    sums = {amount for amount in fields.amounts if amount not in fields.not_owed}
    if len(sums) < 2 and not money.cut_sums(money.with_commas(text)):
        return fields
    amount, how = plain_bills.amount_said(text)
    if how != "owed" or amount is None:
        amount = own_amount(fields, text, plain=True)
        if not fields.invoice_numbers and amount in bills_in_blocks.of_rows(text):
            amount = None  # one row's of a table of several invoices, printed again as what is left of it
    fields = replace(fields, payable=amount, payable_in_file=False, amount_unsure=amount is None)
    return fields if fields.taught else _with_its_number(fields, text, received or date.today())  # "Invoice 3301 has been paid. Invoice 3309 for $216.00 is due"


# --- A total that is a credit ------------------------------------------------------------------------------------

# The line that gives what a paper comes to ("Total", "Amount due"), and one that gives what it takes off ("Total credit").
_TOTAL_LINE = when_used(
    r"(?:^|\||(?<=[.!?] ))[ \t]{0,20}(?:(?P<credit>(?:total[ \t]+(?:amount[ \t]+)?credit(?:ed)?(?:[ \t]+(?:amount|due(?:[ \t]+(?:to[ \t]+)?you)?))?|credit[ \t]+total|amount[ \t]+credited|total[ \t]+to[ \t]+be[ \t]+credited)"
    r"(?![ \t]*(?:limit|available|terms|card)))|(?:please[ \t]+(?:pay|remit)(?:[ \t]+(?:this|the)[ \t]+amount)?"
    # Other ways of saying what is to pay.
    r"|(?:total|amount|balance|net)(?:[ \t]+amount)?[ \t]+(?:now[ \t]+)?payable|amount[ \t]+to[ \t]+pay|due[ \t]+now"
    r"|(?:grand[ \t]+)?total[ \t]*(?:\((?:USD|CAD|EUR|GBP)\)|(?:incl?\.?|including)[ \t]+(?:sales[ \t]+)?(?:tax|GST|HST|VAT))|balance(?:[ \t]+(?:outstanding|owing))?|(?:(?:invoice|grand|net|document)[ \t]+)?(?:total(?:[ \t]+(?:amount|balance))?(?:[ \t]+(?:now[ \t]+)?due)?|(?:amount|balance)(?:[ \t]+now)?[ \t]+due)))"
    r"[ \t:=|]{0,20}(?P<sign>(?<![A-Za-z](?=[-\u2212]))[-\u2212(](?=[$\u20ac\u00a3\d]|US\$|CA\$))?(?:(?:US\$|CA\$|[$\u20ac\u00a3]|USD|CAD|EUR|GBP)[ \t]{0,3})?(?P<sign2>[-\u2212(](?=[$\d]))?"
    r"(?P<figure>\d[\d,]{0,15}\.\d{2})(?!\d)(?P<tail>[ \t]{0,3}\)?[ \t]{0,3}CR\b(?!\.?[ \t]{0,3}cards?\b)|\)?-(?=[ \t]{0,20}(?:\||$)))?",
    re.I | re.M,
)


# A paper headed "CREDIT MEMO" or "CREDIT NOTE CM-3", and one that gives a sum as due.
_CREDIT_HEADING = when_used(r"[ \t]*credit[ \t]+(?:memo(?:randum)?|note)(?:[ \t]*(?:no\.?|number|#)?[ \t]*:?[ \t]*[\w-]{0,12}\d[\w-]{0,12})?[ \t]*", re.I)
_SOMETHING_DUE = when_used(
    r"\b(?:amount|balance|total)[ \t]+(?:now[ \t]+)?due\b"
    r"|\b(?:please[ \t]+(?:pay|remit)|(?:amount|balance|total)[ \t]+payable|amount[ \t]+to[ \t]+pay)[ \t]*[:|]?[ \t]*(?:US\$|CA\$|[$\u20ac\u00a3])?[ \t]?\d",
    re.I,
)
# A paper's own title as an invoice: "INVOICE", "Invoice no. 88".
_INVOICE_HEADING = when_used(r"[ \t]*(?:(?:tax|sales)[ \t]+)?invoice(?:[ \t]*(?:no\.?|number|#)?[ \t]*:?[ \t]*[\w-]{0,12}\d[\w-]{0,12})?[ \t]*", re.I)
# What stands under a credit's own title: its number, or what it comes to. A column's heading has other words there.
_UNDER_CREDIT = when_used(r"[ \t]*(?:(?:no\.?|number|#)[ \t]*:?[ \t]*)?(?:[\w-]{0,12}\d[\w-]{0,12}[ \t]*$|(?:grand[ \t]+)?total\b)", re.I)
# What closes "(450.00" where it is a figure written as a credit, and not the start of an aside ("(450.00 hours)").
_CLOSED = when_used(r"[ \t]{0,3}\)\.?(?=[ \t]*(?:(?:USD|CAD|EUR|GBP)\b[ \t]*)?(?:\||$))", re.M)


def _headed_credit(text: str) -> bool:
    """Whether one of a paper's first lines is just "Credit memo", and nothing on it is said to be due. Under a line that
    names the paper an invoice, one with its own number ("Credit memo CM-3") is a credit the invoice takes off, and one with
    neither a number nor a total under it is a column's heading."""
    lines = [line for line in text[:600].splitlines() if line.strip() and not line.startswith("[")]
    invoice = False
    for n, line in enumerate(lines[:6]):
        invoice = invoice or bool(_INVOICE_HEADING.fullmatch(line))
        if _CREDIT_HEADING.fullmatch(line) and not (invoice and (any(letter.isdigit() for letter in line) or not _UNDER_CREDIT.match("".join(lines[n + 1 : n + 2])))):
            return not _SOMETHING_DUE.search(text)
    return False


def _asked_further_on(text: str, found: re.Match[str]) -> bool:
    """Whether the line gives the same figure again after it, not as a credit ("Total  -900.00  900.00")."""
    rest = text[found.end() : (text + "\n").find("\n", found.end())]
    value = float(found["figure"].replace(",", ""))
    return bool(re.search(rf"(?<![\d.,(\u2212-])(?<![(\u2212-]\$){re.escape(f'{value:,.2f}')}(?![\d)-])(?![ \t]*CR\b)", rest, re.I))


def reads_as_credit_total(text: str, amount: float | None) -> bool:
    """Whether what an invoice comes to is written as a credit ("Total -$450.00", "(450.00)", "450.00 CR", "Total
    credit"): money taken off, not money to pay. Not where a total line gives the same figure as owed: an invoice that
    takes a credit memo off and asks for the rest is to pay.

    Not the same question as ``extract.ends_in_credit``, which says that no sum should be read at all."""
    if _headed_credit(text):
        return True
    cents = None if amount is None else round(abs(amount) * 100)
    credit = False
    for found in _TOTAL_LINE.finditer(text):
        if cents is not None and round(float(found["figure"].replace(",", "")) * 100) != cents:
            continue
        bracket = "(" in (found["sign"], found["sign2"]) and _CLOSED.match(text, found.end("figure"))
        minus = any(sign and sign != "(" for sign in (found["sign"], found["sign2"]))
        taken_off = bracket or minus or (found["tail"] or "").strip(" \t)")
        if taken_off and _asked_further_on(text, found):
            return False  # a row of columns: what was taken off, and then the same figure to pay
        if found["credit"] or taken_off:
            credit = True
        else:
            return False
    return credit


# What is left to pay, as a line says it: "Balance due: -$25.00", "(25.00)", "25.00 CR". A dash glued to the word before
# it or standing apart from the figure only separates them.
_LEFT_DUE = when_used(r"\b(?:(?:amount|balance|total)(?:[ \t]+now)?[ \t]+due|please[ \t]+(?:pay|remit))\b", re.I)
_LEFT_FIGURE = when_used(
    r"[ \t:=|]{0,20}(?:(?:(?<=[A-Za-z])-|[-\u2013\u2014](?=[ \t]))[ \t]{0,3})?(?P<minus>(?<=[ \t:=|])[-\u2212](?=[$\u20ac\u00a3\d]|US\$|CA\$))?"
    r"(?P<open>\()?(?:(?:US\$|CA\$|[$\u20ac\u00a3]|USD|CAD|EUR|GBP)[ \t]{0,3})?(?P<minus2>[-\u2212](?=\d))?"
    r"(?P<figure>\d[\d,]{0,15}\.\d{2})(?!\d)(?P<close>\))?(?P<cr>[ \t]{0,3}CR\b)?",
    re.I,
)
_LINE_STARTS = when_used(r"(?:^|\|)[ \t]*(?:(?:invoice|net|total)[ \t]+)?$", re.I)


def nothing_left(text: str) -> bool:
    """Whether the balance due is nothing or less: every line that says what is due says so. One after other words
    ("Previous balance due") isn't what this paper asks for."""
    below = False
    for found in _LEFT_DUE.finditer(text):
        before = text[text.rfind("\n", 0, found.start()) + 1 : found.start()]
        figure = _LEFT_FIGURE.match(text, found.end())
        if figure is None or not _LINE_STARTS.search(before):
            continue
        less = figure["minus"] or figure["minus2"] or figure["cr"] or (figure["open"] and figure["close"])
        if not less and float(figure["figure"].replace(",", "")):
            return False
        below = True
    return below


def overpaid(text: str) -> bool:
    """Whether a paper gives a total to pay and then a balance of less than nothing: it is paid, and no credit note."""
    totals = any(
        not (found["credit"] or found["sign"] or found["sign2"] or (found["tail"] or "").strip(" \t)"))
        and found.group(0).lstrip(" \t|.!?").lower().startswith(("total", "invoice total", "grand total")) and float(found["figure"].replace(",", ""))
        for found in _TOTAL_LINE.finditer(text)
        if "due" not in found.group(0).lower()
    )
    return totals and nothing_left(text)


# "Credit due $450.00" on its own: it may be money owed to you, or the day's credit terms running out. Not "Total credit
# due" (read above as a credit), and not a date.
_CREDIT_DUE = when_used(
    r"(?:^|\|)[ \t]*(?P<said>credit[ \t]+due(?:[ \t]+(?:to[ \t]+)?you)?[ \t]*[:=|]?[ \t]*"
    r"(?:(?:US\$|CA\$|[$\u20ac\u00a3])[ \t]?(?=\d)|(?=\d[\d,]*\.\d\d))(?P<figure>\d[\d,]{0,15}(?:\.\d\d)?))(?![\d/-])",
    re.I | re.M,
)


def credit_due_note(text: str) -> str:
    """What to check on a bill that also gives a "Credit due": it stays listed and added up, as what is owed can't be
    told. "" when it gives none."""
    for found in _CREDIT_DUE.finditer(text):
        if float(found["figure"].replace(",", "")):
            said = " ".join(found["said"].replace("|", " ").split())
            return f'It also says "{said}": check whether anything is owed'
    return ""


# --- Terms -------------------------------------------------------------------------------------------------------

# Only the terms businesses use: "net 118" is a weight or a figure, not terms.
_DAYS = r"(7|10|14|15|20|21|25|28|30|35|40|45|50|60|75|90|120)"
# "Net 30", "NET-45 days", "n/30", "30 days net".
_NET = when_used(
    r"\bnet[\s-]{0,20}" + _DAYS + r"\b(?![.,]?\d|\s*(?:%|kgs?\b|lbs?\b|tons?\b|t\b|\$))"
    r"|(?<![\w/])n\s?/\s?" + _DAYS + r"\b(?![/.,]?\d)"
    r"|(?<![\d.,/-])" + _DAYS + r"\s*days?,?\s+net\b(?!\s+(?:weight|wt|of)\b|[\s-]{0,3}\d)",
    re.I,
)
# "due within 30 days", "Terms: 30 days from invoice date", "payable 30 days after the date of the invoice".
_WITHIN = when_used(
    r"\b(?:within|in|terms?|payment|payable|due|pay|net)\b[\s:|=,\u2013-]{0,20}(?:(?:is|are|of|strictly|a|maximum|max|thirty|sixty|forty[ -]five|ninety|fifteen|ten)\b[\s:|(]{0,20}){0,3}"
    r"(?<![\d.,/-])" + _DAYS + r"\)?\s*(?:calendar\s+)?days?\b(?!\s*(?:past|late|over|old|overdue|notice)\b)",
    re.I,
)
# "Net 10th prox", "2% 10th, net 25th", "due the 10th of the following month": a day of the month after the invoice's.
# "2% 10th prox" alone says when the discount ends, not when it is due.
_NEXT_MONTH = r"(?:prox(?:imo)?\b\.?|(?:day[ \t]+)?of[ \t]+(?:the[ \t]+)?(?:(?:following|next)[ \t]+month|month[ \t]+following)\b)"
_PROX = when_used(
    r"\bnet[\s:-]{0,5}(\d{1,2})(?:st|nd|rd|th)\b(?:[ \t]*" + _NEXT_MONTH + r")?"
    r"|\b(?:due|terms?|payable|pay|payment)\b[ \t:|]{1,6}(?:(?:the|on|by|is|are)[ \t]+){0,3}(\d{1,2})(?:st|nd|rd|th)[ \t]+" + _NEXT_MONTH
    + r"|(?:^|[|:])[ \t]{0,9}(\d{1,2})(?:st|nd|rd|th)[ \t]+prox(?:imo)?\b",
    re.I | re.M,
)
# "This invoice is 21 days past due". Not what would follow if it were ("a fee when 10 days past due", "over 30 days late"),
# nor a heading of an aging ("1-30 days past due").
_PAST_DUE = when_used(r"(?<![\d.,/+-])(\d{1,3})[ \t]+(?:calendar[ \t]+)?days?[ \t]+(?:past[ \t-]+due|overdue)\b", re.I)
_IF_PAST_DUE = when_used(r"\b(?:if|when|once|after|over|than|any|each|every|unless|until|before|not|or|accounts?|invoices|balances|fees?|interest|charged?|at|within|for)\b[^.;\n]{0,40}$", re.I)
_PAYING = when_used(r"\b(?:terms?|due|payable|payments?|pay|paid|remit\w*|settle\w*)\b", re.I)
# Days that say something else: a discount, what happens when it isn't paid, how long there is to dispute or return it.
_OTHER_DAYS = when_used(
    r"\b(?:discount|if|unless|not|disput\w*|returns?|returned|warrant\w*|guarantee\w*|refund\w*|claims?|late|interest|penalt\w*|"
    r"overdue|notice|notify|cancel\w*|report\w*|object\w*|deliver\w*|ship\w*|over|after|older|valid|expir\w*|quot\w*|was|were|trial|previous\w*)\b|%",
    re.I,
)
_MONTH_END = when_used(r"\s{0,9}(?:days?)?\s{0,9},?\s{0,9}(?:(?:from|after)\s+)?(?:the\s+)?(?:EOM\b|end\s+of\s+(?:the\s+)?(?:invoice\s+)?month|month[\s-]end)", re.I)
_ON_RECEIPT = when_used(
    r"\b(?:due|payable|payment|terms?)(?:\s{1,9}(?:date|terms?|is|are|due)){0,4}\s{0,9}[:|]?\s{0,9}(?:[^:|\n]{1,60}:\s{0,9})?(?:(?:up)?on|immediately\s+(?:up)?on)\s+(?:receipt|presentation)\b"
    r"|\b(?:due|payable)\s+immediately\b|\bterms?\s*[:|]\s*(?:immediate(?:ly)?\b|cash\s+on\s+receipt\b)",
    re.I,
)
_LABELLED_DATE = when_used(
    r"(?<![^\W_])(?:(?:invoice|inv\.?|bill(?:ing)?|issue|document|application)\s*date|date\s+of\s+(?:(?:the\s+)?invoice|issue)|date\s+issued|issued(?:\s+on)?|"
    r"invoiced\s+on|tax\s+point|dated)\s{0,20}[:|\-]?\s{0,20}(" + _ANY_DATE + ")",
    re.I,
)
# "Invoice BM-7716, $185.00 ... Dated August 20, net 30", "invoice 4 was sent on August 10": said in a sentence, mostly with
# no year. The contract, the check or the letter it goes with has a date of its own.
_A_DAY_SAID = r"(?:" + _ANY_DATE + r"|" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?![\d,]*\d)|\d{1,2}/\d{1,2}(?![\d/]))"
_SAID_DATED = when_used(r"\b(?:dated|invoice\s+date\s+of|(?P<sent>(?:sent|issued|mailed|e-?mailed|billed|invoiced)(?:\s+(?:it|this|out|over|(?:to\s+)?you)){0,2}\s+on))\s+(?P<day>" + _A_DAY_SAID + r"|\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"\b(?![\s,]*\d))", re.I)
_ITS_OWN = when_used(r"\b(?:invoices?|inv|bill|billing)\b", re.I)
_ANOTHER_PAPERS = when_used(
    r"\b(?:(?:prior|previous|earlier|last|other|original)\s+(?:invoice|bill)|(?:replac\w{1,5}|supersed\w{1,3}|in\s+place\s+of|cancel\w{1,6})(?:\s+(?:our|the|your)\b)?(?:\s+original\b)?(?:\s+(?:invoice|bill)\b)?|(?:sub)?contract|agreement|letter|statement|order|p\.?o\.?|estimate|quote|quotation|proposal|bid|waiver|lien|check|cheque|e-?mail|report|notice|lease|permit|policy|certificate|ticket|amendment|addendum|"
    r"drawings?|plans?|request|application|reminder|payment|copy|w-?9|prior|previous|earlier|last)\b", re.I)
_PLAIN_DATE = when_used(r"(?:^[ \t]*|[|\t] {0,20})date[ \t]{0,20}[:|]?[ \t]{0,20}(" + _ANY_DATE + ")", re.I | re.M)
_NUMBER_CELL = when_used(r"\b(?:invoice|inv|bill)\b", re.I)
_DATE_LINE = when_used(r"[ \t]*(" + _ANY_DATE + r")[ \t]*", re.I)
_MARKER = when_used(r"\[[a-z]+(?: [^\]\n]{0,80})?\][ \t]*$")
# A date read as further back than this, or ahead, says nothing about when it is due.
_LONGEST_AGO, _LONGEST_AHEAD = 366, 62


# The day after an invoice's number: "9003318821 / 12/15/2026", and "Invoice TF-0912      12 Sept 2026" with nothing else on
# the line (and no heading over it that calls it the due date).
_DATE_BESIDE = when_used(rf"(?:\s*(?:/|(?:,\s*)?(?:date[d:]?|of)(?![a-z]))|:(?=[ \t]*[\d A-Za-z,./-]{{6,20}}[ \t]*(?:\||$)))\s*({_ANY_DATE})", re.I | re.M)
_ENDS_IN_DATE = when_used(rf"[ \t]*[,|\u2013-]?[ \t]*({_ANY_DATE})(?:[ |\t]+(?:terms:?[ \t]*)?net[ \t]*\d+(?:[ \t]+days)?)?[ \t]*$", re.I | re.M)
_DATE_BEFORE = when_used(rf"[ \t|]*({_ANY_DATE})[ \t|]+(?:(?:invoice|inv|bill)\b\.?[ \t|]*#?[ \t]*)?", re.I)
_FROM_THE_WORK = when_used(r"\s*(?:from|of|after)\s+(?:the\s+)?(?:date\s+of\s+)?(?:delivery|service|completion|pickup|shipment|installation)\b", re.I)
# The day those terms count from: "Delivered 08/18/26", "completed on September 21"; or said beside them ("net 10, we finished yesterday").
_WORK_DONE = when_used(r"\b(?:delivered|delivery\s+date|date\s+of\s+(?:delivery|service|completion)|service\s+date|completed|completion\s+date|finished|installed|picked\s+up|shipped|ship(?:ped|ment)?\s+date)\b[\s:|]*(?:on\s+)?(?P<day>" + _A_DAY_SAID + r"|yesterday\b)", re.I)
_FINISHED_THEN = when_used(r"\b(?:we|i|work|job|it|they|crew)\b[^.;\n]{0,30}?\b(?:finished|completed|wrapped)\b(?:\s+(?:up|it|the\s+(?:job|work)|everything|here|there)){0,2}\s+(?:on\s+)?(?P<day>yesterday|(?:last\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day|" + _A_DAY_SAID + r")\b", re.I)
_EVERY_DAY = when_used(_ANY_DATE, re.I)
_AND_ANOTHER_DAY = when_used(r"\s{0,3}(?:,|&|-|\u2013|and|to|thru|through)\s{0,3}(?:and\s+)?" + _A_DAY_SAID, re.I)
_ONLY_TERMS = when_used(r"^[ \t]*" + _DAYS + r"[ \t]+days[ \t]*\.?[ \t]*$", re.I | re.M)


_FROM_THIS_PAPER = when_used(r"\bdays?\s+(?:of|from|after)\s+the\s+date\s+of\s+this\s+(?:notice|letter)\b", re.I)
_PAPERS_DAY = when_used(r"\b(?:date\s+of\s+(?:this\s+)?(?:notice|letter)|(?:notice|letter)\s+date)[ \t]*[:|]?[ \t]*(" + _ANY_DATE + ")", re.I)

# What some papers call their own date: a metered bill its "Statement date", a premium or tax notice its "Notice date",
# a tax bill the day it was "Mailed". Each counts only on that kind of paper.
_OWN_DAY_NAMES = (
    (
        when_used(r"(?<!previous )(?<!prior )(?<!last )(?<!next )(?<!bank )(?<!card )\bstatement\s+date[ \t]*[:|]?[ \t]*(" + _ANY_DATE + ")", re.I),
        when_used(r"\b(?:meter\w*|therms|kwh|ccf|current\s+charges)\b", re.I),
        when_used(r"\b(?:invoices?|statement\s+of\s+account|account\s+statement)\b", re.I),
    ),
    (
        when_used(r"\b(?:date\s+of\s+(?:this\s+)?notice|notice\s+date)[ \t]*[:|]?[ \t]*(" + _ANY_DATE + ")", re.I),
        when_used(r"\b(?:premium\s+notice|(?:tax|assessment)\s+notice|notice\s+of\s+(?:assessment|premium|tax|amount\s+due))\b", re.I),
        when_used(r"\b(?:invoices?|reminder|past\s+due)\b", re.I),
    ),
    (
        when_used(r"(?<!check )(?<!payment )\bmailed[ \t]*[:|]?[ \t]*(" + _ANY_DATE + ")", re.I),
        when_used(r"tax[ \t]*bill", re.I),
        when_used(r"\binvoices?\b", re.I),
    ),
)


def terms_due(text: str, received: date, number: str = "") -> tuple[date | None, str]:
    """The day an invoice's terms come to, and how it was worked out; (None, "") when it prints none, or more than
    one. Counted from the invoice's date where it prints one, else from the day it came, which the words say. One that
    prints no date and says how long it is past due was due that long before it came."""
    text = in_english(text)
    dated = invoice_date(text, received, number)
    if _FROM_THIS_PAPER.search(text):
        # "Within 30 days of the date of this notice": counted from the day the notice gives itself, never from arrival.
        given = {_gone_day(match.group(1), received) for match in _PAPERS_DAY.finditer(text)} - {None}
        dated = given.pop() if len(given) == 1 else dated
        if dated is None:
            return None, ""
    if dated is None and (late := _past_due(text, received)):
        return late
    worked = None if dated else _finished_on(text, received)
    start, since = dated or received, f"from {dated:%b} {dated.day}" if dated else FROM_ARRIVAL
    if worked:
        start, since = worked, f"from {worked:%b} {worked.day}, when the work was done"
    days: dict[int, bool] = {}  # the terms it prints, and whether they count from the end of the month
    for match in _NET.finditer(text):
        if _FROM_THE_WORK.match(text, match.end()) and (begun := _work_day(text, received)):
            net = int(match.group(1) or match.group(2) or match.group(3))
            return begun + timedelta(days=net), f"Net {net} from {begun:%b} {begun.day}, when the work was done"  # "Net 10 from completion"
        days.setdefault(int(match.group(1) or match.group(2) or match.group(3)), _MONTH_END.match(text, match.end()) is not None)
    for match in [] if days else _WITHIN.finditer(text):
        before = text[max(0, match.start() - 160) : match.start()]
        clause = re.split(r"[;\n]|\.\s", before)[-1]
        after = re.split(r"[;,\n]|\.\s", text[match.end() : match.end() + 40])[0]
        if _FROM_THE_WORK.match(after):
            begun = _work_day(text, received)
            if begun is None:
                if dated is None:
                    continue  # "15 days from delivery": from a day it doesn't say
            elif _PAYING.search(f"{clause}{match.group(0)}") and not _OTHER_DAYS.search(clause.rpartition("|")[2]):
                return begun + timedelta(days=int(match.group(1))), f"{match.group(1)} days from {begun:%b} {begun.day}"
        clause = re.split(r"\band\s+(?=(?:our|the|your|my|its?|is)\b)", clause)[-1]  # "it was sent on August 10 and our terms are 30 days"
        said = f"{clause}{match.group(0)}"
        if _PAYING.search(said) and not _OTHER_DAYS.search(said.rpartition("|")[2]) and not re.search(r"(?i)\bdiscount\b|\d\s*%", after):
            days.setdefault(int(match.group(1)), _MONTH_END.match(text, match.end()) is not None)
    for match in [] if days else _ONLY_TERMS.finditer(text):  # a line of its own at the foot of a small bill
        days.setdefault(int(match.group(1)), False)
    if len(days) == 1:
        (net, from_month_end), = days.items()
        if from_month_end:
            start = start.replace(day=calendar.monthrange(start.year, start.month)[1])
            since = f"from {start:%b} {start.day}"
        return start + timedelta(days=net), f"Net {net} {since}"
    if days:
        return None, ""
    if len(said := {int(match.group(match.lastindex)) for match in _PROX.finditer(text)}) == 1 and 1 <= (day := said.pop()) <= 31:
        year, month = start.year + start.month // 12, start.month % 12 + 1
        return date(year, month, min(day, calendar.monthrange(year, month)[1])), f"Net {day}{_ordinal(day)} of the next month, {since}"
    if _ON_RECEIPT.search(text):
        # A dated bill was asked for from its date on, however late its email came.
        if dated and dated < received:
            return dated, f"Due on receipt, dated {dated:%b} {dated.day}"
        if dated is None and (done := _only_work_day(text, received)):
            # A freight bill with its shipping day and no date of its own: the day it came may be weeks after it was owed.
            return done, f"Due on receipt, and its only date is {done:%b} {done.day}, when the work was done or shipped: check the day"
        return received, "Due on receipt"
    return _past_due(text, received) or (None, "")


FROM_ARRIVAL = "from the day it came"


def _gone_day(raw: str, received: date, day_first: bool = False) -> date | None:
    """A day that has been, within the year before an email came; None for any other."""
    words = " ".join(raw.lower().split())
    if words == "yesterday":
        return received - timedelta(days=1)
    found = parse_due_date(words.removeprefix("last ") if words.endswith("day") else raw, as_of=received, day_first=day_first, past=True)
    day = date.fromisoformat(found) if found else None
    return day if day and 0 <= (received - day).days <= _LONGEST_AGO else None


def _work_day(text: str, received: date) -> date | None:
    """The one day a bill says its goods or its work were delivered, for terms that count from it."""
    found = [match for said in (_WORK_DONE, _FINISHED_THEN) for match in said.finditer(text)]
    if any(_AND_ANOTHER_DAY.match(text, match.end()) for match in found):
        return None  # "delivered 9/10 and 9/15"
    days = {_gone_day(match.group("day"), received, reads_day_first(text, received)) for match in found} - {None}
    return days.pop() if len(days) == 1 else None


def _only_work_day(text: str, received: date) -> date | None:
    """The day of the delivery or the work, gone by, when the paper prints no other day."""
    day = _work_day(text, received)
    if day is None or day >= received:
        return None
    day_first = reads_day_first(text, received)
    printed = {parse_due_date(match.group(0), as_of=received, day_first=day_first, past=True) for match in _EVERY_DAY.finditer(text)} - {None}
    return day if printed <= {day.isoformat()} else None


def _finished_on(text: str, received: date) -> date | None:
    """The day the work was finished, when the sentence that gives the terms says it: "Net 10 if you can, we finished up
    yesterday". Said anywhere else, the bill's own day counts."""
    for match in list(_NET.finditer(text))[:20]:
        before = re.split(r"[;\n]|[.!?]\s", text[max(0, match.start() - 160) : match.start()])[-1]
        after = re.split(r"[;\n]|[.!?](?:\s|$)", text[match.end() : match.end() + 160])[0]
        said = _FINISHED_THEN.search(f"{before} {match.group(0)} {after}")
        if said:
            return _gone_day(said.group("day"), received)
    return None


def _ordinal(day: int) -> str:
    return "th" if 10 < day < 14 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")


def _past_due(text: str, received: date) -> tuple[date, str] | None:
    """The day a bill was due by how long it says it is past due, counted back from the day it came."""
    late = _days_late(text)
    return None if late is None else (received - timedelta(days=late), f"They say {money.so_many(late, 'day')} past due")


def _days_late(text: str) -> int | None:
    """How many days past due a text says its invoice is, when it says one number of days."""
    said = {int(match.group(1)) for match in _PAST_DUE.finditer(text) if not _IF_PAST_DUE.search(text[max(0, match.start() - 60) : match.start()])}
    return said.pop() if len(said) == 1 and 0 not in said else None


_DATE_AT_END = when_used(r"[ \t]*([A-Z][^\n|]{2,60}?)(?:[ ]{3}|\t)[ \t]*(" + _ANY_DATE + r")[ \t]*", re.I)
_OTHER_DAY = when_used(
    r"\b(?:due|through|thru|period|deliver\w*|ship\w*|service|order\w*|start\w*|end\w*|until|valid|expir\w*|paid|pay\w*|dates?|from|to|by|on|week|work\w*|rent\w*|pick\w*|return\w*|received|complet\w*|install\w*|visit|as\s+of|po|contract|ticket|permit)\b|\d", re.I)


# A header table as a PDF's columns are read ("Bill To | Date | INVOICE: 11/12/2026"): the cell says "Date" and no more.
_DATE_CELL = when_used(r"(?:^|[|:])[ \t]*(?:invoice[ \t]+)?date[ \t]*\|[^|:\n]{0,60}:[ \t]*(" + _ANY_DATE + r")[ \t]*(?=\||$)", re.I | re.M)
# A scan's line, where the customer and the date stand side by side with one space: "Harbor LLC Date 11/17/2026".
_DATE_AFTER_NAME = when_used(r"([^\n|:]{0,60}?)[ \t]+Date[ \t]+(" + _ANY_DATE + r")[ \t]*", re.I)
_NOT_THE_PAPERS = when_used(r"\b(?:statement|effective|expir\w*|issue|birth|hire|ship\w*|due|see|the|a)\b", re.I)


def _its_own_date(text: str, at: int, *, sent: bool = False) -> bool:
    """Whether "dated" or "sent on" at ``at`` is said of the invoice, not of the contract or the letter named last before it."""
    before = re.split(r"\n[ \t]*\n", text[max(0, at - 200) : at])[-1]
    own = max((match.end() for match in _ITS_OWN.finditer(before)), default=-1)
    other = max((match.end() for match in _ANOTHER_PAPERS.finditer(before)), default=-1)
    return own > other if sent else own > other or other < 0


# Written like the letters i, s and k when capitals don't count: a text with one of them is looked through the slow way.
_LIKE_ANOTHER = when_used("[\u0130\u0131\u017f\u212a]")


def _where_named(text: str, number: str) -> list[tuple[int, int]]:
    """Where a number starts and ends in a text, capitals or not, never from the middle of a word: what the pattern
    ``(?<![\\w-])number`` finds. Making a pattern of every invoice's number took longer than reading for it."""
    if not number:
        return []
    if not number.isascii() or _LIKE_ANOTHER.search(text):
        return [match.span() for match in re.finditer(rf"(?<![\w-]){re.escape(number)}", text, re.I)]
    low, wanted, found = text.lower(), number.lower(), []
    at = low.find(wanted)
    while at >= 0:
        before = text[at - 1] if at else " "
        if before.isalnum() or before in "_-":
            at = low.find(wanted, at + 1)
            continue
        found.append((at, at + len(wanted)))
        at = low.find(wanted, at + len(wanted))
    return found


# Working out one bill asks this two or three times over, one call after another: a few are kept.
@lru_cache(maxsize=8)
def invoice_date(text: str, received: date, number: str = "") -> date | None:
    """The date an invoice prints as its own: the one labelled so, or written with its number ("9003318821 /
    12/15/2026"), or its only "Date", or the one that stands alone near its top as on a letter."""
    text = _one_row_tables(in_english(text))
    day_first = reads_day_first(text, received)

    def read(raw: str) -> date | None:
        day = parse_due_date(raw, as_of=received, day_first=day_first, past=True)
        found = date.fromisoformat(day) if day else None
        return found if found and -_LONGEST_AGO <= (found - received).days <= _LONGEST_AHEAD else None

    def labelled() -> Iterable[str]:
        for match in islice(_LABELLED_DATE.finditer(text), 500):
            if match.group(0).lower().startswith("dated") and not _its_own_date(text, match.start()):
                continue
            yield match.group(1)
        for match in islice(_DATE_CELL.finditer(text[:4000]), 20):
            yield match.group(1)

    def plain() -> Iterable[str]:
        for match in _PLAIN_DATE.finditer(text):
            line = text[text.rfind("\n", 0, match.start() + 1) + 1 : text.find("\n", match.end()) % (len(text) + 1)]
            # "Date: 11/04/26 | Atty: JH | Description: ...": a line of the work, not the invoice's own date.
            if len(re.split(r"[|\t]", line)) <= 2 or _NUMBER_CELL.search(line):
                yield match.group(1)

    def alone() -> Iterable[str]:
        lines = [line for line in text[:4000].split("\n") if line.strip() and not _MARKER.match(line)]
        return [match.group(1) for line in lines[:16] if (match := _DATE_LINE.fullmatch(line))]

    # Where the number stands. The days beside it are patterns of their own, made once.
    named = _where_named(text, number)

    def at_the_end() -> Iterable[str]:
        # "Ridgeline Build                         9/21/26": beside who it is billed to, with nothing to say it is another day.
        for line in [line for line in text[:4000].split("\n") if line.strip()][:12]:
            if len(line) < 200 and (match := _DATE_AT_END.fullmatch(line)) and not _OTHER_DAY.search(match.group(1)):
                yield match.group(2)
        for line in [line for line in text[:4000].split("\n") if line.strip()][:12]:
            if (match := _DATE_AFTER_NAME.fullmatch(line)) and not _OTHER_DAY.search(match.group(1)) and not _NOT_THE_PAPERS.search(match.group(1)):
                yield match.group(2)

    def said() -> Iterable[str]:
        for match in islice(_SAID_DATED.finditer(text), 500):
            if (day := _gone_day(match.group("day"), received, day_first)) and _its_own_date(text, match.start(), sent=bool(match.group("sent"))):
                yield day.isoformat()

    def with_number() -> Iterable[str]:
        near = text[:4000]
        for start, end in _where_named(near, number) if named else ():
            if not (ends := _ENDS_IN_DATE.match(near, end)):
                continue
            starts = near.rfind("\n", 0, start) + 1
            if start - starts <= 40:
                above = near[:starts].rstrip().rpartition("\n")[2]
                if not re.search(r"(?i)\bdue\b", f"{above}\n{near[starts : ends.end()]}"):
                    yield ends.group(1)
        for start, end in named:  # "08/05/26  Inv 55102       246.80   terms net 30"
            before = max(0, start - 200)
            starts = text.rfind("\n", before, start) + 1
            if (not starts and before) or re.match(r"[\w-]", text[end : end + 1]):
                continue
            if found := _DATE_BEFORE.fullmatch(text, starts, start):
                above = text[max(0, starts - 400) : starts].rstrip().rpartition("\n")[2]
                if not re.search(r"(?i)\bdue\b", above):
                    yield found.group(1)

    def called_otherwise() -> Iterable[str]:
        for label, this_kind, not_on in _OWN_DAY_NAMES:
            if this_kind.search(text) and not not_on.search(text):
                yield from (match.group(1) for match in islice(label.finditer(text), 20))

    for given in (
        labelled(),
        [found.group(1) for _start, end in named if (found := _DATE_BESIDE.match(text, end))],
        with_number(),
        # One still to come is more likely the day it is due than the day it was made.
        bill_lines.date_beside(text, number, lambda cell: _DATE_LINE.fullmatch(cell) is not None and _gone_day(cell, received, day_first) is not None) if number else [],
        plain(),
        alone(),
        at_the_end(),
        said(),
    ):
        days = {day for raw in given if (day := read(raw))}
        if len(days) == 1:
            return days.pop()
    # Only where none of the usual places gives a day.
    days = {day for raw in called_otherwise() if (day := read(raw))}
    return days.pop() if len(days) == 1 else None


# --- Several, in one sentence --------------------------------------------------------------------------------------

_INVOICE_NO = r"(?P<number>(?=[\w/-]{0,7}\d)[A-Za-z]{0,6}[-/]?\d[\w/-]*)"
# "Invoice 3301", then "and 3309 ($2,275.00)": another only where its sum follows at once.
_NAMES_ONE = when_used(r"\b(?:invoices?|inv)\b\.?\s*(?:(?:no|number|num)\b\.?|#)?\s*:?\s*#?" + _INVOICE_NO + r"|(?:,|&|\band)\s*#?" + _INVOICE_NO.replace("number", "next") + r"(?=\s*(?:\(|for\b|at\b|[-\u2013:])\s*(?:[$\u20ac\u00a3]|(?:USD|EUR|GBP|CAD)\s?[$\u20ac\u00a3]?\s?\d))", re.I)
_SAID_SUM = when_used(r"(?:[$\u20ac\u00a3]|(?<![A-Za-z])(?:USD|EUR|GBP|CAD)\s?[$\u20ac\u00a3]?)\s?(\d{1,3}(?:,\d{3})+(?:\.\d\d)?|\d+(?:\.\d\d)?)(?![\d%])")
# A sentence of these says more than what is open: which one is paid, or stands in for another.
_NOT_TO_ADD_UP = when_used(r"\b(?:paid|credit\w*|void\w*|replac\w*|instead|cancel\w*|correct\w*|duplicate|revised|short|applied|settled|received|not\s+due|cleared|on\s+hold|(?:do\s+not|don['\u2019]t)\s+pay|disput\w*|taken\s+care|got\s+your|for\s+sending)\b", re.I)
_NOT_PAID_YET = when_used(r"(?:\bnot|n['\u2019]t|\bnever)\s+(?:\w+\s+){0,2}?(?:paid|received|settled|applied)\b", re.I)
_DAYS_IN = when_used(_A_DAY_SAID, re.I)
_SAID_DUE = when_used(r"\b(?:due|overdue|pay(?:able|ment)?|by)\b", re.I)
# What makes one open: "is due", "net 30", "still outstanding", "attached for payment". Without it, nothing more may be told of it.
_SAID_OPEN = when_used(r"\b(?:due|payable|net\s+\d\d|owed?|open|outstanding|unpaid|overdue|attached|enclosed|please|(?:not|never|n['\u2019]t)\s+(?:yet\s+)?(?:been\s+)?(?:paid|received))\b", re.I)
_TELLS_MORE = when_used(r"\b(?:was|were|went|has|have|had|been|sent|got|it|you|we|i|they|he|she|cover\w*|will|follow\w*|with|against|toward\w*|on\s+top)\b", re.I)


def _is_open(piece: str) -> bool:
    """Whether the words after an invoice's name say it is open, or tell nothing else of it, as "was sent to Owen" does."""
    return bool(_SAID_OPEN.search(piece)) or not _TELLS_MORE.search(piece)


# Words that say a day due has been, and those that only say the bill is open: it may still be to come.
_IS_LATE = when_used(
    r"\b(?:was|were)\s+(?:(?:originally|initially|first|already|actually|last|supposed\s+to\s+be|to\s+be)\s+)?(?:due(?!\s+to\b)|payable|expected)\b|\b(?:came|fell)\s+due\b|\bdue(?:\s+date)?\s+was\b"
    r"|\b(?:past[\s-]+due|overdue)\b(?!\s+(?:after|if|fees?|interest|charges?|amounts?|balances?|notices?))", re.I)
_STILL_OPEN = when_used(r"\b(?:still|remains?)\s+(?:\w+\s+)?(?:open|owed|due)\b|\b(?:unpaid|outstanding|late|delinquent|in\s+arrears)\b", re.I)
_IS_TO_COME = when_used(r"\b(?:is|are|will\s+be|falls?|comes?|becomes?)\s+(?:\w+\s+)?(?:due|payable)\b", re.I)
# "Will be overdue after 10/15", "to avoid it being past due": it isn't yet.
_NOT_YET_LATE = when_used(r"\b(?:not|n['\u2019]t|will|would|be|being|becom\w+|goes|go|gets?|if|once|when|until|unless|before|avoid|neither|none)\s+(?:\w+\s+){0,2}?(?:past[\s-]+due|overdue)\b", re.I)
# "And your overdue invoice 3309": said of the one it stands before.
_NEXT_IS_LATE = when_used(r"\b(?:and|your|our|the|an)\s+(?:past[\s-]+due|overdue)[ \t]*$", re.I)
# "Both are overdue", "these invoices are past due:", and "Past due:" over a list, where one may be of another month.
# "3301 due 9/30 and 3309 due 10/31 are past due": "are" is said of every one before it.
_THEY_ARE = r"(?<=\d)(?:st|nd|rd|th)?[),]*\s+(?:(?:both|all)\s+)?(?:are|were|remain)\s+(?:(?:both|all|each|now|already|still|currently|long)\s+){0,2}"
_ALL_ARE_LATE = when_used(r"(?:\b(?:both|all|they|these|which|following|invoices|bills)\s+|,\s*)(?:are|were)\s+(?:(?:both|all|now|already)\s+){0,2}(?:past[\s-]+due|overdue)\b|" + _THEY_ARE + r"(?:past[\s-]+due|overdue)\b", re.I)
_ALL_ARE_OPEN = when_used(_THEY_ARE + r"(?:unpaid|open|outstanding|owed|late|delinquent)\b", re.I)
_LATE_HEADING = when_used(r"\b(?:past[\s-]+due|overdue)\b[^:\n]{0,20}:\s*$|^\W*(?:past[\s-]+due|overdue)(?:\s+(?:invoices?|bills?|items?))?\W*$", re.I)
# Up to here the words are of the bill named before them: the next sentence is of another thing, unless it says "it".
_NEXT_SENTENCE = when_used(r"[;\n](?!\s*(?:it|this|that)(?:['\u2019]s|\s+(?:\w+\s+)?(?:is|was))\b)", re.I)


def _days_due(piece: str, received: date, day_first: bool, *, late: bool, listed_late: bool) -> list[str]:
    """The days a bill is due, of the words that follow its name. One without a year is last year's only where that bill is
    said to be late, not a deposit in the next sentence or the bill named after it. ``late``: said so before its name;
    ``listed_late``: under a heading that says so, or all of them are still open."""
    if not (due := _SAID_DUE.search(piece)):
        return []
    days = list(_DAYS_IN.finditer(piece, due.start())) or list(_DAYS_IN.finditer(piece))
    if not days:
        return []
    end = _NEXT_SENTENCE.search(piece, days[-1].end())
    said = _NEXT_IS_LATE.sub(" ", _NOT_YET_LATE.sub(" ", piece[: end.start()] if end else piece))
    late = late or _IS_LATE.search(said) is not None
    found = []
    for match in days:
        day = parse_due_date(match.group(), as_of=received, day_first=day_first, past=late)
        if day and not late and (listed_late or _STILL_OPEN.search(said) or not _IS_TO_COME.search(said)):
            # "Due 9/15", or "is due 9/15, still unpaid", written in January: the nearer of the two.
            gone = parse_due_date(match.group(), as_of=received, day_first=day_first, past=True)
            day = min(day, gone or day, key=lambda one: abs((date.fromisoformat(one) - received).days))
        if day:
            found.append(day)
    return found


def said_apart(text: str, received: date) -> list[tuple[str, float, str]]:
    """The invoices an email names one after another, each with its own sum and day due: "Invoice 3301 ($4,480.00) is due 9/30
    and invoice 3309 ($2,275.00) is due 10/15", or a line each. Empty unless each has one sum, so none is ever given another's."""
    from controller_inbox.mail_words import sentences

    day_first = reads_day_first(text)
    runs = [""]
    for part in sentences(text)[:80]:
        if bills_in_blocks.EARLIER.search(part):
            break  # "Previous invoices:" and what is under it
        names, sums = _NAMES_ONE.search(part), _SAID_SUM.search(part)
        if len(part) > 600 or _NOT_TO_ADD_UP.search(_NOT_PAID_YET.sub("", part)) or bool(names) != bool(sums) or not (names or (runs[-1] and _SAID_DUE.search(part))):
            runs.append(f"{part}\n" if len(part) <= 80 and _LATE_HEADING.search(part) else "")
        else:
            runs[-1] += f"{part}\n"
    for part in runs:
        named = list(_NAMES_ONE.finditer(part))
        if len(named) < 2 or _SAID_SUM.search(part, 0, named[0].start()):
            continue
        ends = [*(match.start() for match in named[1:]), len(part)]
        pieces = [part[match.end() : end] for match, end in zip(named, ends, strict=True)]
        numbers = [_named_number(match) for match in named]
        lines = [line for line in part.split("\n") if _NAMES_ONE.search(line)]
        if not all(map(_is_open, pieces)) or not all(map(_is_open, lines)):
            continue  # "It covers what was left over from invoice 3301": named, not billed
        sums = [_SAID_SUM.findall(piece) for piece in pieces]
        if len(sums[-1]) == 2 and abs(sum(float(one[0].replace(",", "")) for one in sums if one) - float(sums[-1][1].replace(",", ""))) < 0.005:
            sums[-1].pop()  # "..., total $6,755.00": what they come to
        if len({invoice_key(number) for number in numbers}) < len(numbers) or any(len(one) != 1 for one in sums):
            continue
        first = part[: named[0].start()]
        all_late, heading = _ALL_ARE_LATE.search(_NOT_YET_LATE.sub(" ", part)) is not None, _LATE_HEADING.search(first) is not None or _ALL_ARE_OPEN.search(part) is not None
        days = [
            _days_due(piece, received, day_first, late=all_late or _NEXT_IS_LATE.search(before) is not None, listed_late=heading)
            for piece, before in zip(pieces, [first, *pieces], strict=False)
        ]
        if not any(days[:-1]) and len(days[-1]) in (1, len(numbers)):  # "are due September 28 and October 12", "both due October 1"
            days = [[day] for day in (days[-1] if len(days[-1]) > 1 else days[-1] * len(numbers))]
        if any(len(one) > 1 for one in days):
            days = [[] for _ in numbers]
        for n, piece in enumerate(pieces):
            if not days[n] and (net := terms_due(piece, received)[0]):  # "net 30", "due upon receipt"
                days[n] = [net.isoformat()]
        return [(number, float(one[0].replace(",", "")), day[0] if day else "") for number, one, day in zip(numbers, sums, days, strict=True)]
    return []


def _apart(text: str, received: date) -> list[tuple[str, float, str]]:
    """The invoices an email's words give one by one, in a sentence or each under its own heading, with sum and day."""
    return said_apart(text, received) or [(one.number, one.amount, one.due) for one in bills_in_blocks.told_apart(text, received)]


def _marked_total(fields: ExtractedFields, amounts: list[float]) -> tuple[ExtractedFields, bool]:
    """The fields with what several sums come to marked in their currency, and whether they have one: dollars and euros
    aren't added up."""
    marks = {fields.currency_of(amount) for amount in amounts}
    if len(marks) > 1:
        return fields, False
    currency = marks.pop()
    return replace(fields, currencies={**fields.currencies, f"{sum(amounts):.2f}": currency}) if currency else fields, True


def _named_number(match: re.Match[str]) -> str:
    """The number ``_NAMES_ONE`` found: "INV-3301" is the whole of it, and not "-3301" after the word "inv"."""
    number = match.group("number") or match.group("next")
    return f"INV{number}" if number.startswith("-") else number


_WAS_PAID = when_used(r"\b(?:paid|paying|payment\s+(?:for|of|on))\b", re.I)


def _named_beside(text: str, fields: ExtractedFields, amount: float) -> tuple[str, list[str]] | None:
    """The one invoice in the same sentence as the sum, where the first one named is said to be paid in a sentence of its own:
    "Invoice 3301 was paid on 9/2, thank you. Invoice 3309 for $216.00 is due October 15"."""
    from controller_inbox.mail_words import sentences

    first, beside = invoice_key(fields.invoice_numbers[0]), set()
    paid = False
    for part in sentences(text[: bills_in_blocks.MOST])[:80]:
        here = {_named_number(match) for match in _NAMES_ONE.finditer(part)}
        sums = {float(figure.replace(",", "")) for figure in _SAID_SUM.findall(part)}
        if amount in sums:
            if len(here) != 1 or len(sums) != 1 or _NOT_TO_ADD_UP.search(_NOT_PAID_YET.sub("", part)):
                return None
            beside |= here
        elif {invoice_key(number) for number in here} == {first}:
            paid = _WAS_PAID.search(part) is not None  # or never was: either way the sum is said of the other
    return (beside.pop(), []) if paid and len(beside) == 1 else None


def _with_its_number(fields: ExtractedFields, text: str, received: date) -> ExtractedFields:
    """The fields with the number and the day of the invoice whose sum was read, when several are named, each under its own
    heading, and couldn't all be told apart: never the first one's number beside another's sum."""
    sums = {fields.payable} if fields.payable is not None else {amount for amount in fields.amounts if amount not in fields.not_owed}
    if len(sums) != 1 or len(fields.invoice_numbers) < 2:
        return fields
    amount = sums.pop()
    whose = bills_in_blocks.whose(text, received, amount) or _named_beside(text, fields, amount)
    if whose is None or invoice_key(whose[0]) == invoice_key(fields.invoice_numbers[0]):
        return fields
    number, days = whose
    others = [one for one in fields.invoice_numbers if invoice_key(one) != invoice_key(number)]
    return replace(fields, invoice_numbers=[number, *others], due_dates=[*days, *(day for day in fields.due_dates if day not in days)] if days else fields.due_dates)


def _say_more(found: list[Invoice], fields: ExtractedFields, body: str, received: date) -> list[Invoice]:
    """The first says so when the email's own words give other invoices than ``found`` a sum of their own: they aren't listed,
    and a bill may be among them."""
    from controller_inbox.classify import own_words

    if any(one.account or one.part or one.pay_app for one in found) or fields.taught.get("total"):
        return found
    said, listed = own_words(body), {invoice_key(one.number) for one in found}
    if found[0].file is not None:
        named = [number for number, _amount, _day in _apart(said, received)]
    else:
        # Beside several that are listed, one that is said to be paid needs no word.
        # The bill of a forward with a line written above it stands in what was forwarded, and so do the others.
        said = said if not found[0].number or found[0].number in said else body
        named = bills_in_blocks.named(said, received, still_open=len(found) > 1)
        if len(named) < 2 and len(found) == 1 and found[0].amount is None and len(fields.amounts) > 1:
            named = fields.invoice_numbers
    missing = [number for number in named if invoice_key(number) not in listed]
    if not missing or len(named) < 2 and len(found) < 2:
        return found
    if len(found) > 1:
        named = [*(one.number for one in found), *missing]
    return [replace(found[0], more=_names_several(named, "email")), *found[1:]]


def _names_several(numbers: list[str], what: str) -> str:
    said = ", ".join(numbers[:4]) + (f" and {len(numbers) - 4} more" if len(numbers) > 4 else "")
    return f"This {what} names more than one invoice ({said}): open it to see what is still to pay"


# --- Which invoices an email brings ------------------------------------------------------------------------------


def of_email(email: EmailRecord, received: date) -> list[Invoice]:
    """The invoices a stored email brings (``of``)."""
    return of([(att, att.document_type) for att in email.attachments], email.extracted, email.body_text or "", received)


def of(files: Files, fields: ExtractedFields, body: str, received: date) -> list[Invoice]:
    """The invoices an email brings (``_of``), the first with the credit memos that came beside them."""
    first, *rest = _say_more(_of(files, fields, body, received), fields, body, received)
    credits = {}
    for att, kind in files:
        if kind == DocumentType.CREDIT_MEMO:
            own = att.extracted_fields
            number = own.credit_number or ""
            key = invoice_key(number) or att.sha256 or att.filename
            credits.setdefault(key, (number, next((one for one in own.invoice_numbers if invoice_key(one) != invoice_key(number)), ""), own.primary_amount_text))
    return [replace(first, credits=tuple(credits.values())), *rest] if credits else [first, *rest]


_ENDS_IN_DIGITS = when_used(r"\d[\d-]{2,}\d$")


def number_in_full(att: AttachmentRecord, numbers: Iterable[str]) -> str:
    """The number the email gives in full (``numbers``) for a file that has a part of it in its name and prints none:
    "Invoice-10051.pdf" beside "INV-2026-10051". "" when the file says a number itself, or it could be more than one."""
    own = att.extracted_fields
    if len(own.invoice_numbers) != 1 or own.taught.get("invoice_number") or not (tail := _ENDS_IN_DIGITS.search(short := own.invoice_numbers[0])):
        return ""
    digits, letters = tail.group(), re.match(r"[A-Za-z]*", short).group().lower()
    if digits not in att.filename or digits in (att.extracted_text or "").replace(att.filename, ""):
        return ""
    longer = {invoice_key(number): number for number in numbers if invoice_key(number) != invoice_key(short) and re.search(rf"(?<!\d){re.escape(digits)}$", number) and number.lower().startswith(letters)}
    return longer.popitem()[1] if len(longer) == 1 else ""


def in_full(files: Files, numbers: Iterable[str]) -> Files:
    """The invoice files, each going by its number as the email writes it in full (``number_in_full``)."""
    numbers = list(numbers)
    return [
        (replace(att, extracted_fields=replace(att.extracted_fields, invoice_numbers=[full])), kind) if kind == DocumentType.AP_INVOICE and (full := number_in_full(att, numbers)) else (att, kind)
        for att, kind in files
    ]


def _of(files: Files, fields: ExtractedFields, body: str, received: date) -> list[Invoice]:
    """The invoices an email brings: one for each of its invoice files with a number of its own, one for each without
    a number that comes to another amount, and one for each invoice inside a file that holds several. ``fields`` are the
    email's. An email whose files are no invoices, or that has none, is one invoice itself."""
    from controller_inbox.classify import own_words

    files = in_full(files, fields.invoice_numbers)
    found, unread = _in_files(files, received)
    if not found:
        text = "\n".join([body, *(on_show(att.extracted_text or "") for att, _kind in files)])
        if fields.several and not (fields.payable_in_file or fields.taught.get("total")) and (apart := _apart(own_words(body), received) or _apart(body, received)):
            # One under a heading goes by its own lines: another's day or sum is none of its.
            lines = {one.number: one.text for words in (own_words(body), body) for one in bills_in_blocks.told_apart(words, received)}
            return [
                Invoice(f"{WHOLE_EMAIL}#{invoice_key(number)}", None, replace(fields, several=0, invoice_numbers=[number], payable=amount, amounts=[amount], due_dates=[day] if day else []), lines.get(number, text), number, amount, day)
                for number, amount, day in apart
            ]
        number = fields.primary_invoice or ""
        # A bill in words alone, payable in parts: each part has its own sum and day. Never one that came with a file.
        if not files and not fields.taught and not fields.several and (parts := part_payments.read(own_words(body), received)):
            return [
                Invoice(f"{WHOLE_EMAIL}#part{n}", None, replace(fields, payable=amount, amounts=[amount], due_dates=[day] if day else []), text, number, amount, day, part=name)
                for n, (name, amount, day) in enumerate(parts, 1)
            ]
        if not files and not fields.taught and not fields.several and (parts := part_payments.whole(own_words(body), received)) and parts[2]:
            amount, day, said = parts
            if amount:
                fields = replace(part_payments.marked(fields, amount), payable=amount, amounts=[amount, *(one for one in fields.amounts if one != amount)], amount_unsure=False, due_dates=[day] if day else fields.due_dates)
            return [_dated(Invoice(WHOLE_EMAIL, None, fields, text, number, amount or fields.primary_amount, unclear=said), [fields.primary_due], [text], received)]
        if fields.several and not files:
            from controller_inbox import asked_sums

            # A notice of several accounts: each has its own sum and day.
            rows = asked_sums.accounts("", body, as_of=received)
            if len(rows) == fields.several:
                return [
                    Invoice(f"{WHOLE_EMAIL}-{n}", None, replace(fields, several=0, payable=row.amount, amounts=[row.amount], due_dates=[row.due]), "", "", row.amount, row.due, f"Account {row.account}" if row.account else "", account=row.account)
                    for n, row in enumerate(rows, 1)
                ]
        return [_dated(Invoice(WHOLE_EMAIL, None, fields, text, number, fields.primary_amount), [fields.primary_due], [text], received)]
    # The days the email's own text names, which are for all it brings.
    in_files = {day for att, _kind in files for day in att.extracted_fields.due_dates}
    asked = [day for day in fields.due_dates if day not in in_files]
    if len(found) > 1:
        return [_dated(replace(one, unread=unread if n == 0 else ()), [one.fields.primary_due, *asked[:1]], [one.text, body], received) for n, one in enumerate(found)]
    one = found[0]
    own = {invoice_key(number) for number in one.fields.invoice_numbers}
    number = one.number or fields.primary_invoice or "" if one.pay_app else fields.primary_invoice or one.number
    if own and invoice_key(number) not in own or one.more and "invoice_number" not in fields.taught:
        number = one.number  # of several on one paper, the one whose sum it is
    amount = one.amount
    if fields.taught.get("total"):
        amount = fields.primary_amount
    elif one.holds:
        amount = _beside_the_file(fields, one)
    elif one.fields.payable is None and not one.fields.taught.get("total") and not fields.several and fields.payable is not None:
        amount = fields.payable  # the email says what is due, and its file doesn't
    elif amount is None:
        amount = _in_words(fields, one, files)
    taught = (fields.taught.get("due_date") or {}).get("value")
    single = replace(one, fields=_with_currencies(fields, one.fields), number=number, amount=amount, text=f"{one.text}\n{body}", unread=unread)
    return [_dated(single, [taught, one.fields.primary_due, fields.primary_due], [one.text, body], received)]


def _beside_the_file(fields: ExtractedFields, one: Invoice) -> float | None:
    """What an email asks for, when its file holds several invoices that couldn't be told apart: not one of their figures."""
    return fields.payable if fields.payable not in one.fields.amounts else None


def _in_words(fields: ExtractedFields, one: Invoice, files: Files) -> float | None:
    """What the email itself says an invoice comes to, when no figure could be read in its file (a scan, a damaged
    file): the only one its own words give."""
    if one.fields.amounts:
        return None
    others = {amount for att, _kind in files for amount in att.extracted_fields.amounts}
    said = [amount for amount in fields.amounts if amount not in others and amount not in fields.not_owed]
    return said[0] if len(set(said)) == 1 else None


def _with_currencies(fields: ExtractedFields, own: ExtractedFields) -> ExtractedFields:
    return replace(fields, currencies={**fields.currencies, **own.currencies})


def _dated(invoice: Invoice, printed: list[str | None], texts: list[str], received: date) -> Invoice:
    """With the first of the days ``printed`` that is one, or else the day its terms come to in the first of
    ``texts`` that prints any."""
    for day in printed:
        try:
            due = date.fromisoformat(day or "").isoformat()
            last = next((one for text in texts if (one := who_owes.last_day_to_pay(text, as_of=received))), "") if due < received.isoformat() else ""
            # "Due September 15 ... must be received no later than September 30": it can still be paid by then.
            return replace(invoice, due=last, due_note=f"It was due {day_words(due)}") if last else replace(invoice, due=due)
        except ValueError:
            continue
    for text in texts:
        day, note = terms_due(text, received, invoice.number)
        if day is not None:
            return replace(invoice, due=day.isoformat(), due_note=note)
    listed = {day for text in texts[-1:] for day in due_days_listed(text, as_of=received) if day}
    if len(listed) > 1:
        # A statement: its sum isn't due on any one day, and the first of its days is still said.
        return replace(invoice, due_note=f"It lists several bills, the first due {day_words(min(listed))}")
    return invoice


def _only_a_note(one: Invoice) -> bool:
    """A text file, which is read whole, that has no figure and no word of paying: not a scan with little read from it."""
    return one.file.filename.lower().endswith((".txt", ".md")) and not re.search(r"(?i)\d|\b(?:bill|pay|paid|due|owe|balance|total|charge|cost|price)", one.text)


def _in_files(files: Files, received: date) -> tuple[list[Invoice], tuple[str, ...]]:
    """The invoices in the files filed as such, and the names of those that may be another and couldn't be read. Two
    files with one number are one invoice (the PDF and its workbook). One without a number is a copy when it comes to
    what another does, and part of another when that one prints its figure."""
    from controller_inbox.classify import is_data_file

    every: list[Invoice] = []
    for att, kind in files:
        if kind != DocumentType.AP_INVOICE:
            continue
        data = is_data_file(att.filename, att.content_type)
        if data and len(set(att.extracted_fields.invoice_numbers)) > 1:
            continue  # a list of invoices (an export, an aging), not one
        every += _parts(att, received)
    if not every:
        return [], ()
    if any(one.pay_app for one in every):
        return _with_pay_apps(every)

    def rank(one: Invoice) -> tuple:
        return (one.fields.payable is not None, one.amount is not None, not is_data_file(one.file.filename, one.file.content_type), one.amount or 0)

    numbered: dict[str, Invoice] = {}
    for one in every:
        if key := invoice_key(one.number):
            if key not in numbered or rank(one) > rank(numbered[key]):
                numbered[key] = one
    for one in every:
        key = invoice_key(one.number)
        if key and _disagree(numbered[key], one):
            numbered[key] = replace(numbered[key], other_total=one.amount)
            every = [numbered[key] if invoice_key(other.number) == key and other.key == numbered[key].key else other for other in every]
    kept = {id(one) for one in numbered.values()}
    for one in sorted((one for one in every if not one.number), key=rank, reverse=True):
        others = [other for other in every if id(other) in kept]
        if one.amount is None or (others and is_data_file(one.file.filename, one.file.content_type)):
            continue
        if any(one.amount == other.amount or (one.amount in other.fields.amounts and one.amount not in other.fields.not_owed) for other in others):
            continue
        kept.add(id(one))
    found = [one for one in every if id(one) in kept]
    if not found:
        return [max(every, key=rank)], ()
    unread = [
        one.file_name for one in every
        if id(one) not in kept and not one.number and one.amount is None and not is_data_file(one.file.filename, one.file.content_type)
        and (not one.fields.amounts and len(one.text) < 200 and not _only_a_note(one) or re.search(r"(?i)(?<![^\W_])invoice(?!\s+date)", f"{one.file_name}\n{one.text[:400]}"))
    ]
    return found, tuple(dict.fromkeys(unread))


def _disagree(kept: Invoice, other: Invoice) -> bool:
    """Whether two files with one number each state a total, the two differ, and neither file prints the other's."""
    mine, theirs = kept.fields.payable, other.fields.payable
    if mine is None or theirs is None or kept.amount is None or other.amount is None or kept.amount == other.amount:
        return False
    if kept.fields.currency_of(kept.amount) != other.fields.currency_of(other.amount):
        return False
    return kept.amount not in other.fields.amounts and other.amount not in kept.fields.amounts


def in_file(att: AttachmentRecord, received: date) -> list[Invoice]:
    """The invoices in one file filed as an invoice, whatever else its email brings."""
    return _parts(att, received)


def _one_pay_app(one: Invoice, other: Invoice) -> bool:
    """Whether two files are the same pay application, as far as each could be read."""
    mine, theirs = one.pay_app, other.pay_app
    pairs = [(mine.get("n"), theirs.get("n")), (one.amount, other.amount), (mine["lines"].get("original"), theirs["lines"].get("original"))]
    return all(None in pair or pair[0] == pair[1] for pair in pairs)


def _with_pay_apps(every: list[Invoice]) -> tuple[list[Invoice], tuple[str, ...]]:
    """The bills of an email that brings a pay application: each pay app once (the PDF and its workbook are one). An
    invoice for the same amount is the cover of it, whose number and day due it takes; any other invoice came with it."""
    from controller_inbox import payapp

    apps: list[Invoice] = []
    for one in sorted((one for one in every if one.pay_app), key=lambda one: (one.amount is None, one.pay_app.get("read") != "all")):
        if not any(_one_pay_app(one, other) for other in apps):
            apps.append(one)
    rest: list[Invoice] = []
    for one in every:
        if one.pay_app:
            continue
        of = next((n for n, app in enumerate(apps) if app.amount is not None and app.amount == one.amount), None)
        if of is None:
            rest.append(replace(one, came_with=payapp.label(apps[0].pay_app)))
        elif not apps[of].number:
            due = apps[of].fields.due_dates or one.fields.due_dates
            apps[of] = replace(apps[of], number=one.number, fields=replace(apps[of].fields, due_dates=due), text=f"{apps[of].text}\n{one.text}")
    others: dict[str, Invoice] = {}
    for one in rest:  # as elsewhere, two files with one number are one invoice
        if one.number or one.amount is not None:
            others.setdefault(invoice_key(one.number) or one.key, one)
    order = [one.key for one in every]
    unread = [one.file_name for one in rest if not one.number and one.amount is None]
    return [*sorted(apps, key=lambda one: order.index(one.key)), *others.values()], tuple(dict.fromkeys(unread))


def _parts(att: AttachmentRecord, received: date) -> list[Invoice]:
    """The invoices in one file: one, or one for each when its pages are several invoices."""
    fields, text = att.extracted_fields, on_show(att.extracted_text or "")
    key = att.sha256 or att.id
    if len(set(fields.invoice_numbers)) > 1 and not fields.pay_app:
        pages = (_by_page(text, received) if "\n[page 2]" in text else ()) or _by_heading(text, received)
        if len(pages) > 1:
            shown = {name: entry for name, entry in fields.taught.items() if entry.get("by") == "you" and entry.get("value")}
            return [
                Invoice(f"{key}#{invoice_key(own.primary_invoice)}", att, own, words, own.primary_invoice or "", own_amount(own, words))
                for own, words in ((_with_shown(own, shown), words) for own, words in pages)
            ]
    if len(set(fields.invoice_numbers)) > 1 and not fields.pay_app and not fields.taught and "\n[page 2]" in text and (named := _on_its_cover(text, received)):
        # Several, and which sum is whose can't be told: any one of them would stand beside another's number.
        return [Invoice(key, att, replace(fields, payable=None), text, fields.primary_invoice or "", None, holds=_names_several(list(named), "file"))]
    more = ""
    if len(set(fields.invoice_numbers)) > 1 and not fields.pay_app and not fields.taught and "\n[page 2]" not in text:
        # Each with its sum on its own line, or in its own sentence, which are no headings of a paper.
        blocks = bills_in_blocks.told_apart(text, received)
        if blocks and (fields.payable is None or fields.payable in {round(sum(one.amount for one in blocks), 3), *(one.amount for one in blocks)}):
            return [
                Invoice(f"{key}#{invoice_key(one.number)}", att, replace(one.fields, invoice_numbers=[one.number], payable=one.amount, due_dates=[one.due] if one.due else []), one.text, one.number, one.amount)
                for one in blocks
            ]
        if len(named := bills_in_blocks.named(text, received)) > 1:
            more, fields = _names_several(named, "file"), _with_its_number(fields, text, received)
    if len(set(fields.invoice_numbers)) > 1 and not fields.pay_app and not fields.taught.get("total") and _mixed(text):
        fields = replace(fields, payable=None)  # the last one's total, or anyone's
    if len(set(fields.invoice_numbers)) > 1 and not fields.pay_app and not fields.taught.get("total") and (numbers := _side_by_side(text, tuple(dict.fromkeys(fields.invoice_numbers)))):
        # Any one of their totals would be a guess: no amount, and why.
        said = f"This file seems to hold {len(numbers)} invoices ({', '.join(numbers[:-1])} and {numbers[-1]}): open it to enter each"
        return [Invoice(key, att, replace(fields, payable=None), text, fields.primary_invoice or "", None, holds=said)]
    return [Invoice(key, att, fields, text, fields.primary_invoice or "", own_amount(fields, text, plain=plain_bills.REASON in att.classification_reasons), more=more)]


# The label of an invoice's own number, and of its total with the sum the line ends on. Not "Previous invoice number", nor a
# subtotal.
_ITS_NUMBER = when_used(r"(?i)(?<![\w-])(?P<before>[a-z]{2,20}[ \t])?(?P<label>invoice\s?(?:number|num|no\.?|#)(?![a-z])(?:[^|:\n]{0,24}[:|])?)\s{0,3}(?P<number>[\w./-]{1,40})")
_ITS_TOTAL = when_used(
    r"(?i)(?<![\w-])(?P<label>(?:invoice\s|grand\s)?total(?:\s(?:amount\s)?due)?|amount\sdue|balance\sdue)(?:\s?[:|]\s?(?:[\w./-]{1,40}[^|:\n]{0,60}:\s)?|\s)(?:US|CA)?[$\u20ac\u00a3]?\s?(?P<sum>\d{1,3}(?:,\d{3}){0,3}\.\d\d)(?![\d.,])")
_ANOTHERS = {"previous", "prior", "original", "last", "old", "related", "replaces", "corrected", "credited", "reference", "ref", "customer", "vendor", "supplier",
            "your", "our", "parent", "master", "deposit", "credit", "paid", "earlier", "against", "for", "of", "on", "to", "from", "with", "per", "see", "and"}


# A day of an invoice's own, which each of several has and one that is only named seldom does.
_ITS_DAY = when_used(r"(?i)(?<![\w-])(?P<label>(?:invoice\s|inv\s|issue\s|due\s)?date|due|dated)\s?[:|]?\s?(?=" + _ANY_DATE + ")")
# A line over a number that says it is another's: what is taken off, was paid, or is still open from before.
_TAKEN_OFF = when_used(
    r"(?i)\b(?:less|credit\w*|payments?|paid|deposits?|retain\w*|retention|appl(?:y|ied)|prior|previous\w*|earlier|past|open|outstanding|unpaid|balances?|history|statement|account|activity|"
    r"references?|related|original|replac\w*|supersed\w*|correct\w*|cancel\w*|void\w*|refund\w*|adjust\w*|already|received|last|carried|brought|backup|supplier\w*)\b")


def _starts_its_own(page: str, at: int) -> bool:
    """Whether the label of an invoice's number starts an invoice: nothing stands before it on its line or in its cell, and the
    line above is no "Less credit memo:"."""
    starts = page.rfind("\n", 0, at) + 1
    if page[starts:at].rpartition("|")[2].strip():
        return False
    above = page[max(0, starts - 400) : starts].rstrip().rpartition("\n")[2]
    return len(above) > 80 or not _TAKEN_OFF.search(above)


@lru_cache(maxsize=256)
def _side_by_side(text: str, numbers: tuple[str, ...]) -> tuple[str, ...]:
    """The numbers of the invoices one page holds, when they couldn't be told apart (beside each other, or slips the PDF
    reader takes for one table). Only when that is certain: each number has the label of an invoice's number, written the
    same way, starts an invoice of its own and has a day of its own, one and the same label of a total has a different sum
    for each of them, and no sum is what the others come to. The numbers stand on one line, or each has its total before the
    next number, and no other has a total the others don't: an invoice that only names another ("credit from invoice # 7650")
    has them otherwise."""
    from controller_inbox.documents import PAGE_MARKER_RE

    # One number written two ways ("INV-07701", "INV07701") is one invoice.
    numbers = tuple({invoice_key(number): number for number in reversed(numbers)}.values())[::-1]
    if len(numbers) < 2:
        return ()
    for page in PAGE_MARKER_RE.split(text[: bill_lines.MOST]):
        page = page or ""
        # Where each number first stands, by how its label is written.
        labelled: dict[str, dict[str, int]] = {}
        for found in _ITS_NUMBER.finditer(page):
            if (found["before"] or "").strip().lower() not in _ANOTHERS and _starts_its_own(page, found.start()):
                written = " ".join(found["label"].strip(" :|").split())
                labelled.setdefault(written, {}).setdefault(invoice_key(found["number"].strip(".,")), found.start("label"))
        at = next((sorted(of[invoice_key(number)] for number in numbers) for of in labelled.values() if all(invoice_key(number) in of for number in numbers)), [])
        if not 2 <= len(at) <= 20:
            continue
        one_line = "\n" not in page[at[0] : at[-1]]

        def for_each(places: list[int]) -> set[int]:
            """How many of these each invoice has: on one line, as many as each gets when they are shared out evenly."""
            if one_line:
                return {len(places) // len(numbers) if len(places) % len(numbers) == 0 else 0}
            return {sum(first < place < then for place in places) for first, then in zip(at, [*at[1:], len(page)])}

        days: dict[str, list[int]] = {}
        for found in _ITS_DAY.finditer(page):
            days.setdefault(" ".join(found["label"].lower().split()), []).append(found.start())
        if not any(0 not in for_each(places) for places in days.values()):
            continue
        sums: dict[str, list[tuple[int, float]]] = {}
        for found in _ITS_TOTAL.finditer(page):
            sums.setdefault(" ".join(found["label"].lower().split()), []).append((found.start(), float(found["sum"].replace(",", ""))))
        if any(0 in for_each([place for place, _figure in places]) for places in sums.values()):
            continue
        for places in sums.values():
            its = {figure for _place, figure in places}
            if len(its) != len(numbers) or 0 in its or (len(its) > 2 and round(2 * max(its), 2) == round(sum(its), 2)):
                continue
            return numbers
    return ()


def _with_shown(fields: ExtractedFields, shown: dict[str, dict]) -> ExtractedFields:
    """What you showed on a file that holds several invoices is the one's that prints it."""
    printed = {"total": [f"{amount}" for amount in fields.amounts], "invoice_number": fields.invoice_numbers, "due_date": fields.due_dates}
    return replace(fields, taught={name: entry for name, entry in shown.items() if str(entry["value"]) in printed.get(name, [])})


_A_WORD = when_used(r"[\w./-]{2,40}")
_A_FIGURE = when_used(r"(?<![\d.,])\d{1,3}(?:,\d{3}){0,3}\.\d\d(?![\d.,]\d)|(?<![\d.,])\d{4,9}\.\d\d(?!\d)|(?<=\$)\d{1,3}(?:,\d{3}){0,3}(?![\d.,]?\d)")


@lru_cache(maxsize=64)
def _by_page(text: str, received: date) -> tuple[tuple[ExtractedFields, str], ...]:
    """A file's invoices with the pages of each, when it holds several: a page that prints one invoice number, not the
    one before it, starts another. Empty when it is one invoice: unless each has its own amount, and none is a figure
    of the first (a bill with the receipts behind it), the numbers on its pages say nothing of the kind."""
    from controller_inbox.documents import PAGE_MARKER_RE

    starts = [match.start() for match in PAGE_MARKER_RE.finditer(text)]
    groups: list[list] = []  # its number, then the text of its pages
    cover = ""  # the pages before the first that prints one number
    for start, end in zip(starts, [*starts[1:], len(text)]):
        page = text[start:end]
        numbers = {invoice_key(number) for number in extract_fields(page, as_of=received).invoice_numbers}
        if len(numbers) > 1 and groups and groups[-1][0] not in numbers:
            return ()  # which one it is can't be told
        if len(numbers) == 1 and (not groups or groups[-1][0] not in ("", *numbers)):
            if any(number in numbers for number, _pages in groups):
                return ()  # back to an earlier one's number: pages that name each other's
            groups.append([*numbers, page])
        elif groups:
            if not groups[-1][0] and len(numbers) == 1:
                groups[-1][0], cover = numbers.pop(), groups[-1][1]
            groups[-1][1] += page
        else:
            groups.append(["", page])
    if len(groups) < 2 or not all(number for number, _pages in groups):
        return ()
    found = tuple((extract_fields(pages, as_of=received), pages) for _number, pages in groups)
    if not cover and len(groups[0][1]) > starts[1] - starts[0]:
        cover = text[starts[0] : starts[1]]  # a list of which only one number was read as an invoice's
    if cover and _is_a_list_of(cover, [number for number, _pages in groups], received):
        first = groups[0][1][len(cover) :]
        alone = ((extract_fields(first, as_of=received), first), *found[1:])
        if _adds_them_up(cover, [(number, own_amount(*one)) for (number, _pages), one in zip(groups, alone, strict=True)]):
            found = alone  # what the cover lists are the others' sums, and no lines of the first one
    amounts = [own_amount(fields, pages) for fields, pages in found]
    if None in amounts or _backs_up(found[0][0], amounts):
        return ()
    return found


def _names_in(page: str) -> dict[str, int]:
    """Every word of a page that may be an invoice's number, as ``invoice_key`` writes it, with where it first stands."""
    return {invoice_key(word.group().strip("./-")): word.start() for word in reversed(list(_A_WORD.finditer(page[: bill_lines.MOST])))}


def _is_a_list_of(cover: str, numbers: list[str], received: date) -> bool:
    """Whether a page before several invoices is a list of them: it names two of them at least, none that isn't there (which
    may be its own: "Invoice 5000, for invoices 3301 and 3302"), and isn't headed by the number of one."""
    if len(_names_in(cover).keys() & set(numbers)) < 2 or not {invoice_key(number) for number in extract_fields(cover, as_of=received).invoice_numbers} <= set(numbers):
        return False
    return len({invoice_key(found["number"].strip(".,")) for found in _ITS_NUMBER.finditer(cover) if _starts_its_own(cover, found.start())}) != 1


def _adds_them_up(cover: str, amounts: list[tuple[str, float | None]]) -> bool:
    """Whether a list of invoices gives beside each number what its own pages come to, and no other sum than what they all do."""
    at = _names_in(cover)
    if any(amount is None or number not in at for number, amount in amounts):
        return False
    listed = sorted((at[number], amount) for number, amount in amounts)
    beside = [{float(figure.replace(",", "")) for figure in _A_FIGURE.findall(cover, begins, ends)} for (begins, _amount), ends in zip(listed, [*(begins for begins, _amount in listed[1:]), len(cover)], strict=True)]
    total = round(sum(amount for _begins, amount in listed), 2)
    return all(amount in figures and figures <= {amount, *([total] if n == len(listed) - 1 else [])} for n, ((_begins, amount), figures) in enumerate(zip(listed, beside, strict=True)))


@lru_cache(maxsize=64)
def _on_its_cover(text: str, received: date) -> tuple[str, ...]:
    """The invoices that the first page of a file lists, when it is a list of those on the pages after it."""
    from controller_inbox.documents import PAGE_MARKER_RE

    starts = [match.start() for match in PAGE_MARKER_RE.finditer(text)]
    pages = [text[start:end] for start, end in zip(starts, [*starts[1:], len(text)])]
    after: dict[str, str] = {}
    for page in pages[1:]:
        if len(found := {invoice_key(number): number for number in extract_fields(page, as_of=received).invoice_numbers}) == 1:
            after.update(found)
    return tuple(after.values()) if len(after) > 1 and _is_a_list_of(pages[0], list(after), received) and _A_FIGURE.search(pages[0]) else ()


@lru_cache(maxsize=64)
def _by_heading(text: str, received: date) -> tuple[tuple[ExtractedFields, str], ...]:
    """A file's invoices by their headings, when several stand on one page or in one scan: each with a total of its own, by its
    label or by its lines. Empty when any has none, or when the last one's is what they all come to."""
    found = []
    if bills_in_blocks.EARLIER.search(text):
        return ()  # under "Previous invoices:" are none of this paper's
    for piece in bill_lines.split(text):
        own = extract_fields(piece.text, as_of=received)
        numbers = [number for number in own.invoice_numbers if invoice_key(number) == invoice_key(piece.number)] or [piece.number]
        own = replace(own, invoice_numbers=numbers)
        if (amount := own.payable if own.payable is not None else _added_up(own, piece.text)) is None:
            return ()
        found.append((replace(own, payable=amount), piece.text))
    amounts = [own.payable for own, _words in found]
    if len(found) < 2:
        return ()
    if not _two_alike(found, received) and _comes_to_all(found[-1][0], amounts[:-1]):
        return ()
    if _backs_up(found[0][0], amounts):
        return ()
    return tuple(found)


# The line over the number of an invoice this one only names: made in its place, a copy of it, or paid before.
_IN_PLACE_OF = when_used(
    r"(?i)\b(?:(?:replac|supersed|correct|cancel|void|amend|revis|duplicat|referenc|reissu)\w{0,12}|cop(?:y|ies)|original|(?:previous\w{0,2}|prior|earlier)(?!\s+balance)|related|already|paid|same\s+as)\b")
_A_SUM = when_used(r"\d[.,]\d\d(?!\d)")


def _two_alike(found: list[tuple[ExtractedFields, str]], received: date) -> bool:
    """Whether these are two bills for the same sum, as one month's rent and the next's: the second has a day of its own, and
    isn't only named by the first, as the one it revises or repeats."""
    if len(found) != 2 or found[0][0].payable != found[1][0].payable:
        return False
    (_first, before), (second, words) = found
    over = before.rstrip().rpartition("\n")[2]
    # Not a line of figures ("Less credit: $0.00"), nor one printed over each of them ("ORIGINAL").
    names_it = len(over) <= 80 and _IN_PLACE_OF.search(over) and not _A_SUM.search(over) and [line.strip() for line in before.splitlines()].count(over.strip()) == 1
    return invoice_date(words, received, second.invoice_numbers[0]) is not None and not names_it


def _backs_up(first: ExtractedFields, amounts: list[float | None]) -> bool:
    """Whether a later one's total is one of the first's own lines: the receipt behind it, and no invoice more."""
    return any(amount in first.amounts and amount not in first.not_owed and amount != amounts[0] for amount in amounts[1:])


def _comes_to_all(last: ExtractedFields, before: list[float]) -> bool:
    """Whether the last invoice's total is that of every one before it too, with or without its own lines."""
    left = round(last.payable - sum(before), 3)
    return left == 0 or left in last.amounts and left != last.payable


@lru_cache(maxsize=256)
def _mixed(text: str) -> bool:
    """Whether a text holds several invoices, each under its own letterhead or on its own page, that couldn't be told apart:
    then a total in it is one of them's, and which can't be said."""
    pieces = bill_lines.split(text)
    if len(pieces) < 2 or not all(piece.apart for piece in pieces) or not all(re.search(r"\d[.,]\d\d\b", piece.text) for piece in pieces):
        return False
    day = date(2000, 1, 1)  # only its figures are read
    read = [extract_fields(piece.text, as_of=day) for piece in pieces]
    sums = [fields.payable for fields in read]
    return None in sums or not (_backs_up(read[0], sums) or _comes_to_all(read[-1], sums[:-1]))


def of_file(att: AttachmentRecord, received: date) -> ExtractedFields:
    """A file's fields with what it comes to as an invoice: how many invoices it holds and their sum, when it holds
    several, and no amount when it can't be told which figure is its total."""
    fields = replace(att.extracted_fields, several=0, amount_unsure=False)
    if att.document_type != DocumentType.AP_INVOICE:
        return fields
    if plain_bills.REASON in att.classification_reasons and not fields.taught:
        from controller_inbox import asked_sums

        asks = asked_sums.on_paper(att.filename, on_show(att.extracted_text or ""), as_of=received, need_day=False)
        if asks is not None:
            fields = replace(fields, payable=asks.amount, due_dates=[asks.due] if asks.due else fields.due_dates, invoice_numbers=fields.invoice_numbers or ([asks.number] if asks.number else []))
    parts = _parts(replace(att, extracted_fields=fields), received)
    if len(parts) == 1 and parts[0].more:
        fields = replace(fields, invoice_numbers=parts[0].fields.invoice_numbers)
    if len(parts) > 1:
        return replace(fields, several=len(parts), payable=round(sum(one.amount or 0 for one in parts), 3))
    return replace(fields, payable=parts[0].fields.payable, amount_unsure=bool(fields.amounts) and parts[0].amount is None)


def sum_up(fields: ExtractedFields, files: Files, received: date | None = None) -> ExtractedFields:
    """An email's fields with what its invoice files come to: the one's own amount, or, of several, how many there are
    and their sum. A figure of another file (a contract, a job's costs to date) is never the invoice's; when the invoice
    doesn't say what it comes to, and nor does the email, no amount is given."""
    found, _unread = _in_files(files, received or date.today())
    found = [one for one in found if not one.came_with]
    fields = replace(fields, pay_app=found[0].pay_app if found else {})
    if len(found) > 1:
        amounts = [one.amount for one in found]
        same = len({one.fields.currency_of(one.amount) for one in found}) == 1
        total = round(sum(amounts), 3) if same and None not in amounts else None
        currency = found[0].fields.currency_of(amounts[0])
        marks = {**fields.currencies, f"{total:.2f}": currency} if total is not None and currency else fields.currencies
        return replace(fields, several=len(found), payable=total, payable_in_file=True, amount_unsure=total is None, currencies=marks)
    if fields.several and not found and not fields.payable_in_file:
        return fields  # told apart in the email's own words
    if fields.several:  # one of them is left (the others were taken out)
        fields = replace(fields, payable=None, payable_in_file=False)
    fields = replace(fields, several=0, amount_unsure=False)
    if not found:
        return fields
    one = found[0]
    if one.pay_app:
        # Its number is the cover invoice's, or one the email gives: not those of the invoices sent to back it up, nor
        # the 4 of "pay app 4".
        theirs = {invoice_key(number) for att, _kind in files for number in att.extracted_fields.invoice_numbers}
        numbers = [one.number] if one.number else [number for number in fields.invoice_numbers if invoice_key(number) not in theirs and not re.fullmatch(r"\D{0,8}\d{1,3}", number)]
        amount = one.amount if one.amount is not None or fields.payable_in_file else fields.payable
        return replace(
            fields, invoice_numbers=fields.invoice_numbers if "invoice_number" in fields.taught else numbers,
            payable=amount, payable_in_file=one.amount is not None, amount_unsure=amount is None,
        )
    own = [invoice_key(number) for number in one.fields.invoice_numbers]
    if own and fields.invoice_numbers and invoice_key(fields.invoice_numbers[0]) not in own and "invoice_number" not in fields.taught:
        # The email names another first ("your question about INV-99"): the invoice it brings is the one it goes by.
        numbers = [number for number in fields.invoice_numbers if invoice_key(number) in own]
        fields = replace(fields, invoice_numbers=numbers + [number for number in fields.invoice_numbers if number not in numbers])
    if one.holds and not fields.taught.get("total"):
        said = _beside_the_file(fields, one)
        return replace(fields, payable=said, payable_in_file=False, amount_unsure=said is None)
    read = own_amount(replace(one.fields, taught={}), one.text, plain=one.file is not None and plain_bills.REASON in one.file.classification_reasons)  # a total you showed is the email's own already, until it is taken back
    if fields.payable is None and read is not None:
        return replace(fields, payable=read, payable_in_file=True)
    if fields.payable is None and (said := _in_words(fields, one, files)) is not None:
        return replace(fields, payable=said, payable_in_file=False)
    return replace(fields, amount_unsure=fields.payable is None and bool(fields.amounts))


# --- Whose invoice it is ----------------------------------------------------------------------------------------

_NAME_TEXT = r"[^\n|\t]{2,90}"
# "Vendor: Tidal Towing", "Make checks payable to Vale Security LLC", "Remit to" over a name.
_PAID_TO = when_used(
    r"(?<![^\W_])(?:(?:vendor|supplier|seller)(?:[ \t]+name)?|sold[ \t]+by|bill(?:ed)?[ \t]+from|issued[ \t]+by|"
    r"remit(?:tance)?(?:[ \t]+(?:payments?|checks?|cheques?))?[ \t]+to|(?:checks?|cheques?|payments?)[ \t]+payable[ \t]+to|pay[ \t]+to)"
    r"[ \t]*(?:[:|-][ \t]*(?:\n[ \t]*)?|\n[ \t]*|(?<=payable to)[ \t]+)(" + _NAME_TEXT + ")",
    re.I,
)
_BILLED_TO = when_used(
    r"(?<![^\W_])(?:(?:bill(?:ed)?|sold|ship(?:ped)?|deliver(?:ed)?|invoiced?)[ \t]+to|customer(?:[ \t]+name)?|client|attn|attention)[ \t]*(?:[:|-][ \t]*)?(?:\n[ \t]*)?(" + _NAME_TEXT + ")",
    re.I,
)
# Who an invoice is made out to. Not "Ship to" or "Attn", which name a place or a person there: beside or under "Bill
# to" they are passed over. "Customer" and "Client" are a label only where one stands, not in "our customer portal".
_MADE_OUT_TO = when_used(
    r"(?<![^\W_])(?:bill(?:ed)?|sold|invoiced?)[ \t]+to[ \t]*(?:[:|-][ \t]*)?(?:ship(?:ped)?[ \t]+to\b[^\n]*(?=\n))?(?:\n[ \t]*)?"
    r"(?:(?:attn|attention|accounts?[ \t]+(?:payable|department|dept))\b[^\n|]*\n[ \t]*)?(" + _NAME_TEXT + ")",
    re.I,
)
_CUSTOMER_LABEL = when_used(r"(?:^|\|)[ \t]*(?:customer(?:[ \t]+name)?|client)[ \t]*(?:[:|-][ \t]*(?:\n[ \t]*)?|\n[ \t]*)(" + _NAME_TEXT + ")", re.I | re.M)
# What stands at the top of an invoice and is nobody's name.
_NO_NAME = frozenset(
    "a account accounts adjusted advice amount an and any attention bill billed billing by charges commercial confidential copy corrected credit customer date delivery "
    "department description details document draft due duplicate electronic estimate fax file final first for forma freight from full here in information invoice invoices "
    "job last memo monthly new no not note notice number of office on online only order original our overdue page paid past pay payable payment period phone please "
    "po pro proforma progress project proposal purchase quarterly quote receipt receivable records reference remittance reminder reprint revised sales scan scanned "
    "second service services statement summary tax tel terms thank the this ticket to total urgent utility vendor void welcome with work your you".split()
)
_TITLE_LINE = when_used(r"\s*(?:(?:tax|sales|commercial|service|freight|progress|final)\s+)?(?:invoice|bill)\b.{0,40}$", re.I)
# A title that stands where the name is looked for: "APPLICATION FOR PAYMENT", "FREIGHT BILL".
_PAPER_TITLE = when_used(r"\s*(?:(?:tax|sales|commercial|service|freight|progress|final|rent)\s+)?(?:invoice|bill|facture|factuur|rechnung|application\s+(?:and\s+certificate\s+)?for\s+payment)\s*", re.I)
_TITLE_AFTER = when_used(r"(?<=[a-z.])[ \t]+(?:(?:TAX|SALES)[ \t]+)?INVOICE(?:[ \t]*(?:No\.?|NO\.?|Number|#)[ \t]*:?[ \t]*(?=[A-Z-]{0,6}\d)[\w-]{1,20})?$")
_COMPANY = when_used(r"\b(?:Inc|LLC|L\.L\.C|Ltd|Limited|Corp|Corporation|Company|Co|LLP|LP|PLC|GmbH|S\.?A|B\.?V|Pty|P\.?C)\b\.?,?$", re.I)
_ADDRESS = when_used(
    r"\bP\.?\s?O\.?\s+Box\b|\b\d{1,6}\s+(?:[NSEW]\.?\s+)?[A-Z][\w.' ]{1,40}\b(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Dr|Drive|Ln|Lane|Way|Hwy|Pkwy|Suite|Ct|Court|Pl)\b|\b[A-Z]{2}\s+\d{5}\b|\(?\b\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b|@|\bwww\.",
    re.I,
)
# Words of a sentence, not of a name: "Thank you for your business".
_SENTENCE = when_used(r"\b(?:you|your|we|our|thanks?|please|is|are|was|will|must|has|have|been)\b", re.I)
# "Hi,", "Hi Tina,", "Good morning", "Dear Accounts:": how a letter opens, never a name. "Hi Tech Electric" is a name.
_HELLO = r"(?:hi|hello|hey|greetings|good\s+(?:morning|afternoon|evening|day)|morning)"
_GREETING = when_used(r"\s*(?:" + _HELLO + r"(?:\s+(?:all|there|team|everyone|both|folks))?\s*[,!:.]?|(?:" + _HELLO + r"|dear)\b[^,|:!\n]{0,40}[,:!]|dear\s+(?:sir|madam)(?:\s+or\s+(?:sir|madam))?|happy\s+(?:mon|tues|wednes|thurs|fri)day\s*[,!.])\s*", re.I)
_HOST = when_used(r"(?:@|\bwww\.|https?://)([a-z0-9-]{3,63})\.[a-z.]{2,12}", re.I)
_FROM_LINE = when_used(r"^[ \t>*]*From:[ \t*]{0,20}\"?([^<\[\n\"]{0,120}?)\"?[ \t]{0,20}[<\[(](?:mailto:)?([^\s<>\]\[()]{1,120}@[a-z0-9.-]{3,120})", re.I | re.M)


def _name(raw: str) -> str:
    """A company's or person's name in what is written where one goes; "" for an address, a number or a heading."""
    if _GREETING.fullmatch(raw):
        return ""
    text = re.sub(r"\s+(?:19|20)\d\d$", "", raw.strip())  # "Harvest Trade Show 2027"
    text = re.split(r"(?<=\bLLC)\.\s|(?<=\bInc)\.\s(?=[A-Z])|(?<=\bLtd)\.\s(?=[A-Z])|\s{3,}|,\s*(?=\d|P\.?\s?O\b|Suite\b|Attn\b)|\s+[\u2013\u2014-]\s+|\s+(?=\d{2,}\s+[A-Z])", text)[0].strip(" \t.,:;*#-")
    # "Kessler GmbH · Industriestraße 12 · 70565 Stuttgart", but "Rapid Plumbing • Heating" is one name.
    first = re.split(r"\s+[\u00b7\u2022](?:\s|$)", text)[0]
    text = first if _COMPANY.search(first) else re.split(r"\s+[\u00b7\u2022]\s+(?=[^\u00b7\u2022]*\d)", text)[0].rstrip(" \u00b7\u2022")
    words = re.findall(r"[^\W\d_][\w'\u2019&.-]*", text)
    if not 2 <= len(text) <= 60 or len(words) > 7 or not text[0].isalnum() or _ADDRESS.search(text) or _SENTENCE.search(text) or re.search(r"\d{4}|[$€£%:/]", text):
        return ""
    if not any(word[0].isupper() for word in words) or all(word.lower().strip(".") in _NO_NAME for word in words):
        return ""
    return text


def _plain(name: str) -> str:
    return _letters(_COMPANY.sub("", name.strip()))


def _letters(name: str) -> str:
    """A name's letters and figures as an address writes them: "Boréalis" is borealis."""
    low = name.lower()
    return re.sub(r"[^a-z0-9]", "", low if low.isascii() else unicodedata.normalize("NFKD", low))


def _same_name(one: str, other: str) -> bool:
    a, b = sorted((_plain(one), _plain(other)), key=len)
    return len(a) >= 3 and b.startswith(a)


def same_name(one: str, other: str) -> bool:
    return bool(one and other) and _same_name(one, other)


def goes_with(name: str, domain: str) -> bool:
    """Whether a company's name and the domain its mail comes from are one: "Summit Electrical LLC" and
    summitelectric.com. A domain that only shares a word with it doesn't count: that is how a lookalike is made."""
    from controller_inbox import fraud

    if not domain or domain in fraud.FREEMAIL:
        return False
    ending = fraud._ENDING_RE.search(domain)
    stem = _plain((domain[: ending.start()] if ending else domain).rsplit(".", 1)[-1])
    full = _letters(name)
    return len(stem) >= 4 and len(_plain(name)) >= 4 and (full.startswith(stem) or stem.startswith(_plain(name)) or _of_its_words(stem, name))


def _of_its_words(stem: str, name: str) -> bool:
    """Whether an address is the name's own words and nothing else, the first and at least one more, in their order:
    "northforklab" for "Northfork Dental Lab"."""
    words = [word for part in re.split(r"[\s/-]+", name.replace("&", " and ")) if (word := _letters(part))]
    if not words or not stem.startswith(words[0]):
        return False
    left, used = stem[len(words[0]) :], 1
    for word in words[1:]:
        if left.startswith(word):
            left, used = left[len(word) :], used + 1
    return not left and used > 1 and len(stem) >= 8


def forwarded_from(body: str, own: set[str]) -> tuple[str, str]:
    """Who sent the email that a forward or reply quotes, from outside the domains ``own``: (name, address). Empty
    when it quotes nobody from outside, or mail from two places."""
    from controller_inbox.fraud import FREEMAIL
    from controller_inbox.senders import billing_service

    found = [(name.strip(), address.lower()) for name, address in _FROM_LINE.findall(body or "")]
    outside = [(name, address) for name, address in found if address.rpartition("@")[2] not in own]
    if len({address.rpartition("@")[2] for _name, address in outside}) != 1:
        return "", ""
    # At a free mail service each address is somebody else, and a billing service writes for each name it uses.
    domain = outside[0][1].rpartition("@")[2]
    if (domain in FREEMAIL and len({address for _name, address in outside}) > 1) or (billing_service(domain) and len({name.casefold() for name, _address in outside}) > 1):
        return "", ""
    name, address = outside[0]
    return ("" if "@" in name else name), address


def _customers(text: str) -> list[str]:
    return [name for match in _BILLED_TO.finditer(text) if (name := _name(match.group(1)))]


def billed_to(text: str, domain: str) -> bool:
    """Whether an invoice is made out to the company whose mail comes from ``domain``."""
    return any(goes_with(name, domain) for name in _customers(text[:6000]))


# Words for a part of a company, or for another place on the page: no customer's name is made of these alone.
_NO_CUSTOMER = _NO_NAME | frozenset(
    "above accounting accounts address admin administration ap as department dept facilities finance hr it maintenance manager marketing office operations "
    "portal purchasing receiving same sales ship shipping support team to warehouse".split()
)


# A workbook gives "Bill to" in one cell and the name in the next: "A3: Bill to | B3: Bluebell Bakery Ltd".
_BESIDE_ITS_LABEL = when_used(r"\b((?:bill(?:ed)?|invoiced?|sold)[ \t]+to):?[ \t]*\|[ \t]*[A-Z]{1,3}\d+:[ \t]*", re.I)


def made_out_to(text: str, own: Collection[str] = ()) -> str:
    """The customer an invoice is made out to, as printed; "" when it prints none, or it is the user's own company
    (its mail domains ``own``): a firm's name on one copy and its client's on another are not two customers."""
    paper = _BESIDE_ITS_LABEL.sub(r"\1: ", text[:6000])
    for label in (_MADE_OUT_TO, _CUSTOMER_LABEL):
        for match in label.finditer(paper):
            name = _name(match.group(1))
            words = [word.lower().strip(".") for word in re.findall(r"[^\W\d_][\w.]*", name)]
            if name and not all(word in _NO_CUSTOMER for word in words) and words[0] not in ("attn", "attention", "same"):
                return "" if any(goes_with(name, domain) for domain in own) else name
    return ""


def _as_scanned(word: str) -> str:
    """A word of a name with a scan's usual slips undone: "B1uebell" is Bluebell."""
    return word.translate(str.maketrans("015", "ols")) if any(char.isalpha() for char in word) else word


def other_customer(one: str, two: str) -> bool:
    """Whether two invoices are made out to two different customers: each name has a word the other has none like.
    "Harbor St. Dental" is Harbor Street Dental, and a name that isn't printed says nothing."""
    words = [[_as_scanned(word) for word in re.findall(r"[^\W_]+", _COMPANY.sub("", name.strip()).lower())] for name in (one, two)]
    return all(any(not any(a.startswith(b) or b.startswith(a) for b in others) for a in mine) for mine, others in (words, words[::-1]))


# Whose each invoice is: Bills to pay asks it of every bill at each opening, and it goes through the whole paper.
_VENDORS = memo.LRU(8_000)


# What a workbook's reader puts round its cells, and the name of its first one: no part of a letterhead.
_SHEET_SCAFFOLD = when_used(r"Workbook with \d+ sheets?:.*|\(\d+ rows? with data\)")
# A pay application names who it is from: "FROM SUBCONTRACTOR: Acme Electric LLC, 88 Foundry Rd".
_FROM_CONTRACTOR = when_used(r"\bFROM[ \t]+(?:SUB)?CONTRACTOR[ \t]*:[ \t]*([^,|:\n]{3,60}?\b(?:LLC|Inc|Ltd|Corp|LLP)\b\.?)", re.I)


def vendor_name(text: str, own: set[str], hint: str = "") -> str:
    """``_vendor_name``, worked out once for each paper."""
    key = (hashlib.sha1(text.encode("utf-8", "replace")).digest(), frozenset(own), hint)
    return _VENDORS.get_or(key, lambda: _vendor_name(text, own, hint))


def _first_cell(line: str) -> str:
    """A letterhead as a file's reader gives it when the title or the page stands beside it: "Alder Tool Co | INVOICE",
    "Alder Tool Co | Alder Tool Co (2)". "" for any other row of a table."""
    cell, *others = [cell.strip() for cell in line.split("|")]
    if len(others) == 1 and _PAPER_TITLE.fullmatch(cell) and not _PAPER_TITLE.fullmatch(others[0]):
        cell, others = others[0], [cell]  # "TAX INVOICE | Kestrel Forwarding Ltd"
    # "FACTUUR / INVOICE" is one title in two languages.
    others = [other for other in others if not all(_PAPER_TITLE.fullmatch(part) for part in other.split(" / "))]
    return cell if all(_TITLE_LINE.fullmatch(other) or re.sub(r" \(\d\)$", "", other) == cell for other in others) else ""


def _vendor_name(text: str, own: set[str], hint: str = "") -> str:
    """The vendor's name as its invoice prints it, or "" when it can't be told: the one labelled as the vendor, or
    whom to pay, or the one at the top, when the invoice bears it out (a company's ending, its address or website, the
    name again further down, or the title "Invoice" right under it). Never the customer's, nor that of the user's
    own company (its mail domains ``own``). ``hint`` is the address the invoice was sent from, when it is known."""
    customers = _customers(text)

    def ours(name: str) -> bool:
        return any(_same_name(name, customer) for customer in customers) or any(
            len(stem) >= 3 and _plain(name).startswith(stem) for stem in (re.sub(r"[^a-z0-9]", "", domain.split(".")[0]) for domain in own)
        )

    paid = {name for match in _PAID_TO.finditer(text) if (name := _name(match.group(1))) and not ours(name)}
    named = {name for match in _FROM_CONTRACTOR.finditer(text[:4000]) if (name := _name(match.group(1))) and not ours(name)}
    if len(named) == 1:
        return named.pop()
    lines = [line.strip() for line in text[:3000].split("\n") if line.strip() and not _MARKER.match(line) and not _SHEET_SCAFFOLD.fullmatch(line.strip())]
    lines = [line.removeprefix("A1: ") for line in lines][:12]
    numbered = {_TITLE_AFTER.sub("", line) for line in lines if (title := _TITLE_AFTER.search(line)) and title.group(0)[-1].isdigit()}
    lines = [_TITLE_AFTER.sub("", line) for line in lines]  # "Brightcusp Dental Lab INVOICE", as a scan reads its top
    first = next((n for n, line in enumerate(lines[:3]) if not _TITLE_LINE.match(_first_cell(line) or line) and _name(_first_cell(line) or line)), None)
    top = _name(_first_cell(lines[first])) if first is not None else ""
    if not top and lines and hint and (small := lines[0]).islower() and len(small) <= 60 and goes_with(small, hint.rpartition("@")[2]) and _name(small.title()):
        first, top = 0, small  # a letterhead all in small letters, of the company it came from
    if top and not ours(top):
        near = lines[first + 1 : first + 4]
        hosts = {re.sub(r"[^a-z0-9]", "", host.lower()) for host in _HOST.findall(f"{text}\n{hint}")}
        shown = (
            _COMPANY.search(top)
            or lines[first] in numbered  # "Ferro Lock & Key INVOICE No. 12" heads its own invoice
            or any(_ADDRESS.search(line) and not _BILLED_TO.match(line) for line in near)
            or any(_same_name(host, top) or _same_name(top, host) for host in hosts)
            or text.lower().count(top.lower()) > 1
            or any(_TITLE_LINE.match(line.split("|")[0]) for line in near)
        )
        if shown:
            # Paid to someone else (a parent company, a factor): which of the two is the vendor can't be told.
            return top if all(_same_name(top, name) or _same_name(name, top) for name in paid) else ""
    return paid.pop() if len(paid) == 1 else ""
