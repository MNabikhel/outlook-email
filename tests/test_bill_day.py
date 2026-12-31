"""A revised pay app or corrected invoice with no due date keeps the earlier one's: the same day on Bills to pay, on its
task, on Today, in the digest, in the chat and in the spreadsheets."""

from __future__ import annotations

import csv
import io
from datetime import timedelta

import pytest

from controller_inbox import bills, services
from controller_inbox.models import ActionStatus
from helpers import PAGE
from test_payapp import LOWER, TODAY, form, pdf, rows_of, send

DAY = TODAY + timedelta(days=3)


def revised(store, settings, *, lines=(), marked=False):
    """Pay app 4 with a due date, then the revised one with none (or ``lines`` of its own)."""
    send(store, settings, pdf([*form(), f"Payment due date: {DAY.isoformat()}"]), id="a", days=8, body="Attached.")
    if marked:
        services.mark_done(store, "a", True)
    send(store, settings, pdf([*form(**LOWER), *lines]), id="c", days=2, body="Revised. Attached.")


def entering(store, id="c"):
    (task,) = [item for item in store.get_email(id).actions if item.source == "invoice"]
    return task


def bill(store, settings, id="c"):
    (found,) = [one for one in rows_of(store, settings) if one["id"] == id]
    return found


@pytest.mark.parametrize("marked", [False, True])
def test_the_task_and_every_page_give_the_day_bills_to_pay_gives(client, store, settings, marked):
    revised(store, settings, marked=marked)
    assert bill(store, settings)["due"] == DAY.isoformat()
    listed = client.get("/api/tasks", headers=PAGE).json()
    client.get("/actions")
    task = entering(store)
    assert task.due_date == DAY.isoformat() and "This one gives none" in task.detail, (task, listed)
    assert store.get_email("c").due_day == DAY.isoformat()
    assert client.get("/api/mail/c", headers=PAGE).json()["due"] == DAY.isoformat()
    assert DAY.isoformat() in [action.due_date for action, _email in store.list_actions(due_from=DAY.isoformat(), due_to=DAY.isoformat())]
    rows = list(csv.DictReader(io.StringIO(client.get("/export/actions.csv").content.decode("utf-8-sig"))))
    (row,) = [one for one in rows if one["title"] == task.title and one["email_id"] == "c"]
    assert row["due_date"] == DAY.isoformat()


def test_saying_it_is_another_bill_takes_the_day_back(store, settings):
    revised(store, settings)
    services.digest_now(store, settings, TODAY)
    assert entering(store).due_date == DAY.isoformat()
    store.answer_copy("c", ["a"], "different")
    services.digest_now(store, settings, TODAY)
    assert bill(store, settings)["due"] == ""
    assert entering(store).due_date is None and "This one gives none" not in entering(store).detail


def test_a_revision_with_its_own_day_keeps_it(store, settings):
    own = DAY + timedelta(days=6)
    revised(store, settings, lines=[f"Payment due date: {own.isoformat()}"])
    services.digest_now(store, settings, TODAY)
    assert entering(store).due_date == bill(store, settings)["due"] == own.isoformat()
    assert "This one gives none" not in entering(store).detail


def test_marking_done_keeps_the_day_and_reading_it_again_gets_it_back(store, settings):
    revised(store, settings)
    services.digest_now(store, settings, TODAY)
    services.mark_done(store, "c", True)
    services.digest_now(store, settings, TODAY)
    assert entering(store).status == ActionStatus.DONE and entering(store).due_date == DAY.isoformat()
    services.mark_done(store, "c", False)
    services.digest_now(store, settings, TODAY)
    assert entering(store).due_date == DAY.isoformat()
    # Read again, the task is written afresh with no day.
    store.set_task_day(entering(store).id, None, "")
    services.digest_now(store, settings, TODAY)
    assert entering(store).due_date == DAY.isoformat()


def invoice(store, settings, id, days, lines, *, sender="ar@granite.example", subject="Invoice GR-204", body="Attached."):
    """An invoice from a made-up vendor, by email."""
    return send(store, settings, pdf(["INVOICE", "Invoice number: GR-204", *lines], "GR-204.pdf"), id=id, days=days, sender=sender, name="Granite Rentals", subject=subject, body=body)


FIRST = ["Amount due: $812.00", f"Due date: {DAY.isoformat()}"]
CORRECTED = dict(subject="Corrected invoice GR-204", body="Here is the corrected invoice GR-204.")


def test_a_corrected_invoice_is_given_the_day_and_today_the_digest_and_the_chat_say_it(client, store, settings):
    invoice(store, settings, "a", 8, FIRST)
    invoice(store, settings, "c", 2, ["Amount due: $790.00"], **CORRECTED)
    assert bill(store, settings)["due"] == DAY.isoformat()
    payload = services.digest_now(store, settings, TODAY, whole=True)
    (row,) = [one for one in payload["due_this_week"] if one["email_id"] == "c" and one["title"].endswith("($790.00)")]
    assert row["due_date"] == DAY.isoformat(), row
    (soon,) = [one for one in client.get("/api/tasks", headers=PAGE).json()["items"] if one["email_id"] == "c" and one["title"].endswith("($790.00)")]
    assert soon["due"] == DAY.isoformat()
    assert store.get_email("c").due_day == DAY.isoformat()


def test_a_task_asked_for_sooner_keeps_that_day_and_says_the_bills_own(store, settings):
    revised(store, settings)
    services.digest_now(store, settings, TODAY)
    soon = (TODAY + timedelta(days=1)).isoformat()
    store.set_task_day(entering(store).id, soon, "Vendor invoice ready for AP.")
    services.digest_now(store, settings, TODAY)
    assert (entering(store).due_date, entering(store).own_day) == (soon, DAY.isoformat())
    assert store.get_email("c").due_day == bill(store, settings)["due"] == DAY.isoformat()


@pytest.mark.parametrize("lines, more", [
    (["Amount due: $790.00"], dict(sender="billing@otherstone.example", **CORRECTED)),
    (["Credit total: -$790.00", "Amount due: -$790.00"], CORRECTED),
    (["Amount due: $0.00"], CORRECTED),
])
def test_what_is_another_bill_or_asks_for_nothing_is_given_no_day(store, settings, lines, more):
    invoice(store, settings, "a", 8, FIRST)
    invoice(store, settings, "c", 2, lines, **more)
    services.digest_now(store, settings, TODAY)
    assert not any("which this one" in task.detail or task.due_date == DAY.isoformat() for task in store.get_email("c").actions)


def test_marked_done_its_bill_on_the_email_has_the_day_too(client, store, settings):
    revised(store, settings)
    services.digest_now(store, settings, TODAY)
    services.mark_done(store, "c", True)
    (paid,) = bills.paying(store, settings, store.get_email("c"), TODAY)
    assert paid["due"] == DAY.isoformat()
