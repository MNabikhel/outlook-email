"""Sums of a million in words, a day on which something stops if a bill isn't paid, and short lists of papers wanted."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox import extract
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2027, 2, 22, 15, 0, tzinfo=timezone.utc)


def tasks(store, settings, body, *, subject="Note", sender="kim@summitsupply.example"):
    raw = RawMessage(
        id="m", subject=subject, sender_name="Kim", sender_email=sender, received_at=NOW, body_text=body, body_preview="",
        has_attachments=False, attachments=[], internet_message_id="<m@x>", threading={},
    )
    return process_message(raw, store, settings.model_copy(update={"mailbox": "dana@alderquay.example"}), now=NOW).actions


@pytest.mark.parametrize("said, figures", [
    ("one million two hundred thousand dollars", "$1,200,000"),
    ("two million five hundred dollars", "$2,000,500"),
    ("a million dollars", "$1,000,000"),
    ("three billion dollars", "$3,000,000,000"),
    ("a hundred dollars", "$100"),
])
def test_large_sums_in_words(said, figures):
    assert extract.in_figures(said) == figures


@pytest.mark.parametrize("said", [
    "one thousand and two thousand dollars", "a few hundred dollars", "a few hundred and fifty dollars", "2 hundred dollars",
    "1.2 million dollars", "half a million dollars", "one point two million dollars", "several thousand dollars",
])
def test_words_that_give_no_one_sum_stay_as_they_are(said):
    assert extract.in_figures(said) == said


def test_a_wire_of_a_million_is_not_a_smaller_one(store, settings):
    titles = " ".join(task.title for task in tasks(store, settings, "Dana, please wire one million two hundred thousand dollars by Friday."))
    assert "$1,200,000" in titles and "$200,000" not in titles


@pytest.mark.parametrize("line, due", [
    ("The cut-off is March 5.", "2027-03-05"),
    ("Your account closes on March 5.", "2027-03-05"),
    ("The account will be suspended on March 5.", "2027-03-05"),
    ("Service will be disconnected on March 5.", "2027-03-05"),
    ("Your line will be shut off on March 5.", "2027-03-05"),
    ("Our office closes on March 5.", None),
    ("The cut-off for spring orders is March 5.", None),
    ("The road closes on March 5.", None),
])
def test_the_day_something_stops_is_the_day_to_pay_by(store, settings, line, due):
    found = tasks(store, settings, f"Hi Dana,\n\nInvoice 4417 for $500.00 is for the January work. {line}\n\nKim", subject="Invoice 4417")
    assert [task.due_date for task in found if task.source == "invoice"] == [due]


@pytest.mark.parametrize("body, items, due", [
    ("I need these by Friday:\n- AR aging\n- Bank rec\n- P&L", 3, "2027-02-26"),
    ("Before Friday I need:\n1. AR aging\n2. Bank rec", 2, "2027-02-26"),
    ("The auditors need these by March 1:\n- AR aging\n- Lease schedule", 2, "2027-03-01"),
])
def test_a_short_list_of_papers_is_asked_for(store, settings, body, items, due):
    found = tasks(store, settings, f"Hi Dana,\n\n{body}\n\nRaj", sender="raj@alderquay.example")
    assert len(found) == items and {task.due_date for task in found} == {due}


def test_a_shopping_list_is_no_list_of_papers(store, settings):
    assert len(tasks(store, settings, "Hi Dana,\n\nOn the menu:\n- Soup\n- Bread rolls\n\nRaj", sender="raj@alderquay.example")) == 0


def test_what_a_contract_is_worth_is_no_sum_asked_for(store, settings):
    found = tasks(store, settings, "Dana,\n\nPlease reissue the schedule of values with that change before the meeting on 3/4. The contract total of $4,872,000 must not change.\n\nImani",
                  subject="Revised schedule of values required")
    assert [task.source for task in found] and not any("4,872,000" in task.title for task in found)


def test_a_calendar_with_names_gives_each_of_your_lines_once_and_nobody_elses(store, settings):
    lines = "- AP cutoff: Mon 3/1 (Lena)\n- Bank recs: Wed 3/3 (Dana)\n- Flux commentary: Fri 3/5 (Dana)\n"
    found = tasks(store, settings, f"Dana, please confirm the close calendar below by Friday:\n{lines}", subject="Close calendar", sender="raj@alderquay.example")
    assert not any("AP cutoff" in task.title for task in found)
    assert sorted((task.due_date for task in found if "Bank recs" in task.title or "Flux" in task.title)) == ["2027-03-03", "2027-03-05"]
    assert any("confirm" in task.title.lower() and task.due_date == "2027-02-26" for task in found)
