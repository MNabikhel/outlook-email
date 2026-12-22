"""The bank account a sender is paid to, as its mail gives it, and whether an email gives another one than before.

Only the last four digits of an account number are kept anywhere (``extract.redact_financial_secrets``), and that is
all this reads. A number after "account" is as often the customer's own with the vendor, so an ending counts only where
bank words stand beside it: a routing number, "ACH", "wire", "bank".
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from controller_inbox import company, memo
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    from controller_inbox.config import Settings
    from controller_inbox.models import EmailRecord
    from controller_inbox.store import Store

# "account ****4417", "IBAN ****4417", "Acct. no. xxxx4417", "account ending in 4417": all as stored.
_ENDING = when_used(
    r"\b(?:(?P<iban>iban)|account|acct|a/c)\b[^\n\d*]{0,30}?(?:[*xX•]{2,12}[ -]?|\bending(?:[ ]+(?:in|with))?[ ]*[:#*]*[ ]*)(?P<last4>\d{4})(?!\d)",
    re.IGNORECASE,
)
_ROUTING = when_used(r"\b(?:routing|aba|sort\s+code|swift|bic|iban)\b", re.IGNORECASE)
_BANK = when_used(
    r"\b(?:routing|aba|sort\s+code|swift|bic|iban|ach|eft|wir(?:e|es|ing)|bank(?:ing)?|beneficiary|remit(?:tance)?|electronic\s+(?:payments?|transfers?))\b",
    re.IGNORECASE,
)
# Another account than the sender's: the customer's own with the vendor, the one money came from, or one of the books.
_THEIRS = when_used(
    r"\b(?:your|customer|client|member|policy|tenant|subscriber|utility|service|loan|from|debit(?:ed)?|payer(?:'s)?|our\s+customer|g/?l|ledger|expense|cod(?:e|ed|ing)(?:\s+(?:it|this))?\s+to)"
    r"(?:\s+(?!bank\b)[\w&'.-]+){0,2}\s*$",
    re.IGNORECASE,
)
# Money that moved already is a bank's or a customer's news, no request to pay an account.
_MOVED = when_used(
    r"\b(?:(?:was|were|has\s+been|have\s+been|is\s+being)\s+(?:sent|debited|credited|deposited|withdrawn|transferred|posted|paid|initiated|processed|received)|"
    r"we\s+(?:have\s+)?(?:sent|paid|deposited|transferred)|withdrawal|deposited\s+(?:in)?to|transfer(?:red)?\s+from|(?:payment|remittance)\s+advice)\b",
    re.IGNORECASE,
)
_NEAR = 160  # characters


def endings(text: str) -> list[str]:
    """The last four digits of each account the text gives to be paid to, in its order: those beside a routing number
    when any are, else those beside other bank words."""
    text = text or ""
    beside: dict[str, bool] = {}
    for match in _ENDING.finditer(text):
        start, end = match.span()
        if _THEIRS.search(text, max(0, start - 60), start):
            continue
        # Two lines above it and one below: "Bank: ...", "Routing: ...", "Account: ...".
        low = start
        for _ in range(3):
            line = text.rfind("\n", max(0, start - _NEAR), low)
            low = line if line >= 0 else max(0, start - _NEAR)
        high = text.find("\n", end)
        high = text.find("\n", high + 1) if high >= 0 else -1
        around = text[low : min(end + _NEAR, high if high >= 0 else len(text))]
        if _MOVED.search(around):
            continue
        if match["iban"] or _ROUTING.search(around):
            beside[match["last4"]] = True
        elif _BANK.search(around):
            beside.setdefault(match["last4"], False)
    sure = [last4 for last4, routed in beside.items() if routed]
    return sure or list(beside)


def given(email: EmailRecord, own: str, *, leave_out: Iterable[str] = ()) -> list[list[str]]:
    """The account endings an email gives: a list for each of its files that gives any, else one for ``own``, what its
    sender wrote. ``leave_out``: files that aren't the sender's own (a held email's)."""
    from controller_inbox.fraud import ATTACHED_MAIL
    from controller_inbox.models import DocumentType

    not_asking = {DocumentType.BANK_STATEMENT, DocumentType.BANK_RECONCILIATION, DocumentType.REMITTANCE_ADVICE, DocumentType.PAYROLL,
                  DocumentType.EXPENSE_REPORT, DocumentType.TAX_DOCUMENT, DocumentType.WORKPAPER, DocumentType.SPREADSHEET}
    left_out = set(leave_out)
    found = []
    for att in email.attachments:
        if att.id in left_out or att.document_type in not_asking or (att.extracted_text or "").startswith(ATTACHED_MAIL):
            continue
        if got := endings(att.extracted_text):
            found.append(got)
    return found or [got for got in [endings(own)] if got]


def changed(store: Store, email: EmailRecord, *, ours: Collection[str] = (), leave_out: Iterable[str] = (), own: str | None = None) -> str:
    """Why an email's account isn't the one its sender's earlier mail gave ("Asks for payment to an account ending 7788.
    The last 3 from this sender gave 4417."), or "" when it is, or when that can't be told.

    Its earlier mail is that from its address, or from its domain where that isn't a public mail provider, that wasn't
    held or cautioned, or that the user marked Not fraud. At least the last two emails or files that gave an account gave
    the same one. An email that gives a known account among others says nothing new. ``ours``: the user's own company's
    domains (company.py)."""
    from controller_inbox.classify import own_words
    from controller_inbox.fraud import FREEMAIL, domain_of

    own = own_words(email.body_text or "") if own is None else own
    now = {last4 for one in given(email, own, leave_out=leave_out) for last4 in one}
    sender = (email.sender_email or "").strip().lower()
    domain = domain_of(sender)
    # A colleague passes on many vendors' accounts. One who only may be a colleague is checked as a vendor is.
    if not now or not sender or company.colleague(email, ours):
        return ""
    ids = store.account_mail_before(email.received_at or "", exclude=email.id, **({"sender": sender} if domain in FREEMAIL or not domain else {"domain": domain}))
    known: set[str] = set()
    before: list[list[str]] = []  # the latest first
    earlier = store.get_emails(ids)
    for email_id in ids:
        other = earlier.get(email_id)
        if other is None or not _same_payee(email, other):
            continue
        if "fraud_cleared" not in other.flags and {"fraud_risk", "payment_caution", "do_not_process"} & set(other.flags):
            continue
        before += given(other, own_words(other.body_text or ""))
        # Every account it names, whatever for: the customer's own number with the vendor is no new account either.
        for text in [other.body_text, *(att.extracted_text for att in other.attachments)]:
            known |= {match["last4"] for match in _ENDING.finditer(text or "")}
    if not before or (now | set(endings(own))) & (known | {last4 for one in before for last4 in one}):
        return ""
    count, usual = 0, ""
    for last4 in before[0]:
        same = next((n for n, one in enumerate(before) if last4 not in one), len(before))
        count, usual = max((count, usual), (same, last4))
    if count < 2:
        return ""
    return f"Asks for payment to an account ending {' or '.join(sorted(now))}. The last {count} from this sender gave {usual}."


# A long number beside a word about sending money is an account too, though nobody wrote "account" before it ("switch
# the remit-to to 1212009944"). Not an amount, a date, a phone number, or an invoice's own number.
_LONG = when_used(r"(?<![\w.,$€£/#*-])\d{8,17}(?![\w/-]|[.,]\d)")
_SENDING = when_used(r"\b(?:pay(?:ment|ing)?|wir(?:e|es|ing)|money|funds|bank(?:ing)?|acct|accounts?|remit(?:tance|-to)?|routing|deposit|ach|switch(?:ed)?)\b", re.IGNORECASE)
_NOT_AN_ACCOUNT = when_used(
    r"\b(?:invoices?|inv|bill|p\.?o\.?|orders?|job|ticket|tracking|check|cheque|ref(?:erence)?|confirmation|case|tel|phone|call|cell|mobile|fax|text|office|desk|direct\s+(?:line|dial)|routing|aba)"
    r"(?:\s+(?:number|no\.?|at|on|me))*\s*[:#.]?\s*$", re.IGNORECASE)
_ROUTED = when_used(r"\brouting\s+\*{4}(\d{4})\b", re.IGNORECASE)


def named(text: str) -> dict[str, str]:
    """The accounts a text names, by their last four digits: with the whole number where it was written out without the
    word that hides it (``extract.redact_financial_secrets``), else ""."""
    text = text or ""
    found = {match["last4"]: "" for match in _ENDING.finditer(text) if not _THEIRS.search(text, max(0, match.start() - 60), match.start())}
    for match in _LONG.finditer(text):
        start, end = match.span()
        if _SENDING.search(text, max(0, start - _NEAR), min(len(text), end + 60)) and not _NOT_AN_ACCOUNT.search(_without_list(text[max(0, start - _MOST_IN_LIST) : start], end - start)[-40:]):
            found.setdefault(match.group(0)[-4:], match.group(0))
    return found


def _without_list(before: str, digits: int) -> str:
    """What comes before a number, without the numbers of the same length listed just before it ("invoices 5512340001 and
    5512346640"): what the first is called, they all are."""
    while (earlier := _EARLIER_IN_LIST.search(before[-40:])) and len(earlier[1]) == digits:
        before = before[: len(before) - len(earlier.group(0))]
    return before


def held_says(store: Store, row) -> str:
    """What a held email (``Store.held_mail``) says itself, with its files, for the accounts it names."""
    from controller_inbox.classify import own_words
    from controller_inbox.fraud import ATTACHED_MAIL

    email = None if row["gone"] else store.get_email(row["id"])
    files = [att.extracted_text or "" for att in email.attachments] if email is not None else []
    return "\n\n".join([own_words(row["body_text"] or ""), *(text for text in files if not text.startswith(ATTACHED_MAIL))])


def of_held(store: Store, email: EmailRecord, own: str, *, colleague: bool) -> str:
    """Why an account that ``own`` (what the email's sender wrote) names is one of a held email's: "Account ending 7788, as
    in “Updated bank details” from Harbor Steel, which is held."; "" when none is. The held email came first, and no
    ordinary mail named the account before it did. Four digits can be the same by chance: from someone who is no colleague
    and not at the held email's company, the routing number or the whole number has to be the same too."""
    from controller_inbox.fraud import FREEMAIL, domain_of

    mine = named(own)
    if not mine:
        return ""
    routed = set(_ROUTED.findall(own))
    domain = domain_of(email.sender_email)
    for row in sorted(store.held_mail(), key=lambda row: row["received_at"] or "", reverse=True):
        came = min(row["received_at"] or "", row["created_at"] or "") or row["received_at"] or ""
        if row["id"] == email.id or came > (email.received_at or came):
            continue
        said = held_says(store, row)
        theirs = named(said)
        same_place = domain == domain_of(row["sender_email"]) and domain not in FREEMAIL
        for last4, whole in mine.items():
            if last4 not in theirs or (whole and theirs[last4] and whole != theirs[last4]):
                continue
            if not (colleague or same_place or routed & set(_ROUTED.findall(said)) or (whole and whole == theirs[last4])):
                continue
            if not store.account_was_known(last4, came, exclude=email.id):
                return f"Account ending {last4}, as in “{row['subject']}” from {row['sender_name'] or row['sender_email']}, which is held."
    return ""


# --- What the local model is shown ------------------------------------------------------------------------------------

# A number as long as an account's, whole or in groups ("5580 216 640", "5580.216.640"), or an IBAN; not part of a word, a
# code or an amount. After a comma, seven digits or more are no part of an amount ("061000104,5580216640").
_TYPED = when_used(
    r"(?<![A-Za-z0-9$\u20ac\u00a3+])(?<![$\u20ac\u00a3] )(?<!\d\.)(?:(?P<iban>[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,3})?)|\d{7,17}|(?<!\d,)(?:\d{2,6}(?:[ \u00a0\u2010-\u2014-]\d{2,6}){1,7}|\d{2,6}(?:\.\d{2,6}){2,7}))(?![A-Za-z0-9]|\.\d|,\d(?!\d{6})|-(?!\d{9}(?![\d-]))\d)"
)
_CODE_BEFORE = when_used(r"(?:\b(?!(?:ACH|ACCT|BANK|WIRE|ABA|RTN)\b)[A-Z]{1,5}|\w*\d\w*)[-_/]$")  # "INV-5512346640"; not "routing 061000104/5580216640"
_ROUTING_BEFORE = when_used(r"(?<!\d)\d{9}[/-]$")
# "12-22-2026", "2026.12.22", "1.556.640": a day, or an amount as written abroad.
_DAY_OR_AMOUNT = when_used(r"(?:\d{1,2}([-. ])\d{1,2}\1(?:19|20)\d\d|(?:19|20)\d\d([-. ])\d{1,2}\2\d{1,2}|\d{1,3}(?:\.\d{3})+)$")
# What a number is when it is no account. "invoice_numbers: 5512346640" is how CloseDesk itself writes it.
_LABEL = when_used(
    r"(?:\b(?:invoices?|inv|bill|p\.?o\.?|purchase\s+orders?|orders?|job|ticket|tracking|ref(?:erences?)?|confirmation|case|permit|policy|g/?l|ledger|tel|phone|mobile|cell|fax)(?:[\s_-]*(?:numbers?|nos?|id|is|at|on)\b)*"
    r"|\b(?:check|cheque)[\s_-]*(?:#|numbers?\b|no\b)"
    r"|\b(?:call|text|phone|reach)\s+(?:(?:me|us|him|her|them|\w+)\s+)?(?:at|on)"
    r"|(?:^|[\n|,;]\s*|\s)[tcmpofwd][:.])[\s:#.=\"'\[(-]*$",
    re.IGNORECASE,
)
_EARLIER_IN_LIST = when_used(r"(\d{7,17})(?:\s*[,;&]\s*(?:and\s+)?|\s+and\s+)$")
_ABROAD = when_used(r"\+\d[\d\s()-]{0,14}$")
_PHONE_GROUPS = {(3, 3, 4), (3, 4), (5, 4)}  # and a ZIP+4
_MOST_IN_LIST = 400  # characters
_STORES = memo.LRU(4)
_NAMED = memo.LRU(1024)
_ORDINARY = memo.LRU(2048)


def _all_named(text: str) -> dict[str, str]:
    """``named``, with every other account the text has: "your account ****6640" too."""
    return {**{match["last4"]: "" for match in _ENDING.finditer(text)}, **named(text)}


class _Known:
    """The accounts of the held emails by their last four digits: the whole numbers, where one was typed out; whether
    one is known by those four alone; and when the first email that names it came."""

    def __init__(self, store: Store):
        self.store = store
        self.whole: dict[str, set[str]] = {}
        self.masked: set[str] = set()
        self.came: dict[str, str] = {}
        self.marker = ""
        for row in store.held_mail():
            came = min(row["received_at"] or "", row["created_at"] or "") or row["received_at"] or ""
            says = "\n\n".join([row["subject"] or "", row["body_text"] or "", held_says(store, row)])
            for last4, whole in _NAMED.get_or(says, lambda: _all_named(says)).items():
                if whole:
                    self.whole.setdefault(last4, set()).add(whole)
                else:
                    self.masked.add(last4)
                self.came[last4] = min(self.came.get(last4, came), came)

    def ordinary(self, written: str, digits: str, *, sure: bool) -> bool:
        """Whether ordinary mail gave this number before the held email did, or has it as an invoice's."""
        came = self.came[digits[-4:]]
        self.marker = self.marker or self.store.invoices_marker()
        key = (str(self.store.path), self.marker, written, came, sure)
        return _ORDINARY.get_or(key, lambda: self.store.number_was_known({written, digits}, came, invoices=not sure))


def without_held(settings: Settings, text: str) -> str:
    """The text as the local model may see it: an account number known from a held email is cut to its last four digits,
    also where whoever typed it again left out the word "account" ("Corinth, 5580216640")."""
    return texts_without_held(settings, [text])[0]


def texts_without_held(settings: Settings, texts: list[str]) -> list[str]:
    """``without_held`` for each text; the held mail is looked at once, and only when a text has a long number."""
    typed = [bool(text and _TYPED.search(text)) for text in texts]
    known = _known(settings) if any(typed) else None
    return [_without(text, known) if one else text for text, one in zip(texts, typed)]


def messages_without_held(settings: Settings, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``without_held`` for each message of a prompt, the text beside a picture too. ``messages`` stay as they were."""
    parts = [part for message in messages for part in (message["content"] if isinstance(message.get("content"), list) else [message])]
    keys = ["content" if "content" in part else "text" for part in parts]
    said = [part.get(key) if isinstance(part.get(key), str) else "" for part, key in zip(parts, keys)]
    cleaned = iter([{**part, key: new} if new != old else part for part, key, old, new in zip(parts, keys, said, texts_without_held(settings, said))])
    return [{**message, "content": [next(cleaned) for _part in message["content"]]} if isinstance(message.get("content"), list) else next(cleaned) for message in messages]


def _known(settings: Settings) -> _Known | None:
    from controller_inbox.store import Store

    path = Path(settings.db_path)
    return _Known(_STORES.get_or(path, lambda: Store(path))) if path.exists() else None


def _without(text: str, known: _Known | None) -> str:
    if known is None or not known.came:
        return text

    def cut(match: re.Match[str]) -> str:
        said = match.group(0)
        if match["iban"]:
            last4 = re.sub(r"\D", "", said)[-4:]
            return f"IBAN ****{last4}" if len(re.sub(r"\s", "", said)) >= 15 and last4 in known.came else said
        groups = list(re.finditer(r"\d+", said))
        for size in range(len(groups), 0, -1):
            for first in range(len(groups) - size + 1):
                start, end = groups[first].start(), groups[first + size - 1].end()
                if _is_held(text, match.start() + start, match.start() + end, [len(one.group(0)) for one in groups[first : first + size]], known, alone=size == len(groups)):
                    return f"{said[:start]}****{re.sub(r'[^0-9]', '', said[start:end])[-4:]}{said[end:]}"
        return said

    return _TYPED.sub(cut, text)


def _is_held(text: str, start: int, end: int, groups: list[int], known: _Known, *, alone: bool) -> bool:
    written = text[start:end]
    digits = re.sub(r"\D", "", written)
    last4 = digits[-4:]
    if last4 not in known.came or not 7 <= len(digits) <= 17 or _DAY_OR_AMOUNT.match(written):
        return False
    if digits in known.whole.get(last4, ()):
        return not known.ordinary(written, digits, sure=True)
    if last4 not in known.masked:
        return False
    # Only the last four digits are known, and another number can end the same.
    before = text[max(0, start - _MOST_IN_LIST) : start]
    if _CODE_BEFORE.search(before[-40:]) and not _ROUTING_BEFORE.search(before[-12:]):
        return False
    if len(groups) > 1:
        if tuple(groups[-3:]) in _PHONE_GROUPS or tuple(groups) in _PHONE_GROUPS:
            return False
        # "5580 216 640" is one number; "12 450 6640" is as likely a row of figures, unless it speaks of paying.
        if not (alone and groups[-1] < 4) and not _SENDING.search(text, max(0, start - _NEAR), end + 60):
            return False
    if groups == [3, 4] or _ABROAD.search(before[-20:]) or re.match(r"(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:[0-2]\d|3[01])$", digits):
        return False
    return not _LABEL.search(_without_list(before, len(digits))[-60:]) and not known.ordinary(written, digits, sure=False)


def _same_payee(email: EmailRecord, other: EmailRecord) -> bool:
    """Whether both are from the same company. A service sends many companies' invoices from one address (QuickBooks,
    Bill.com): there the Reply-To, or the name shown, says whose it is."""
    from controller_inbox.classify import AUTOMATED_SENDERS
    from controller_inbox.fraud import domain_of
    from controller_inbox.senders import billing_service

    def answers(one: EmailRecord) -> str:
        reply_to = (one.reply_to or "").strip().lower()
        return reply_to if reply_to and domain_of(reply_to) != domain_of(one.sender_email) else ""

    if answers(email) or answers(other):
        return answers(email) == answers(other)
    if billing_service(domain_of(email.sender_email)) or any(needle in (email.sender_email or "").lower() for needle in AUTOMATED_SENDERS):
        return (email.sender_name or "").strip().lower() == (other.sender_name or "").strip().lower()
    return True
