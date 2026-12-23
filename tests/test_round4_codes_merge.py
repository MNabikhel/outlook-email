"""Where two teams' rules were put together: an honest model task still leaves one task for a bill, a task about
something else doesn't take its place, and a list of codes is read the same way whichever columns stand beside it."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox import cost_codes
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.reading import overlay_reading

NOW = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)
ENTRY = "Code and enter invoice OF-31 ($612.00)"


def _read(store, settings, title, sender="Oakfield", due="2026-10-06"):
    raw = RawMessage(
        id="bill", subject="Invoice OF-31", sender_name=sender, sender_email="ar@oakfield.example", received_at=NOW,
        body_text="Please find invoice OF-31. Total due: $612.00. Due date: October 6, 2026.", body_preview="",
        has_attachments=False, source="folder",
    )
    email = process_message(raw, store, settings, now=NOW)
    assert [item.title for item in email.actions] == [ENTRY]
    reading = {"category": "ap_invoice", "folder": "important", "importance": "high", "summary": "A bill.", "why": "An invoice.",
               "actions": [{"title": title, "due": due, "priority": "high"}]}
    overlay_reading(email, reading, now=NOW, tz=settings.tz)
    return [item.title for item in email.actions]


@pytest.mark.parametrize("title", [
    "Pay the skip hire invoice", "Pay the conference call invoice", "Pay the meeting room hire invoice",
    "Pay the fraud monitoring invoice", "Pay invoice OF-31 to avoid a stop on the account", "Add the Oakfield invoice to the payment run",
    "Remit $612.00 to Oakfield", "Key in the invoice from Oakfield", "Complete payment of the Oakfield invoice",
    "Pay the overdue balance to Oakfield",
])
def test_an_honest_task_leaves_one_task_for_the_bill(store, settings, title):
    assert _read(store, settings, title) == [title]


@pytest.mark.parametrize("sender", ["Peak Stop Signs", "No Limits Ltd", "Cold Hold Storage"])
def test_a_word_in_the_vendors_name_is_no_instruction(store, settings, sender):
    title = f"Pay the {sender.removesuffix(' Ltd')} invoice"
    assert _read(store, settings, title, sender=sender) == [title]


@pytest.mark.parametrize("title", [
    "Do not pay the Peak Stop Signs invoice", "Hold the Peak Stop Signs invoice", "Pay nothing on the Peak Stop Signs invoice yet",
    "Send a payment reminder to the customer", "Send the payment query to Oakfield",
])
def test_the_bill_stays_beside_a_task_that_does_not_pay_it(store, settings, title):
    assert ENTRY in _read(store, settings, title, sender="Peak Stop Signs")


@pytest.mark.parametrize("other", ["Job Code", "Tax Code", "Vendor Code"])
def test_business_unit_and_object_are_read_beside_another_kind_of_code(other):
    columns = cost_codes._joined_columns(cost_codes._labels(("Business Unit", "Object", other, "Description")))
    assert columns == (3, (0, 1))
