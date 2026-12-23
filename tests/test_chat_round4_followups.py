"""A first question and what an accountant asks next, with no model running."""

from __future__ import annotations

import pytest

from test_chat_owed import filled, talk  # noqa: F401 - fixtures


def test_and_yesterday_after_what_came_in_this_morning_lists_yesterdays_mail(talk):  # noqa: F811
    talk("what came in this morning?")
    said = talk("and yesterday?")
    assert "arrived yesterday" in said and "Your focus list" not in said, said
    assert {"ASK", "HOLD"} <= set(talk.ids), talk.ids


def test_deadlines_coming_are_what_is_coming_due(talk):  # noqa: F811
    said = talk("what deadlines are coming?")
    assert "couldn't find" not in said and talk.ids, said
    said = talk("what about tomorrow?")
    assert "due tomorrow" in said and "TC-20418" in said, said


def test_meetings_or_deadlines_does_not_leave_the_deadlines_out(talk):  # noqa: F811
    said = talk("what meetings or deadlines are coming?")
    assert "TC-20418" in said and "already overdue" in said, said
    said = talk("what about tomorrow?")
    assert "TC-20418" in said and "None of the emails that match" not in said, said


def test_the_next_vendor_is_still_summed_after_asking_when(talk):  # noqa: F811
    talk("how much do we owe Summit?")
    talk("when?")
    said = talk("and Lakeside?")
    assert "You owe **Lakeside Tooling** $2,310.00" in said, said


@pytest.mark.parametrize("asked", ["for what?", "since when?", "and which is older?"])
def test_a_short_follow_up_is_about_the_last_answer(talk, asked):  # noqa: F811
    talk("how much do we owe Summit?")
    said = talk(asked)
    assert set(talk.ids) == {"S1", "S2"} and "didn't narrow" not in said, said
