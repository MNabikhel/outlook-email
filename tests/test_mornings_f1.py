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
def test_thanks_for_what_was_asked_closes_it(store, settings, then):
    assert not after(store, settings, then)
