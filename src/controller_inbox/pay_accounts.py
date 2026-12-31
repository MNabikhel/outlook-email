"""The bank account a sender is paid to, as its mail gives it, and whether an email gives another one than before.

Only the last four digits of an account number are kept anywhere (``extract.redact_financial_secrets``), and that is
all this reads. A number after "account" is as often the customer's own with the vendor, so an ending counts only where
bank words stand beside it: a routing number, "ACH", "wire", "bank".
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from controller_inbox import company, memo, trouble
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
# "Please email remittance advice to ...", on a form that asks for the money.
_SEND_ADVICE = when_used(r"\b(?:e-?mail|send|fax|forward)\s+(?:(?:us|a|an|the|all|any|your|copies\s+of)\s+){0,3}(?:payment|remittance)\s+advices?\b", re.IGNORECASE)
_NEAR = 160  # characters


def _tells_of_payment(text: str) -> bool:
    return bool(_MOVED.search(_SEND_ADVICE.sub(" ", text)))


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
        if _tells_of_payment(around):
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

    not_asking = {DocumentType.BANK_STATEMENT, DocumentType.BANK_RECONCILIATION, DocumentType.PAYROLL,
                  DocumentType.EXPENSE_REPORT, DocumentType.TAX_DOCUMENT, DocumentType.WORKPAPER, DocumentType.SPREADSHEET}
    left_out = set(leave_out)
    found = []
    for att in email.attachments:
        if att.id in left_out or att.document_type in not_asking or (att.extracted_text or "").startswith(ATTACHED_MAIL):
            continue
        # A "new remittance form" is filed as a remittance advice. An advice tells of money paid; a form asks for it.
        if att.document_type == DocumentType.REMITTANCE_ADVICE and _tells_of_payment(att.extracted_text or ""):
            continue
        if got := endings(att.extracted_text):
            found.append(got)
    return found or [got for got in [endings(own)] if got]


def _bill_numbers(email: EmailRecord) -> set[str]:
    """The invoice numbers its files give, as compared."""
    return {number.upper() for att in email.attachments for number in att.extracted_fields.invoice_numbers}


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
    unchecked: list[list[str]] = []  # those of them you didn't have to mark Not fraud
    reissued: tuple[str, str] | None = None
    earlier, came = store.get_emails(ids), store.other_readings(ids)
    for email_id in ids:
        other = earlier.get(email_id)
        if other is not None and email_id in came:
            other = came[email_id].of(other)  # an account that only one way of reading it gives is not known yet
        if other is None or not _same_payee(email, other):
            continue
        if "fraud_cleared" not in other.flags and {"fraud_risk", "payment_caution", "do_not_process"} & set(other.flags):
            continue
        theirs = given(other, own_words(other.body_text or ""))
        before += theirs
        unchecked += theirs if "fraud_cleared" not in other.flags else []
        # The same invoice again, to be paid somewhere else: one earlier copy is enough.
        again = _bill_numbers(email) & _bill_numbers(other)
        had = {last4 for one in theirs for last4 in one}
        if again and had and not now & had and not now & known:
            reissued = reissued or (min(again), " or ".join(sorted(had)))
        # Every account it names, whatever for: the customer's own number with the vendor is no new account either.
        for text in [other.body_text, *(att.extracted_text for att in other.attachments)]:
            known |= {match["last4"] for match in _ENDING.finditer(text or "")}
    if not before or (now | set(endings(own))) & (known | {last4 for one in before for last4 in one}):
        return ""
    if reissued:
        return f"Invoice {reissued[0]} came before with an account ending {reissued[1]}. This copy asks for one ending {' or '.join(sorted(now))}."
    count, usual, apart = 0, "", ""
    # An account you checked by phone and marked Not fraud is known from then on, but it doesn't undo the usual one:
    # a third account after it is still a change.
    for row in (before, unchecked):
        for last4 in row[0] if row else ():
            same = next((n for n, one in enumerate(row) if last4 not in one), len(row))
            if (same, last4) > (count, usual):
                count, usual = same, last4
                apart = "Apart from mail you marked Not fraud, the" if row is unchecked and len(unchecked) < len(before) else "The"
    if count < 2:
        return ""
    misread = any(sum(a != b for a, b in zip(one, usual)) == 1 for one in now)
    hint = " Only one digit differs, as a file read wrongly would: open it and look." if misread else ""
    return f"Asks for payment to an account ending {' or '.join(sorted(now))}. {apart} last {count} from this sender gave {usual}.{hint}"


# A long number beside a word about sending money is an account too, though nobody wrote "account" before it ("switch
# the remit-to to 1212009944"). Not an amount, a date, a phone number, or an invoice's own number.
_LONG = when_used(r"(?<![\w.,$€£/#*-])\d{8,17}(?![\w/-]|[.,]\d)")
_SENDING = when_used(r"\b(?:pay(?:ment|ing)?|wir(?:e|es|ing)|money|funds|bank(?:ing)?|acct|accounts?|remit(?:tance|-to)?|routing|deposit|ach|switch(?:ed)?)\b", re.IGNORECASE)
_NOT_AN_ACCOUNT = when_used(
    r"\b(?:invoices?|inv|bill|p\.?o\.?|orders?|job|ticket|tracking|permit|parcel|check|cheque|ref(?:erence)?|confirmation|case|tel|phone|call|cell|mobile|fax|text|office|desk|direct\s+(?:line|dial)|routing|aba)"
    r"(?:\s+(?:number|no\.?|at|on|me))*\s*[:#.]?\s*$", re.IGNORECASE)
_ROUTED = when_used(r"\brouting\s+\*{4}(\d{4})\b", re.IGNORECASE)


def named(text: str) -> dict[str, str]:
    """The accounts a text names, by their last four digits: with the whole number where it was written out without the
    word that hides it (``extract.redact_financial_secrets``), else ""."""
    found: dict[str, str] = {}
    for _match, last4, whole in _places(text or ""):
        found.setdefault(last4, whole)
    return found


def _places(text: str, *, sending: bool = True) -> Iterator[tuple[re.Match[str], str, str]]:
    """Where ``named`` finds each: the last four digits, and the whole number or "". ``sending``: only a long number
    beside a word about sending money."""
    for match in _ENDING.finditer(text):
        if not _THEIRS.search(text, max(0, match.start() - 60), match.start()):
            yield match, match["last4"], ""
    for match in _LONG.finditer(text):
        start, end = match.span()
        if (not sending or _SENDING.search(text, max(0, start - _NEAR), min(len(text), end + 60))) and not _NOT_AN_ACCOUNT.search(_without_list(text[max(0, start - _MOST_IN_LIST) : start], end - start)[-40:]):
            yield match, match.group(0)[-4:], match.group(0)


# What says that the account beside it isn't the usual one, or is where somebody's money is to go from now on.
_ANOTHER = when_used(
    r"\b(?:new|different|another|other|alternat(?:e|ive)|second(?:ary)?|personal|correct(?:ed)?|right|holding)\s+(?:[\w-]+\s+){0,2}?(?:accounts?|acct|bank(?:ing)?|details)\b"
    r"|\b(?:accounts?|acct|bank)\b[^.\n]{0,40}?\b(?:wrong|incorrect|closed|(?:has|have|is)\s+(?:now\s+)?(?:moved|with|at))\b"
    r"|\bclosed\s+(?:our|my|the)\s+(?:[\w-]+\s+){0,2}?(?:accounts?|acct)\b|\bno\s+longer\s+(?:us(?:e|ing)|with|bank\w*|at)\b"
    r"|\bprepaid\s+card\b|\bresend\b|\binstead\b(?!\s+of\s+(?:(?:by|a|paper)\s+){0,2}(?:checks?|cheques?|cards?|cash)\b)|\bfollowing\s+(?:bank\s+)?account\s*,?\s+not\b"
    r"|\b(?:disregard|ignore|do\s+not\s+use|don't\s+use)\s+(?:the|our|any|all|that)\s+(?:[\w-]+\s+){0,2}?(?:accounts?|acct|bank(?:ing)?|details)\b"
    r"|\b(?:chang|switch|mov|updat)(?:e|ed|ing)\s+(?:[\w-]+\s+){0,3}?(?:banks?|accounts?|deposits?|dd|payroll)\b",
    re.IGNORECASE,
)
_PAY = r"\b(?:pay|paid|send|sent|wire|transfer|remit|deposit|switch|direct|resend|refund|return)\b"
_ASKS_TO_PAY = when_used(_PAY + r"|\b(?:pay(?:roll|check|day)|wages|salary|put|update|change|use|key|set|release|process|issue)\b", re.IGNORECASE)
# "Pay the bill to their new account today, 55512345": no bank words, and still where the money goes.
_PAY_INTO = when_used(_PAY + r"[^.\n]{0,100}?(?<!\d{7} )\b(?:to|into)\s+(?:(?:[\w'-]+\s+){0,4}?(?:account|acct|bank)\b[^.\n]{0,40})?$", re.IGNORECASE)
# "55512345 is Harlan's new acct, pay them there".
_IS_NEW = when_used(r"^\s+is\s+(?:[\w'’]+\s+){1,4}?new\s+(?:bank\s+)?(?:account|acct)\b[^.\n]{0,40}?" + _PAY, re.IGNORECASE)
# "Did the transfer to 0044120112 go out?" and "We opened the new payroll account" ask for no payment.
_ASKS_WHETHER = when_used(r"^\W*(?:did|has|was|were)\s+(?:the|that|this|my|our|your)\b", re.IGNORECASE)
_OPENED = when_used(r"\bwe(?:'ve|\s+have)?\s+(?:just\s+|also\s+)?opened\b", re.IGNORECASE)
_NINE = when_used(r"(?<!\d)\d{9}(?!\d)")
_BOOKS = when_used(r"\b(?:g/?l|ledger|cod(?:e|ed|ing)|post(?:ed|ing)?|book(?:ed)?|expensed|expense\s+(?:it|this|them|to|accounts?)|charged?|reclass\w*|journal|accru\w*|cost\s+code)\b", re.IGNORECASE)


def _routing_number(digits: str) -> bool:
    """Nine digits that begin and add up as a US bank's routing number does."""
    return len(digits) == 9 and digits != "0" * 9 and (digits[:2] <= "12" or "21" <= digits[:2] <= "32" or "61" <= digits[:2] <= "72" or digits[:2] == "80") and sum(int(one) * weight for one, weight in zip(digits, (3, 7, 1) * 3)) % 10 == 0


def _heard(store: Store, address: str, email: EmailRecord) -> str:
    """What an address, or its company, sent before this email: "account" when it gave one, "bills" when it sent two or
    more and never did, else ""."""
    from controller_inbox.fraud import FREEMAIL, domain_of

    if not address:
        return ""
    domain = domain_of(address)
    who = {"sender": address} if domain in FREEMAIL or not domain else {"domain": domain}
    before = email.received_at or ""
    if store.account_mail_before(before, exclude=email.id, **who, limit=1):
        return "account"
    return "bills" if store.bills_before(before, **who) >= 2 else ""


# A bare number given as another account to pay, with no word of a bank: "kindly note the new account for your payment:
# 4410029981". The number has to follow those words, in a sentence about paying. Not the reader's own number with the
# sender ("your new account number is"), and not "payable to", which every biller says beside a customer's number.
_PAYING = when_used(r"\b(?:pay(?:ments?(?!\s+terms)|able)?|send|wire|transfer|remit\w{0,6})\b", re.IGNORECASE)
_GIVEN_AS_NEW = when_used(
    r"(?:\b(?:new|different|another)\s+(?:bank\s+)?(?:account|acct)|\b(?:the|our|an)\s+updated\s+(?:bank\s+)?(?:account|acct)|"
    r"\binstead,?\s+(?:to\s+)?(?:bank\s+)?(?:account|acct))"
    r"(?:\s+(?:number|no\.?|is|for\s+(?:[\w'-]{1,20}\s+){0,2}?(?:this\s+)?payments?)){0,3}\s*[:#-]?\s*$",
    re.IGNORECASE,
)
# The number itself, shown whole or hidden but for its last digits.
_THE_NUMBER = when_used(r"(?:[*xX•]{2,12}[\s-]?)?\d{2,17}$")
_YOURS = when_used(r"\byour\s+(?:[\w'-]+\s+){0,3}?(?:account|acct)\b", re.IGNORECASE)
# A thank-you, a payment that is missing, one not to send, or a number only to be quoted asks for nothing to be paid there.
_NO_ASK = when_used(r"\b(?:thank(?:s|\s+you)\s+(?:(?:very|so)\s+much\s+)?for|received|find\s+your|not\s+due|do\s+not|don'?t|quot(?:e|ing)|reference|billed|payments\s+continue|portal|(?:sign|log)(?:ged)?\s+in)\b", re.IGNORECASE)


def _to_pay_elsewhere(upto: str, sentence: str) -> bool:
    """``upto``: the sentence as far as the end of the number; ``sentence``: all of it."""
    before = _THE_NUMBER.sub("", upto[-120:])
    return bool(_GIVEN_AS_NEW.search(before) and _PAYING.search(sentence) and not _YOURS.search(sentence) and not _NO_ASK.search(sentence))


_UNSEEN = "Gives an account ending {} to pay, which no earlier email has."


def unseen(store: Store, email: EmailRecord, own: str, everything: str, *, colleague: bool, ours: Collection[str] = (), leave_out: Iterable[str] = ()) -> str:
    """"Gives an account ending 2345 to pay, which no earlier email has.", or "". The account is one that no ordinary mail
    named before this email, and the email says it isn't the usual one, or a colleague asks to pay it or passes on a
    known vendor's bill with it, or a vendor whose earlier bills had none gives one, here or in a file. No list of
    wordings: a bill's own bank details, with nothing said of another account, stay quiet. ``own``: what the sender
    wrote; ``everything``: the thread below it too, where a colleague's "please key it in" has the vendor's letter."""
    from controller_inbox.fraud import domain_of
    from controller_inbox.invoices import forwarded_from

    heard = lru_cache(maxsize=1)(lambda: _heard(store, email.sender_email, email))

    def first() -> bool:
        return heard() == "bills"

    def known(last4: str, whole: str = "") -> bool:
        came = email.received_at or ""
        return store.account_was_known(last4, came, exclude=email.id) or bool(whole and store.number_was_known({whole}, came))

    @lru_cache(maxsize=1)
    def passed_on() -> bool:
        vendor = forwarded_from(email.body_text or "", {*ours, domain_of(email.sender_email)})[1] if colleague else ""
        return bool(_heard(store, vendor, email)) and not any(known(last4) for last4 in endings(everything))

    for text, asked in ((own, colleague), (everything, False)):
        read = set()
        for match, last4, whole in _places(text, sending=False):
            start, end = match.span()
            if (last4, whole) in read or len(read) > 50:
                continue
            before, after = text[max(0, start - 240) : start], text[end : end + 80]
            sentence = re.split(r"[.!?]\s|\n[ \t]*\n", before)[-1]
            # "Ally 124003116, 1103384421": a routing number beside it that nobody called one.
            # Not a PO or a permit number that happens to add up as one.
            nines = [(start - 25 + one.start(), one.group(0)) for one in _NINE.finditer(before[-25:].rjust(25))] + [(end + one.start(), one.group(0)) for one in _NINE.finditer(after[:25])]
            beside = [number for at, number in nines if (label := _NOT_AN_ACCOUNT.search(text[max(0, at - 40) : at])) is None or _ROUTING.search(label.group(0))]
            if _routing_number(whole) and any(8 <= len(number) <= 17 for number in re.findall(r"\d+", before[-25:] + " " + after[:25])):
                continue
            routed = any(map(_routing_number, beside))
            says_new = bool(asked and _IS_NEW.search(after))
            elsewhere = text is own and _to_pay_elsewhere(sentence + match.group(0), sentence + match.group(0) + re.split(r"[.!?](?:\s|$)|\n", after)[0]) and bool(heard())
            banked = routed or says_new or elsewhere or _PAY_INTO.search(before[-160:]) or _ROUTING.search(before[-_NEAR:] + match.group(0) + after)
            if not banked or (_BOOKS.search(before[-_NEAR:]) and not routed) or _MOVED.search(sentence + after) or _ASKS_WHETHER.search(sentence):
                continue
            if colleague and _OPENED.search(sentence) and not re.search(_PAY, before + after, re.IGNORECASE):
                continue
            # A vendor whose account is known is ``changed``'s, but not a number typed bare, which that doesn't read.
            if not (says_new or elsewhere or _ANOTHER.search(before + match.group(0)) or _ANOTHER.search(after) or (asked and _ASKS_TO_PAY.search(before + after))
                    or (text is own and (first() or (whole and routed and heard()))) or (text is not own and passed_on())):
                continue
            read.add((last4, whole))
            if not known(last4, whole):
                return _UNSEEN.format(last4)
    for last4 in {last4 for one in given(email, "", leave_out=leave_out) for last4 in one}:
        if first() and not known(last4):
            return _UNSEEN.format(last4)
    return ""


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
    said = row["body_text"] or ""
    try:
        said = own_words(said)
    except Exception as exc:
        trouble.in_one_email(row["id"], exc)  # all of it counts as its own then: more is kept back, never less
    if (other := store.other_reading(row["id"])) is not None:
        files += [other.text, *(att.extracted_text or "" for att in other.files)]
    return "\n\n".join([said, *(text for text in files if not text.startswith(ATTACHED_MAIL))])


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


def store_of(settings: Settings) -> Store | None:
    """The database these settings are for, where only the settings are at hand; None when there is none."""
    from controller_inbox.store import Store

    path = Path(settings.db_path)
    return _STORES.get_or(path, lambda: Store(path)) if path.exists() else None


def _known(settings: Settings) -> _Known | None:
    store = store_of(settings)
    return _Known(store) if store is not None else None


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
