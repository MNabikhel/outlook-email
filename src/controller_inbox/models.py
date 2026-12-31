from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import date, datetime
from enum import Enum
from typing import Any

from controller_inbox.money import fmt_money, symbol_for
from controller_inbox.patterns import when_used
from controller_inbox.trick_shapes import NOT_A_BILL

# How mail is read: raised when new rules read it differently enough that people should be asked whether to have the
# mail they have sorted again (sort_again.py). Each email keeps the number it was read under.
READING_VERSION = 5


class DocumentType(str, Enum):
    REPLY_NEEDED = "reply_needed"
    APPROVAL_REQUEST = "approval_request"
    MEETING = "meeting"
    NOTIFICATION = "notification"
    AP_INVOICE = "ap_invoice"
    AR_INVOICE = "ar_invoice"
    CREDIT_MEMO = "credit_memo"
    PURCHASE_ORDER = "purchase_order"
    PACKING_SLIP = "packing_slip"
    REMITTANCE_ADVICE = "remittance_advice"
    VENDOR_STATEMENT = "vendor_statement"
    BANK_STATEMENT = "bank_statement"
    BANK_RECONCILIATION = "bank_reconciliation"
    WIRE_ACH_REQUEST = "wire_ach_request"
    PAYMENT_INSTRUCTION_CHANGE = "payment_instruction_change"
    PAYROLL = "payroll"
    EXPENSE_REPORT = "expense_report"
    TAX_DOCUMENT = "tax_document"
    CONTRACT = "contract"
    INSURANCE = "insurance"
    AUDIT_REQUEST = "audit_request"
    WORKPAPER = "workpaper"
    SPREADSHEET = "spreadsheet"
    IMAGE_SCAN = "image_scan"
    NEWSLETTER = "newsletter"
    INTERNAL_FYI = "internal_fyi"
    MIXED = "mixed"
    OTHER = "other"


class Importance(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class ActionStatus(str, Enum):
    OPEN = "open"
    DONE = "done"
    SNOOZED = "snoozed"


DOCUMENT_LABELS = {
    DocumentType.REPLY_NEEDED: "Reply needed",
    DocumentType.APPROVAL_REQUEST: "Approval request",
    DocumentType.MEETING: "Meeting / calendar",
    DocumentType.INTERNAL_FYI: "FYI",
    DocumentType.NEWSLETTER: "Newsletter",
    DocumentType.NOTIFICATION: "Automated notification",
    DocumentType.PAYMENT_INSTRUCTION_CHANGE: "Payment instruction change",
    DocumentType.AP_INVOICE: "AP invoice",
    DocumentType.AR_INVOICE: "AR / customer invoice",
    DocumentType.CREDIT_MEMO: "Credit memo",
    DocumentType.PURCHASE_ORDER: "Purchase order",
    DocumentType.PACKING_SLIP: "Packing slip",
    DocumentType.REMITTANCE_ADVICE: "Remittance / cash application",
    DocumentType.VENDOR_STATEMENT: "Vendor statement",
    DocumentType.BANK_STATEMENT: "Bank statement",
    DocumentType.BANK_RECONCILIATION: "Bank reconciliation",
    DocumentType.WIRE_ACH_REQUEST: "Wire / ACH request",
    DocumentType.PAYROLL: "Payroll",
    DocumentType.EXPENSE_REPORT: "Expense report",
    DocumentType.TAX_DOCUMENT: "Tax document",
    DocumentType.CONTRACT: "Contract / agreement",
    DocumentType.INSURANCE: "Insurance",
    DocumentType.AUDIT_REQUEST: "Audit / PBC request",
    DocumentType.WORKPAPER: "Workpaper",
    DocumentType.SPREADSHEET: "Spreadsheet / data file",
    DocumentType.IMAGE_SCAN: "Scanned image",
    DocumentType.MIXED: "Mixed attachments",
    DocumentType.OTHER: "Other / uncategorized",
}

IMPORTANCE_LABELS = {
    Importance.CRITICAL: "Critical",
    Importance.HIGH: "High",
    Importance.MEDIUM: "Medium",
    Importance.LOW: "Low",
}


def json_safe(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    return value


# The list each taught field's value is put first in (teach.py).
TAUGHT_LISTS = {
    "invoice_number": "invoice_numbers",
    "po_number": "po_numbers",
    "total": "amounts",
    "due_date": "due_dates",
    "vendor": "vendor_candidates",
}


@dataclass
class ExtractedFields:
    invoice_numbers: list[str] = field(default_factory=list)
    po_numbers: list[str] = field(default_factory=list)
    amounts: list[float] = field(default_factory=list)
    # What it asks to be paid, where it says so ("Balance due $6,000.00"); None when no figure is labelled so.
    payable: float | None = None
    # ``payable`` as its invoice file prints it (``pipeline._email_fields``), which counts over what the email says.
    payable_in_file: bool = False
    # How many invoices the email brings, when it is more than one (invoices.py): ``payable`` is then their sum.
    several: int = 0
    # Its invoice prints figures and doesn't say which is its total, and the email doesn't either: no amount is shown.
    amount_unsure: bool = False
    # Figures it names as something else ("Credit limit", "Previous balance", "Payment received"): never what is owed.
    not_owed: list[float] = field(default_factory=list)
    # The credit memo's own number, when that is what it is; "" for anything else.
    credit_number: str = ""
    due_dates: list[str] = field(default_factory=list)
    vendor_candidates: list[str] = field(default_factory=list)
    account_last4: list[str] = field(default_factory=list)
    mentions_routing_or_account: bool = False
    mentions_attachment: bool = False
    # Fields shown on the page (teach.py): {"total": {"value": "4210.0", "by": "you" | "learnt", "label": "Total due"}}.
    # A taught value is the one used over what the scripts guessed.
    taught: dict[str, dict] = field(default_factory=dict)
    # A taught value is also put first in its list (``TAUGHT_LISTS``). The list as the scripts read it is kept here,
    # by field, so taking the taught value back (Undo) puts the list back as it was read.
    as_read: dict[str, list] = field(default_factory=dict)
    # The amounts that aren't in dollars, by the figure: {"1234.56": "EUR"}. One that isn't here is written with "$".
    currencies: dict[str, str] = field(default_factory=dict)
    # A subcontractor's pay application, as its form was read (payapp.py); empty for anything else.
    pay_app: dict[str, Any] = field(default_factory=dict)
    # A scan read two ways: what the other reading has for "total", "due_date" and "invoice_number" where it differs,
    # and "by", whose that reading is. {"alone": "OvisOCR2"} for one that only the page reader could read.
    other_reading: dict[str, str] = field(default_factory=dict)

    @property
    def reading_note(self) -> str:
        """What to check on a scan before its figures are used, in a sentence; "" when there is nothing."""
        told = {key: value for key, value in self.other_reading.items() if (self.taught.get(key) or {}).get("by") != "you"}
        names = {"total": "total", "due_date": "due date", "invoice_number": "invoice number"}
        parts = [f"{told[key]} for the {name}" for key, name in names.items() if told.get(key)]
        if parts:
            said = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]
            return f"This scan was read two ways, and {told.get('by') or 'the other reading'} read {said}: check it against the file"
        if told.get("alone") and len([key for key in ("total", "due_date") if (self.taught.get(key) or {}).get("by") == "you"]) < 2:
            return f"Only {told['alone']} could read this scan: check it against the file"
        return ""

    def currency_of(self, amount: float | None) -> str:
        """"EUR", "GBP" or "CAD" for an amount the mail prints in it; "" for dollars, or when it doesn't say. A total
        you showed that the scripts hadn't read has the currency of the others, when they all have the same."""
        if amount is None:
            return ""
        read = self.as_read.get("total", self.amounts)
        found = self.currencies.get(f"{amount:.2f}", "")
        if found or not self.currencies or amount in read:
            return found
        others = {self.currencies.get(f"{other:.2f}", "") for other in read}
        return others.pop() if len(others) == 1 else ""

    def amount_text(self, amount: float | None) -> str:
        """The amount as it is shown, with its currency's mark: "$4,210.00", "€4,210.00"; "" for none."""
        return fmt_money(amount, symbol=symbol_for(self.currency_of(amount)))

    @property
    def primary_amount_text(self) -> str:
        return self.amount_text(self.primary_amount)

    def _taught(self, key: str) -> str | None:
        value = (self.taught.get(key) or {}).get("value")
        return str(value) if value not in (None, "") else None

    @property
    def primary_amount(self) -> float | None:
        taught = self._taught("total") if not self.several else None
        if taught is not None:
            try:
                return float(taught)
            except ValueError:
                pass
        if self.payable is not None or self.amount_unsure:
            return self.payable
        return max([amount for amount in self.amounts if amount not in self.not_owed] or self.amounts, default=None)

    @property
    def primary_invoice(self) -> str | None:
        return self._taught("invoice_number") or (self.invoice_numbers[0] if self.invoice_numbers else None)

    @property
    def invoice_label(self) -> str:
        """The invoice it is about, as it is shown beside the amount: its number, or "3 invoices"."""
        if self.several:
            return f"{self.several} {'bills' if self.pay_app else 'invoices'}"
        number = self.pay_app.get("n")
        return self.primary_invoice or (f"Pay app {number}" if number else "Pay app" if self.pay_app else "")

    @property
    def primary_due(self) -> str | None:
        return self._taught("due_date") or (self.due_dates[0] if self.due_dates else None)

    def merged_with(self, other: "ExtractedFields") -> "ExtractedFields":
        def uniq(items: list) -> list:
            seen: set[str] = set()
            out = []
            for item in items:
                key = str(item)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
            return out

        # The invoice file's figure over the email's; the larger of two files'.
        asked = [side for side in (self, other) if side.payable is not None]
        asked = [side for side in asked if side.payable_in_file] or asked
        payable = max((side.payable for side in asked), default=None)
        return ExtractedFields(
            invoice_numbers=uniq(self.invoice_numbers + other.invoice_numbers),
            po_numbers=uniq(self.po_numbers + other.po_numbers),
            amounts=uniq(self.amounts + other.amounts),
            payable=payable,
            payable_in_file=self.payable_in_file or other.payable_in_file,
            several=self.several or other.several,
            amount_unsure=payable is None and (self.amount_unsure or other.amount_unsure),
            not_owed=[
                amount
                for amount in uniq(self.not_owed + other.not_owed)
                if all(amount in side.not_owed or amount not in side.amounts for side in (self, other))
            ],
            credit_number=self.credit_number or other.credit_number,
            due_dates=uniq(self.due_dates + other.due_dates),
            vendor_candidates=uniq(self.vendor_candidates + other.vendor_candidates),
            account_last4=uniq(self.account_last4 + other.account_last4),
            mentions_routing_or_account=self.mentions_routing_or_account
            or other.mentions_routing_or_account,
            mentions_attachment=self.mentions_attachment or other.mentions_attachment,
            # What you showed beats what was learnt; the first file's wins between two of the same kind.
            taught=_merge_taught(self.taught, other.taught),
            as_read={
                key: uniq(self.as_read.get(key, getattr(self, TAUGHT_LISTS[key])) + other.as_read.get(key, getattr(other, TAUGHT_LISTS[key])))
                for key in {**self.as_read, **other.as_read}
                if key in TAUGHT_LISTS
            },
            currencies={**other.currencies, **self.currencies},
            other_reading=self.other_reading or other.other_reading,
            pay_app=self.pay_app or other.pay_app,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ExtractedFields":
        if not data:
            return cls()
        return cls(**{key: data[key] for key in _FIELD_NAMES if key in data})


_FIELD_NAMES = tuple(item.name for item in fields(ExtractedFields))  # asked once: a list reads hundreds of these


def _merge_taught(first: dict, second: dict) -> dict:
    out = dict(second or {})
    for key, entry in (first or {}).items():
        if key not in out or not (out[key].get("by") == "you" and entry.get("by") != "you"):
            out[key] = entry
    return out


@dataclass
class AttachmentRecord:
    id: str
    email_id: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    extracted_text: str
    document_type: DocumentType
    document_confidence: float
    extracted_fields: ExtractedFields = field(default_factory=ExtractedFields)
    classification_reasons: list[str] = field(default_factory=list)
    # Its text as it was shown when it was loaded: handed back like that, it is no new reading of the file.
    as_loaded: str | None = field(default=None, compare=False, repr=False)

    @property
    def number_label(self) -> str:
        """The number on its card: its invoice's, and a credit memo's own (or the invoice it is for, said as such)."""
        fields = self.extracted_fields
        if self.document_type == DocumentType.CREDIT_MEMO:
            return f"Credit memo {fields.credit_number}" if fields.credit_number else f"Credit for invoice {fields.primary_invoice}" if fields.primary_invoice else ""
        return "" if self.document_type == DocumentType.VENDOR_STATEMENT else fields.invoice_label


# In the detail of the task to enter a bill, after "Due Dec 24, 2026.": the day its sender asks for it (actions.py).
ASKED_FOR_BY = " They ask for it by "
_OWN_DAY = when_used(r"\bDue ([A-Z][a-z]{2} \d{1,2}, \d{4})\b")


@dataclass
class ActionItem:
    id: str
    email_id: str
    title: str
    detail: str
    due_date: str | None
    priority: Importance
    status: ActionStatus = ActionStatus.OPEN
    source: str = "body"
    created_at: str = ""
    # On the task to enter an invoice, which of the email's invoices it is for (``invoices.Invoice.key``).
    bill: str = ""

    @property
    def own_day(self) -> str:
        """The day a bill falls due itself, when its sender asks for it sooner and ``due_date`` is the day they ask;
        else ""."""
        own = _OWN_DAY.search(self.detail) if self.due_date and ASKED_FOR_BY in self.detail else None
        try:
            return datetime.strptime(own[1], "%b %d, %Y").date().isoformat() if own else ""
        except ValueError:
            return ""

    def due_on(self, today: str) -> str | None:
        """The day it is due. A bill asked for sooner is for the day they ask, and once that has gone by for its own:
        only after that is it overdue."""
        return self.own_day if self.own_day and self.due_date < today else self.due_date

    def late(self, today: str) -> bool:
        """Whether it is overdue. A bill goes by its own day, also when its sender names a later day to pay by."""
        day = self.own_day or self.due_date
        return bool(day) and day < today

    def shown_day(self, today: str) -> str:
        """The day to give beside it where nothing else says "asked for by": its own once that is what counts."""
        return (self.own_day if self.late(today) and self.own_day else self.due_on(today)) or ""

    def asked_for(self, today: str) -> str:
        """The day its sender asks for a bill by, until the bill's own day has come; "" when they don't."""
        return self.due_date if self.own_day and (self.due_date >= today or self.own_day > today) else ""


# How "Why it is here" (or "Why it was flagged") starts a reason the local model gave, and what CloseDesk's own check of its reading changed.
MODEL_SAID = "Local model: "
CHECK_SAID = "Checked: "
# As these were written before: mail read then shows today's words (``plain_reasons``).
_SAID_BEFORE = {"Bionic: ": MODEL_SAID, "Guard: ": CHECK_SAID}


def plain_reasons(reasons: list[str]) -> list[str]:
    """``reasons`` with today's words in place of the ones mail read by an older CloseDesk was saved with."""
    reasons = [re.sub(r"^Due in \d+ day\(s\)$", "Due soon when it was read", reason) for reason in reasons]
    reasons = [re.sub(r"^Month-end is in \d+ day\(s\)$", "Close to month-end", reason) for reason in reasons]
    return [
        next((now + reason[len(before):] for before, now in _SAID_BEFORE.items() if reason.startswith(before)), reason)
        for reason in reasons
    ]


# How the summary of mail in Reference ends.
FILED = "Filed for reference."


def plain_summary(summary: str, open_tasks: bool) -> str:
    """``summary`` without "Filed for reference." while the email has an open task, and in today's words."""
    summary = summary.replace("Filed for reference, not an overnight task.", FILED)
    return summary.removesuffix(f" {FILED}") if open_tasks else summary


class Changed(Exception):
    """The email was filed otherwise since the copy to be saved was loaded (a verdict, a correction, a field taught), or
    is gone: it wasn't saved, and is to be worked out again from what it is now."""


@dataclass
class EmailRecord:
    id: str
    subject: str
    sender_name: str
    sender_email: str
    received_at: str
    body_text: str
    body_preview: str
    has_attachments: bool
    outlook_importance: str
    is_read: bool
    category: DocumentType
    category_confidence: float
    importance: Importance
    importance_score: int
    importance_reasons: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    extracted: ExtractedFields = field(default_factory=ExtractedFields)
    source: str = "graph"
    conversation_id: str = ""
    internet_message_id: str = ""
    writeback_status: str = "skipped"
    created_at: str = ""
    folder: str = ""
    summary: str = ""
    model_status: str = "script_draft"
    source_path: str = ""
    reply_to: str = ""
    attachments: list[AttachmentRecord] = field(default_factory=list)
    actions: list[ActionItem] = field(default_factory=list)
    # How the message ties to others (links.py): "in_reply_to" and "references" (Message-IDs), "conversation"
    # (Outlook's conversation, from its Thread-Index), "to" (the addresses it went to, To and Cc).
    threading: dict = field(default_factory=dict)
    # When it was loaded: whether it was put away until later (later.py), its open tasks "snoozed" only until it is back,
    # and the tasks that were done with it when it was marked done, not ticked one by one (``actions.tasks_before``).
    away: bool = field(default=False, compare=False, repr=False)
    done_with: tuple = field(default=(), compare=False, repr=False)
    # A mark of how it was filed when it was loaded (``Store.upsert_email``); none on one that was just read.
    read_as: bytes = field(default=b"", compare=False, repr=False)
    # On the copy a model is given (``fraud.as_model_reads``): its subject is one held as possible payment fraud came with.
    subject_held: bool = field(default=False, compare=False, repr=False)

    @property
    def titled(self) -> str:
        """Its subject as a list or a page names it: one without a subject says so, or its link would have no words."""
        return self.subject.strip() or "(no subject)"

    @property
    def due_day(self) -> str:
        """When it falls due: the day printed on it, else the one its invoice's terms come to, which its task to enter
        it has (``invoices.terms_due``); "" for none. The first, when it brings several invoices. A trick's deadline is
        none of yours; an email that only asks you to sign in keeps its day when it names an invoice."""
        if NOT_A_BILL & set(self.flags) or ("sign_in_asked" in self.flags and not self.extracted.primary_invoice):
            return ""
        days = sorted(task.own_day or task.due_date for task in self.actions if task.source == "invoice" and task.due_date)
        if self.extracted.several and days:
            return days[0]
        if not days and any(task.source == "invoice" and task.title.startswith((CHECK_CREDIT, CHECK_CANCELLED)) for task in self.actions):
            return ""  # its total is a credit, or it is cancelled: no day to pay by
        printed = self.extracted.primary_due
        # The day the email asks for a bill by isn't the day on the bill.
        return next((task.own_day for task in self.actions if task.own_day and task.due_date == printed), printed) or (days[0] if days else "")


    @property
    def asked_about(self) -> list[str]:
        """The invoices an email that is no bill itself names, when it names several ("when are 55120 and 55163 paid?").
        One amount beside them reads as the first one's, and may be another's, so none is shown (``amount_unclear``)."""
        return _asked_about(self.category, self.extracted)

    @property
    def invoice_shown(self) -> str:
        """The invoice, or invoices, shown for it on a list and on its page."""
        asked = self.asked_about
        return ", ".join(asked[:3]) + (f", +{len(asked) - 3}" if len(asked) > 3 else "") if asked else self.extracted.invoice_label

    @property
    def amount_unclear(self) -> bool:
        """Whether its amount may be only one of the several invoices it names. What a customer writes they paid for them
        is known: the one amount given, or the one the others add up to."""
        return _amount_unclear(self.category, self.extracted)

    @property
    def amount_shown(self) -> str:
        return "" if self.amount_unclear else self.extracted.primary_amount_text


def _asked_about(category: DocumentType, extracted: ExtractedFields) -> list[str]:
    numbers = extracted.invoice_numbers
    no_bill = category not in (DocumentType.AP_INVOICE, DocumentType.CREDIT_MEMO, DocumentType.VENDOR_STATEMENT)
    return numbers if no_bill and len(numbers) > 1 and not extracted.several and not extracted.taught else []


def _amount_unclear(category: DocumentType, extracted: ExtractedFields) -> bool:
    if not _asked_about(category, extracted):
        return False
    main, amounts = extracted.primary_amount, extracted.amounts
    paid = category == DocumentType.REMITTANCE_ADVICE and main is not None
    return not (paid and (len(amounts) == 1 or abs(sum(amounts) - 2 * main) < 0.005))


def amount_on_lists(category: DocumentType, extracted: ExtractedFields) -> float | None:
    """The amount a list shows for an email, or None: what its row carries, and what the Amounts filter keeps."""
    return None if _amount_unclear(category, extracted) else extracted.primary_amount


# How the task for an invoice whose total is a credit starts.
CHECK_CREDIT = "Check credit"
# And the task for an email that only says an invoice is cancelled.
CHECK_CANCELLED = "Check cancelled"

EVERYDAY_CATEGORIES = frozenset(
    {
        DocumentType.REPLY_NEEDED,
        DocumentType.APPROVAL_REQUEST,
        DocumentType.MEETING,
        DocumentType.NOTIFICATION,
        DocumentType.INTERNAL_FYI,
        DocumentType.NEWSLETTER,
        DocumentType.OTHER,
    }
)

FOLDERS = ("important", "informational", "reference")

FOLDER_LABELS = {
    "important": "Important",
    "informational": "Informational",
    "reference": "Reference",
}


@dataclass
class RawAttachment:
    id: str
    filename: str
    content_type: str
    size_bytes: int
    content: bytes = b""
    quoted: bool = False  # a picture shown only in an earlier email this one quotes


@dataclass
class Reading:
    """An email's text and files, in one of the ways it can be read."""

    text: str
    files: list[RawAttachment]


@dataclass
class OtherReading:
    """What an email that is stored as it was divided anew says as it came (mail_parts.both_ways). It is never shown: the
    check for payment fraud looks at it whenever it looks at the email."""

    text: str
    files: list[AttachmentRecord]

    def of(self, email: EmailRecord) -> EmailRecord:
        """The email as it reads that way. Pages of its scans that were read since are known here too."""
        email = copy.copy(email)
        now = {att.sha256: att for att in email.attachments if att.sha256}
        email.attachments = [replace(att, id=now[att.sha256].id, extracted_text=now[att.sha256].extracted_text) if att.sha256 in now else att for att in self.files]
        email.body_text = self.text
        return email


@dataclass
class RawMessage:
    id: str
    subject: str
    sender_name: str
    sender_email: str
    received_at: datetime
    body_text: str
    body_preview: str
    has_attachments: bool
    outlook_importance: str = "normal"
    is_read: bool = False
    conversation_id: str = ""
    internet_message_id: str = ""
    source: str = "graph"
    reply_to: str = ""
    attachments: list[RawAttachment] = field(default_factory=list)
    threading: dict = field(default_factory=dict)  # as EmailRecord.threading
    meetings: list = field(default_factory=list)  # an Outlook meeting request's meeting (calendar_events.Meeting)
    # What a dropped .eml or .msg doesn't say itself and was taken from its file: "subject" (the file's name)
    # or "sent" (the file's date).
    from_file: tuple[str, ...] = ()
    has_pictures: bool = False  # its body shows pictures, which Microsoft 365 doesn't count among the attachments
    # How it reads with nothing in it divided anew, when something was (mail_parts.both_ways): the check for payment
    # fraud looks at both.
    before: Reading | None = None

    @property
    def brings_files(self) -> bool:
        return bool(self.attachments or (self.before and self.before.files))
