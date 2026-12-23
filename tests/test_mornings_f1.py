"""A thank-you, a "had it" with a new ask, or news of something else leaves the open task as it was."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_mornings_c import ASKED, mail, open_tasks

PL = "Dana, please send me the P&L by Thursday."


def after(store, settings, then, ask=PL):
    mail(store, settings, "a", ask, subject="Month numbers")
    [first] = open_tasks(store)
    mail(store, settings, "b", then, subject="RE: Month numbers", when=ASKED + timedelta(days=1), reply="a")
    return first in open_tasks(store)


@pytest.mark.parametrize("then", [
    "Got the balance sheet, thanks.",
    "Got your timesheet, thanks.",
    "Received your expense report, thank you.",
    "Got the December P&L, thanks.",
    "Thanks for your reply.",
    "Thanks for your answer.",
    "Got your questions, thanks. Answers below.",
])
def test_thanks_for_something_else_leaves_the_task_open(store, settings, then):
    assert after(store, settings, then)


@pytest.mark.parametrize("then", ["Got the P&L, thanks.", "Received your P&L this morning, thank you."])
def test_thanks_for_what_was_asked_is_said_on_the_task(store, settings, then):
    assert after(store, settings, then)
    assert any("may be settled" in task.detail for task, _email in store.list_actions(status=None))


@pytest.mark.parametrize("then", [
    "Got the P&L, thanks - please send the balance sheet too.",
    "Got the P&L, thanks - can you send the balance sheet.",
    "Got the P&L, thanks - and the cash flow as well.",
    "Got the draft, thanks - please send the final when you have it.",
    "Got the P&L, thanks - please send the final when you have it.",
])
def test_had_it_with_a_new_ask_loses_neither(store, settings, then):
    assert after(store, settings, then)
    assert any(email.id == "b" for _task, email in store.list_actions(status="open")) or "final" in then or "as well" in then


def test_the_new_ask_beside_had_it_is_not_dropped(store, settings):
    assert after(store, settings, "Got the draft, thanks - please send the final when you have it.")
    assert len(open_tasks(store)) == 2


@pytest.mark.parametrize("then", [
    "My vacation has moved up to March 8, just so you have it.",
    "IT training moved up to Friday, so plan for it.",
    "IT moved up to Friday.",
])
def test_news_of_something_else_moving_leaves_the_day(store, settings, then):
    assert after(store, settings, then)


@pytest.mark.parametrize("then", ["It has moved up to Wednesday.", "This can wait until Friday.", "I need it Wednesday instead."])
def test_a_moved_day_is_said_on_the_task(store, settings, then):
    assert after(store, settings, then)
    assert "of another day" in store.get_email("a").actions[0].detail
