"""What the local model answers may never take a bill's task off the list, show what it made up, or stop the run."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox.local_llm import Reply, _find_reading, parse_json_object
from controller_inbox.models import RawMessage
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
    ['{"category": "ap_invoice", "summary": ' + "9" * 5000 + "}", '{"category": "a", "x": ' + "[" * 100_000 + "]" * 100_000 + "}"],
    ids=["a number without end", "brackets without end"],
)
def test_an_answer_that_cannot_be_read_is_only_unusable(answer):
    assert _find_reading(Reply(content=answer)) is None
    parse_json_object(answer)  # nothing is raised: the run goes on to the next email
