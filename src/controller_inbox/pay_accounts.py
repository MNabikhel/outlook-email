"""The bank account a sender is paid to, as its mail gives it, and whether an email gives another one than before.

Only the last four digits of an account number are kept anywhere (``extract.redact_financial_secrets``), and that is
all this reads. A number after "account" is as often the customer's own with the vendor, so an ending counts only where
bank words stand beside it: a routing number, "ACH", "wire", "bank".
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING

from controller_inbox import company

if TYPE_CHECKING:
    from controller_inbox.models import EmailRecord
    from controller_inbox.store import Store

# "account ****4417", "IBAN ****4417", "Acct. no. xxxx4417", "account ending in 4417": all as stored.
_ENDING = re.compile(
    r"\b(?:(?P<iban>iban)|account|acct|a/c)\b[^\n\d*]{0,30}?(?:[*xX•]{2,12}[ -]?|\bending(?:[ ]+(?:in|with))?[ ]*[:#*]*[ ]*)(?P<last4>\d{4})(?!\d)",
    re.IGNORECASE,
)
_ROUTING = re.compile(r"\b(?:routing|aba|sort\s+code|swift|bic|iban)\b", re.IGNORECASE)
_BANK = re.compile(
    r"\b(?:routing|aba|sort\s+code|swift|bic|iban|ach|eft|wir(?:e|es|ing)|bank(?:ing)?|beneficiary|remit(?:tance)?|electronic\s+(?:payments?|transfers?))\b",
    re.IGNORECASE,
)
# Another account than the sender's: the customer's own with the vendor, the one money came from, or one of the books.
_THEIRS = re.compile(
    r"\b(?:your|customer|client|member|policy|tenant|subscriber|utility|service|loan|from|debit(?:ed)?|payer(?:'s)?|our\s+customer|g/?l|ledger|expense|cod(?:e|ed|ing)(?:\s+(?:it|this))?\s+to)"
    r"(?:\s+(?!bank\b)[\w&'.-]+){0,2}\s*$",
    re.IGNORECASE,
)
# Money that moved already is a bank's or a customer's news, no request to pay an account.
_MOVED = re.compile(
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
