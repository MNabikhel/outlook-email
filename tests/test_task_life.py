"""The life of a task: what the user did with it is what Undo gives back."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import services
from helpers import PAGE

BILL = "demo-packaging"  # a bill of the sample mail with its one task, to enter it


def _to_pay(store, settings, email_id):
    return services.bills_to_pay(store, settings, email_id, date.today())


@pytest.fixture
def bill(loaded, settings):
    email = next(e for e in loaded.list_emails(limit=-1) if _to_pay(loaded, settings, e.id) and len(loaded.get_email(e.id).actions) == 1)
    return loaded.get_email(email.id)


def test_undoing_a_reopened_task_leaves_its_bill_done(client, loaded, settings, bill):
    client.post(f"/api/mail/{bill.id}/done", json={"done": True}, headers=PAGE)
    task = bill.actions[0].id
    client.post(f"/api/tasks/{task}", json={"status": "open"}, headers=PAGE)  # a slip in the Done list
    client.post(f"/api/tasks/{task}", json={"status": "done", "undo": True}, headers=PAGE)  # its Undo
    assert loaded.is_done(bill.id) and not _to_pay(loaded, settings, bill.id)
    client.post(f"/api/mail/{bill.id}/done", json={"done": False}, headers=PAGE)
    assert loaded.get_email(bill.id).actions[0].status.value == "open"


def test_undoing_a_reopened_task_keeps_every_task_done_with_its_email(client, loaded):
    email = next(e for e in (loaded.get_email(x.id) for x in loaded.list_emails(limit=-1)) if len(e.actions) > 1 and "fraud_risk" not in e.flags
                 and all(a.source not in ("fraud_rule", "caution_rule") for a in e.actions))
    client.post(f"/api/mail/{email.id}/done", json={"done": True}, headers=PAGE)
    client.post(f"/api/tasks/{email.actions[0].id}", json={"status": "open"}, headers=PAGE)
    client.post(f"/api/tasks/{email.actions[0].id}", json={"status": "done", "undo": True}, headers=PAGE)
    client.post(f"/api/mail/{email.id}/done", json={"done": False}, headers=PAGE)
    assert {a.status.value for a in loaded.get_email(email.id).actions} == {"open"}


def test_ticking_a_reopened_bill_task_again_later_does_not_say_the_bill_is_paid(client, loaded, settings, bill):
    client.post(f"/api/mail/{bill.id}/done", json={"done": True}, headers=PAGE)
    task = bill.actions[0].id
    client.post(f"/api/tasks/{task}", json={"status": "open"}, headers=PAGE)
    client.post(f"/api/tasks/{task}", json={"status": "done"}, headers=PAGE)  # entered, not paid: a tick, not Undo
    assert not loaded.is_done(bill.id) and _to_pay(loaded, settings, bill.id)


def test_reopening_a_finished_task_by_mistake_and_undoing_it_leaves_the_bill_done(site, page, loaded, settings, bill):
    loaded.set_done(bill.id, True)
    task = bill.actions[0]
    page.goto(f"{site}/app/tasks?status=done")
    row = page.locator("#list .item", has_text=task.title).first
    row.hover()
    row.locator(".item-done").click()
    with page.expect_response(lambda r: "undo" in (r.request.post_data or "")):
        page.locator(".toast", has_text="Task reopened").get_by_role("button", name="Undo", exact=True).click()
    assert loaded.is_done(bill.id) and not _to_pay(loaded, settings, bill.id)


def test_a_bills_task_opened_again_stays_open_when_the_email_is_read_again(client, loaded, settings, bill):
    task = bill.actions[0].id
    loaded.mark_bill(bill.id, "email", "done", tasks=[task])  # as Done on its row of Bills to pay closes it
    client.post(f"/api/tasks/{task}", json={"status": "open"}, headers=PAGE)
    loaded.upsert_email(loaded.get_email(bill.id))  # read again
    assert next(a for a in loaded.get_email(bill.id).actions if a.id == task).status.value == "open"
