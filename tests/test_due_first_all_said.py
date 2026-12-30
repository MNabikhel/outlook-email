""" "Which bill is due first?" when many are due the same day, as rent on the 1st: those not listed are counted, never
left out without a word. All bills here are invented."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, quick_asks, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
STREETS = ("Maple", "Birch", "Cedar", "Aspen", "Willow", "Poplar", "Linden", "Hazel", "Rowan", "Elm", "Alder", "Beech", "Spruce", "Juniper")


@pytest.fixture
def rents(store, settings):
    def add(n, day, first=0):
        for at in range(first, first + n):
            process_message(RawMessage(
                id=f"rent-{at}", subject=f"Invoice RT-10{at:02}", sender_name=f"{STREETS[at]} Properties", sender_email=f"rent@{STREETS[at].lower()}.example", received_at=NOW - timedelta(days=2),
                body_text=f"Invoice number: RT-10{at:02}\nAmount due: ${1000 + at * 10:,}.00\nDue date: {day:%m/%d/%Y}\n", body_preview="", has_attachments=False, internet_message_id=f"<rent-{at}@x>",
            ), store, settings, now=NOW)

    return add


def _asked(store, settings, question="which bill is due first?"):
    return quick_asks.answer(quick_asks.Asked(store, settings, TODAY, question))


def test_ten_due_the_same_day_are_all_listed(store, settings, rents):
    rents(10, date(2026, 12, 24))
    rents(1, date(2026, 12, 26), first=10)
    told = _asked(store, settings)
    assert [name for name in STREETS[:11] if name not in told.text] == [] and "more" not in told.text, told.text
    assert told.text.count("After that") == 1 and len(told.emails) == 11


def test_more_than_a_list_holds_are_counted(store, settings, rents):
    rents(14, date(2026, 12, 24))
    told = _asked(store, settings)
    named = sum(name in told.text for name in STREETS)
    assert named == 12 and "2 more are due that day: Bills to pay, in the left menu, has them all." in told.text, told.text


@pytest.mark.parametrize(("n", "said"), [(2, "1 more is due that day too"), (4, "3 more are due that day too")])
def test_after_that_says_when_several_share_the_next_day(store, settings, rents, n, said):
    rents(1, date(2026, 12, 24))
    rents(n, date(2026, 12, 26), first=1)
    told = _asked(store, settings)
    assert told.text.startswith("**Maple Properties**") and "After that: **" in told.text and said in told.text, told.text


def test_those_on_hold_that_are_not_named_are_counted(store, settings, rents):
    rents(5, date(2026, 12, 23))
    for bill in [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]:
        services.mark_paying(store, settings, bill["id"], bill["key"], "hold", TODAY, reason="short shipped")
    rents(1, date(2026, 12, 24), first=5)
    told = _asked(store, settings)
    assert told.text.startswith("**Poplar Properties**") and told.text.count("On hold, and due by then too: ") == 3 and "2 more on hold are due by then." in told.text, told.text


def test_whats_next_after_it_has_all_of_that_day(store, settings, rents):
    """The answer before showed only one of them, and counted the rest."""
    rents(1, date(2026, 12, 24))
    rents(4, date(2026, 12, 26), first=1)
    rents(1, date(2026, 12, 28), first=5)
    before, earlier = _asked(store, settings).emails, []
    for question, there in (("what's next?", STREETS[1:6]), ("and what's next?", STREETS[5:6])):
        earlier.append(("which bill is due first?" if not earlier else "what's next?", [email.id for email in before]))
        told = quick_asks.answer(quick_asks.Asked(store, settings, TODAY, question, before=earlier[-1][1], earlier=list(earlier)))
        assert [name for name in STREETS if f"**{name} Properties**" in told.text] == sorted(there, key=STREETS.index), told.text
        before = told.emails


def test_whats_next_of_some_bills_stays_with_those(store, settings, rents):
    rents(3, date(2026, 12, 24))
    rents(3, date(2026, 12, 26), first=3)
    some = ["rent-0", "rent-3"]
    first = quick_asks.answer(quick_asks.Asked(store, settings, TODAY, "which of those is due first?", before=some, earlier=[("what do we owe Maple and Aspen?", some)]))
    ids = [email.id for email in first.emails]
    told = quick_asks.answer(quick_asks.Asked(store, settings, TODAY, "what's next?", before=ids, earlier=[("what do we owe Maple and Aspen?", some), ("which of those is due first?", ids)]))
    assert told.text.startswith("**Aspen Properties**") and len(told.emails) == 1, told.text
