"""Fast script drafts, and the reading the local model is allowed to file.

Scripts pull text, amounts, dates, and file types. They also place every
message in a folder so the morning board works before Bionic has run.
The model is the reader when it is on. A payment-instruction warning cannot
be filed as informational or reference, and it cannot lose the phone-verify
action.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone, tzinfo
from functools import cached_property

from controller_inbox import answer_check, documents, table_lookup, trick_shapes
from controller_inbox.actions import BANK_CHANGE_HELD, CARRIED_SUMMARY, FOLLOWS_SUMMARY, HANDING_ON_RE, HELD_FOR, VERIFY_TITLE, held_words, received_day, tasks_before
from controller_inbox.classify import QUOTE_START_RE, read_part
from controller_inbox.clock import day_words
from controller_inbox.extract import extraction_failed, on_show, reads_as_credit
from controller_inbox.file_kinds import not_read
from controller_inbox.fraud import READ_CUT, attachments_locked, subject_for_model
from controller_inbox.models import (
    ASKED_FOR_BY,
    CHECK_CANCELLED,
    CHECK_CREDIT,
    CHECK_SAID,
    DOCUMENT_LABELS,
    EVERYDAY_CATEGORIES,
    FILED,
    FOLDERS,
    MODEL_SAID,
    ActionItem,
    ActionStatus,
    DocumentType,
    EmailRecord,
    Importance,
    plain_reasons,
)
from controller_inbox.patterns import when_used

# Per attachment in the overnight packet: the section list, the opening, and what matches the email.
PACKET_FILE_CHARS = 1500

REFERENCE_CATEGORIES = {
    DocumentType.BANK_STATEMENT,
    DocumentType.BANK_RECONCILIATION,
    DocumentType.PURCHASE_ORDER,
    DocumentType.CONTRACT,
    DocumentType.INSURANCE,
    DocumentType.SPREADSHEET,
    DocumentType.IMAGE_SCAN,
    DocumentType.PACKING_SLIP,
    DocumentType.NOTIFICATION,
}

ACTION_CATEGORIES = {
    DocumentType.REPLY_NEEDED,
    DocumentType.APPROVAL_REQUEST,
    DocumentType.AP_INVOICE,
    DocumentType.AR_INVOICE,
    DocumentType.CREDIT_MEMO,
    DocumentType.TAX_DOCUMENT,
    DocumentType.AUDIT_REQUEST,
    DocumentType.WIRE_ACH_REQUEST,
    DocumentType.EXPENSE_REPORT,
    DocumentType.PAYROLL,
    DocumentType.REMITTANCE_ADVICE,
    DocumentType.VENDOR_STATEMENT,
    DocumentType.PAYMENT_INSTRUCTION_CHANGE,
}

INFO_CATEGORIES = {DocumentType.NEWSLETTER, DocumentType.INTERNAL_FYI, DocumentType.MEETING}

# Script tasks that guard a payment ("call before paying", "check this isn't a double entry"), or say that an email
# couldn't be read: the model's reading adds its own tasks but never takes these away.
SAFEGUARD_SOURCES = {"caution_rule", "duplicate_rule", "pay_app_rule", "not_read_rule"}

FRAUD_SUMMARY = (
    "Possible payment-instruction fraud — verify by phone before anything else. "
    "Do not change bank details or pay from this email."
)


class ReadingRefused(ValueError):
    """The message was corrected by the user, so a model reading may not replace it."""


def script_folder(category: DocumentType, importance: Importance, flags: list[str]) -> str:
    if "fraud_risk" in flags or category == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        return "important"
    if "not_read" in flags:
        return "important"  # what it asks isn't known: only Outlook opens it
    if {"bank_change_caution", "gift_card_request", "call_first", "follows_held_mail"} & set(flags):
        return "important"  # there is a call to make before any money goes
    if category != DocumentType.NEWSLETTER and {"asks_you", "act_by", "answers_you", "pay_list"} & set(flags):
        return "important"  # whatever it is about, someone waits for the reader
    if "worth_a_look" in flags:
        return "important"  # the rules saw nothing to do, and its words read otherwise (worth_a_look.py)
    if "for_information" in flags and category in ACTION_CATEGORIES:
        return "informational"
    if "vendor_form" in flags and category == DocumentType.TAX_DOCUMENT:
        return "informational"
    if category == DocumentType.MEETING and importance in {Importance.CRITICAL, Importance.HIGH}:
        return "important"
    if category in INFO_CATEGORIES:
        return "informational"
    if category == DocumentType.WORKPAPER and "month_end" in flags:
        return "important"
    if category == DocumentType.CONTRACT and "deadline" in flags:
        return "important"  # it renews by itself unless you say no in time
    if category in REFERENCE_CATEGORIES or category == DocumentType.WORKPAPER:
        return "reference"
    if category in ACTION_CATEGORIES or importance in {Importance.CRITICAL, Importance.HIGH}:
        return "important"
    return "informational"


def script_summary(email: EmailRecord, said: str | None = None) -> str:
    """One line on the email (``_line``), then the files of it that couldn't be read, so Today and the digest say so."""
    line = _line(email, said)
    if (
        {"fraud_risk", "carries_held_mail", "follows_held_mail", "bank_change_caution", "gift_card_request", "not_read"} & set(email.flags)
        or email.category in {DocumentType.PAYMENT_INSTRUCTION_CHANGE, DocumentType.NEWSLETTER, DocumentType.NOTIFICATION}
        or trick_shapes.words_for(email.flags)
    ):
        return line
    if why := _why_no_amount(email):
        line = f"{line}{'' if line.endswith(('.', '!', '?', '…')) else '.'} {why}".lstrip(". ")
    unread = names_not_read(email)
    if not unread:
        return line
    what, them = (unread[0], "it") if len(unread) == 1 else (f"{len(unread)} of its files", "them")
    end = "" if line.endswith((".", "!", "?", "…")) else "."
    return f"{line}{end} Couldn't read {what}: open {them} to check.".lstrip(". ")


def names_not_read(email: EmailRecord) -> list[str]:
    """The names of an email's files that weren't read: empty, damaged, or a zip with files left in it."""
    unread = []
    for att in email.attachments:
        unread += _damaged_inside(att.extracted_text)
        if extraction_failed(att.extracted_text) or not_read(att.extracted_text) or _left_packed(att.extracted_text) or (not att.size_bytes and not (att.extracted_text or "").strip()):
            unread.append(att.filename)
    return unread


def _left_packed(text: str) -> bool:
    """A zip's own text, naming a file left in it: locked, too deep, too large or too many (``extract.zip_text``).
    Damaged ones are named one by one (``_damaged_inside``)."""
    return (text or "").startswith("[Zip file with ") and any(not line.endswith(" (damaged)") for line in text.splitlines()[1:])


_DAMAGED_ENTRY = when_used(r"(?m)^- (.+) \(damaged\)$")


def _damaged_inside(text: str) -> list[str]:
    """The files a zip's own text says are damaged, so weren't unpacked (``extract.zip_text``)."""
    text = text or ""
    return _DAMAGED_ENTRY.findall(text) if text.startswith("[Zip file with ") else []


_A_TOTAL = r"(?:grand total|invoice total|total ttc|total(?: amount)?(?: due)?|amount due|balance due)"
_CELL_NAME = r"[A-Z]{1,3}\d{1,7}"
# A total a sheet shows only as its formula: after its label (blank cells between them), or under it as a heading.
_NAMED_CELL = _CELL_NAME + r"(?: \([^)\n]*\))?:[ \t]*"
_TOTAL_UNWORKED = when_used(
    r"(?im)(?:(?:^|\|)[ \t]*" + _NAMED_CELL + _A_TOTAL + r"[ \t]*:?[ \t]*(?:\|[ \t]*" + _NAMED_CELL + r"not listed[ \t]*)*\|[ \t]*" + _NAMED_CELL
    + r"|(?:^|\|)[ \t]*" + _CELL_NAME + r" \(" + _A_TOTAL + r"\):[ \t]*)=[^|\n]*(?=\||$)"
)
# A credit's total in brackets: "Total Credit (405.94)".
_CREDIT_IN_BRACKETS = when_used(
    r"(?i)(?<![\w-])(?<!sub )(?:credit total|total(?: credit)?(?: amount)?|amount of credit)[ \t]*:?[ \t]*"
    r"(?:\|[ \t]*(?:" + _CELL_NAME + r"(?: \([^)\n]*\))?:[ \t]*)?)?\([ \t]*([$€£]?[ \t]?\d[\d,]*\.\d\d)[ \t]*\)"
)


def _why_no_amount(email: EmailRecord) -> str:
    """Why a bill or credit memo shows no amount, where its files say why."""
    bills = {DocumentType.AP_INVOICE, DocumentType.AR_INVOICE, DocumentType.CREDIT_MEMO}
    if email.category not in bills or email.extracted.primary_amount is not None:
        return ""
    texts = [(att.filename, on_show(att.extracted_text or "")) for att in email.attachments]
    for name, text in texts:
        if _TOTAL_UNWORKED.search(text):
            return f"No amount: the total in {name} is a formula with no saved value. Open it, save it and ask for that copy."
    for _name, text in texts:
        if reads_as_credit(text) and len(found := set(_CREDIT_IN_BRACKETS.findall(text))) == 1:
            return f"No amount to pay: it is a credit of ({found.pop()})."
    return ""


def _line(email: EmailRecord, said: str | None) -> str:
    """One line on the email. ``said``: what its sender wrote, where that is known better than from the text itself (an
    email that passes on a held one)."""
    if "fraud_risk" in email.flags or email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE:
        return held_words(email.flags).summary
    if "carries_held_mail" in email.flags:
        if any(item.source == "caution_rule" and item.status != ActionStatus.DONE for item in email.actions):
            return CARRIED_SUMMARY
        lead = lead_sentence(email.body_text if said is None else said)
        return f"{lead} (Passes on an email held as possible payment fraud.)".strip()
    if "follows_held_mail" in email.flags:
        return FOLLOWS_SUMMARY
    if "paid_another_way" in email.flags:
        return "Asks for payment to go another way than before. Confirm by phone with a number you already have before any money or bank details are sent."
    if "bank_change_caution" in email.flags:
        return "Bank details may have changed. Confirm by phone with a number you already have before any payment."
    if "not_read" in email.flags:
        return lead_sentence(email.body_text)
    if "gift_card_request" in email.flags:
        return "Asks for gift cards. Call the person on a number you already have before you buy any or send codes."
    from controller_inbox import statements

    if trick := trick_shapes.words_for(email.flags):
        return trick.summary
    label = DOCUMENT_LABELS.get(email.category, email.category.value)
    lead = lead_sentence(email.body_text)
    # A certificate's figures are limits of cover, not an amount to show.
    has_facts = bool(email.extracted.primary_invoice or email.extracted.primary_amount is not None) and email.category != DocumentType.INSURANCE
    if email.category in {DocumentType.NEWSLETTER, DocumentType.NOTIFICATION}:
        who = email.sender_name or email.sender_email or "an automated sender"
        return f"{label} from {who}: {email.subject}".strip()
    if lead and (email.category in EVERYDAY_CATEGORIES or not has_facts):
        if email.category in {DocumentType.OTHER, DocumentType.INTERNAL_FYI}:
            return lead
        return f"{label}: {lead}"
    bits = [label]
    if email.extracted.several:
        bits = [email.extracted.invoice_label]
    elif email.category == DocumentType.VENDOR_STATEMENT:
        # The whole balance is not the first invoice's: it says how many there are instead.
        if invoices := statements.listed(email):
            bits.append(f"{invoices} {'invoice' if invoices == 1 else 'invoices'}")
    elif email.invoice_shown:
        bits.append(email.invoice_shown)
    amount = None if email.amount_unclear else email.extracted.primary_amount
    if amount is not None:
        balance = "balance " if email.category == DocumentType.VENDOR_STATEMENT and email.extracted.payable is not None else ""
        bits.append(balance + email.extracted.primary_amount_text)
    if email.due_day:
        bits.append(f"{'first due' if email.extracted.several else 'due'} {day_words(email.due_day)}")
    line = " · ".join(bits)
    if email.folder == "informational":
        return f"{line}. Nothing required unless you want it."
    if email.folder == "reference":
        return f"{line}. {FILED}"
    if "duplicate_invoice" in email.flags:
        return f"{line}. Possible duplicate — check before posting."
    if "missing_attachment" in email.flags:
        return f"{line}. The note says a file was attached, and none arrived."
    return line


_GREETING = when_used(
    r"^(?:(?:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening))\b[^.!?,\n]{0,40}[,!:.]?|"
    r"(?:team|all|folks|everyone|everybody)\s*[,!:.]?)\s*$",
    re.I,
)
# Several people greeted at once: "Hi Maya, Tom and Priya," and, on a line of its own, "Maya / Tom,".
_A_NAME = r"[A-Z][\w.'’-]{1,20}"
_NAMES_LINE = when_used(
    r"^(?:(?i:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening))\s+)?" + _A_NAME + r"(?:\s*(?:,\s*and|,|/|&|\sand)\s*" + _A_NAME + r"){1,8}\s*[,:!\u2014\u2013-]\s*$"
)
_NAMES_FIRST = when_used(
    r"^(?i:hi|hello|hey|dear|good\s+(?:morning|afternoon|evening))\s+" + _A_NAME + r"(?:\s*[,/]\s*" + _A_NAME + r"){0,8}\s*(?:,\s*and|/|&|\sand)\s*" + _A_NAME + r"\s*[,:!\u2014\u2013-]+\s*"
)
# A few words that are the whole answer, though they are short.
_ANSWER = when_used(
    r"^(?:approved|declined|denied|rejected|yes|no|not\s+yet|not\s+approved|(?:ok(?:ay)?|fine|good)\s+to\s+pay|do\s+not\s+pay|don['’]t\s+pay|agreed|confirmed|correct|done|paid|on\s+hold)[.!]?$", re.I
)
_THANKS = when_used(r"^(?:many\s+)?thank(?:s|\s+you)\b(?!.*\b(?:but|however|please|still|need|can|could|would|once|if|when|will|until|except)\b)[^?]*$", re.I)
_SIGNS_OFF = when_used(r"^(?:best|kind|warm|regards|sincerely|cheers|thank|thanks|sent\s+from|get\s+outlook)\b", re.I)
_FILLER = when_used(
    r"^(?:please\s+(?:find|see)\s+(?:the\s+)?attached|(?:see|find)\s+attached|"
    r"(?:i\s+)?hope\s+(?:you|this|all)|thanks?(?:\s+you)?(?:\s+(?:so\s+much|again))?[,.!]|"
    r"thank\s+you\s+for\s+your\s+(?:email|message|note)|happy\s+(?:monday|friday))",
    re.I,
)


def _says_more(sentence: str) -> bool:
    """Whether this is a sentence of its own after a thanks, not a name and a company under it."""
    return len(sentence) >= 15 and sentence[-1] in ".!?" and bool(re.search(r"\s[a-z]{2,}", sentence)) and not _SIGNS_OFF.match(sentence) and not _FILLER.match(sentence)


def lead_sentence(body: str, limit: int = 160) -> str:
    """The first real sentence of a message, without the greeting or the quoted thread."""
    text = read_part(body or "")
    quote = QUOTE_START_RE.search(text)
    if quote:
        text = text[: quote.start()]
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not _GREETING.match(line)]
    if lines and _NAMES_LINE.match(lines[0]) and not _ANSWER.match(re.split(r"[\s,]", lines[0])[0]):
        lines = lines[1:]
    if len(lines) > 1 and _ANSWER.match(lines[0]) and lines[0][-1] not in ".!":
        lines[0] += "."
    flat = re.sub(r"\s+", " ", " ".join(lines)).strip()
    flat = _NAMES_FIRST.sub("", flat, count=1)
    flat = re.sub(
        r"^(?:(?:hi|hello|hey|dear)(?:\s+[\w.'-]+){0,3}?|team|all|folks|everyone|everybody)\s*[,!:\u2014\u2013-]+\s*",
        "",
        flat,
        flags=re.I,
    )
    sentences = [sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", flat)]
    answer = f"{sentences[0]} " if _ANSWER.match(sentences[0]) else ""
    for at, sentence in enumerate(sentences):
        if len(sentence) >= 15 and not _FILLER.match(sentence):
            if at < 3 and _THANKS.match(sentence) and any(_says_more(later) for later in sentences[at + 1 : at + 4]):
                continue
            if answer:
                sentence = answer + sentence
            sentence = sentence[0].upper() + sentence[1:]
            return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"
    flat = flat[:limit]
    return flat[:1].upper() + flat[1:]


def assign_script_draft(email: EmailRecord, said: str | None = None) -> EmailRecord:
    email.folder = script_folder(email.category, email.importance, email.flags)
    email.summary = script_summary(email, said)
    if "user_trained" in email.flags:
        email.model_status = "corrected"
    else:
        email.model_status = "script_draft"
        if email.category_confidence < 0.55 and "needs_model" not in email.flags:
            email.flags.append("needs_model")
    return email


def build_packet(email: EmailRecord, corrections: list[dict] | None = None) -> dict:
    sender = (email.sender_email or "").lower()
    matched = []
    from controller_inbox.learn import subjects_alike
    from controller_inbox.senders import many_senders

    # From an address that passes on many companies' mail, only what was said of mail with this subject.
    any_subject = not (corrections and many_senders(email))
    for row in corrections or []:
        if (row.get("sender_email") or "").lower() == sender and sender and (any_subject or subjects_alike(row.get("subject") or "", email.subject)):
            matched.append(
                {
                    "category": row.get("corrected_category"),
                    "reason": row.get("reason"),
                    "subject": row.get("subject"),
                }
            )
    attachments = []
    locked = attachments_locked(email)
    focus = f"{email.subject} {(email.body_text or '')[:600]}"
    for att in email.attachments[:4]:
        text = (att.extracted_text or "").strip()
        note = "" if text else "No extractable text. Treat this as a scan and do not invent its contents."
        if locked:
            text, note = "", "Not read: this email is flagged as possible payment fraud."
        attachments.append(
            {
                "filename": att.filename,
                "script_type": att.document_type.value,
                "text": documents.excerpt(text, focus, PACKET_FILE_CHARS) if text else "",
                "note": note,
            }
        )
    return {
        "email_id": email.id,
        "subject": subject_for_model(email),
        "sender_name": email.sender_name,
        "sender_email": email.sender_email,
        "received_at": email.received_at,
        "body": (email.body_text or "")[:4000],
        "filenames": [att.filename for att in email.attachments],
        "attachments": attachments,
        "extracted": {
            "invoice_numbers": email.extracted.invoice_numbers[:8],
            "po_numbers": email.extracted.po_numbers[:8],
            "amounts": email.extracted.amounts[:8],
            "due_dates": email.extracted.due_dates[:8],
            "account_last4": email.extracted.account_last4[:4],
        },
        "script_draft": {
            "category": email.category.value,
            "folder": email.folder,
            "importance": email.importance.value,
            "summary": email.summary,
            "flags": email.flags,
            "note": "Hint from the fast tools. You decide the reading unless a fraud flag is present.",
        },
        "saved_corrections_for_sender": matched[:6],
    }


def overlay_reading(
    email: EmailRecord, parsed: dict, *, now: datetime | None = None, tz: tzinfo | None = None
) -> EmailRecord:
    """Apply a model reading onto a message.

    Fraud cannot be talked out of Important. A small model's summary that
    quotes an amount or a date not in the message is replaced by the script
    summary, a task that does is left out, a due date it made up is dropped,
    and a message with a task due within a week stays in Important. A deadline
    the scripts found stays on the task list when the model's tasks leave it out.
    """
    now = now or datetime.now(timezone.utc)
    # Today where the user is: what due dates and "within a week" are measured against.
    today = received_day(now, tz)
    script_line, unread_kind = email.summary, email.category
    category = _category(parsed.get("category"), email.category)
    importance = _importance(parsed.get("importance"), email.importance)
    folder = parsed.get("folder") if parsed.get("folder") in FOLDERS else email.folder or "informational"
    summary = _clean_sentence(_said(parsed.get("summary")) or email.summary or "")
    why = _clean_sentence(_said(parsed.get("why")) or "Local model reading", limit=300)
    guard_notes: list[str] = []
    message = _Message(email, tz=tz)
    if summary != script_line and (made_up := message.lacks(summary)):
        guard_notes.append(
            f"Kept the script summary: the model quoted {', '.join(made_up)}, which is not in the message."
        )
        summary = script_line
    if message.lacks(why):
        why = "Local model reading"

    fraud = _is_fraud(email)
    if category == DocumentType.PAYMENT_INSTRUCTION_CHANGE and not fraud:
        # The model alone cannot block an email: the fraud check found no bank-change request.
        category = email.category
        if "fraud_cleared" not in email.flags:
            email.flags = list(dict.fromkeys([*email.flags, "model_said_bank_change", "payment_caution"]))
            guard_notes.append(
                "The model read a bank-detail change that the fraud check did not flag. "
                "Confirm any bank change by phone before acting on it."
            )
    # A bill the scripts read from the message stays on Bills to pay: the message's own words can steer the model.
    if not fraud and email.category == DocumentType.AP_INVOICE and email.extracted.amounts and category not in (DocumentType.AP_INVOICE, DocumentType.PAYMENT_INSTRUCTION_CHANGE) and not any(
        item.document_type == DocumentType.AP_INVOICE for item in email.attachments  # an attached bill stays listed anyway
    ):
        category = DocumentType.AP_INVOICE
        guard_notes.append("Kept as an invoice to enter: the message states an amount. Change its category if it is no bill.")
    if fraud:
        if folder != "important" or importance != Importance.CRITICAL:
            guard_notes.append(
                f"Kept in Important as critical: possible payment-instruction fraud (the model said {folder}, {importance.value})."
            )
        folder = "important"
        importance = Importance.CRITICAL
        if category in INFO_CATEGORIES | {DocumentType.OTHER, DocumentType.MIXED}:
            category = (
                email.category
                if email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
                else DocumentType.PAYMENT_INSTRUCTION_CHANGE
            )
        email.flags = list(dict.fromkeys([*email.flags, "fraud_risk", "do_not_process"]))
    else:
        email.flags = [flag for flag in email.flags if flag != "needs_model"]

    email.category = category
    email.importance = importance
    email.importance_score = _score(importance, fraud)
    email.folder = folder
    email.summary = summary or script_summary(email)
    email.model_status = "bionic"
    email.category_confidence = max(email.category_confidence, 0.7)
    email.flags = [flag for flag in email.flags if flag != "needs_model"]
    # The day the message arrived where the user is: evening mail west of UTC is already tomorrow in UTC.
    as_of = received_day(email.received_at, tz)
    previous_actions = tasks_before(email)
    provided = parsed.get("actions")
    if isinstance(provided, list) and provided:
        made_up = []
        tasks = _actions_from_model(
            email.id, provided, as_of, now, known_dates=_known_dates(email), lacks=message.lacks, made_up=made_up,
            found_dates={item.due_date for item in previous_actions if item.due_date},
        )
        if made_up:
            guard_notes.append(
                f"Left out {len(made_up)} task(s) the model wrote with {', '.join(dict.fromkeys(sum(made_up, [])))}, which is not in the message."
            )
        if tasks:  # none it can use ("No action required"): the scripts' stay, as when it gives an empty list
            email.actions = _with_user_tasks(previous_actions, tasks, keep_open=bool(made_up), sender=email.sender_name)
        dropped = [item for item in email.actions if item.detail.startswith(_DATE_NOTE)]
        if dropped:
            guard_notes.append(
                f"Replaced {len(dropped)} due date(s) the model gave that are not in the message"
                + (" with the message's own date." if all(item.due_date for item in dropped) else ".")
            )
    if fraud:
        # Only the held email's own task is safe ("verify by phone", "don't buy gift cards"): anything else the
        # model suggests ("call them, then update the vendor record") could act on what it asks for.
        only = {held_words(email.flags).title, VERIFY_TITLE}
        verify = [item for item in email.actions if item.title in only] or [
            item for item in previous_actions if item.title in only
        ]
        dropped = [item for item in email.actions if item.title not in only]
        if dropped:
            guard_notes.append(
                f"Removed {len(dropped)} task(s): on a possible bank-detail change the only task is to verify by phone."
                if held_words(email.flags) is BANK_CHANGE_HELD else
                f"Removed {len(dropped)} task(s): on a held email the only task is “{held_words(email.flags).title}”."
            )
        email.actions = verify[:1] or [_verify_action(email, today, now)]
    elif "carries_held_mail" in email.flags:
        # Entering or paying it waits for the held email's check, whatever its sender asks and the model repeats.
        waiting = [item for item in email.actions if item.status == ActionStatus.OPEN and item.source not in SAFEGUARD_SOURCES
                   and HANDING_ON_RE.search(item.title)]
        if waiting:
            guard_notes.append(f"Left out {len(waiting)} task(s) to enter or pay: this passes on an email held as possible payment fraud.")
            email.actions = [item for item in email.actions if item not in waiting]
        if script_line and any(item.source in SAFEGUARD_SOURCES and item.status == ActionStatus.OPEN for item in email.actions):
            email.summary = script_line
    elif "follows_held_mail" in email.flags:
        # What its sender asks waits for the held email's check, however the model puts it.
        email.actions = [item for item in email.actions if item.source != "bionic" or item.status != ActionStatus.OPEN]
        email.folder = "important"
    elif "not_read" in email.flags:
        # The model was given only the sentence that says so.
        email.folder, email.category = "important", unread_kind
        email.summary = script_line
    elif email.folder != "important":
        soon = (today + timedelta(days=7)).isoformat()
        pressing = [
            item
            for item in email.actions
            if item.status == ActionStatus.OPEN and item.due_date and item.due_date <= soon
        ]
        if pressing:
            email.folder = "important"
            if email.importance == Importance.LOW:
                email.importance = Importance.MEDIUM
                email.importance_score = _score(Importance.MEDIUM, False)
            guard_notes.append(f"Kept in Important: “{pressing[0].title}” is due {day_words(pressing[0].due_date)}.")
    if not fraud and {"bank_change_caution", "gift_card_request", "follows_held_mail", *trick_shapes.TRICKS} & set(email.flags) and "carries_held_mail" not in email.flags and any(
        item.source == "caution_rule" and item.status != ActionStatus.DONE for item in email.actions
    ):
        email.summary = script_summary(email)  # the call to make, until it is made: not the model's line instead
    if fraud and not _warns(email.summary):
        words = held_words(email.flags)
        email.summary = FRAUD_SUMMARY if words is BANK_CHANGE_HELD else words.summary
        guard_notes.append("Replaced the model's summary with a fraud warning: it did not warn about the bank change."
                           if words is BANK_CHANGE_HELD else "Replaced the model's summary with the warning: it did not say why the email is held.")

    reasons = [item for item in plain_reasons(email.importance_reasons) if not item.startswith((MODEL_SAID, CHECK_SAID))]
    email.importance_reasons = [MODEL_SAID + why] + [CHECK_SAID + note for note in guard_notes] + reasons
    return email


def apply_bionic_reading(store, email_id: str, parsed: dict, tz: tzinfo | None = None) -> EmailRecord:
    """Save a model reading. A message the user corrected is never overwritten (``ReadingRefused``)."""
    def read(email: EmailRecord) -> None:
        if is_corrected(email):
            raise ReadingRefused(f"Message {email_id} was corrected by you; the model reading was not saved.")
        overlay_reading(email, parsed, tz=tz)

    if (email := store.change_email(email_id, read)) is None:
        raise KeyError(email_id)
    store.set_state(READ_CUT + email_id, "")  # what this reading was given isn't known
    return email


def is_corrected(email: EmailRecord) -> bool:
    return email.model_status == "corrected" or "user_trained" in email.flags


def _is_fraud(email: EmailRecord) -> bool:
    return "fraud_risk" in email.flags or email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE


def _category(value, fallback: DocumentType) -> DocumentType:
    try:
        return DocumentType(str(value))
    except ValueError:
        return fallback


def _importance(value, fallback: Importance) -> Importance:
    try:
        return Importance(str(value))
    except ValueError:
        return fallback


def _score(importance: Importance, fraud: bool) -> int:
    if fraud:
        return 100
    return {
        Importance.CRITICAL: 90,
        Importance.HIGH: 72,
        Importance.MEDIUM: 48,
        Importance.LOW: 18,
    }[importance]


_DATE_NOTE = "Model suggested due"
# A piece of the reply format sent back as it was given ("<one sentence>"), not filled in.
_NOT_FILLED_IN = when_used(r"\s*<[^<>]{1,40}>?\s*")


def _said(value) -> str:
    """What the model wrote in a field, "" when it isn't words or it only sent the reply format back."""
    text = value if isinstance(value, str) else ""
    return "" if _NOT_FILLED_IN.fullmatch(text) else text


def _clean_sentence(value, *, limit: int = 240) -> str:
    text = re.sub(r"[*_`#>]+", "", str(value or ""))
    text = " ".join(text.split())
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return text


_WARN_PHONE = when_used(r"\b(?:phone|call|known\s+number|number\s+on\s+file)\b", re.I)
_WARN_HOLD = when_used(
    r"\b(?:do\s+not|don'?t|never)\s+(?:pay|change|update|release|send|wire|act)\b|\bbefore\s+(?:any|paying|a)\s+payment\b",
    re.I,
)


def _warns(summary: str) -> bool:
    """A fraud summary must say to phone and not to pay or change anything; "verify" alone is not a warning."""
    text = summary or ""
    return text in {FRAUD_SUMMARY, *(words.summary for words in HELD_FOR.values())} or bool(_WARN_PHONE.search(text) and _WARN_HOLD.search(text))


_CODES = r"USD|EUR|GBP|CAD|CDN|MXN|AUD|NZD|CHF|JPY"
_CODE_THEN_FIGURE = when_used(rf"\b({_CODES})(?=\d)", re.I)
_MONEY_BEFORE = when_used(rf"(?:\b(?:{_CODES})|(?:\b(?:US|CA?|MX|AU?|NZ))?[$€£¥])\s?$", re.I)
_MONEY_AFTER = when_used(rf"\s?(?:(?:{_CODES}|dollars?|euros?|pounds?)\b|[€£¥])", re.I)
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_NAMES_A_DAY = when_used(r"\b(mon|tue|wed|thu|fri|sat|sun)(?:s|nes|rs|ur|urs)?(?:day)?s?\b", re.I)
_DAYS_ON = when_used(r"\b(\d{1,3})[ -](?:\w{1,12} )?(day|week)s?\b", re.I)  # "within 10 business days", "2 weeks"
_MONTH_ENDS = when_used(r"\bend of\b|\b(?:month|year|quarter)[ -]?end\b|\bEO[MY]\b", re.I)
_THE_NTH = when_used(r"\b(\d{1,2})(?:st|nd|rd|th)\b", re.I)


# An invoice or order number as a task or a summary names it: "invoice INV-9913", "PO #4411".
_NUMBER_NAMED = when_used(r"(?i)\b(?:invoice|inv|bill|PO)\b[.:]?\s*(?:(?:#|no\.|number)\s*)?((?:[A-Z]{1,6}-?|(?-i:[A-Z]{1,6}) )?\d{3}[\w-]*)")


class _Message:
    """What an email says, in its own words and its files', for checking what the model wrote about it. Worked out when
    first asked for, and once: a file can be long."""

    def __init__(self, email: EmailRecord, *, tz: tzinfo | None = None, also: str = ""):
        self.email, self.tz = email, tz
        self.parts = [part for part in (email.subject, email.body_text, also, *(att.extracted_text for att in email.attachments)) if part]

    @cached_property
    def amounts(self) -> list[float]:
        found = [*self.email.extracted.amounts, self.email.extracted.primary_amount]
        for att in self.email.attachments:
            found += att.extracted_fields.amounts
        return [float(value) for value in found if value is not None]

    @cached_property
    def figures(self) -> answer_check.Grounding:
        return answer_check.Grounding(self.parts)

    @cached_property
    def days(self) -> set[str]:
        """Its dates as month/day ("10/12"): the ones written in it, both ways round (05/10 is October 5 where the day
        comes first), and the days it names another way ("by Friday", "within 10 days")."""
        found = {key for part in self.parts for key in table_lookup.date_keys(part)}
        found |= {"/".join(reversed(key.split("/"))) for key in found}
        stated = {*_known_dates(self.email), *(item.due_date or "" for item in self.email.actions)}
        days = {date.fromisoformat(day) for day in stated if _iso_date(day)}
        arrived = min(max(received_day(self.email.received_at, self.tz), date(1980, 1, 1)), date(9000, 1, 1))
        around = [arrived + timedelta(days=n) for n in range(-7, 15)]
        days |= {day for day in around if abs((day - arrived).days) <= 1}
        named = {match.group(1).lower() for part in self.parts for match in _NAMES_A_DAY.finditer(part)}
        days |= {day for day in around if _WEEKDAYS[day.weekday()] in named}
        for part in self.parts:
            for match in _DAYS_ON.finditer(part):
                days.add(arrived + timedelta(days=int(match.group(1)) * (7 if match.group(2).lower() == "week" else 1)))
        return found | {f"{day.month}/{day.day}" for day in days}

    @cached_property
    def nth(self) -> set[str]:
        """The days of the month it names alone ("the 15th"); the last ones when it says "the end of the month"."""
        found = {match.group(1).lstrip("0") for part in self.parts for match in _THE_NTH.finditer(part)}
        if any(_MONTH_ENDS.search(part) for part in self.parts):
            found |= {"28", "29", "30", "31"}
        return found

    def lacks(self, text: str) -> list[str]:
        """The figures, dates and invoice numbers in ``text`` that the email doesn't have, as written there ("$18,250.00",
        "Oct 30", "INV-9913")."""
        return [*self.lacks_amounts(text), *self.lacks_dates(text), *self.lacks_numbers(text)]

    def lacks_numbers(self, text: str) -> list[str]:
        named = [match.group(1) for match in _NUMBER_NAMED.finditer(text or "")]
        if not named:
            return []
        files = [att.filename for att in self.email.attachments]
        written = " ".join([*self.parts, *files, *self.email.extracted.invoice_numbers, *self.email.extracted.po_numbers])
        written += " " + re.sub(r"(?<=\d)[ ,-](?=\d)", "", written)  # "1200" of $1,200.00, "774410" of PO 77-4410
        return [number for number in named if any(digits not in written for digits in re.findall(r"\d{3,}", number))]

    def lacks_amounts(self, text: str) -> list[str]:
        text = _CODE_THEN_FIGURE.sub(r"\1 ", text or "")
        invented = []
        for number in answer_check.numbers_in(text):
            before, after = _MONEY_BEFORE.search(text[max(0, number.start - 6): number.start]), _MONEY_AFTER.match(text, number.end)
            if not (number.money or before or after):  # not said to be money: a figure worth checking all the same?
                exact = number.percent or "," in number.shown or "." in number.shown
                if not exact or not answer_check._is_claim(text, number):
                    continue
            if self.figures.has(replace(number, money=True) if before or after else number):
                continue
            rounded = number.tolerance >= 50  # "$48k", "$1.2M"
            if any(abs(number.value - item) <= (max(0.06 * item, 1) if rounded else number.tolerance + 1e-9) for item in self.amounts):
                continue
            invented.append(((before.group(0) if before else "") + number.shown + (after.group(0) if after else "")).strip())
        return invented

    def lacks_dates(self, text: str) -> list[str]:
        invented = []
        for key in dict.fromkeys(table_lookup.date_keys(text or "")):
            month, day = key.split("/")
            if key not in self.days and day not in self.nth:
                invented.append(day_words(f"2000-{int(month):02d}-{int(day):02d}").split(",")[0])
        return invented


def ungrounded_amounts(text: str, email: EmailRecord, *, also: str = "") -> list[str]:
    """The amounts in what the model wrote about the email (in any currency, with its mark or code before or after the
    figure), its percentages and its other figures written with thousands or decimals, that the message itself doesn't
    have. ``also``: other text they may come from (what the user asked a draft to say)."""
    return _Message(email, also=also).lacks_amounts(text)


def _known_dates(email: EmailRecord) -> set[str]:
    dates = {*email.extracted.due_dates, email.due_day or ""} - {""}
    for att in email.attachments:
        dates.update(att.extracted_fields.due_dates)
    return dates


def _task_words(title: str) -> set[str]:
    return set(re.findall(r"[a-z0-9][a-z0-9$,.\-]*[a-z0-9]|[a-z0-9]", title.lower()))


_SMALL_WORDS = {"a", "an", "and", "the", "this", "please", "for", "from", "to", "of"}


def _same_purpose(model: ActionItem, script: ActionItem) -> bool:
    """The model's task is the script's under its own words: the same title, nearly the same words, or the script's
    with some left out, and every number in it (an invoice number, an amount) also in the script's title. "Pay invoice
    INV-7741" is not "Code and enter invoice INV-7741", so a paid invoice's entry task isn't ticked by mistake."""
    ours, theirs = _task_words(model.title), _task_words(script.title)
    if ours == theirs:
        return True
    numbers = {word for word in ours if any(ch.isdigit() for ch in word)}
    if not ours or not numbers <= theirs:
        return False
    # "Enter the invoice INV-7741": only with the number, as "Enter the invoice" could be any of several.
    return len(ours & theirs) / len(ours | theirs) >= 0.6 or (bool(numbers) and len(ours - _SMALL_WORDS) > 1 and ours - _SMALL_WORDS <= theirs)


def _names_numbers(named: str, title: str) -> bool:
    """Whether ``named`` names the invoice of the task ``title`` ("Code and enter invoice INV-7001 ($100.00)")."""
    head = re.sub(r"\([^()]*\)$", "", title)
    if title.startswith(("Code and enter", "Pay back", "Pay what", "Check ")):
        # Digits in a subject ("October 2026 cleaning") or in a sender's name are not the bill's number.
        head = re.sub(r"\bfrom .*?(?= for account |$)", "", head.split(": ", 1)[0])
    number = next((word for word in head.split() if any(ch.isdigit() for ch in word)), "")
    return bool(number) and re.search(rf"(?<![\w-]){re.escape(number)}(?![\w-])", named, re.I) is not None


# A task that enters or pays a bill, however it is worded ("Pay the Oakfield invoice"), and one that says not to
# or is about something else to do with it (a call, a dispute).
_DOES_THE_BILL = when_used(
    r"(?i)^\W*(?:please\s+)?(?:(?:review|check|verify)\s+and\s+)?"
    r"(?:pay|approve|enter|code|post|process|schedule|book|record|settle|review|submit|arrange|initiate|issue|add|remit|complete|key\s+in|payment(?=\s+(?:of|to|for|due)\b)|(?:make|send)(?=\s+(?:the\s+|a\s+)?payment))\b"
)
_BILL_WORD = when_used(r"(?i)\b(?:invoice|inv|bill|payment|balance)\b")
_PAY_A_NAME = when_used(r"^\W*(?:[Pp]lease\s+)?[Pp]ay\s+[A-Z][\w&'.-]*(?:\s+[A-Z][\w&'.-]*)*\W*$")  # "Pay Quill"
# "Make sure it gets paid" asks for the payment; it doesn't say it was made.
_TO_GET_PAID = when_used(r"(?i)^(\W*(?:ensure|make\s+sure|get)\b.*?)\bpaid\b")
_NOT_TO = when_used(
    r"(?i)\b(?:no(?!\.|:|\s*[#\d])|not|never|nothing|already|ignore|disregard|delete|remove|skip(?!\s+hire)|cancel\w*|void|without(?!\s+(?:delay|fail))"
    r"|(?<!avoid\sa\s)stop|hold|withhold|dispute\w*|attention|meeting(?![ -]room)|(?<!conference\s)call(?![ -]?outs?\b)|scam"
    r"|fraud(?!\s+(?:monitoring|protection|detection|prevention))\w*|paid|as\s+done)\b|n['’]t\b"
)


_COMPANY_END = when_used(r"(?i)(?<!\W)\W+(?:ltd|limited|llc|inc|co|plc)\W*$")


def _says_not_to(title: str, sender: str) -> bool:
    """Whether ``title`` says not to, or is about something else. Words in the sender's own name ("Peak Stop Signs")
    are a name, not an instruction."""
    name = _COMPANY_END.sub("", sender).strip()
    if len(name.split()) > 1:
        title = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "them", title, flags=re.I)
    return bool(_NOT_TO.search(_TO_GET_PAID.sub(r"\1", title)))


def _does_bill(title: str, script: str) -> bool:
    """Whether ``title`` enters or pays the bill of the task ``script``: it says invoice, bill or payment, or its amount,
    or is only "Pay" and a name."""
    if _PAY_A_NAME.search(title):
        return True
    if not (_DOES_THE_BILL.search(title) or _TO_GET_PAID.search(title)):
        return False
    figure = re.search(r"\(([^()]*)\)$", script)
    amounts = {number.value for number in answer_check.numbers_in(figure.group(1))} if figure else set()
    return bool(_BILL_WORD.search(title)) or any(number.value in amounts for number in answer_check.numbers_in(title))


# How a task to enter or pay a bill begins: "Pay ...", "Review, code and enter ...", "Please issue payment ...".
_LEAD = r"\W*(?:(?:please|kindly|urgent)\W+)?(?:(?:review|check|verify|code)(?:\s*,\s*(?:and\s+)?|\s+and\s+))*"
_PAYS = when_used(_LEAD + r"(?:(?:pay|remit|settle)\b(?!\s+attention)|payment\s+(?:of|for|to|due)\b)", re.I)
_ENTERS = when_used(
    _LEAD + r"(?:(?:enter|code|key\s+in|book|post|record|log|process|approve|submit|apply)\b"
    r"|add\s+(?:(?:the|this)\s+)?(?:[\w'-]+\s+){0,2}?(?:invoice|bill)\b"
    r"|(?:schedule|release|send|make|arrange|initiate|issue|authori[sz]e|prepare|complete|set\s+up|queue)\b(?=.*\bpayments?\b)"
    r"|(?:ensure|make\s+sure|get)\b(?=.*\b(?:paid|payment|approved|entered|coded)\b)"
    r"|review\b(?=.*\b(?:for\s+(?:payment|approval|entry|coding|processing)|and\s+(?:pay|enter|code|approve))\b))",
    re.I,
)
_A_BILL = when_used(r"\b(?:invoices?|inv|bills?|payments?|credit|application|AP)\b", re.I)
# Speaks of a payment without being the work: it was paid already, or it is about a call or a confirmation.
_ONLY_ABOUT_IT = when_used(
    r"\b(?:as|already|been|was)\s+paid\b|^\W*(?:check|verify)\b.*\bpaid\b|\b(?:a|the)\s+(?:call(?![ -]?outs?\b)|meeting(?![ -]room))\b"
    r"|\b(?:payment\s+(?:confirmation|receipt|status|terms|details|history|information)|remittance\s+advice)\b"
    r"|^\W*send\b.*\bpayment\s+(?:reminder|query)\b",
    re.I,
)


def _enters_or_pays(task: ActionItem, old: ActionItem) -> bool:
    """Whether the model's ``task`` is to enter or pay what the task ``old`` is to enter. "Mark it as paid" is not."""
    if _ONLY_ABOUT_IT.search(task.title):
        return False
    if _PAYS.match(task.title):
        return True
    if not _ENTERS.match(task.title):
        return False
    figure = re.search(r"\(([^()]*\d)\)$", old.title)  # "Enter Quill's $75.00": the bill by its amount
    return bool(_A_BILL.search(task.title) or _names_numbers(task.title, old.title) or (figure and figure.group(1) in task.title))


def _with_user_tasks(previous: list[ActionItem], model: list[ActionItem], *, keep_open: bool = False, sender: str = "") -> list[ActionItem]:
    """The model's tasks, with what the user did with the ones they had kept. A model task for the same purpose
    as an earlier one keeps its id and status (done stays done, snoozed stays snoozed), a snoozed or finished task
    the model doesn't repeat is kept, so is the task to enter one of several invoices it leaves out, and a payment safeguard ("Confirm the bank-detail change by phone before
    paying") stays at the top.

    A deadline is never lost to the model's reading: an open task with a due date stays too, unless one of the model's
    is due that day. The task to enter an invoice gives way only to one that enters or pays it (due that day, when the
    invoice's has a date). When the model names no date for the same task, or for the same invoice, its task gets the earlier
    one's. ``keep_open``: some of the model's tasks were left out, so nothing says it covered the others: every open
    task stays."""
    claimed: dict[str, ActionItem] = {}
    out: list[ActionItem] = []

    def stands_for(item: ActionItem, old: ActionItem) -> ActionItem:
        claimed[old.id] = old
        # The day the scripts read beside "due" counts over a later one the model took from elsewhere in the message.
        due = min(day for day in (item.due_date, old.due_date) if day) if item.due_date or old.due_date else None
        # The task to enter a bill stays known as one: the day its terms come to is read from it (``due_day``).
        source = old.source if old.source == "invoice" else item.source
        # So does the day its sender asks for it by, beside its own.
        sooner = old.own_day and due == old.due_date and f"{item.detail.rstrip()} Due {day_words(old.own_day)}.{ASKED_FOR_BY}{day_words(due)}.".strip()
        return replace(item, id=old.id, status=old.status, created_at=old.created_at, bill=old.bill, due_date=due, source=source, detail=sooner or item.detail)

    for item in model:
        old = next((b for b in previous if b.id not in claimed and _same_purpose(item, b)), None)
        out.append(item if old is None else stands_for(item, old))
    several = len({item.bill for item in previous if item.bill}) > 1

    def does_the_bill(item: ActionItem, old: ActionItem) -> bool:
        """A bill's task gives way only to one that does the same: it enters or pays it, says nothing against that,
        and names its invoice, or speaks of the only one."""
        if _says_not_to(item.title, sender) or not _enters_or_pays(item, old):
            return False
        return _names_numbers(item.title, old.title) or (not several and _does_bill(item.title, old.title))

    # One that says to check first (a credit, a cancellation) keeps its own words, whatever the model names.
    checks = {item.id for item in previous if item.source == "invoice" and item.title.startswith((CHECK_CREDIT, CHECK_CANCELLED))}
    for n, item in enumerate(out):
        if item.due_date or item.id in claimed:
            continue
        old = next((b for b in previous if b.id not in claimed and b.id not in checks and _is_deadline(b) and b.source != "body" and _names_numbers(item.title, b.title)
                    and (b.source != "invoice" or does_the_bill(item, b))), None)
        if old is not None:
            out[n] = stands_for(item, old)
    for old in previous:
        if old.id in claimed or old.id in checks or old.source != "invoice" or old.status != ActionStatus.OPEN:
            continue
        for n, item in enumerate(out):
            if item.id in claimed or item.due_date not in (None, old.due_date):
                continue
            if does_the_bill(item, old):
                out[n] = stands_for(item, old)
                break
    rest = [item for item in previous if item.id not in claimed]
    covered = {item.due_date for item in out if item.status == ActionStatus.OPEN}

    def done_by_the_models(old: ActionItem) -> bool:
        if old.source != "invoice":
            return not _is_deadline(old) or old.due_date in covered
        return any(t.status == ActionStatus.OPEN and (not old.due_date or t.due_date == old.due_date) and does_the_bill(t, old) for t in out)

    kept = {item.id for item in rest if keep_open or not done_by_the_models(item)}
    if several:  # the bills the model names no task for
        named = " ".join(item.title for item in out if not _says_not_to(item.title, sender))
        kept |= {item.id for item in rest if item.bill and not _names_numbers(named, item.title)}
    kept |= checks
    out += [item for item in rest if item.id in kept and item.status == ActionStatus.OPEN and item.source not in SAFEGUARD_SOURCES]
    guards = [item for item in rest if item.source in SAFEGUARD_SOURCES]
    held = [item for item in rest if item.source not in SAFEGUARD_SOURCES and item.status != ActionStatus.OPEN]
    return guards + out + held


def _is_deadline(item: ActionItem) -> bool:
    return bool(item.due_date) and item.status == ActionStatus.OPEN and item.source not in SAFEGUARD_SOURCES


# "No action required", "None", "N/A", "Nothing to do": the model saying there is no task, in a task's place.
_NO_TASK = when_used(
    r"\W*(?:n/?a|null|(?:there\s+(?:is|are)\s+)?(?:none|nothing|no(?:\s+(?:further|immediate|specific|other|manager))?\s+"
    r"(?:actions?|tasks?|reply|response|follow[- ]?up)(?:\s+items?)?)"
    r"(?:\s+(?:(?:is|are)\s+)?(?:required|needed|necessary|requested|identified|to\s+do))?(?:\s+(?:at\s+this\s+time|for\s+now|from\s+you))?)\W*",
    re.I,
)


def _actions_from_model(
    email_id: str,
    raw_actions: list,
    as_of: date,
    now: datetime,
    *,
    known_dates: set[str] | None = None,
    found_dates: set[str] = frozenset(),
    lacks: Callable[[str], list[str]] | None = None,
    made_up: list[list[str]] | None = None,
) -> list[ActionItem]:
    """The tasks the model gave that can be used. ``known_dates`` are the message's due dates and ``found_dates`` the
    days the scripts worked out from it ("by Friday"): any other the model gives is dropped. ``lacks`` gives the
    figures and dates in a task's words that aren't in the message: a task with one is left out, and they are added to
    ``made_up``."""
    created = now.replace(microsecond=0).isoformat()
    items: list[ActionItem] = []
    seen: set[str] = set()
    for raw in raw_actions[:8]:
        if not isinstance(raw, dict):
            continue
        title = _said(raw.get("title")).strip()[:180]
        key = title.lower()
        if not title or key in seen or _NO_TASK.fullmatch(title):
            continue
        seen.add(key)
        detail = _said(raw.get("detail"))[:500]
        if lacks is not None and (wrong := lacks(title)):
            if made_up is not None:
                made_up.append(wrong)
            continue
        if lacks is not None and lacks(detail):
            detail = ""
        due = raw.get("due") or raw.get("due_date")
        due_text = str(due).strip() if due else None
        if due_text in {"", "null", "none", "None"}:
            due_text = None
        if due_text and len(due_text) >= 10:
            due_text = due_text[:10]
        if due_text and not _iso_date(due_text):
            due_text = None
        if due_text and known_dates is not None and due_text not in known_dates and due_text not in found_dates:
            only = next(iter(known_dates)) if len(known_dates) == 1 else None
            used = f" Using {only}, the date in the message." if only else ""
            detail = f"{_DATE_NOTE} {due_text}; that date is not in the message.{used} {detail}".strip()
            due_text = only
        priority = _importance(raw.get("priority"), Importance.MEDIUM)
        items.append(
            ActionItem(
                id=str(uuid.uuid4()),
                email_id=email_id,
                title=title,
                detail=detail,
                due_date=due_text,
                priority=priority,
                status=ActionStatus.OPEN,
                source="bionic",
                created_at=created,
            )
        )
    return items


def _verify_action(email: EmailRecord, as_of: date, now: datetime) -> ActionItem:
    words = held_words(email.flags)
    return ActionItem(
        id=str(uuid.uuid4()),
        email_id=email.id,
        title=words.title,
        detail=words.detail,
        due_date=as_of.isoformat(),
        priority=Importance.CRITICAL,
        status=ActionStatus.OPEN,
        source="fraud_rule",
        created_at=now.replace(microsecond=0).isoformat(),
    )


def _iso_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True
