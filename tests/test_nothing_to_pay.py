"""Mail that only says money was taken already, or why a bill is held, makes no task to pay or to hold. A bill still to
be collected or paid keeps its task, and so does a real ask to hold."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)


def tasks(store, settings, subject, body, sender="billing@vanhire.example"):
    settings.mailbox = "dana.reed@brookfield-build.example"
    raw = RawMessage(
        id="m", subject=subject, sender_name="Pat Cole", sender_email=sender, received_at=NOW, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<m@x>",
        threading={"to": ["tom@brookfield-build.example"], "cc": ["dana.reed@brookfield-build.example"]},
    )
    process_message(raw, store, settings, now=NOW)
    return [item.title for item, _email in store.list_actions()]


@pytest.mark.parametrize("body", [
    "We have collected £612.40 by direct debit on 14 December for agreement MF-2207. Your VAT invoice is available in your online account. No action is required.",
    "£612.40 has been collected by direct debit. Your VAT invoice is available online.",
    "Your direct debit of £612.40 was taken today. Your invoice is in your account.",
])
def test_money_already_collected_is_not_to_pay(store, settings, body):
    found = tasks(store, settings, "Your direct debit has been collected", body)
    assert not [title for title in found if "£612.40" in title or title.startswith(("Code and enter", "Pay"))], found


@pytest.mark.parametrize("body", [
    "Invoice MF-9 for £612.40 is due on 28 December. It will be collected by direct debit. No action is needed unless your details have changed.",
    "We have collected £100.00 by direct debit. The balance of £512.40 on invoice MF-9 is due by 28 December.",
    "We have collected £100.00 by direct debit. Please pay the remaining £512.40 on invoice MF-9 by bank transfer.",
])
def test_a_bill_with_money_still_to_go_keeps_its_task(store, settings, body):
    assert tasks(store, settings, "Invoice MF-9", body)


COLLEAGUE = "rita@brookfield-build.example"


def test_why_something_is_held_told_to_another_is_no_ask_to_hold(store, settings):
    body = ("Tom, the Oakridge delivery note hasn't turned up. Can you chase the yard and get a signed copy over to accounts by Wednesday? "
            "Copying Dana so she knows why the invoice is on hold.")
    found = tasks(store, settings, "Tom - can you chase the delivery note?", body, COLLEAGUE)
    assert not [title for title in found if title.startswith("Hold")], found


@pytest.mark.parametrize("body", [
    "Please hold invoice 5530 until the delivery note turns up.",
    "Tom, chase the yard. Dana, please hold invoice 5530.",
    "Copying Dana so she knows why invoice 5530 is on hold.",
    "Copying Dana so she knows why the invoice is on hold. Please don't pay it.",
    "So they know why the invoice is on hold, hold it until Friday.",
])
def test_a_real_hold_still_makes_the_task(store, settings, body):
    found = tasks(store, settings, "Oakridge invoice", body, COLLEAGUE)
    assert [title for title in found if title.startswith("Hold")], found
