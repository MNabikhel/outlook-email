"""Good first questions for Ask CloseDesk: the few that fit the page on screen, or the open email, and the mail as it is
today. Only a question that has something to answer is offered, never one whose answer would be "nothing", and each is
answered well with no model. They go by what the pages count already; no model is asked."""

from __future__ import annotations

from datetime import date
from typing import Iterator

from controller_inbox import assistant, asked, bills, fraud, month_end, services
from controller_inbox.config import Settings
from controller_inbox.models import ActionStatus, DocumentType, EmailRecord
from controller_inbox.store import Store

MOST = 4

# What each button says, and what it asks.
URGENT = ("What's urgent today?", "What's urgent today?")
HELD = ("What is held, and why?", "What is held as possible payment fraud, and why?")
APPROVALS = ("What needs my approval?", "Anything waiting for my approval?")
REPLIES = ("What needs a reply?", "What needs a reply from me?")
SETUP = ("How do I set up CloseDesk?", "How do I set up CloseDesk?")
PUT_OFF = ("What did I put off?", "What did I put off?")
MONTH_END = ("What's left for month-end?", "What's left for month-end?")
OWED = ("What do we owe, and to whom?", "What do we owe?")
ON_HOLD = ("Which bills are on hold?", "Which bills are on hold?")
SUMMARY = ("Summarize this email", "Summarize this email and its attachments")
NEEDS = ("What does it need from me?", "What does this email need from me?")
WHEN_DUE = ("When is it due?", "When is it due?")
WHY_HELD = ("Why is this held?", "Why is this held?")
CAME_TODAY = ("What came in today?", "What came in today?")
# Asked of the days they name, so offered only when something falls on them.
BILLS_DUE = ("Which bills are overdue?", "Which bills are due this week?", "Which bills are due next week?")
TASKS_DUE = ("What is overdue?", "What is due today?", "What is due this week?")
MEETINGS_TODAY = "What meetings do I have today?"

_APPROVALS = (DocumentType.APPROVAL_REQUEST, DocumentType.EXPENSE_REPORT)
_DATED = (DocumentType.AP_INVOICE, DocumentType.TAX_DOCUMENT)


def starters(store: Store, settings: Settings, today: date, *, view: str = "", email_id: str = "") -> list[dict[str, str]]:
    """At most ``MOST`` first questions, each ``{"label", "question"}``: about the email ``email_id`` when it is open, else
    those of the page ``view`` (the workspace's name for it: "bills", "tasks", ...) and then those of the day."""
    email = store.get_email(email_id) if email_id else None
    found = _about_email(email) if email is not None else _about_mail(store, settings, today, view)
    out: dict[str, str] = {}
    for label, question in found:
        out.setdefault(question, label)
        if len(out) == MOST:
            break
    return [{"label": label, "question": question} for question, label in out.items()]


def _about_email(email: EmailRecord) -> Iterator[tuple[str, str]]:
    if fraud.attachments_locked(email):
        yield WHY_HELD  # nothing it says is read, and nothing is asked that sounds as if it were
        return
    yield SUMMARY
    if any(action.status == ActionStatus.OPEN for action in email.actions):
        yield NEEDS
    if email.due_day and email.category in _DATED:
        yield WHEN_DUE


def _about_mail(store: Store, settings: Settings, today: date, view: str) -> Iterator[tuple[str, str]]:
    counts = store.counts()
    if not counts["emails"]:
        yield SETUP
        return
    yield from _of_page(store, settings, today, view, counts)
    if services.digest_now(store, settings, today, wait=False)["focus"]:
        yield URGENT
    if counts["fraud_alerts"]:
        yield HELD
    if any(_waiting(store, kind) for kind in _APPROVALS):
        yield APPROVALS
    if _waiting(store, DocumentType.REPLY_NEEDED):
        yield REPLIES


def _of_page(store: Store, settings: Settings, today: date, view: str, counts: dict[str, int]) -> Iterator[tuple[str, str]]:
    """The questions about what the page on screen shows."""
    if view == "bills":
        board = bills.board(store, settings, today)
        owed = [bill for group in board["groups"] for bill in group["bills"] if bills.is_owed(bill)]
        for question in BILLS_DUE:
            window = asked.due(question, today)
            if window and any(bill["due"] and window.holds(date.fromisoformat(bill["due"])) for bill in owed):
                yield question, question
        if any(bill["amount"] is not None for bill in owed):
            yield OWED
        if board["on_hold"]["count"]:
            yield ON_HOLD
    elif view == "tasks":
        for question in TASKS_DUE:
            window = asked.due(question, today)
            if window and assistant.due_mail(store, window):
                yield question, question
    elif view == "calendar":
        if services.meetings_on(store, settings, today, today):
            yield MEETINGS_TODAY, MEETINGS_TODAY
    elif view == "later":
        if set(store.later_days()) - set(store.held_ids()):
            yield PUT_OFF
    elif view == "fraud":
        if counts["fraud_alerts"]:
            yield HELD
    elif view == "month-end":
        if any(section["count"] for section in month_end.view(month_end.board(store, settings, today))["sections"]):
            yield MONTH_END
    elif view == "digest":
        if came := assistant._came_in(store, settings, CAME_TODAY[1], today.isoformat()):
            if came.total:
                yield CAME_TODAY
    elif view == "settings":
        yield SETUP


def _waiting(store: Store, kind: DocumentType) -> int:
    return store.count_emails(category=kind.value, done=False, held=False)
