from __future__ import annotations

import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from controller_inbox import asked_lists
from controller_inbox import cancelled, for_whom, mail_asks, mail_words, payapp, plain_bills, to_pay, trick_shapes, who_owes
from controller_inbox.classify import BOUNCED, POSITIVE_PAY_RE, normalize_text, own_words, read_part
from controller_inbox.clock import aware_utc, day_words, parse_stamp
from controller_inbox.extract import asked_by, due_days_listed, on_show, within_days, written_on
from controller_inbox.invoices import credit_due_note
from controller_inbox.the_day import days_said, the_day
from controller_inbox.models import (
    ASKED_FOR_BY,
    ActionItem,
    ActionStatus,
    DocumentType,
    EmailRecord,
    ExtractedFields,
    Importance,
)
from controller_inbox.patterns import when_used

if TYPE_CHECKING:
    from controller_inbox.invoices import Invoice


ACTION_RE = when_used(
    r"(please\s+(?:(?:also|then|just|kindly)\s+)*(?:approve|review|sign(?!\s*(?:in|up|out|into)\b)|send|confirm|process|pay(?!\s+(?:only\s+)?(?:from\s+(?:(?:the|our|your)\s+)?(?:\w+\s+)?invoices?|off\s+(?:of\s+)?invoices)\b)|code|post|reconcile|"
    r"respond|provide|complete|enter|forward|flag|verify)|"
    r"kindly\s+(?:approve|review|sign(?!\s*(?:in|up|out|into)\b)|send|confirm|process|provide)|"
    r"(?:need|needs|needed)\s+you\s+to|"
    r"(?:can|could)\s+you\s+(?:(?:please|also|just)\s+)*(?:approve|review|send|confirm|process|pay|provide|reconcile)|"
    r"(?<!no )(?<!no further )(?<!no other )action\s+required|"
    # "No action required today, but send the W-9 Friday.": the rest of the sentence still asks.
    r"action\s+required(?=[^.!?\n]{0,40}?(?:\b(?:but|except|however|though|other\s+than|besides)\b|[,;\u2013\u2014-]\s*(?:just|only)?\s*(?:please\s+)?send\b))|"
    r"for\s+your\s+(?:approval|review)|"
    r"please\s+see\s+that|"
    r"do\s+not\s+process)",
    re.IGNORECASE,
)

# "If we had it by this Thursday that would be great".
_HAD_IT_BY = when_used(r"\b(?:it|them|both|those|these)\s+by\b", re.IGNORECASE)
# "Also send me your certificate of insurance", beside the rent: the rent's day is not its day.
_A_PAPER_OF_OURS = when_used(r"\b(?:certificates?|coi|insurance|w-?9|licen[cs]e|permit)\b", re.IGNORECASE)
# "We need a signed copy of Exhibit C back", "could you send a current W-9": wanted beside a bill, which paying it doesn't give them.
_A_PAPER_BACK = when_used(_A_PAPER_OF_OURS.pattern + r"|\bsigned\s+(?:copy|original)|\bcounter-?sign", re.IGNORECASE)
# What says no more than that something waits for you.
_FOR_YOUR = when_used(r"\bfor\s+your\s+(?:approval|review)\b|\baction\s+required\b", re.IGNORECASE)

# "Also the petty cash tin is nearly empty, can you top it up by Thursday?": "also" says it is something else.
_ALSO_CAN_YOU = when_used(r"^\W*(?:also|and\s+also|oh,?\s+and|separately|one\s+more\s+thing)\b[^?\n]{0,160}\b(?:can|could)\s+you\b[^?\n]*\?", re.IGNORECASE)

# A sentence about moving the money, which on an email with changed bank details waits for the phone call.
PAYING_RE = when_used(r"\b(?:wire|pay(?:ment|ing)?|process|remit\w*|transfer|ach|account|bank(?:ing)?)\b", re.IGNORECASE)

# "Do not pay yet." after "Hold pay app 3 until the drywall is fixed": the hold said again, not a second task.
HOLD_AGAIN_RE = when_used(r"\W*(?:(?:so|and|please)[\s,]+)*(?:do\s+not|don['\u2019]t)\s+pay(?:\s+(?:it|this|that|them|anything))?(?:\s+(?:yet|for\s+now|until\s+then))?\W*", re.IGNORECASE)

# The same, and handing the bill on to be entered: what a colleague asks about an email that is held waits for its check.
HANDING_ON_RE = when_used(
    PAYING_RE.pattern + r"|\b(?:code|enter|book|post|approve|release|schedule|check|cheque|vendor\s+(?:file|master|record))\b", re.IGNORECASE
)


@dataclass(frozen=True)
class HeldWords:
    """What a held email says about itself: its one task, its summary, and its reason ("" keeps the classifier's)."""

    title: str
    detail: str
    summary: str
    reason: str = ""


VERIFY_TITLE = "Verify payment-instruction change by phone before doing anything"
BANK_CHANGE_HELD = HeldWords(
    VERIFY_TITLE,
    "Do not update vendor master data or release a payment from this email. Call a known number on file.",
    "Payment instructions may have changed. Confirm by phone before any payment.",
)
# By the flag that says what else an email is held for (``fraud.FraudCheck.flags``, and the user's own verdict).
HELD_FOR = {
    "fraud_confirmed": HeldWords(
        "Don't pay or reply: you marked this email as fraud",
        "If something was paid already, call your bank right away. To reach the sender's company, call a number you already have.",
        "You marked this email as fraud. Don't pay or reply; call the company on a number you already have.",
        "You marked this email as fraud",
    ),
    "reported_sender": HeldWords(
        "Don't pay or reply: you reported this sender as fraud",
        "All mail from this sender is held. If this one is right after all, call a number you already have, then mark it Not fraud.",
        "You reported this sender as fraud. Don't pay or reply without a call to a number you already have.",
        "You reported this sender as fraud: their mail is held",
    ),
    "gift_card_request": HeldWords(
        "Don't buy gift cards or send codes: call the person first",
        "Asking for gift cards by email is a common fraud. Call the person on a number you already have, not one from this email.",
        "Asks for gift cards. Don't buy any or send codes; call the person on a number you already have.",
        "Asks for gift cards: possible fraud, call the person first",
    ),
}


def held_words(flags: list[str]) -> HeldWords:
    """The words of a held email, by what holds it: your own verdict, a sender you reported, gift cards, else changed
    bank details. One you corrected to a payment-instruction change is about those."""
    for flag, words in HELD_FOR.items():
        if flag in flags and not (flag == "fraud_confirmed" and "user_trained" in flags):
            return words
    return BANK_CHANGE_HELD


CALL_TITLE = "Call the sender on a number you already have before paying or sending anything"
GIFT_CALL_TITLE = "Call them before buying gift cards or sending codes"
def marked_fraud(flags: list[str]) -> bool:
    """Whether you said this email is fraud: its check is answered, so no page asks you to verify it."""
    return held_words(flags) is HELD_FOR["fraud_confirmed"]


# What such a held email's row is called, in place of "Verify by phone".
MARKED_LABEL = "Marked as fraud"


# The one task of an email that passes on a held one, when there was something to enter, approve or pay.
CARRIED_TITLE = "Check the held email by phone before paying anything from this one"
CARRIED_DETAIL = (
    "This passes on an email held as possible payment fraud. Call its sender on a number you already have, not one from the "
    "email. The tasks to enter or pay come back when you mark the held email Not fraud (or this one, once that email is no longer in your mail)."
)
CARRIED_SUMMARY = "Passes on an email held as possible payment fraud. Don't enter or pay anything from it until that is checked by phone."
# The one task of an email from a held email's sender, in the same conversation.
FOLLOWS_TITLE = "Check the held email by phone before answering or paying"
FOLLOWS_DETAIL = (
    "The same sender's earlier email in this conversation is held as possible payment fraud, so what they ask now waits for the "
    "same call, to a number you already have. The other tasks come when you mark either email Not fraud."
)
FOLLOWS_SUMMARY = "From the sender of an email held as possible payment fraud, in the same conversation. Don't answer or pay until that is checked by phone."
# What such an email asks for because of the one it passes on, not its sender's own question.
_FOR_THE_HELD = {
    DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT, DocumentType.BANK_STATEMENT,
    DocumentType.BANK_RECONCILIATION, DocumentType.PAYROLL, DocumentType.REMITTANCE_ADVICE, DocumentType.EXPENSE_REPORT,
    DocumentType.AUDIT_REQUEST, DocumentType.TAX_DOCUMENT, DocumentType.WIRE_ACH_REQUEST, DocumentType.WORKPAPER,
    DocumentType.APPROVAL_REQUEST,
}
_ANSWERS_RE = when_used(r"\s*(?:\[[^\]\n]{1,30}\]\s*)?(?:re|fwd?|aw|wg|tr|sv|vs|rv|antw)\s*:", re.IGNORECASE)

# "Please process.", "Kindly pay the attached invoice": on a bill, the task to enter it says as much, with its number.
BARE_ASK_RE = when_used(
    r"\W*(?:(?:please|kindly|(?:can|could)\s+you)\s+)+(?:process|pay|enter|code|post)"
    r"(?:\s+(?:and|process|pay|enter|code|post|it|this|the|our|attached|enclosed|above|invoice|bill|payment|for|to|accordingly|"
    r"promptly|asap|soon|when|you|can|at|your|earliest|convenience|thanks?|thank))*\W*",
    re.IGNORECASE,
)

# Kinds of email whose every request is a task ("please book ...", "I need the ..."). An invoice, a statement or an audit
# list has its own task, and only the plain asks of ``ACTION_RE`` beside it.
_OPEN_KINDS = {
    DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST, DocumentType.CONTRACT, DocumentType.SPREADSHEET, DocumentType.IMAGE_SCAN,
}


# Kinds whose task is an answer: a day that has been is no day for it.
_LOOSELY_DATED = {DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST, DocumentType.OTHER, DocumentType.MIXED, DocumentType.SPREADSHEET, DocumentType.IMAGE_SCAN}

# Kinds whose own task only says what the email is about ("Complete auditor PBC / document request"): a sentence that
# asks for it plainly is the better title, and takes its place.
_SAID_BETTER = frozenset({"audit", "tax", "payroll", "bank_rec", "close", "bank_statement"})


_SET_UP_RE = when_used(r"\bset(?:ting)?\s+(?:(?:him|her|them|us|me|it|this|the\s+\w+)\s+)?up\b|\badd\s+(?:him|her|them|us|me)\s+(?:as\s+a|to\s+the)\s+vendor", re.IGNORECASE)


_MAIL_SYSTEM = when_used(r"postmaster|mailer-daemon|mail delivery|microsoft outlook", re.IGNORECASE)


def _only_sets_up(sentence: str, items: list[ActionItem]) -> bool:
    """ "Can you set him up so I can pay him?", with the W-9 whose task that is. "Get them set up and also ask for the
    insurance certificate" asks for more, and stays a task."""
    said = _SET_UP_RE.search(sentence)
    return bool(said and any(item.source == "vendor_form" for item in items) and not re.search(r"\b(?:and|also)\b", sentence[said.end() :], re.IGNORECASE))


_ABOUT_THE_LIST = when_used(r"\b(?:send|upload|e-?mail|return|provide|submit|reply|get|need|have|bring|attach)\b[^.?!\n]{0,40}\b(?:the\s+(?:documents?|items?|records?|files?|forms?|information|above)|these|those|them|everything|all\s+(?:three|two|of))\b", re.IGNORECASE)
_NO_LIST = {DocumentType.NEWSLETTER, DocumentType.MEETING, DocumentType.AP_INVOICE, DocumentType.WIRE_ACH_REQUEST}


def extract_actions(
    *,
    email_id: str,
    subject: str,
    body: str,
    category: DocumentType,
    importance: Importance,
    fields: ExtractedFields,
    flags: list[str],
    as_of: date,
    bills: list[Invoice] | None = None,
    now: datetime | None = None,
    sender: str = "",
    has_invite: bool = False,
    received_on: date | None = None,
    entered_elsewhere: bool = False,
    invitation: str = "",
    meeting_over: bool = False,
    readers: frozenset[str] | set[str] = frozenset(),
    files: list[str] | None = None,
    mailbox: str = "",
) -> list[ActionItem]:
    """Tasks for a message.

    ``invitation`` is what its invitation is (``calendar_events.invitation_method``): only a request (or a meeting
    sent for the calendar) asks for an answer; a cancellation, an answer or a proposed new time doesn't, nor does an
    invitation to a meeting already over (``meeting_over``, ``calendar_events.all_over``).

    An email that passes on one held as possible payment fraud ("carries_held_mail") asks for one phone call, and for
    what its sender asks besides entering or paying it; ``body`` and ``fields`` are then what is its own
    (``pipeline.without_held``). Its other tasks come back when the held email is marked Not fraud.

    ``as_of`` is today: task priorities and "due today" are measured from it. Relative dates in
    the text ("by Friday", "tomorrow") are read from ``received_on``, the day the message arrived
    (``as_of`` when not given).

    ``bills`` are the invoices it brings (``invoices.of``): each gets a task to enter it, with its own number, amount
    and day due.

    ``files`` is the text of what it brings and ``mailbox`` the user's address: a list asked for line by line, each with
    its day (``asked_lists``), is a task for each line that is theirs.

    ``readers`` are the addresses at the user's company it was sent to: what it puts to somebody else by name is no task.
    """
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    created = now.replace(microsecond=0).isoformat()
    items: list[ActionItem] = []
    seen: set[str] = set()

    body = read_part(body)  # a very long email: its top and end
    read_from = received_on or as_of
    written = written_on(body, as_of=read_from)

    def day_asked(sentence: str) -> str | None:
        day = within_days(sentence, as_of=read_from, written=written) or mail_asks.last_of_two_days(sentence, as_of=read_from) or asked_by(sentence, as_of=read_from)
        # "Can you send it before year end? Need it by the 29th.": the sooner day said of it just after.
        after = body.partition(sentence)[2][:160] if day else ""
        if (again := _NEEDED_BY.match(after)) and (sooner := asked_by(again.group(1), as_of=read_from)):
            return min(day, sooner)
        return day

    def add(title: str, detail: str, due: str | None, priority: Importance, source: str, bill: str = "") -> None:
        key = title.strip().lower()
        if not key or key in seen:
            return
        seen.add(key)
        items.append(
            ActionItem(
                id=str(uuid.uuid4()),
                email_id=email_id,
                title=title.strip()[:180],
                detail=detail.strip()[:500],
                due_date=due,
                priority=priority,
                status=ActionStatus.OPEN,
                source=source,
                created_at=created,
                bill=bill,
            )
        )

    held = "fraud_risk" in flags or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    waits = "carries_held_mail" in flags and not held
    if "follows_held_mail" in flags and not held:
        add(FOLLOWS_TITLE, FOLLOWS_DETAIL, as_of.isoformat(), max(importance, Importance.HIGH, key=_RANK.index), "caution_rule")
        return items
    left_out = "bank_change_caution" in flags  # whether a task of this email's waits for the call
    if held:
        words = held_words(flags)
        add(words.title, words.detail, as_of.isoformat(), Importance.CRITICAL, "fraud_rule")
    elif "bank_change_caution" in flags and not waits:
        # Cleared as not fraud, or from someone you trust: no block, but changed bank details still get a call,
        # first, and as urgent as the email.
        another_way = "paid_another_way" in flags
        add(
            "Confirm the new way of paying by phone first" if another_way else "Confirm the bank-detail change by phone before paying",
            "This email asks for payment to go another way than before. Call a number you already have before you send money, bank details or a payment form."
            if another_way else "Bank details on this email changed. Call a number you already have before paying the new account.",
            as_of.isoformat(),
            max(importance, Importance.HIGH, key=_RANK.index),
            "caution_rule",
        )
    if "gift_card_request" in flags and not held:
        # From someone you trust, whose address anyone can put on an email: no block, but a call before anything is bought.
        add(
            GIFT_CALL_TITLE,
            "Asking for gift cards by email is a common fraud, also under a colleague's name. Call them on a number you already "
            "have, not one from this email.",
            as_of.isoformat(),
            max(importance, Importance.HIGH, key=_RANK.index),
            "caution_rule",
        )

    if "call_first" in flags and not held and not waits:
        trick = trick_shapes.words_for(flags)
        add(
            trick.title if trick else CALL_TITLE,
            trick.detail if trick else "Something about this email doesn't fit: its fraud check says what. Don't use a number from the email itself.",
            as_of.isoformat(),
            max(importance, Importance.HIGH, key=_RANK.index),
            "caution_rule",
        )
        if trick and trick.alone:
            return items  # to answer, or to sign in, is what the trick wants: its other tasks come back with Not fraud

    if "duplicate_invoice" in flags and fields.primary_invoice and not held:  # a held email is checked by phone, not as a copy
        add(
            f"Review possible duplicate invoice {fields.primary_invoice}",
            "Another email has this invoice number. The top of this email says which, and what differs.",
            as_of.isoformat(),
            Importance.HIGH,
            "duplicate_rule",
        )

    if "not_read" in flags and not held:
        add(f"Read in Outlook: {subject}", "CloseDesk couldn't read this email: it is encrypted, or signed or put together in a way only Outlook opens.",
            as_of.isoformat(), Importance.MEDIUM, "not_read_rule")

    if "missing_attachment" in flags and not held:  # a held email isn't written back to
        add(
            f"Request the missing attachment: {subject}",
            "The sender said something was attached, but no file arrived.",
            as_of.isoformat(),
            Importance.MEDIUM,
            "missing_attachment",
        )

    stops: list[str] = []
    if "pay_hold" in flags and not held and not waits:
        from controller_inbox.pay_word import holds_asked

        name = (sender or "a colleague").split("<")[0].strip() or "a colleague"
        for number, words in holds_asked(subject, body, fields.invoice_numbers):
            stops.append(" ".join(words.split()))
            add(f"Hold invoice {number}: {name} asked" if number else f"Hold a payment: {name} asked", f"{stops[-1]} Put it on hold in your accounting system too.", None, Importance.HIGH, "pay_hold")

    own = own_words(body)
    given = for_whom.given_to(own, readers)
    own = for_whom.for_reader(own, body, readers) or own
    who = (sender or "the sender").split("<")[0].strip() or "the sender"
    # What the email is about, beside its category: a quote, a contract that renews by itself, a W-9 they want.
    quote = category == DocumentType.REPLY_NEEDED and ("quote" in flags or mail_words.brings_a_quote(subject, own))
    renewal = category == DocumentType.CONTRACT and mail_words.renews_itself(subject, own)
    w9 = category == DocumentType.REPLY_NEEDED and mail_words.wants_a_w9(subject, own)
    # They can only pay once the reader bills them.
    billing = category == DocumentType.REPLY_NEEDED and not quote and who_owes.wants_your_invoice(subject, own)
    chaser = mail_words.asks_when_paid(subject, own) and not mail_words.gives_the_invoice(own) and (
        category == DocumentType.REPLY_NEEDED or (category == DocumentType.AP_INVOICE and entered_elsewhere)
    )

    # The bank returns or pays the check by its default that same afternoon.
    decides_today = category == DocumentType.APPROVAL_REQUEST and bool(POSITIVE_PAY_RE.search(own))

    # Nothing to do about it: the payroll ran, the return was accepted, the money is on its way.
    told = "for_information" in flags
    # A notice that something is due, or failed: its subject is the task, on the day it gives.
    waits_for = (mail_words.duty(subject, own) or mail_words.leaves_open(subject, own)) if "act_by" in flags else ""

    due = fields.primary_due
    asked_day: str | None = None
    asked: list[str] = []
    amount = fields.primary_amount
    invoice = fields.primary_invoice
    amount_txt = fields.amount_text(amount) if amount is not None else "an amount"
    if waits:
        # What it is about is the held email's, or can't be told from it.
        left_out |= category in _FOR_THE_HELD and not entered_elsewhere
    elif told:
        pass
    elif waits_for and (
        category in {DocumentType.PAYROLL, DocumentType.NOTIFICATION, DocumentType.OTHER, DocumentType.INSURANCE, DocumentType.PURCHASE_ORDER, DocumentType.SPREADSHEET, DocumentType.IMAGE_SCAN}
        or (category == DocumentType.APPROVAL_REQUEST and "asks_you" not in flags and mail_words.duty(subject, ""))  # the subject says it all
    ):
        day = within_days(waits_for, as_of=read_from, written=written) or next((one for part in _sentences(own) if (one := within_days(part, as_of=read_from, written=written))), None) or mail_words.duty_day(waits_for, as_of=read_from) or the_day(own, as_of=read_from, subject=subject or "") or due or mail_words.duty_day(waits_for, as_of=read_from, of_a_period=True)
        add(mail_words.without_lead(subject) or _title_from_sentence(waits_for), waits_for, day, _due_priority(day, as_of, importance), "deadline")
    elif category == DocumentType.TAX_DOCUMENT and "vendor_form" in flags:
        if "asks_you" not in flags or _SET_UP_RE.search(own):
            add(f"Set up vendor: {who} (W-9 attached)", "Keep the W-9 with the vendor's record: it is what their 1099 is made from.", None, Importance.MEDIUM, "vendor_form")
    elif category == DocumentType.AP_INVOICE and entered_elsewhere:
        pass
    elif category == DocumentType.CREDIT_MEMO and "asks_you" in flags and "credit" in own.lower() and mail_words.open_question(own):
        pass  # "Shall I apply the credit or send a check?": the answer comes first
    elif category == DocumentType.AP_INVOICE:
        for bill in bills or [None]:
            number, figure, day, note, key = (bill.number, bill.amount_text, bill.due, bill.due_note, bill.key) if bill else (invoice, fields.primary_amount_text, due, "", "")
            app = payapp.label(bill.pay_app) if bill else ""
            if not app and (bill is None or bill.file is None) and cancelled.takes_back(number or "", subject or "", body, flags):
                add(
                    _named("Check", "cancelled invoice", number, subject),
                    "This email says the invoice is cancelled. Check it, and don't pay it if it is.",
                    None, Importance.MEDIUM, "invoice", key,
                )
                continue
            if bill and not app and to_pay.is_credit(bill.text, bill.amount, in_words=bill.file is None):
                add(
                    _named("Check", "credit", number, bill.file_name if len(bills) > 1 else subject) + (f" ({figure})" if figure else ""),
                    "Its total reads as a credit, not money to pay. Check it, and apply it against the vendor account.",
                    None, Importance.MEDIUM, "invoice", key,
                )
                continue
            if bill and bill.part:
                title = f"Code and enter the {bill.part} from {_billed_by(who, body, readers)}: {mail_words.without_lead(subject) or subject}"
            elif app:
                title = f"Code and enter {app}{f', invoice {number}' if number else ''}{f', {bill.file_name}' if len(bills) > 1 else ''}"
            elif mail_words.wants_money_back(own):
                title = f"Pay back {who}: {mail_words.without_lead(subject)}"
            elif not number and mail_words.charge_failed(subject, own):
                title = f"Pay what couldn't be charged: {mail_words.without_lead(subject)}"
            elif bill and bill.account:
                title = f"Code and enter the bill from {_billed_by(who, body, readers)} for account {bill.account}"
            elif not number and len(bills or ()) == 1 and "invoice" not in subject.lower():
                title = f"Code and enter the bill from {_billed_by(who, body, readers)}: {mail_words.without_lead(subject) or subject}"
            else:
                title = _named("Code and enter", "invoice", number, bill.file_name if bill and len(bills) > 1 else subject)
            if bill and bill.unclear:
                title = f"{title[:120]} - in parts, check"
            if figure:
                title += f" ({figure})"
            said = f"Due {day_words(day)}{f' ({note})' if note else ''}." if day else f"{note}." if note else "No due date on it."
            what = "Pay application ready for AP" if app else f"It came with {bill.came_with}: its backup, or a bill of its own" if bill and bill.came_with else "Vendor invoice ready for AP"
            check = bill.reading_note if bill else fields.reading_note
            if bill and not app and (unsure := credit_due_note(on_show(bill.text))):
                said = f"{said} {unsure}."
            add(title, f"{what}. {said}{f' {check}.' if check else ''}{f' {bill.unclear}.' if bill and bill.unclear else ''}{f' {bill.holds}.' if bill and bill.holds else ''}", day or None, _due_priority(day, as_of, importance), "invoice", key)
        for number, applies_to, figure in (one for bill in bills or [] for one in bill.credits):
            add(
                _named("Enter", "credit memo", number or (f"for invoice {applies_to}" if applies_to else None), subject) + (f" ({figure})" if figure else ""),
                f"It came with the invoice{f', and is for invoice {applies_to}' if number and applies_to else ''}. Apply the credit against the vendor account.",
                None, Importance.MEDIUM, "credit_memo",
            )
    elif category == DocumentType.CREDIT_MEMO:
        add(
            _named("Enter", "credit memo", fields.credit_number or (f"for invoice {invoice}" if invoice else None), subject),
            "Apply the credit against the vendor account.",
            due,
            importance,
            "credit_memo",
        )
    elif category == DocumentType.VENDOR_STATEMENT:
        add(
            *statement_task(subject),
            None,
            importance if importance != Importance.LOW else Importance.MEDIUM,
            "vendor_statement",
        )
    elif category == DocumentType.BANK_STATEMENT:
        add(
            "Reconcile bank statement",
            subject,
            _close_due(as_of),
            Importance.HIGH if _days_to_month_end(as_of) <= 10 or as_of.day <= CLOSING_DAYS else Importance.MEDIUM,
            "bank_statement",
        )
    elif category == DocumentType.BANK_RECONCILIATION:
        add("Review / finish bank reconciliation", subject, _close_due(as_of), Importance.HIGH, "bank_rec")
    elif category == DocumentType.PAYROLL:
        add("Review payroll register and post payroll JE", subject, due or as_of.isoformat(), Importance.HIGH, "payroll")
    elif category == DocumentType.REMITTANCE_ADVICE:
        add(
            _named("Apply cash from", "remittance", _listed([invoice, *fields.invoice_numbers]) if invoice else None, subject),
            "Match the remittance to open AR and post cash.",
            due or as_of.isoformat(),
            Importance.HIGH,
            "cash_app",
        )
    elif category == DocumentType.EXPENSE_REPORT and "receipts" in flags:
        add(f"Record the receipts from {who}", subject, due, Importance.MEDIUM, "expense")
    elif category == DocumentType.EXPENSE_REPORT:
        add("Review and approve expense report", subject, due, importance if importance != Importance.LOW else Importance.MEDIUM, "expense")
    elif category == DocumentType.AUDIT_REQUEST:
        add("Complete auditor PBC / document request", subject, due, Importance.HIGH, "audit")
    elif category == DocumentType.TAX_DOCUMENT and mail_words.tax_return_due(subject, own):
        add(f"File the tax return: {subject}", "The email says when it is due.", due, Importance.CRITICAL, "tax")
    elif category == DocumentType.TAX_DOCUMENT:
        add("Review tax notice / filing and calendar the deadline", subject, due, Importance.CRITICAL, "tax")
    elif category == DocumentType.WIRE_ACH_REQUEST and amount is None and "bank_change_caution" in flags:
        pass  # no payment is named, only new details: the phone call above is all there is to do
    elif category == DocumentType.WIRE_ACH_REQUEST:
        add(
            f"Approve or reject outgoing payment {amount_txt}" if amount is not None else "Approve or reject the outgoing payment",
            subject,
            due or as_of.isoformat(),
            Importance.HIGH,
            "wire",
        )
    elif category == DocumentType.WORKPAPER:
        add("Complete close workpaper", subject, _close_due(as_of), Importance.HIGH, "close")
    elif renewal:
        day = mail_words.renewal_notice_day(own, as_of=received_on or as_of) or due
        add(f"Decide on the renewal: {subject}", "It renews by itself unless you say no in time.", day, _due_priority(day, as_of, importance), "renewal")
    elif w9:
        add(f"Send the W-9 to {who}", "They need your signed W-9 before they can pay you.", due, _due_priority(due, as_of, importance), "w9")

    if "fraud_risk" not in flags and category != DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        # The subject of a forward or a reply that passes on a held email is that email's.
        theirs = bool({"carries_held_mail", "quotes_held_mail"} & set(flags)) and _ANSWERS_RE.match(subject or "")
        open_kind = category in _OPEN_KINDS or ("asks_you" in flags and not any(item.source == "invoice" for item in items))
        asked = list(dict.fromkeys([*(mail_words.requests(own) if open_kind else []), *given]))
        if open_kind and category == DocumentType.REPLY_NEEDED and not told and mail_words.goes_on_from(asked):
            asked = list(dict.fromkeys([*mail_words.told_to_do(own), *asked]))  # "Accrue the invoice for December. Reverse it on January 4."
        if not asked and category == DocumentType.REPLY_NEEDED and "asks_you" in flags and not mail_words.open_question(own) and not mail_words.leans_on_you(subject, own):
            asked = mail_words.told_to_do(own)
        # "Can you move the temp power to electrical?" is a task when it isn't all there is: alone, it is to be answered.
        if category == DocumentType.AP_INVOICE and not told and items:
            asked += [part for part in _sentences(own) if _A_PAPER_BACK.search(part) and (mail_words.wants_work(part) or mail_words.asks_for_something(part)) and part not in asked]
            # "Also the petty cash tin is nearly empty, can you top it up by Thursday?": work of its own with a day of its own,
            # which is not the bill's.
            asked += [
                part for part in _sentences(own)
                if part not in asked and (mail_words.wants_work(part) or _ALSO_CAN_YOU.search(part)) and day_asked(part)
                and not (mail_words.only_about_the_bill(part) or PAYING_RE.search(part))
            ]
        work = [part for part in _sentences(own) if mail_words.wants_work(part)] if open_kind and not told else []
        if len({piece for part in [*asked, *work] for piece in mail_words.asks_apart(part)}) > 1:
            asked = list(dict.fromkeys([*asked, *work]))
        asked_day = mail_asks.day_for_it(own, as_of=read_from, asked=asked, written=written) if not told else None
        if asked_day is None and not told and not theirs and not any(day_asked(part) for part in _sentences(own) if part in asked or ACTION_RE.search(part)):
            handed_on = len(own.split()) < 40 and _ANSWERS_RE.match(subject or "") and not mail_words.REPLY_SUBJECT.match(subject or "")
            asked_day = the_day(own, as_of=read_from, subject=subject or "") or (the_day(body, as_of=read_from) if handed_on else None)
        listed = mail_words.AskedList()
        if not (told or theirs or waits or "bank_change_caution" in flags or category in _NO_LIST or any(item.source in ("invoice", "deadline") for item in items)):
            # A calendar with a name behind each line has its tasks from asked_lists: the reader's lines, each for its own day.
            listed = mail_words.asked_list(own) if not asked_lists.names_who(own) else listed
        own_days = {day for item in listed.items if (day := day_asked(item))}
        for item in listed.items:
            if _only_sets_up(item, items):
                continue
            whole = next((day for part in (listed.lead, *listed.about_all) if (day := day_asked(part))), None)
            day = day_asked(item) or whole or next((day for day in (asked_day, due) if day and day not in own_days), None)  # "Send me the WIP by Thursday" is only that one's
            add(_title_from_sentence(mail_words.item_title(item, who)), f"{listed.lead} {item}", day, _due_priority(day, as_of, importance), "body")
        if asked_day and items and items[-1].source == "vendor_form":
            items[-1] = replace(items[-1], due_date=asked_day)
        listed_words = " ".join(" ".join((listed.lead, *listed.items, *listed.about_all)).split())
        plain = [part for part in _sentences(own) if part in asked or ACTION_RE.search(_FOR_YOUR.sub(" ", part))]
        if open_kind and not plain and not mail_words.REPLY_SUBJECT.match(subject or ""):
            asked = [part if part.endswith(("?", "!")) else f"{part.rstrip('.')}." for part in mail_words.requests(subject or "")]  # "Please book the audit accrual", and an empty email
        found = _sentences(own if theirs else f"{subject}{'' if subject.rstrip().endswith(('?', '!')) else '.'}\n{own}")
        reports: set[str] = set()  # whose expense report the task for one is about
        # "Please reply by Monday" is the day for what was asked, not a day of its own.
        answer_by = category in (DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST)
        days = {day for part in found if (part in asked or ACTION_RE.search(part)) and not (answer_by and mail_words.only_wants_an_answer(part)) and (day := day_asked(part))}
        before = ""
        for sentence in found:
            earlier, before = before, sentence
            if sentence not in asked and (not ACTION_RE.search(sentence) or mail_words.only_in_case(sentence)):
                continue
            if sentence not in plain and not ACTION_RE.search(_FOR_YOUR.sub(" ", sentence)) and sentence not in asked and (
                plain or any(item.source == "expense" for item in items)
            ):
                continue  # "Payroll 12/19 - ready for your review": what to do is said plainly elsewhere
            if category == DocumentType.NEWSLETTER or told or any(item.source == "deadline" for item in items):
                continue
            if listed.items and _ABOUT_THE_LIST.search(sentence) and len(sentence.split()) < 20:
                continue  # "Please upload the documents": those on the list
            if listed.items and re.sub(r"^\W*(?:\d{1,2}[.)]\s*)?|[\s.;,]+$", "", " ".join(sentence.replace("\u2019", "'").split())) in listed_words:
                continue  # on the list above
            if listed.items and all(item in " ".join(sentence.replace("\u2019", "'").split()) for item in listed.items[:2]):
                continue  # the sentence that holds the list
            if _only_sets_up(sentence, items):
                continue  # to set the vendor up is the task it has
            if mail_words.wants_a_call(sentence):
                about = "" if mail_words.wants_a_call(subject or "") else f": {subject}" if subject else ""
                add(f"Call {who}{about}", sentence.strip(), day_asked(sentence) or asked_day, importance if importance != Importance.LOW else Importance.MEDIUM, "body")
                continue
            if stops and any(" ".join(sentence.split()).rstrip(".") in stop or stop in " ".join(sentence.split()) for stop in stops):
                continue  # its own task above
            if stops and HOLD_AGAIN_RE.fullmatch(sentence):
                continue
            if any(item.source == "wire" for item in items) and PAYING_RE.search(sentence) and mail_words.only_about_the_bill(sentence):
                continue
            statement = next((n for n, item in enumerate(items) if item.source == "vendor_statement"), None)
            if statement is not None and mail_words.only_about_the_bill(sentence):
                # "Kindly remit", "please pay from invoices": to check the statement comes first, by the day they give.
                items[statement] = replace(items[statement], due_date=items[statement].due_date or day_asked(sentence) or (due if due not in days else None))
                continue
            if any(item.source == "invoice" for item in items) and mail_words.only_about_the_bill(sentence):
                # "Please enter it today" is the vendor's wish, not when the bill falls due; "please pay it today" is a day.
                if _sooner(items, asked_by(sentence, as_of=received_on or as_of, alone=bool(PAYING_RE.search(sentence))), as_of, importance):
                    continue  # entering the invoice is the first step of paying it
            if mail_words.only_says_review(sentence) and (quote or category == DocumentType.NOTIFICATION or any(item.source == "invoice" for item in items)):
                continue  # the task to enter the invoice, or to decide on the quote, says as much
            whose = mail_words.expense_report_of(sentence) if "receipts" not in flags else None
            report = next((n for n, item in enumerate(items) if item.source == "expense"), None)
            if whose is None and report is not None and "receipts" not in flags and mail_words.approves_it(sentence) and re.search(r"\b(?:expenses?|mileage)\b", earlier, re.IGNORECASE):
                whose = next(iter(reports), "")  # "Attached is my expense report. Please approve it by Friday."
            if whose is not None and report is not None and whose in (reports := reports or {whose}):
                # "Could you please approve my expense report for November?" is the task it has, for the day it gives.
                items[report] = replace(items[report], detail=sentence.strip())
                if (day := day_asked(sentence)) and items[report].due_date in (None, due):
                    items[report] = replace(items[report], due_date=day, priority=_due_priority(day, as_of, items[report].priority))
                continue
            if ((w9 or billing) and mail_words.sends_the_w9(sentence)) or (renewal and mail_words.says_no_in_time(sentence)):
                continue
            if (category in (DocumentType.REPLY_NEEDED, DocumentType.APPROVAL_REQUEST) and mail_words.only_wants_an_answer(sentence)) or (
                sentence in asked and open_kind and mail_words.waits_on_a_word(sentence)
            ):
                due = day_asked(sentence) or due
                continue
            if "bank_change_caution" in flags and PAYING_RE.search(sentence):
                # "Process the wire today" waits for the phone call above; the payment is its own task after it.
                continue
            if waits and HANDING_ON_RE.search(sentence):
                left_out = True
                continue
            sent_due = day_asked(sentence)
            if sent_due is None and decides_today:
                sent_due = (received_on or as_of).isoformat()
            if sent_due in (None, due) and BARE_ASK_RE.fullmatch(sentence) and any(item.source in ("invoice", "wire") for item in items):
                continue
            # Another sentence's day is that sentence's.
            day = sent_due or (None if _A_PAPER_BACK.search(sentence) and any(item.source == "invoice" for item in items) else (due if due not in days else None) or asked_day)
            for piece in (pieces := mail_words.asks_apart(sentence)):
                if len(pieces) > 1 and re.search(r"\bapprove\b", piece, re.IGNORECASE) and any(item.source == "expense" for item in items):
                    continue  # to approve the report is the task it has
                add(
                    _title_from_sentence(f"{mail_words.without_lead(subject)}: {piece}" if mail_words.says_nothing_alone(piece) and subject and piece not in subject else piece),
                    sentence.strip(),
                    day_asked(piece) or day,
                    importance if importance != Importance.LOW else Importance.MEDIUM,
                    "body",
                )

        papers_by = next((day for part in found if (said := _HAD_IT_BY.search(part)) or mail_words.sends_the_w9(part) if (day := day_asked(f"Please send {part[said.start():]}" if said else part))), None) or next(iter(sorted(days)), None) or asked_day if billing else None
        if len(bills or ()) == 1 and not (told or waits or theirs) and any(item.source == "invoice" and (not item.due_date or item.due_date < read_from.isoformat()) for item in items):
            # Late, or with no day of its own, and "service will be interrupted on September 30 if it remains unpaid".
            _sooner(items, who_owes.wanted_by(own, as_of=read_from), as_of, importance, sent=read_from)
        if papers_by:
            # The day they ask for the papers by, not the day they rent the hall.
            items = [replace(item, due_date=papers_by) if item.source == "w9" else item for item in items]
        if billing and not any(item.source == "body" and re.search(r"\binvoice\b", item.title, re.IGNORECASE) for item in items):
            add(f"Send an invoice to {who}", "They need an invoice from you before they can pay you.", papers_by, _due_priority(papers_by, as_of, importance), "body")
        _subject_once(items, _sentences(f"{subject}."), own)
        if any(item.source == "body" for item in items) and (general := next((item for item in items if item.source in _SAID_BETTER), None)):
            items.remove(general)
            first = next(n for n, item in enumerate(items) if item.source == "body")
            if items[first].due_date is None and due and due not in days:
                items[first] = replace(items[first], due_date=due)
            items[first] = replace(items[first], priority=max(items[first].priority, general.priority, key=_RANK.index))
        # "We need the waiver signed. We would need it by Thursday." The second asks for the same: its day is the only task's.
        only = [n for n, item in enumerate(items) if item.source == "body"]
        said_days = {day for part in asked if (day := day_asked(part))} if len(only) == 1 and not items[only[0]].due_date and not told else set()
        if len(said_days) == 1:
            day = said_days.pop()
            items[only[0]] = replace(items[only[0]], due_date=day, priority=_due_priority(day, as_of, items[only[0]].priority))
        if due and due < read_from.isoformat() and category in _LOOSELY_DATED:
            due = None  # "it was due the 21st": no day to answer by
        due = due or (asked_day if category != DocumentType.MEETING else None)  # a meeting's day is when it is, not when to answer
        # Of invoices told apart in the email's words, one with no day of its own isn't given another's.
        dated = bool(bills and bills[0].key.startswith("email#") and any(bill.due for bill in bills))
        if not billing and not dated and len(listed := {day for day in due_days_listed(own, as_of=read_from) if day}) > 1:
            # A statement's list: the first of its bills to fall due.
            items = [replace(item, due_date=min(listed)) if item.due_date is None and item.source == "invoice" else item for item in items]
        if asked_day:
            # On a bill with no number the day has to be one to pay by, not that of the work ("swapped it on Friday").
            pay_day = asked_day if invoice or category != DocumentType.AP_INVOICE or plain_bills.of_mail(subject, own) is None else plain_bills.day_to_pay(own, as_of=read_from)
            if pay_day == asked_day and not _day_for_money(own, asked_day, read_from, day_asked):
                pay_day = None  # "Gallery link coming tomorrow, invoice attached": the day of something else
            pay_day = pay_day or _day_before_a_penalty(own, read_from, written)
            items = [replace(item, due_date=pay_day if item.source == "invoice" else asked_day) if item.due_date is None and not (dated and item.source == "invoice") and item.source in ("invoice", "w9", "tax", "audit", "expense", "renewal") else item for item in items]
    body_tasks = any(item.source in ("body", "w9") for item in items)
    if "asks_you" in flags and not body_tasks and not held and not waits and [item.source for item in items] in (["tax"], ["audit"], ["payroll"]) and mail_words.open_question(own):
        # "Do I just pay it or is it wrong?", with the notice: the question is the work.
        old = items.pop()
        add(f"Reply to {who}: {subject}", "They asked you something and are waiting on an answer.", old.due_date or due, old.priority, "reply")
    if waits:
        # Also when no task was left out: a held file sent on with "FYI" still has the call to make. Not one that says
        # the held email was a scam.
        call = "payment_caution" in flags and (left_out or not _says_scam(own))
        if call:
            add(CARRIED_TITLE, CARRIED_DETAIL, as_of.isoformat(), max(importance, Importance.HIGH, key=_RANK.index), "caution_rule")
            items.insert(0, items.pop())
        if not (call and left_out) and category == DocumentType.REPLY_NEEDED and not body_tasks:
            who = (sender or "the sender").split("<")[0].strip() or "the sender"
            add(f"Reply to {who}: {subject}", "They asked you something and are waiting on an answer.", due, _due_priority(due, as_of, importance), "reply")
    elif category == DocumentType.AP_INVOICE and not (body_tasks or told or held or chaser or _ANSWERS_RE.match(subject or "")) and any(item.source == "invoice" for item in items) and plain_bills.asks_besides(own):
        # The bill, and "do you want me to renew it for one year or three?"
        add(f"Reply to {who}: {subject}", "They also asked you something beside the bill.", None, Importance.MEDIUM, "reply")
    elif "answers_you" in flags and not body_tasks:
        add(f"{who} answered: {mail_words.without_lead(subject) or subject}", "You wrote that something waits for this answer.", None, max(importance, Importance.MEDIUM, key=_RANK.index), "answer")
    elif any(item.source == "vendor_form" for item in items):
        # "Here is his W-9. Does he need a certificate of insurance too?"
        if "asks_you" in flags and not body_tasks and any(part.rstrip().endswith("?") and not _only_sets_up(part, items) for part in _sentences(own)):
            add(f"Reply to {who}: {subject}", "They asked you something and are waiting on an answer.", due, _due_priority(due, as_of, importance), "reply")
    elif category == DocumentType.APPROVAL_REQUEST and not any(item.source == "deadline" for item in items) and not (body_tasks and decides_today) and not any(
        item.source == "body" and re.search(r"\b(approv\w*|sign)\b", item.title, re.I) for item in items
    ):
        add(f"Approve or decline: {subject}", f"{sender or 'The sender'} is waiting on your approval.", due, _due_priority(due, as_of, importance), "approval")
    elif quote and not body_tasks:
        title = _named("Decide on", mail_words.quote_word(subject), None, subject) + (f" ({amount_txt})" if amount is not None else "")
        add(title, "A quote, not a bill: nothing is owed until you order.", due, _due_priority(due, as_of, importance), "quote")
    elif chaser and not body_tasks:
        if invoice and len(set(named := [invoice, *fields.invoice_numbers])) > 1:
            about = f"when will invoices {_listed(named)} be paid"
        else:
            about = f"when will invoice {invoice} be paid" if invoice else subject
        add(f"Reply to {who}: {about}", "They asked when it will be paid.", asked_day, _due_priority(asked_day, as_of, importance), "reply")
    elif any(item.source == "not_read_rule" for item in items) and not body_tasks:
        pass  # to read it in Outlook is all that can be done from here
    elif any(item.source == "pay_hold" for item in items) and "?" not in own:
        pass  # to hold it is what was asked
    elif (category == DocumentType.REPLY_NEEDED and not body_tasks) or ("asks_you" in flags and not held and not told and not items and (category != DocumentType.MEETING or (not invitation and not has_invite and not meeting_over and mail_words.open_question(own)))):
        if category != DocumentType.REPLY_NEEDED and not (mail_words.open_question(f"{subject}\n{own}") or mail_words.requests(own)):
            add(f"Read what {who} wrote: {subject}", "CloseDesk can't tell whether it asks for something.", due, _due_priority(due, as_of, importance), "reply")
        else:
            add(f"Reply to {who}: {subject}", "They asked you something and are waiting on an answer.", due, _due_priority(due, as_of, importance), "reply")
    elif category == DocumentType.MEETING and not meeting_over and (
        invitation in ("REQUEST", "PUBLISH", "ADD")
        if invitation
        else (has_invite or re.match(r"\s*(?:updated\s+)?invitation:.*\s@\s", subject or "", re.I))
        and not re.match(r"\s*(?:(?:re|fw|fwd):\s*)?(?:canceled|cancelled|accepted|declined|tentative\w*|new time proposed)\s*:", subject or "", re.I)
    ):
        add(f"Accept or decline: {subject}", "Meeting invitation waiting on your answer.", due, Importance.MEDIUM, "meeting")
    if "asks_you" in flags and items and not (held or waits or told) and category in _OPEN_KINDS:
        for question in mail_words.questions_beside(own):
            if question not in asked and not any(question.strip() in item.detail for item in items):
                add(f"Answer: {_title_from_sentence(question)}", question.strip(), day_asked(question), importance if importance != Importance.LOW else Importance.MEDIUM, "reply")

    if "pay_list" in flags and not items and not held and not waits:
        add(f"Pay what is listed in the file from {who}: {subject}", "The email asks for payment of what is on its list. Open the file: these are not added to Bills to pay.",
            due, _due_priority(due, as_of, Importance.HIGH), "body")

    if "worth_a_look" in flags and not items and not held and not waits:
        add(f"Look at: {mail_words.without_lead(subject) or subject or f'the email from {who}'}", "It reads like mail that needs you, though it asks nothing plainly.",
            due, _due_priority(due, as_of, Importance.MEDIUM), "look")

    if len(items) == 1 and items[0].source in ("reply", "body", "look") and not (held or waits or told) and mail_words.several_asks(own):
        # One task for several asks says so, and is due by the first day read in the email.
        one = items[0]
        days = [day for part in _sentences(own) if (day := day_asked(part)) and day >= as_of.isoformat()]
        days += [said.day for said in days_said(own, as_of=read_from) if said.weight > 1 and said.day >= as_of.isoformat()]
        day = min([*days, *([one.due_date] if one.due_date else [])], default=None)
        items[0] = replace(
            one, title=f"{one.title[:150]} (asks for several things)", detail=f"{one.detail[:440]} Open the email: it asks for several things.",
            due_date=day, priority=_due_priority(day, as_of, one.priority),
        )

    listed_asks = [] if held or "fraud_risk" in flags or "carries_held_mail" in flags else asked_lists.asked(body, files or [], mailbox=mailbox, sent=read_from)
    if listed_asks:
        # In place of the one "send each item" task, which stays when a row still owed has no task of its own.
        if not listed_asks.some_left_out:
            items = [item for item in items if item.source not in ("audit", "look") and not (item.source in ("body", "reply", "deadline") and _THE_LIST.search(item.detail))]
        who = (sender or "").split("<")[0].strip()
        for what, day, line in listed_asks:
            add(f"{what} (from {who})" if who else what, line, day, _due_priority(day, as_of, Importance.MEDIUM), "list")

    if (lost := BOUNCED.match(subject or "")) and _MAIL_SYSTEM.search((sender or "").split("<")[0]):
        # Nobody to answer: the mail system says your own email never arrived.
        about = subject[lost.end():].strip().removeprefix("Returned to Sender").strip(" :") or "your email"
        title, detail = f"Send it again: {about} didn't get through", "The mail system couldn't deliver your email. Check the address, then send it again."
        for n, item in enumerate(items):
            if item.source == "reply":
                items[n] = replace(item, title=title, detail=detail, due_date=None)
        if not items:
            add(title, detail, None, Importance.MEDIUM, "reply")

    return items


_THE_LIST = when_used(r"\b(?:each|the\s+following|these)\s+items?\b|\b(?:attached|request)\s+list\b|\blist\s+of\s+(?:additional\s+)?(?:items|requests|documents)\b|\bdates?\s+(?:shown|listed)\b|\bfollowing\s+by\b", re.IGNORECASE)


_PENALTY = when_used(r"\bpenalt(?:y|ies)\b", re.IGNORECASE)


def _day_before_a_penalty(own: str, as_of: date, written: date | None) -> str | None:
    """A tax notice read as a bill: the day counted out before a penalty is still the day to act by."""
    return next((day for part in _sentences(own) if _PENALTY.search(part) and (day := within_days(part, as_of=as_of, written=written))), None)


# "Payment run attached", "these need paying", "vendors to pay are attached": payment asked without "please pay".
_PAY_A_LIST = when_used(
    r"\bpayment\s+(?:run|list|batch)\b|\bneeds?\s+(?:paying|to\s+be\s+paid)\b|\b(?:invoices|vendors|bills|these|items)\s+(?:\w+\s+){0,2}?to\s+(?:be\s+)?(?:paid|pay)\b|\bpay\s+when\s+you\s+can\b",
    re.IGNORECASE,
)
# It is told of, or kept from being paid.
_PAYS_NONE = when_used(
    r"\b(?:no\s+(?:action|need)|(?:your|my|our)\s+(?:records|reference|information)|for\s+(?:reference|information)|fyi|paid\s+(?:last|yesterday|on)|(?:we|i|was|were|been)\s+paid|"
    r"went\s+(?:out|through)|already|done|complete\w*|processed|released|review|check(?:ed)?\s+(?:the|this|these|it)|reconcil\w+|before\s+(?:i|we)|from\s+(?:mon|tues|wednes|thurs|fri)day|no\s+\w+\s+to\s+pay|pay\s+attention|last\s+(?:week|month)|do\s*n[o'\u2019]?t|not\s+(?:yet\s+)?(?:to\s+)?(?:be\s+)?(?:pay|paid)|hold\s+off|nothing)\b",
    re.IGNORECASE,
)


def asks_to_pay_a_list(own: str) -> bool:
    """Whether an email's own words ask for what is on a list to be paid."""
    said = _sentences(own)
    if any(re.search(r"(?i)\b(?:no\s+action|do\s*n[o'\u2019]?t\s+pay|hold\s+off)\b", one) for one in said):
        return False
    return any(_PAY_A_LIST.search(one) and not _PAYS_NONE.search(one) and not one.rstrip().endswith("?") for one in said)


def tasks_before(email: EmailRecord) -> list[ActionItem]:
    """An email's tasks as the user left them, for reading or filing it again. On an email put away until later
    (later.py) the open ones are only quiet until it is back, and on one marked done they were done with it, not one by
    one: a new reading that doesn't ask for one replaces it, as on any other email, or it would come back beside the
    task that took its place. (``Store.upsert_email`` saves them quiet, or done, again.)"""
    return [
        replace(item, status=ActionStatus.OPEN)
        if (item.status == ActionStatus.SNOOZED and email.away) or (item.status == ActionStatus.DONE and item.id in email.done_with)
        else item
        for item in email.actions
    ]


def statement_task(subject: str) -> tuple[str, str]:
    """The task of a vendor's statement, until it is checked against the mail (``statements.refresh``)."""
    title = _named("Check", "vendor statement", None, subject)
    return title, "Compare it with AP: invoices that never arrived, amounts that differ, and what is past due."


_ASKS_TO_RE = when_used(r"\b(?:please|kindly|(?:can|could|would|will)\s+you(?:\s+please)?|need\s+you\s+to)\s+([a-z]+)", re.IGNORECASE)
_SMALL_WORDS = frozenset("a an and are as at be by can could for from i in is it me my need now of on or our please kindly re fw fwd that the their this to us we will with would you your".split())


def _said_words(text: str) -> set[str]:
    """What a text is about, word by word: "statements" and "statement" are one."""
    return {word.removesuffix("s") for word in re.findall(r"[a-z0-9][a-z0-9-]*", text.lower()) if word not in _SMALL_WORDS}


def _subject_once(items: list[ActionItem], subject: list[str], own: str) -> None:
    """ "Your statement is ready, please reconcile" and then "Please reconcile your account.": one job, whose task is the
    one the body words. Only when the body has every word of the subject's ask, so "invoice 101" there and "invoice
    102" here stay two. The number of an invoice it brings needn't be said again, when the body names no other."""
    if not any(item.source == "body" and item.detail in subject for item in items):
        return
    body = _said_words(own)
    brought = {word for item in items if item.source == "invoice" for word in _said_words(item.title) if any(mark.isdigit() for mark in word)}
    if all(_said_words(number) <= brought for number in mail_words.invoice_numbers(own)):
        body |= brought
    for said in [item for item in items if item.source == "body" and item.detail in subject and item.detail not in own]:
        verb = _ASKS_TO_RE.search(said.detail)
        if verb is None or not _said_words(said.detail) <= body:
            continue
        same = next((n for n, item in enumerate(items) if item.source == "body" and item is not said and item.detail not in subject
                     and re.search(rf"\b{verb[1]}\b", item.detail, re.IGNORECASE)), None)
        if same is None:
            continue
        if said.due_date and not items[same].due_date:
            items[same] = replace(items[same], due_date=said.due_date)
        items.remove(said)


def _sooner(items: list[ActionItem], day: str | None, as_of: date, importance: Importance, *, sent: date | None = None) -> bool:
    """ "Please pay by Friday" on an invoice due next month: its one task is for Friday. So it is on one that was due before
    it was ``sent``: it stays late, and Friday is what they still ask. False when the day asked for is on no task: with
    several invoices it doesn't say which, so the ask stays a task of its own."""
    bills = [n for n, item in enumerate(items) if item.source == "invoice"]
    if day and len(bills) == 1:
        bill = items[bills[0]]
        late = bool(sent and bill.due_date and bill.due_date < sent.isoformat() <= day)
        if not bill.due_date or day < bill.due_date or late:
            detail = f"{bill.detail.partition(ASKED_FOR_BY)[0]}{ASKED_FOR_BY}{day_words(day)}."
            priority = _due_priority(day, as_of, importance)
            items[bills[0]] = replace(bill, due_date=day, detail=detail, priority=max(priority, bill.priority, key=_RANK.index) if late else priority)
    # A bill payable in parts: "please pay the deposit by the 18th" is said on the part that is due then.
    a_part = any("#part" in items[n].bill and items[n].due_date == day for n in bills)
    return not day or len(bills) == 1 or a_part or all(items[n].due_date and items[n].due_date <= day for n in bills)


# What ``follow_ups`` adds to a task: each reply says it once, so it is kept when the first email is read again.
_SAID_LATER = when_used(r" (?:wrote|asked again) on \w{3} \w{3} \d{1,2}\b")


def _as_left(item: ActionItem, old: ActionItem) -> ActionItem:
    """``item`` as the new reading of ``old``, with what a later email said of it."""
    more = old.detail[len(item.detail):] if old.detail.startswith(item.detail) else ""
    detail = old.detail if _SAID_LATER.search(more) else item.detail
    return replace(item, id=old.id, status=old.status, created_at=old.created_at, detail=detail)


def keep_task_status(fresh: list[ActionItem], stored: list[ActionItem]) -> list[ActionItem]:
    """When an email is read again, a task it still asks for keeps its id and what the user did with it:
    a snoozed task stays snoozed instead of coming back as a new open one. A task
    the user snoozed or finished is kept even when the new reading doesn't ask for it. A task's title carries the
    invoice number and amount, so a file that arrives later can retitle it: as in ``teach._same_tasks``, the one
    task of a kind left over is the same task as the one new task of that kind."""
    held = {item.title.strip().lower(): item for item in stored}
    pairs: dict[int, ActionItem] = {}
    for n, item in enumerate(fresh):
        old = held.pop(item.title.strip().lower(), None)
        if old is not None:
            pairs[n] = old
    for n, item in enumerate(fresh):  # one of several invoices, whose amount is read differently now
        if n not in pairs and item.bill:
            old = next((key for key, old in held.items() if old.source != payapp.SOURCE and (old.bill == item.bill or (_was_whole(old.bill, item.bill) and _unpriced(key) == _unpriced(item.title)))), None)
            if old is not None:
                pairs[n] = held.pop(old)
    for n, item in enumerate(fresh):
        if n in pairs:
            continue
        same = [old for old in held.values() if old.source == item.source]
        if len(same) == 1 and sum(1 for m, other in enumerate(fresh) if m not in pairs and other.source == item.source) == 1:
            pairs[n] = held.pop(same[0].title.strip().lower())
    kept = [
        _as_left(item, pairs[n]) if n in pairs else item
        for n, item in enumerate(fresh)
    ]
    return kept + [item for item in held.values() if item.status != ActionStatus.OPEN]


def _was_whole(before: str, bill: str) -> bool:
    """Whether a task can be the one of ``bill`` from when its file, or its email, was read as one bill (``before``)."""
    return not before or ("#" in bill and before in ("email", bill.split("#")[0]))


def _unpriced(title: str) -> str:
    """A task's title without the amount it ends with."""
    return re.sub(r"\s*\([^()]*\)$", "", title.strip().lower())


def _listed(numbers: list[str]) -> str:
    """Invoice numbers as a task names them: "INV-1 and INV-2", and past four the first three and how many more."""
    named = list(dict.fromkeys(numbers))
    listed = ", ".join(named) if len(named) < 5 else ", ".join([*named[:3], f"{len(named) - 3} more"])
    return " and ".join(listed.rsplit(", ", 1))


def _billed_by(who: str, body: str, readers: Collection[str]) -> str:
    """Whose bill it is, for one with no number to go by: the sender of the email a colleague passes on, else the sender."""
    from controller_inbox.invoices import forwarded_from

    own = {address.rpartition("@")[2].lower() for address in readers} - {""}
    name, address = forwarded_from(body, own) if own else ("", "")
    return name or address or who


def _named(verb: str, noun: str, number: str | None, subject: str) -> str:
    """A task named by its number ("Code and enter invoice INV-1"), or else by the subject. A subject that already
    says "invoice" isn't given the word twice ("Code and enter: Invoice attached — Harbor Packaging")."""
    if number:
        return f"{verb} {noun} {number}"
    if re.search(rf"\b{re.escape(noun)}", subject or "", re.IGNORECASE):
        return f"{verb.removesuffix(' from')}: {subject}"
    return f"{verb} {noun}: {subject}"


def _sentences(text: str) -> list[str]:
    return [part for part in mail_words.sentences(text) if 8 <= len(part) <= 400][:40]


# Money or the bill to be dealt with: what a day has to be said with to be the day to pay by.
_DEAL_WITH_IT = when_used(
    r"\b(?:pay(?:s|ing|ment|ments|able)?|paid|remit\w*|settl\w+|(?:the\s+)?money|cheques?|checks?|cash|transfer|wire|zelle|venmo|funds?|deposit|process\w*|approv\w+|enter(?:ed)?|code|book|fund|"
    r"(?:payment\s+|pay\s+|your\s+|the\s+next\s+|\w+day'?s\s+)run|need(?:ed)?\s+(?:it|this|that|them)|clear\s+(?:the|this|our)\s+balance|(?:sort|get|put|have|take\s+care\s+of)\s+(?:\w+\s+){0,2}?(?:it|this|that|them|one)\b|(?:it|this)\s+(?:goes|to\s+go)\s+out|due(?!\s+(?:for|to)\b)|"
    # What stops if it isn't paid, or when the card is tried again.
    r"is\s+(?:the|our|your)\s+(?:final\s+)?(?:deadline|cut-?\s?off|last\s+day)|(?:deadline|last\s+day)\s+is|cut-?\s?off(?:\s+(?:date|day|time))?\s+is|(?:be|is|are|get)\s+(?:suspended|disconnected|terminated|cancell?ed|shut\s+off|cut\s+off|turned\s+off)|your\s+account\s+(?:closes|will\s+(?:be\s+closed|close))|"
    r"(?:keep|have|lose)\s+(?:your\s+)?access|(?:access|service|account|plan)\s+(?:ends|stops|until)|try\s+(?:it\s+|the\s+card\s+|again\s+)?again|update\s+(?:your\s+|the\s+)?(?:payment|card)|"
    r"(?:would|will)\s+be\s+(?:good|great|ideal|perfect|best)(?=\W*$))\b",
    re.IGNORECASE,
)
# Something else that comes, happens, ships, closes or was: its day is its own.
_ANOTHER_THING = when_used(
    r"\b(?:coming|comes|arriv\w+|follow\w*|ship\w*|deliver\w*|clos\w+|open\w*|start\w*|begin\w*|happen\w*|leav\w+|collect\w*|send(?:ing)?\s+(?:you|the\b)|emailed|will|was|were|finish\w*|meet\w*|party|holiday|"
    r"away|see\s+you|year[- ]end|month[- ]end|apply|applies)\b",
    re.IGNORECASE,
)
_HERE_IT_IS = when_used(r"\b(?:please\s+(?:find|see)\b[^,;.]{0,40}|(?:invoice|bill)\s+(?:is\s+)?(?:attached|enclosed))", re.IGNORECASE)


def _day_for_money(own: str, day: str | None, read_from: date, day_asked) -> bool:
    """Whether a day is said of paying or dealing with the bill: by the part of the sentence that names it, or, where
    that part is only the day ("by Friday please"), by the rest of the sentence."""
    if day is None:
        return False
    said_any = False
    for sentence in _sentences(own):
        for piece in re.split(r"[;,]|\s[-\u2013\u2014]\s|\b(?:and|but)\s+(?=(?:the|our|we|i|your)\b)", sentence):
            if day not in (day_asked(piece), the_day(piece, as_of=read_from)):
                continue
            said_any = True
            if _DEAL_WITH_IT.search(piece):
                return True
            rest = _HERE_IT_IS.sub(" ", sentence)
            if not _ANOTHER_THING.search(piece) and (_DEAL_WITH_IT.search(rest) or re.search(r"\bplease\b|\bkindly\b", rest, re.IGNORECASE)):
                return True
    return not said_any and bool(_DEAL_WITH_IT.search(own)) and not _ANOTHER_THING.search(own)


_NEEDED_BY = when_used(r"\s*(?:(?:I|we)\s+)?need\s+(?:it|this|that|them|those)\s+(?:back\s+)?(by\s[^.?!\n]{2,30})", re.IGNORECASE)


# Said outright of the email passed on: a footer about phishing, or "is this a scam?", says nothing of it.
_PHISHING_SAID_RE = when_used(r"\b(?:is|was|looks\s+like|seems\s+like)\s+(?:a\s+)?phishing\b|\bphishing\s+attempt\b|^\W*phishing\s*(?:[-–—:,.!]|$)", re.IGNORECASE)
_FRAUD_SAID_RE = when_used(r"\b(?:this|it|that)(?:'s|\s+is|\s+was)\s+(?:a\s+)?fraud(?:ulent)?\b|\bfraud\s+attempt\b|\bthey\s+never\s+sent\s+(?:this|it|that)\b", re.IGNORECASE)
_NOT_SURE_RE = when_used(r"\?\W*$|\b(?:if|whether|not\s+(?:sure|certain)|unsure|(?:do\s+not|don'?t)\s+think)\b", re.IGNORECASE)


def _says_scam(own: str) -> bool:
    """Whether the sender's own words say the email they pass on was a scam."""
    from controller_inbox.fraud import DISAVOW_RE

    for sentence in mail_words.sentences(normalize_text(own)):
        if _NOT_SURE_RE.search(sentence):
            continue
        said = DISAVOW_RE.search(sentence)
        if (said and said.group(0).lower() != "phishing") or _PHISHING_SAID_RE.search(sentence) or _FRAUD_SAID_RE.search(sentence):
            return True
    return False


def _title_from_sentence(sentence: str) -> str:
    cleaned = re.sub(r"^(hi|hello|good\s+(?:morning|afternoon)|team)[,:\s]+", "", sentence, flags=re.I)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > 140:
        cleaned = cleaned[:137] + "..."
    return cleaned[0].upper() + cleaned[1:] if cleaned else sentence


def _due_priority(due: str | None, as_of: date, fallback: Importance) -> Importance:
    if not due:
        return fallback if fallback != Importance.LOW else Importance.MEDIUM
    try:
        days = (date.fromisoformat(due) - as_of).days
    except ValueError:
        return fallback
    # A close due date raises the priority; it never lowers what the email already earned.
    if days <= 2:
        return max(fallback, Importance.HIGH, key=_RANK.index)
    if days <= 7:
        return max(fallback, Importance.MEDIUM, key=_RANK.index)
    return fallback


_RANK = [Importance.LOW, Importance.MEDIUM, Importance.HIGH, Importance.CRITICAL]


def _month_end(as_of: date) -> date:
    if as_of.month == 12:
        nxt = date(as_of.year + 1, 1, 1)
    else:
        nxt = date(as_of.year, as_of.month + 1, 1)
    return date.fromordinal(nxt.toordinal() - 1)


def _days_to_month_end(as_of: date) -> int:
    return (_month_end(as_of) - as_of).days


# In a month's first days the month before is being closed.
CLOSING_DAYS = 10


def _close_due(as_of: date) -> str:
    """The day close work is due: five working days on while last month is being closed, else the end of this month."""
    if as_of.day > CLOSING_DAYS:
        return _month_end(as_of).isoformat()
    day, left = as_of, 5
    while left:
        day += timedelta(days=1)
        left -= day.weekday() < 5
    return day.isoformat()


def received_day(received_at, tz: tzinfo | None = None, *, fallback: date | None = None) -> date:
    """The day a message arrived where the user is.

    Relative dates in the message text ("by Friday") are anchored to this day. A timestamp
    without a zone is UTC; a blank or malformed one gives ``fallback`` (default: today).
    """
    zone = tz or timezone.utc
    received = received_at if isinstance(received_at, datetime) else parse_stamp(received_at)
    try:
        if received is not None:
            return aware_utc(received).astimezone(zone).date()
    except OverflowError:  # the first or last moment a datetime can hold, moved to another zone
        pass
    return fallback or datetime.now(zone).date()


def local_today(tz: ZoneInfo, now: datetime | None = None) -> date:
    current = now or datetime.now(tz)
    if current.tzinfo is None:
        current = current.replace(tzinfo=tz)
    return current.astimezone(tz).date()
