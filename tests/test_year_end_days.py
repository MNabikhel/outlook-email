"""Due days read at the year's end. Today is Tuesday 22 December 2026: a wrong day is the worst, and a phrase that
names no single day gets none."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import asked
from controller_inbox.extract import asked_by, extract_fields
from controller_inbox.the_day import the_day
from test_mail_kinds import COLLEAGUE, drop  # noqa: F401

TODAY = date(2026, 12, 22)


def read(sentence: str) -> str | None:
    """The day the request gets, as a task reads it: asked with "by", else the one day the email names."""
    return asked_by(sentence, as_of=TODAY) or the_day(sentence, as_of=TODAY)


@pytest.mark.parametrize(
    ("when", "day"),
    [
        # A weekday counted from somewhere else isn't the coming one.
        ("by the first Friday in January", None),
        ("by the 1st Friday of January", None),
        ("by the second Tuesday in January", None),
        ("by the Monday after next", None),
        ("by the Friday after next", None),
        ("by Friday week", None),
        ("by a week from Friday", None),
        ("by Friday of the following week", None),
        ("by Friday, the week after next", None),
        ("by the first Monday after New Year's", None),
        ("by the Friday before Christmas", None),
        # Nor is "today" or "tomorrow".
        ("by the day after tomorrow", None),
        ("by the Monday after the holidays", None),
        ("by a week today", None),
        # The week is named beside the weekday.
        ("by Friday next week", "2027-01-01"),
        ("by Thursday of next week", "2026-12-31"),
        ("by next week Thursday", "2026-12-31"),
        # As before.
        ("by Friday", "2026-12-25"),
        ("by the Monday after Christmas", "2026-12-28"),
        ("by Thursday before Christmas", "2026-12-24"),
        ("by Friday afternoon", "2026-12-25"),
        ("by the end of the week", "2026-12-25"),
        ("by Friday\nWeek 52 is the last one", "2026-12-25"),
        ("by Jan 5", "2027-01-05"),
    ],
)
def test_a_day_counted_from_another_is_not_the_coming_one(when, day):
    assert read(f"Can you send me the accrual schedule {when}?") == day


def test_the_day_they_are_back_is_not_the_day_it_is_due():
    assert the_day("Please send the accrual schedule. I'm out until Jan 5.", as_of=TODAY) is None
    assert the_day("Our office is closed until January 4.", as_of=TODAY) is None
    assert the_day("The quote is good until January 4.", as_of=TODAY) == "2027-01-04"


def test_a_bill_due_on_the_first_friday_of_january_is_not_due_this_friday():
    for text in ("Payment due on the first Friday of January.", "Please pay by the second Monday in January.", "Please pay by Friday week."):
        assert extract_fields(f"Invoice 7712 for $900.00. {text}", as_of=TODAY).primary_due is None


def test_the_task_in_the_app(drop):  # noqa: F811
    email = drop("Accruals", "Can you send me the accrual schedule by the first Friday in January?", sender=COLLEAGUE)
    assert email.actions and [item.due_date for item in email.actions] == [None] * len(email.actions)


@pytest.mark.parametrize("asked_on", [date(2027, 1, 4), date(2027, 3, 10)])
@pytest.mark.parametrize("question", ["What came in Q4?", "What did I get in Q4?", "Which invoices came in during Q4?"])
def test_mail_of_a_quarter_asked_about_after_new_year_is_the_one_gone_by(question, asked_on):
    came = asked.came(question, asked_on)
    assert came and came.spans == ((date(2026, 10, 1), date(2026, 12, 31)),) and came.said == "in Q4 2026"


@pytest.mark.parametrize("question, asked_on, last", [
    ("What came in from Dec 28 to Jan 3?", date(2027, 1, 1), date(2027, 1, 1)),
    ("What came in between Dec 28 and Jan 3?", date(2027, 1, 2), date(2027, 1, 2)),
    ("What came in from Dec 28 to Jan 3?", date(2026, 12, 31), date(2026, 12, 31)),
])
def test_mail_of_days_that_run_past_today_is_from_the_first_of_them_to_today(question, asked_on, last):
    came = asked.came(question, asked_on)
    assert came and came.spans == ((date(2026, 12, 28), last),)


@pytest.mark.parametrize("question", ["What came in this Q4?", "What came in next Q4?"])
def test_a_quarter_said_to_be_this_or_the_next_is_not_last_years(question):
    found = asked.came(question, date(2027, 5, 3))
    assert found is None or found.first.year == 2027
