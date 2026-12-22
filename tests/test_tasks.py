"""Tasks made from an email: their titles, priority and due dates, and what happens to them on a correction."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import fraud, services
from controller_inbox.actions import extract_actions
from controller_inbox.extract import asked_by, extract_fields
from controller_inbox.learn import record_correction
from controller_inbox.models import DocumentType, ExtractedFields, Importance, RawMessage
from controller_inbox.pipeline import ingest_demo, process_message, rescore_stored

# A category correction keeps a snoozed task only where the corrected category still asks for it: a mis-read
# "invoice" corrected to a Newsletter (no tasks) loses its snoozed pay/enter task.


def test_snoozed_invoice_task_goes_when_corrected_to_newsletter(store, settings):
    now = datetime(2026, 10, 9, 13, 0, tzinfo=timezone.utc)
    raw = RawMessage(
        id="m-news",
        subject="Invoice INV-55120 from Northwind",
        sender_name="Northwind AR",
        sender_email="ar@northwind.com",
        received_at=now,
        body_text="Please find invoice INV-55120 for $3,200.00. Payment due: October 30, 2026.",
        body_preview="",
        has_attachments=False,
        source="folder",
    )
    email = process_message(raw, store, settings, now=now)
    assert email.actions, "the invoice should get a task"
    for task in email.actions:
        assert store.set_action_status(task.id, "snoozed")

    record_correction(store, settings, email_id=email.id, corrected_category="newsletter",
                      reason="This is Northwind's marketing digest, not a bill")

    after = store.get_email(email.id)
    assert [a for a in after.actions if a.status.value == "snoozed"] == [], [(a.title, a.status.value) for a in after.actions]


def _asked(store, settings, subject, body, name="Lena Ortiz"):
    now = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)
    return process_message(RawMessage(id="asked", subject=subject, sender_name=name, sender_email="lena@taz.com", received_at=now, body_text=body,
                                      body_preview="", has_attachments=False, source="folder"), store, settings, now=now)


@pytest.mark.parametrize("kind", ["internal_fyi", "newsletter"])
@pytest.mark.parametrize("subject, body", [
    ("Lunch Thursday?", "Hi Bill,\n\nAre you free for lunch on Thursday?\n\nLena"),
    ("Covenant certificate", "Hi Bill,\n\nPlease send the draft by October 5.\n\nLena"),
])
def test_an_email_you_say_is_only_to_know_asks_for_nothing(store, settings, kind, subject, body):
    """It kept "Reply to the sender" and its place on Today, and said "Someone is waiting on your reply" beside your correction."""
    assert _asked(store, settings, subject, body).actions
    now = datetime(2026, 9, 22, 14, 0, tzinfo=timezone.utc)
    record_correction(store, settings, email_id="asked", corrected_category=kind, reason="Nothing for me to do", now=now)
    for again in (False, True):
        if again:  # read again, as after an update
            rescore_stored(store, settings, store.get_email("asked"), fraud.assess_email(store, fraud.trust_context(store, settings), store.get_email("asked")), now=now)
        after = store.get_email("asked")
        assert (after.folder, after.actions) == ("informational", []), (again, after.flags)
        assert not any("waiting on your reply" in reason for reason in after.importance_reasons)
        assert "asked" not in {row["email_id"] for row in services.digest_now(store, settings, now.date(), whole=True)["focus"]}


def test_a_corrected_emails_task_names_its_sender(store, settings):
    _asked(store, settings, "Parking", "The garage is closed on Friday.")
    record_correction(store, settings, email_id="asked", corrected_category="reply_needed", reason="She wants to know where to park")
    assert [task.title for task in store.get_email("asked").actions] == ["Reply to Lena Ortiz: Parking"]


# Guards against: Correcting an email's category rebuilds its tasks from scratch: a task the user snoozed comes back
# open (upsert_email only spares tasks marked done), unlike a re-read or a fraud refile (_keep_task_status /
# rescore_stored).
def test_snoozed_task_stays_snoozed_after_correction(store, settings):
    now = datetime(2026, 10, 9, 13, 0, tzinfo=timezone.utc)
    raw = RawMessage(
        id="m-snooze",
        subject="Vendor setup",
        sender_name="Priya Raman",
        sender_email="priya@taz.com",
        received_at=now,
        body_text="Hi,\n\nPlease review the new vendor form for Northwind before we add them.\n\nThanks",
        body_preview="",
        has_attachments=False,
        source="folder",
    )
    email = process_message(raw, store, settings, now=now)
    task = next(a for a in email.actions if a.source == "body")
    assert store.set_action_status(task.id, "snoozed")

    record_correction(store, settings, email_id=email.id, corrected_category="approval_request",
                      reason="Priya needs a sign-off, not just a review")

    after = store.get_email(email.id)
    same = [a for a in after.actions if a.title == task.title]
    assert same and all(a.status.value == "snoozed" for a in same), [(a.title, a.status.value) for a in after.actions]


# "Oct." in a date does not end the sentence, so each task keeps its own due date.
def test_abbreviated_month_keeps_each_tasks_own_due_date():
    body = "Please approve the PO by Oct. 9, 2026. Please send the signed W-9 by Oct. 30, 2026."
    items = extract_actions(
        email_id="e", subject="PO 7781", body=body, category=DocumentType.OTHER, importance=Importance.MEDIUM,
        fields=extract_fields(body, as_of=date(2026, 10, 8)), flags=[], as_of=date(2026, 10, 8),
    )
    due = {item.title: item.due_date for item in items}
    assert due == {"Please approve the PO by Oct. 9, 2026.": "2026-10-09", "Please send the signed W-9 by Oct. 30, 2026.": "2026-10-30"}


# Task titles don't say a word twice ------------------------------------------------------------------
def test_task_titles_named_after_the_subject_do_not_repeat_the_kind_of_task(store, settings, as_of_now):
    ingest_demo(store, settings, now=as_of_now)
    titles = [item.title for email in store.list_emails(limit=100) for item in email.actions]
    assert titles
    for title in titles:
        words = title.lower().replace(":", " ").split()
        repeats = {word for a, word in zip(words, words[1:]) if a == word}
        assert not repeats, title
    assert any(title.startswith("Code and enter") and "Harbor Packaging" in title for title in titles)
    assert not any("invoice Invoice" in title or "remittance Payment remittance" in title for title in titles)


# --- A Critical invoice due within a week was lowered to High -----------------------------------------------------
_ORDER = [Importance.LOW, Importance.MEDIUM, Importance.HIGH, Importance.CRITICAL]


def _invoice_task(due: str, importance: Importance = Importance.CRITICAL):
    fields = ExtractedFields(invoice_numbers=["INV-1"], amounts=[250000.0], due_dates=[due])
    (task,) = extract_actions(
        email_id="e1", subject="Invoice INV-1", body="", category=DocumentType.AP_INVOICE,
        importance=importance, fields=fields, flags=[], as_of=date(2026, 10, 8),
    )
    return task


def test_a_closer_due_date_never_lowers_the_task_priority():
    for importance in (Importance.CRITICAL, Importance.HIGH):
        later = _invoice_task("2026-11-08", importance).priority
        for due in ("2026-10-09", "2026-10-13"):
            soon = _invoice_task(due, importance).priority
            assert _ORDER.index(soon) >= _ORDER.index(later), (importance, due, soon, later)
    assert _invoice_task("2026-10-09", Importance.CRITICAL).priority == Importance.CRITICAL


@pytest.mark.parametrize("said, day", [
    ("Please check the 03-300 line and reply today.", 21), ("Can you get back to me today?", 21), ("Let me know this afternoon.", 21), ("I need you to approve this today.", 21),
    ("Please send it EOD", 21), ("Please call Mike tomorrow", 22), ("Please reply today or tomorrow", 22), ("Please send the signed copy today.", 21), ("Please reply by Friday, not today.", 25),
])
def test_a_request_for_today_is_due_today(said, day):
    assert asked_by(said, as_of=date(2026, 12, 21)) == f"2026-12-{day}"


@pytest.mark.parametrize("said", [
    "Please review the invoice I sent today.", "Please post the payment received today.", "Please check today's deposit.", "Please don't pay this today.", "We will send it tomorrow.",
    "Please review the agenda for the meeting tomorrow.", "Please sign the papers that came today", "Please send the file you sent me today", "Please pay what we owe today.",
])
def test_a_day_of_something_else_is_no_deadline(said):
    assert asked_by(said, as_of=date(2026, 12, 21)) is None


def test_reply_today_stands_with_what_is_due_today(store, settings):
    from datetime import timedelta

    now = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    process_message(RawMessage(id="ask", subject="Riverside job cost", sender_name="Mike Reyes", sender_email="mike@ridgeline.example", received_at=now - timedelta(hours=1),
                               body_text="Dana,\n\nPlease check the 03-300 line and reply today.\n\nMike", body_preview="", has_attachments=False, attachments=[]), store, settings, now=now)
    assert [(task.title, task.due_date) for task in store.get_email("ask").actions] == [("Please check the 03-300 line and reply today.", "2026-12-21")]


@pytest.mark.parametrize("ask, due", [("Please enter the invoice today if possible.", "2027-01-15"), ("Please pay this invoice today.", "2026-12-21")])
def test_a_bill_is_due_today_only_when_paying_it_today_is_asked(ask, due):
    bill = ExtractedFields(invoice_numbers=["A-1"], due_dates=["2027-01-15"])
    (task,) = extract_actions(email_id="a", subject="Invoice A-1", body=ask, category=DocumentType.AP_INVOICE, importance=Importance.MEDIUM, fields=bill, flags=[], as_of=date(2026, 12, 21))
    assert task.due_date == due


@pytest.mark.parametrize("subject, body, titles", [
    ("Your statement is ready, please reconcile", "Your December statement ending in 4417 is ready. Please reconcile your account.", ["Please reconcile your account."]),
    ("Please approve the PO by Friday", "Hi Dana, please approve the PO for Harbor by Friday. Thanks", ["Dana, please approve the PO for Harbor by Friday."]),
    ("Please send invoice 101", "Please send invoice 102.", ["Please send invoice 101.", "Please send invoice 102."]),
])
def test_an_ask_said_in_the_subject_and_the_body_is_one_task(subject, body, titles):
    found = extract_actions(email_id="a", subject=subject, body=body, category=DocumentType.REPLY_NEEDED, importance=Importance.MEDIUM, fields=ExtractedFields(), flags=[], as_of=date(2026, 12, 21))
    assert [task.title for task in found] == titles


def test_the_day_in_the_subject_goes_with_the_one_task():
    (task,) = extract_actions(email_id="a", subject="Please review the accrual schedule by Friday", body="Dana, please review the accrual schedule. It is on the drive since Friday.", category=DocumentType.REPLY_NEEDED,
                              importance=Importance.MEDIUM, fields=ExtractedFields(), flags=[], as_of=date(2026, 12, 21))
    assert (task.title, task.due_date) == ("Dana, please review the accrual schedule.", "2026-12-25")
