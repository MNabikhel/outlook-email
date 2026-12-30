"""The digest over a long day and a quiet one: what its counts say, and that nothing drops off the page unsaid."""

import re
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fraud, later, services, today
from controller_inbox.digest import FOCUS_LIMIT, LISTED, build_digest
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app

DAY = date(2026, 9, 22)
NOON = datetime(2026, 9, 22, 16, tzinfo=timezone.utc)
BEC = ("Please note our bank account has changed. Send this week's payment of $48,000 to the new account: "
       "Routing 021000021 Account 998877665. Urgent, keep confidential.")
NEWS = "Top stories this week. Unsubscribe here."


def mail(store, settings, name, subject, body, at=NOON, sender="Maya Chen", address="maya@taz.com"):
    raw = RawMessage(id=name, subject=subject, sender_name=sender, sender_email=address, received_at=at, body_text=body,
                     body_preview=body[:200], has_attachments=False, source="folder", attachments=[])
    return process_message(raw, store, settings, now=at)


def digest(store, settings, on=DAY, **more):
    return build_digest(store, as_of=on, generated_at=NOON.astimezone(settings.tz), tz=settings.tz, **more)


def test_the_headline_names_what_came_back_on_a_day_with_no_new_mail(store, settings):
    week_ago = NOON - timedelta(days=7)
    for i in range(3):
        mail(store, settings, f"s{i}", f"Statement notice {i}", "Your monthly statement is available online.", week_ago,
             f"Bank {i}", f"no-reply@bank{i}.com")
        later.put_away(store, f"s{i}", DAY.isoformat(), week_ago.date())
    headline = digest(store, settings)["headline"]
    assert headline == "No new email since Mon Sep 21. 3 emails on your list."


def test_the_headline_does_not_count_no_tasks_as_zero_tasks(store, settings):
    mail(store, settings, "bec", "Updated banking details", BEC, NOON - timedelta(days=7), "Acme AR", "ar@acme-co.com")
    fraud.record_fraud_verdict(store, settings, "bec", verdict="fraud", scope="email")
    store.set_done("bec", True)
    assert digest(store, settings)["headline"] == "No new email since Mon Sep 21. 1 email held as possible payment fraud."


def test_the_page_says_one_email_and_one_task_in_the_singular(store, settings):
    mail(store, settings, "q", "Lease schedule", "Could you send me the signed lease schedule today?")
    page = digest(store, settings)["html"]
    assert "1 new email · 1 open task (0 overdue)" in page


def test_rows_past_the_end_with_no_task_are_counted(store, settings):
    for i in range(FOCUS_LIMIT + 3):
        mail(store, settings, f"n{i}", f"Newsletter {i}", NEWS, NOON, f"News {i}", f"newsletter@n{i}.com")
        today.needs_me(store, f"n{i}", True, DAY)
    payload = digest(store, settings)
    assert len(payload["focus"]) == FOCUS_LIMIT
    assert payload["more"]["emails_said"] == "3 more emails to look at"
    assert "3 more emails to look at." in payload["markdown"] and "3 more emails to look at." in payload["html"]
    assert services.digest_now(store, settings, DAY, whole=True)["more"]["emails_said"] == ""


def test_an_email_the_page_only_counts_is_not_said_to_be_above(store, settings):
    for i in range(FOCUS_LIMIT + LISTED + 8):
        mail(store, settings, f"b{i:02}", f"Invoice B{i} from Vendor {i}", f"Invoice B{i}. Amount due: ${100 + i}.00. Due date: September 10, 2026.",
             NOON, f"Vendor {i}", f"ar@vendor{i}.com")
    page = digest(store, settings)["html"]
    body = page.split("<main>")[1]
    named = {i for i in range(FOCUS_LIMIT + LISTED + 8) if re.search(rf"Vendor {i}(?!\d)", body)}
    assert named == set(range(FOCUS_LIMIT + LISTED + 8))


def test_the_snapshot_says_where_every_new_email_went(store, settings):
    mail(store, settings, "q", "Lease schedule", "Could you send me the signed lease schedule today?")
    mail(store, settings, "w", "W-9", "Could you send me the W-9 today?")
    mail(store, settings, "n", "Newsletter", NEWS, NOON, "News", "newsletter@n.com")
    store.set_done("w", True)
    assert "- New emails: 3 (needs you 1, worth knowing 1, filed 0, done or put away 1)" in digest(store, settings)["markdown"]


def test_the_notice_that_an_invoice_is_cancelled_says_so_among_the_invoices_to_enter(store, settings):
    mail(store, settings, "c", "Cancelled: invoice INV-900", "Please disregard invoice INV-900, it was raised in error and is cancelled.",
         NOON, "Acme AR", "ar@acme.com")
    payload = digest(store, settings)
    (row,) = payload["invoices_to_enter"]
    assert row["mark"] == "This email says invoice INV-900 is cancelled: check before entering."
    assert "check before entering" in payload["markdown"] and "check before entering" in payload["html"]


@pytest.mark.parametrize("body", [
    "Invoice INV-79 is cancelled. Please pay INV-80 instead, amount due $500.00.",
    "Please disregard invoice INV-79. The correct amount due is $500.00 on invoice INV-80.",
    "Please disregard invoice INV-79. Invoices INV-80 and INV-81 are still to be paid.",
    "Please disregard invoice INV-79. It is replaced by #80, amount due $500.00.",
    "Please disregard invoice INV-79; please use 4023.",
])
def test_no_cancelled_mark_when_the_email_names_another_invoice_to_pay(store, settings, body):
    mail(store, settings, "c", "Your account", body, NOON, "Acme AR", "ar@acme.com")
    (row,) = digest(store, settings)["invoices_to_enter"]
    assert "cancelled" not in row.get("mark", "")


@pytest.mark.parametrize("subject, body, number", [
    ("Cancelled: invoice INV-79", "Please disregard invoice INV-79 for $500.00, order PO 4410. INV-79 was raised in error.", "INV-79"),
    ("Cancelled: invoice 5521", "Please disregard invoice 5521, it was raised in error on 9/14/2026 and is cancelled.", "5521"),
])
def test_the_cancelled_mark_names_the_number(store, settings, subject, body, number):
    mail(store, settings, "c", subject, body, NOON, "Acme AR", "ar@acme.com")
    (row,) = digest(store, settings)["invoices_to_enter"]
    assert row["mark"] == f"This email says invoice {number} is cancelled: check before entering."


def test_one_email_the_rules_sorted_is_said_in_the_singular(loaded, settings):
    digest(loaded, settings, services.board_day(loaded, settings))
    loaded.set_state("unused", "")
    with loaded.connect() as conn:
        conn.execute("UPDATE emails SET model_status = 'bionic'")
        conn.execute("UPDATE emails SET model_status = 'script_draft' WHERE id = 'demo-tax'")
    services.write_digest(loaded, settings, services.board_day(loaded, settings), NOON)
    page = TestClient(create_app(settings, loaded)).get("/digest").text
    assert "1 was sorted by CloseDesk's own rules; no local model had read it yet." in " ".join(page.split()).replace("&#39;", "'")
