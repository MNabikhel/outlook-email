"""What the local model's reading does to an email's tasks: a deadline found in the email stays on the task list, and a
figure or a date the model made up is never shown as the email's."""

from __future__ import annotations

from datetime import date, datetime, timezone

import httpx
import pytest

from controller_inbox import bills
from controller_inbox.digest import build_digest
from controller_inbox.services import correct_category
from controller_inbox.models import ActionStatus, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import overlay_reading, ungrounded_amounts

READING = {"category": "tax_document", "folder": "important", "importance": "high", "summary": "An IRS notice to answer.", "why": "It asks for a reply."}
NOTICE = "Notice CP2000 — Information mismatch"
NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)


def _find(store, subject):
    return next(email for email in store.list_emails(limit=100) if email.subject == subject)


def _tasks(email):
    return [(item.title, item.due_date) for item in email.actions]


def _due_today(store, settings, day):
    board = build_digest(store, as_of=day, generated_at=NOW, tz=settings.tz, finance=True)
    return [row["title"] for row in board["due_today"]]


def _mail(store, settings, body, subject="A note", sender="priya@harbor.example", now=NOW):
    raw = RawMessage(
        id=subject, subject=subject, sender_name="Priya Raman", sender_email=sender, received_at=now, body_text=body,
        body_preview="", has_attachments=False, source="folder",
    )
    return process_message(raw, store, settings, now=now)


# Actions as small models send them that carry no date, or can't be used at all.
NO_DEADLINE = {
    "no date": [{"title": "Respond to the IRS notice", "due": None, "priority": "high"}],
    "no action": [{"title": "No action required", "due": None, "priority": "low"}],
    "strings": ["Answer the notice by October 12"],
    "another key": [{"task": "Send the files"}],
    "none": [{"title": "None"}, {"title": "N/A"}],
    "the format": [{"title": "<task>", "due": "YYYY-MM-DD or null", "priority": "high"}],
}


@pytest.mark.parametrize("name", NO_DEADLINE)
def test_a_deadline_the_scripts_found_stays_after_the_model_read_the_email(loaded, settings, name):
    email = _find(loaded, NOTICE)
    before = _tasks(email)
    assert before and {day for _title, day in before} == {"2026-10-12"}
    overlay_reading(email, {**READING, "actions": NO_DEADLINE[name]}, now=NOW, tz=settings.tz)
    loaded.upsert_email(email)
    after = _tasks(_find(loaded, NOTICE))
    assert [task for task in after if task[1]] == before, "still due October 12"
    assert _due_today(loaded, settings, date(2026, 10, 12)) == [title for title, _day in before]
    extra = [title for title, day in after if not day]
    assert extra == (["Respond to the IRS notice"] if name == "no date" else []), "what isn't a task isn't listed"


def test_a_task_of_the_models_due_that_day_stands_for_the_scripts(loaded, settings):
    email = _find(loaded, NOTICE)
    overlay_reading(email, {**READING, "actions": [{"title": "Answer the IRS", "due": "2026-10-12", "priority": "high"}]}, now=NOW, tz=settings.tz)
    assert _tasks(email) == [("Answer the IRS", "2026-10-12")]


@pytest.mark.parametrize("title", ["Code and enter invoice INV-10482", "Enter the invoice INV-10482", "Pay invoice INV-10482"])
def test_the_models_task_for_the_same_invoice_gets_its_due_date(loaded, settings, title):
    email = loaded.get_email("demo-inv-10482")
    old = next(item for item in email.actions if item.source == "invoice")
    assert old.due_date == "2026-10-05"
    overlay_reading(email, {**READING, "category": "ap_invoice", "actions": [{"title": title, "due": None, "priority": "high"}]}, now=NOW, tz=settings.tz)
    task = next(item for item in email.actions if item.title == title)
    assert (task.id, task.due_date) == (old.id, "2026-10-05")
    assert not any(item.title == old.title for item in email.actions), "one task for it, not two"


def test_the_day_an_invoices_terms_come_to_is_kept(store, settings):
    email = _mail(
        store, settings, "Invoice LS-7701 for $612.00. Invoice date: September 21, 2026. Terms: Net 30. Total due: $612.00", subject="Invoice LS-7701",
        sender="ar@lakeside.example",
    )
    due = email.due_day
    assert due == "2026-10-21"
    overlay_reading(email, {**READING, "category": "ap_invoice", "actions": [{"title": "Pay invoice LS-7701", "due": None}]}, now=NOW, tz=settings.tz)
    assert email.due_day == due and [item.due_date for item in email.actions if item.title == "Pay invoice LS-7701"] == [due]


def test_a_finished_deadline_doesnt_come_back(loaded, settings):
    email = _find(loaded, NOTICE)
    for item in email.actions:
        item.status = ActionStatus.DONE
    overlay_reading(email, {**READING, "actions": NO_DEADLINE["no date"]}, now=NOW, tz=settings.tz)
    assert [item.title for item in email.actions if item.status == ActionStatus.OPEN] == ["Respond to the IRS notice"]


def test_a_later_date_from_elsewhere_in_the_email_doesnt_put_a_deadline_off(store, settings):
    email = _mail(
        store, settings, "Please approve the PO by October 9, 2026.\n\nPlease send the accrual support by October 30, 2026.", subject="PO 7781",
    )
    assert {day for _title, day in _tasks(email)} == {"2026-10-09", "2026-10-30"}
    overlay_reading(email, {**READING, "category": "approval_request", "actions": [
        {"title": "Approve the PO and send the accrual support", "due": "2026-10-30", "priority": "high"},
    ]}, now=NOW, tz=settings.tz)
    assert {day for _title, day in _tasks(email)} == {"2026-10-09", "2026-10-30"}


def test_a_day_the_email_names_in_words_is_the_emails(store, settings):
    # Tuesday September 22: "by Friday" is the 25th, which no list of the email's due dates has.
    email = _mail(store, settings, "Can you send me the signed form by Friday? Thanks, Priya", subject="The form")
    assert [day for _title, day in _tasks(email)] == ["2026-09-25"]
    overlay_reading(email, {**READING, "category": "reply_needed", "summary": "Priya needs the signed form by September 25.", "actions": [
        {"title": "Send Priya the signed form by September 25", "due": "2026-09-25", "priority": "high"},
    ]}, now=NOW, tz=settings.tz)
    assert _tasks(email) == [("Send Priya the signed form by September 25", "2026-09-25")]
    assert email.summary == "Priya needs the signed form by September 25."
    assert not any(reason.startswith("Checked:") for reason in email.importance_reasons)


# Figures and dates the email doesn't have --------------------------------------------------------------------------
@pytest.mark.parametrize("title", [
    "Pay the IRS $34,100.00 by October 12", "Pay the IRS by November 30", "Pay 34,100.00 USD to the IRS", "Send €3,400 to the IRS",
])
def test_a_task_with_a_figure_or_date_the_email_doesnt_have_is_left_out(loaded, settings, title):
    email = _find(loaded, NOTICE)
    before = _tasks(email)
    overlay_reading(email, {**READING, "actions": [{"title": title, "due": "2026-10-12", "priority": "high"}]}, now=NOW, tz=settings.tz)
    assert _tasks(email) == before, "the scripts' tasks stay in its place"
    assert any(reason.startswith("Checked: Left out 1 task") and "not in the message" in reason for reason in email.importance_reasons)


def test_what_the_left_out_task_covered_is_not_lost_with_it(store, settings):
    email = _mail(store, settings, "Could you send me the August accrual for Harbor? Thanks, Priya", subject="Accrual")
    (before,) = _tasks(email)
    assert before[1] is None
    overlay_reading(email, {**READING, "category": "reply_needed", "actions": [
        {"title": "Send Priya the $9,100.00 accrual"}, {"title": "Thank Priya"},
    ]}, now=NOW, tz=settings.tz)
    assert _tasks(email) == [("Thank Priya", None), before]


@pytest.mark.parametrize("summary", [
    "Northwind invoice for 18,250.00 USD.", "€98,500.00 is owed.", "Pay USD 98,500.00 now.", "CAD 98,500.00 is due.", "CAD98500 is due.",
    "98,500 dollars are owed.", "Northwind invoice for $12,850.00, due October 30.", "Due 10/30/2026.", "A 7.5% late fee applies.",
])
def test_a_summary_with_a_figure_or_date_the_email_doesnt_have_isnt_shown(loaded, settings, summary):
    email = loaded.get_email("demo-inv-10482")
    script_line = email.summary
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": summary, "actions": []}, now=NOW, tz=settings.tz)
    assert email.summary == script_line
    assert any(reason.startswith("Checked: Kept the script summary") for reason in email.importance_reasons)


@pytest.mark.parametrize("summary", [
    "Northwind invoice INV-10482 for 12,850.00 USD, due October 5.", "Northwind's $12.9k invoice is due Oct 5, 2026.",
    "USD 12,850 is due 10/5/2026.", "Invoice INV-10482 of 2026-10-05 needs entering.",
])
def test_a_summary_that_writes_the_emails_own_figures_another_way_is_kept(loaded, settings, summary):
    email = loaded.get_email("demo-inv-10482")
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": summary, "actions": []}, now=NOW, tz=settings.tz)
    assert email.summary == summary


def test_the_reason_given_doesnt_carry_a_made_up_figure_either(loaded, settings):
    email = _find(loaded, NOTICE)
    overlay_reading(email, {**READING, "why": "The IRS wants $34,100.00.", "actions": []}, now=NOW, tz=settings.tz)
    assert not any("34,100" in reason for reason in email.importance_reasons)


def test_a_copied_reply_format_is_never_a_summary(loaded, settings):
    email = _find(loaded, NOTICE)
    script_line = email.summary
    overlay_reading(email, {**READING, "summary": "<one sentence>", "why": "<one sentence>", "actions": []}, now=NOW, tz=settings.tz)
    assert email.summary == script_line and not any("one sentence" in reason for reason in email.importance_reasons)


def test_an_amount_written_only_in_the_message_is_not_made_up_and_the_day_of_a_date_is_no_amount(loaded):
    email = loaded.get_email("demo-inv-10482")
    email.body_text += "\nThe freight of 1,377.25 comes on a separate bill on September 22, 2026."
    for said in ("Freight of $1,377.25 follows.", "Freight of USD 1,377.25 follows.", "Freight of 1,377.25 follows."):
        assert ungrounded_amounts(said, email) == [], said
    assert ungrounded_amounts("A fee of $22 applies.", email) == ["$22"] and ungrounded_amounts("A fee of EUR 22 applies.", email) == ["EUR 22"]


def test_a_figure_the_user_asked_a_draft_to_give_is_not_made_up(loaded):
    email = loaded.get_email("demo-inv-10482")
    assert ungrounded_amounts("We can pay $5,000 now.", email) == ["$5,000"]
    assert ungrounded_amounts("We can pay $5,000 now.", email, also="offer $5,000 now, the rest in October") == []


# Draft a reply -----------------------------------------------------------------------------------------------------
def _draft(store, settings, monkeypatch, content, *, finish="stop", instructions=""):
    """The draft of a reply to the sample question, and how long the request for it waits."""
    from controller_inbox import assistant, local_llm

    waits = []

    def post(url, *, json, timeout, **_kwargs):
        waits.append(timeout if isinstance(timeout, (int, float)) else timeout.read)
        reply = {"choices": [{"message": {"content": content}, "finish_reason": finish}]}
        return httpx.Response(200, json=reply, request=httpx.Request("POST", url))

    settings.llm = True
    monkeypatch.setattr(local_llm.httpx, "get", lambda url, **_k: httpx.Response(
        200, json={"data": [{"id": "qwen3-8b"}]}, request=httpx.Request("GET", url)))
    monkeypatch.setattr(local_llm.httpx, "post", post)
    return assistant.draft_reply(settings, store.get_email("demo-question"), instructions=instructions, store=store), waits


def test_a_draft_waits_as_long_as_the_user_set(loaded, settings, monkeypatch):
    from controller_inbox import model_fit

    _reply, waits = _draft(loaded, settings, monkeypatch, "Hi Maya,\n\nWill do.")
    assert waits == [300]
    model_fit.set_wait(loaded, "qwen3-8b", 30)
    _reply, waits = _draft(loaded, settings, monkeypatch, "Hi Maya,\n\nWill do.")
    assert waits == [1800]


def test_a_draft_that_ran_out_of_room_says_so(loaded, settings, monkeypatch):
    draft, _waits = _draft(loaded, settings, monkeypatch, "Hi Maya,\n\nThere are a few points to go", finish="length")
    assert draft["mode"] == "model" and draft["text"].endswith("points to go") and draft["note"].startswith("The draft was cut off at the end")
    draft, _waits = _draft(loaded, settings, monkeypatch, "Hi Maya,\n\nWill do.")
    assert draft["note"] == ""


def test_a_draft_may_give_the_amount_the_user_asked_it_to(loaded, settings, monkeypatch):
    said = "Hi Maya,\n\nWe can offer $5,000 now."
    assert _draft(loaded, settings, monkeypatch, said)[0]["mode"] == "template"
    assert _draft(loaded, settings, monkeypatch, said, instructions="offer $5,000 now")[0]["mode"] == "model"


BILL = "Invoice number: INV-4471\nAmount due: $4,860.00\nDue date: October 2, 2026\n\nPlease pay by the due date.\nQuill Supply"


def _bill(store, settings, body=BILL):
    return _mail(store, settings, body, subject="Invoice INV-4471", sender="billing@quill.example")


def _to_pay(store, settings):
    board = bills.board(store, settings, NOW.date())
    return [bill["amount"] for group in board["groups"] for bill in group["bills"]]


@pytest.mark.parametrize("category", ["reply_needed", "approval_request", "newsletter", "other"])
def test_the_model_cant_take_a_bill_written_in_the_email_off_bills_to_pay(store, settings, category):
    email = _bill(store, settings)
    assert _to_pay(store, settings) == [4860.0]
    overlay_reading(email, {**READING, "category": category, "summary": "Quill wrote about an invoice.", "actions": []}, now=NOW, tz=settings.tz)
    store.upsert_email(email)
    assert _to_pay(store, settings) == [4860.0]


def test_you_can_still_file_that_bill_as_something_else(store, settings):
    email = _bill(store, settings)
    overlay_reading(email, {**READING, "category": "reply_needed", "summary": "Quill wrote.", "actions": []}, now=NOW, tz=settings.tz)
    store.upsert_email(email)
    correct_category(store, settings, email.id, "newsletter", "A newsletter.")
    assert _to_pay(store, settings) == []


@pytest.mark.parametrize("title,due", [
    ("Reply to Quill to thank them", "2026-10-02"),
    ("Mark invoice INV-4471 as paid", "2026-10-02"),
    ("Mark invoice INV-4471 as paid", None),
    ("Book a room for the review", "2026-10-02"),
])
def test_another_task_of_the_models_doesnt_replace_entering_the_invoice(store, settings, title, due):
    email = _bill(store, settings)
    old = next(item for item in email.actions if item.source == "invoice")
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": "A bill from Quill.", "actions": [{"title": title, "due": due}]}, now=NOW, tz=settings.tz)
    assert (old.title, old.due_date) in _tasks(email)
    assert title in [item.title for item in email.actions]


def test_an_invoice_with_no_due_date_keeps_its_entry_task_beside_another(store, settings):
    email = _bill(store, settings, "Invoice number: INV-4471\nAmount due: $4,860.00\n\nPlease pay.\nQuill Supply")
    old = next(item for item in email.actions if item.source == "invoice")
    assert not old.due_date
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": "A bill from Quill.", "actions": [{"title": "Reply to Quill to thank them", "due": None}]}, now=NOW, tz=settings.tz)
    assert old.title in [item.title for item in email.actions]


@pytest.mark.parametrize("title", ["Pay Quill", "Approve the Quill payment", "Please enter the Quill bill", "Review and approve invoice INV-4471", "Schedule payment to Quill"])
def test_the_models_task_to_enter_or_pay_it_that_day_stands_for_the_scripts(store, settings, title):
    email = _bill(store, settings)
    old = next(item for item in email.actions if item.source == "invoice")
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": "A bill from Quill.", "actions": [{"title": title, "due": "2026-10-02"}]}, now=NOW, tz=settings.tz)
    assert old.title not in [item.title for item in email.actions] and title in [item.title for item in email.actions]


@pytest.mark.parametrize("title", [
    "Review invoice INV-4471 and pay it", "Ensure payment of invoice INV-4471 by the due date", "Review invoice INV-4471 for payment",
    "Initiate payment to Quill", "Issue payment for INV-4471", "Authorize payment of INV-4471", "Add invoice INV-4471 to the AP system",
    "Payment of $4,860.00 due to Quill", "Enter Quill's $4,860.00", "Get INV-4471 approved and paid", "Review, code and enter invoice INV-4471",
    "Make sure invoice INV-4471 gets paid",
])
def test_other_words_for_entering_or_paying_it_leave_one_task(store, settings, title):
    email = _bill(store, settings)
    old = next(item for item in email.actions if item.source == "invoice")
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": "A bill from Quill.", "actions": [{"title": title, "due": "2026-10-02"}]}, now=NOW, tz=settings.tz)
    assert old.title not in [item.title for item in email.actions] and title in [item.title for item in email.actions]


@pytest.mark.parametrize("title", [
    "Send Quill the payment confirmation", "Schedule a call about the payment", "Reply to Quill about payment terms",
    "Confirm that payment was received", "Do not pay invoice INV-4471", "Record invoice INV-4471 as paid", "Ensure the meeting room is booked",
    "Review invoice INV-4471 for errors",
])
def test_a_task_that_only_speaks_of_payment_stands_beside_entering_it(store, settings, title):
    email = _bill(store, settings)
    old = next(item for item in email.actions if item.source == "invoice")
    overlay_reading(email, {**READING, "category": "ap_invoice", "summary": "A bill from Quill.", "actions": [{"title": title, "due": "2026-10-02"}]}, now=NOW, tz=settings.tz)
    assert old.title in [item.title for item in email.actions]


@pytest.mark.parametrize("category", ["approval_request", "reply_needed", "purchase_order"])
def test_an_attached_bill_takes_the_models_category_and_stays_on_bills_to_pay(store, settings, category):
    text = "INVOICE\nInvoice number: INV-4471\nAmount due: $4,860.00\nDue date: October 2, 2026"
    raw = RawMessage(
        id="att", subject="Invoice INV-4471", sender_name="Quill", sender_email="billing@quill.example", received_at=NOW,
        body_text="Please approve the attached invoice.", body_preview="", has_attachments=True, source="folder",
        attachments=[RawAttachment(id="a", filename="Invoice INV-4471.txt", content_type="text/plain", size_bytes=len(text), content=text.encode())],
    )
    email = process_message(raw, store, settings, now=NOW)
    assert _to_pay(store, settings) == [4860.0]
    overlay_reading(email, {**READING, "category": category, "summary": "Quill wants an approval.", "actions": []}, now=NOW, tz=settings.tz)
    store.upsert_email(email)
    assert email.category.value == category
    assert _to_pay(store, settings) == [4860.0]
