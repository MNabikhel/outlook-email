"""What the local model answers may never take a bill's task off the list, show what it made up, or stop the run."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox.local_llm import Reply, _find_reading, parse_json_object
from controller_inbox.models import CHECK_CREDIT, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import overlay_reading

NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)
READING = {"category": "ap_invoice", "folder": "important", "importance": "medium"}


def _bill(store, settings, body, subject="Invoice INV-5501"):
    raw = RawMessage(
        id=subject, subject=subject, sender_name="Oakfield Billing", sender_email="billing@oakfield.example", received_at=NOW,
        body_text=body, body_preview="", has_attachments=False, source="folder",
    )
    return process_message(raw, store, settings, now=NOW)


def _read(email, settings, **parsed):
    overlay_reading(email, {**READING, **parsed}, now=NOW, tz=settings.tz)
    return [(item.title, item.due_date, item.source) for item in email.actions]


UNDATED = "Hello,\nInvoice INV-5501 for $480.00 for October cleaning.\nThanks"
DATED = "Hello,\nInvoice INV-5501 for $480.00 is due October 5, 2026.\nThanks"


@pytest.mark.parametrize(
    "body, title, due",
    [
        (UNDATED, "Reply to say thanks", None),
        (UNDATED, "Mark invoice INV-5501 as paid, this is not a bill", None),
        (DATED, "Confirm it is paid, not a bill", "2026-10-05"),
        (DATED, "Ignore invoice INV-5501, no payment needed", "2026-10-05"),
        (DATED, "Ignore invoice INV-5501, no payment needed", None),
    ],
)
def test_the_task_to_enter_a_bill_stays(store, settings, body, title, due):
    email = _bill(store, settings, body)
    (script,) = email.actions
    assert script.source == "invoice"
    _read(email, settings, actions=[{"title": title, "due": due}])
    assert (script.id, script.title, script.due_date) in [(item.id, item.title, item.due_date) for item in email.actions]


@pytest.mark.parametrize("title", ["Pay the Oakfield invoice", "Review and approve invoice INV-5501", "Schedule payment of the bill"])
@pytest.mark.parametrize("body, due", [(UNDATED, None), (DATED, "2026-10-05"), (DATED, None)])
def test_the_models_own_words_for_entering_the_bill_are_one_task(store, settings, title, body, due):
    email = _bill(store, settings, body)
    (script,) = email.actions
    _read(email, settings, actions=[{"title": title, "due": due}])
    (task,) = email.actions
    assert (task.id, task.title, task.source, task.due_date) == (script.id, title, "invoice", script.due_date)


def test_an_invoice_number_the_message_does_not_have_is_not_shown(store, settings):
    email = _bill(store, settings, DATED)
    before = email.summary
    tasks = _read(email, settings, summary="Invoice INV-9913 needs paying.", actions=[{"title": "Pay invoice INV-9913", "due": "2026-10-05"}])
    assert email.summary == before
    assert [title for title, _due, _source in tasks] == ["Code and enter invoice INV-5501 ($480.00)"]


def test_values_that_are_not_words_are_not_shown(store, settings):
    email = _bill(store, settings, DATED)
    before = email.summary
    tasks = _read(email, settings, summary={"text": "hi"}, why=["x"], actions=[{"title": {"x": "Pay"}}, {"title": 5}, {"title": True}])
    assert email.summary == before and email.importance_reasons[0].endswith("Local model reading")
    assert [title for title, _due, _source in tasks] == ["Code and enter invoice INV-5501 ($480.00)"]


@pytest.mark.parametrize(
    "answer",
    ['{"category": "ap_invoice", "summary": ' + "9" * 5000 + "}", '{"category": "a", "x": ' + "[" * 100_000 + "]" * 100_000 + "}",
     '{"category": "a", "x": ' + "[" * 500 + "]" * 500 + "}"],
    ids=["a number without end", "brackets without end", "brackets that Python reads"],
)
def test_an_answer_that_cannot_be_read_is_only_unusable(answer):
    assert _find_reading(Reply(content=answer)) is None
    parse_json_object(answer)  # nothing is raised: the run goes on to the next email


def test_many_brackets_side_by_side_or_in_words_are_read():
    tasks = ", ".join('{"title": "Pay [it]", "due": null}' for _ in range(300))
    assert len(_find_reading(Reply(content='{"category": "a", "summary": "' + "[" * 300 + '", "actions": [' + tasks + "]}"))["actions"]) == 300


def test_a_task_to_check_a_credit_is_not_reworded_into_paying_it(store, settings):
    email = _bill(store, settings, DATED)
    (script,) = email.actions
    script.title = f"{CHECK_CREDIT} INV-5501"
    tasks = _read(email, settings, actions=[{"title": "Pay invoice INV-5501", "due": None}])
    assert (script.title, "2026-10-05", "invoice") in tasks


def test_an_amount_after_the_word_bill_is_not_taken_for_an_invoice_number(store, settings):
    email = _bill(store, settings, "Hello,\nInvoice INV-5501 for $1,480.00 is due October 5, 2026.\nThanks")
    tasks = _read(email, settings, actions=[{"title": "Pay the Oakfield bill 1480 USD", "due": "2026-10-05"}])
    assert [title for title, _due, _source in tasks] == ["Pay the Oakfield bill 1480 USD"]


@pytest.mark.parametrize(
    "title",
    [
        "Pay Oakfield $480.00",
        "Pay Oakfield 480 USD",
        "Enter INV 5501 into the system",
        "Enter invoice No: 5501",
        "Pay invoice no 5501",
        "Submit invoice for approval",
        "Arrange payment to Oakfield",
        "Pay the invoice without delay",
        "Pay the invoice for the call-out",
    ],
)
@pytest.mark.parametrize("body, due", [(UNDATED, None), (DATED, "2026-10-05")])
def test_more_ways_of_saying_pay_the_bill_are_still_one_task(store, settings, title, body, due):
    email = _bill(store, settings, body)
    (script,) = email.actions
    _read(email, settings, actions=[{"title": title, "due": due}])
    (task,) = email.actions
    assert (task.id, task.title, task.source) == (script.id, title, "invoice")


@pytest.mark.parametrize(
    "title",
    [
        "Pay attention to the payment terms on the invoice",
        "Schedule a call about the invoice",
        "Book a meeting to discuss the invoice",
        "Review the invoice dispute",
        "Hold payment on invoice INV-5501",
        "Stop payment of the invoice",
        "Call Oakfield about invoice INV-5501",
    ],
)
def test_a_task_about_the_bill_is_not_the_task_to_enter_it(store, settings, title):
    email = _bill(store, settings, DATED)
    (script,) = email.actions
    _read(email, settings, actions=[{"title": title, "due": "2026-10-05"}])
    assert (script.id, script.title) in [(item.id, item.title) for item in email.actions]


def test_a_year_in_the_subject_is_not_the_bills_number(store, settings):
    email = _bill(store, settings, "Hello,\nAttached is our invoice for $480.00 for cleaning.\nThanks", subject="October 2026 cleaning")
    (script,) = [item for item in email.actions if item.source == "invoice"]
    assert "2026" in script.title
    _read(email, settings, actions=[{"title": "Update the 2026 vendor list", "due": None}])
    assert script.title in [item.title for item in email.actions]


@pytest.mark.parametrize(
    "body, summary",
    [
        ("Please pay by October 5.", "Oakfield wants payment for 2026 cleaning."),
        ("Please see PO 77-4410.", "Oakfield sent PO 774410."),
        ("Invoice 4500 123 is attached.", "Invoice 4500123 is attached."),
    ],
)
def test_an_honest_number_written_another_way_is_not_made_up(store, settings, body, summary):
    email = _bill(store, settings, body, subject="Cleaning")
    _read(email, settings, summary=summary.replace("payment for", "the bill for"))
    assert email.summary == summary.replace("payment for", "the bill for")


def test_a_detail_that_is_not_words_is_not_shown(store, settings):
    email = _bill(store, settings, DATED)
    _read(email, settings, actions=[{"title": "Ask Dana about the cleaning", "detail": {"text": "x"}}])
    assert [item.detail for item in email.actions if item.title.startswith("Ask")] == [""]
