"""A month named with no year: the one gone by when the question looks back, the one to come when it looks ahead."""

from datetime import date

import pytest

from controller_inbox import asked

MONTHS = [name.capitalize() for name in asked.MONTHS_ALL]
DAYS = [date(2027, 1, 5), date(2027, 6, 15), date(2027, 12, 23)]
EVERY = [(today, number) for today in DAYS for number in range(1, 13)]


def gone(today, number):
    """The year of the latest such month that has begun."""
    return today.year - (number > today.month)


def coming(today, number):
    """The year of the next such month, this one counted."""
    return today.year + (number < today.month)


def owed(today, number):
    """The year a deadline asked about ahead is in: a month just gone by is still that one."""
    return today.year + (number < today.month and today.month - number > asked.MONTHS_BACK) - (number - today.month >= 12 - asked.MONTHS_BACK)


def due_month(question, today):
    first, last = asked.due(question, today).spans[0]
    assert last == asked.month_end(first)
    return first


@pytest.mark.parametrize("today, number", EVERY)
@pytest.mark.parametrize("wording", [
    "What was due in {}?", "What did we have due in {}?", "What did I have due in {}?", "What bills had we due in {}?",
    "Which invoices were due in {}?",
])
def test_due_looking_back(today, number, wording):
    assert due_month(wording.format(MONTHS[number - 1]), today) == date(gone(today, number), number, 1)


@pytest.mark.parametrize("today, number", EVERY)
@pytest.mark.parametrize("wording", [
    "What is due in {}?", "Did Acme say what is due in {}?", "I had a question: what is due in {}?",
    "I was asked which bills are due in {}",
])
def test_due_looking_ahead(today, number, wording):
    assert due_month(wording.format(MONTHS[number - 1]), today) == date(owed(today, number), number, 1)


@pytest.mark.parametrize("today, number", EVERY)
def test_what_will_be_due_is_the_month_to_come(today, number):
    assert due_month(f"Did they say what will be due in {MONTHS[number - 1]}?", today) == date(coming(today, number), number, 1)


@pytest.mark.parametrize("today, number", EVERY)
@pytest.mark.parametrize("wording", [
    "What meetings did I have in {}?", "What was on my calendar in {}?", "Which meetings were in {}?", "Who had I seen in {}?",
])
def test_calendar_looking_back(today, number, wording):
    days, said = asked.period(wording.format(MONTHS[number - 1]), today)
    assert (days[0], said) == (date(gone(today, number), number, 1), f"in {MONTHS[number - 1]}")


@pytest.mark.parametrize("today, number", EVERY)
@pytest.mark.parametrize("wording", [
    "What meetings do I have in {}?", "What is on my calendar in {}?", "Did Acme say what is due in {}?",
    "I had a question: what is due in {}?",
])
def test_calendar_looking_ahead(today, number, wording):
    assert asked.period(wording.format(MONTHS[number - 1]), today)[0][0] == date(coming(today, number), number, 1)


@pytest.mark.parametrize("today, number", EVERY)
def test_a_year_this_and_next_win(today, number):
    month = MONTHS[number - 1]
    after = date(today.year + (number <= today.month), number, 1)
    for wording in ("What was due in {}?", "What did we have due in {}?", "What is due in {}?"):
        assert due_month(wording.format(f"{month} 2025"), today) == date(2025, number, 1)
        assert due_month(wording.format(f"next {month}"), today) == after
        assert due_month(wording.format(f"this {month}"), today) == date(today.year, number, 1)
    for wording in ("What meetings did I have in {}?", "What meetings do I have in {}?"):
        assert asked.period(wording.format(f"{month} 2025"), today)[0][0] == date(2025, number, 1)
        assert asked.period(wording.format(f"next {month}"), today)[0][0] == after
        assert asked.period(wording.format(f"this {month}"), today)[0][0] == date(today.year, number, 1)
    said = asked.period(f"What meetings did I have in {month} 2025?", today)[1]
    assert said == f"in {month} 2025"
