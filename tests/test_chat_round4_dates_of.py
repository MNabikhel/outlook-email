"""What the chat says depends on the day it is asked: the last day of a period, a month gone by after New Year, and the
day a discount ends."""

from datetime import date

import pytest

from controller_inbox import asked, bills_asked

FRIDAY = date(2027, 1, 1)
SUNDAY = date(2027, 1, 3)
MONDAY = date(2027, 1, 4)
NEW_YEARS_EVE = date(2026, 12, 31)


@pytest.mark.parametrize("question, today", [
    ("how much cash do I need by Friday?", FRIDAY),
    ("what is due by Friday?", FRIDAY),
    ("how much is due this week?", SUNDAY),
    ("what is due by Sunday?", SUNDAY),
    ("what is due this month?", NEW_YEARS_EVE),
    ("what is due by the end of the year?", NEW_YEARS_EVE),
    ("what is due by December 31?", NEW_YEARS_EVE),
])
def test_the_last_day_of_a_period_still_has_what_is_overdue_in_mind(question, today):
    assert asked.due(question, today).up_to


@pytest.mark.parametrize("question, today", [
    ("what is due today?", FRIDAY),
    ("what is due on Friday?", FRIDAY),
    ("what was due this week?", SUNDAY),
    ("what is due next week?", SUNDAY),
    ("what is due in January?", SUNDAY),
])
def test_one_day_or_a_later_time_is_that_alone(question, today):
    assert not asked.due(question, today).up_to


@pytest.mark.parametrize("question, first, last", [
    ("what was due in September?", date(2026, 9, 1), date(2026, 9, 30)),
    ("what bills were due in June?", date(2026, 6, 1), date(2026, 6, 30)),
    ("what was due in Q4?", date(2026, 10, 1), date(2026, 12, 31)),
    ("what was due in December?", date(2026, 12, 1), date(2026, 12, 31)),
    ("what was due since September?", date(2026, 9, 1), date.max),
])
def test_a_month_gone_by_is_not_next_years(question, first, last):
    assert asked.due(question, MONDAY).spans == ((first, last),)


@pytest.mark.parametrize("question, first", [
    ("what is due in September?", date(2027, 9, 1)),
    ("did Acme send the invoice due in March?", date(2027, 3, 1)),
    ("what was due in September 2027?", date(2027, 9, 1)),
    ("what was due in January?", date(2027, 1, 1)),
    ("what was due next quarter?", date(2027, 4, 1)),
])
def test_a_month_still_to_come_stays(question, first):
    assert asked.due(question, MONDAY).spans[0][0] == first


@pytest.mark.parametrize("question, first", [
    ("what meetings did I have in September?", date(2026, 9, 1)),
    ("what was on my calendar in June?", date(2026, 6, 1)),
    ("what meetings do I have in September?", date(2027, 9, 1)),
])
def test_meetings_of_a_month_gone_by(question, first):
    days, _said = asked.period(question, MONDAY)
    assert days[0] == first


@pytest.mark.parametrize("question, first, last", [
    ("what is due in the last week of January?", date(2027, 1, 25), date(2027, 1, 31)),
    ("what is due in the first week of February?", date(2027, 2, 1), date(2027, 2, 7)),
    ("what was due the last week of December?", date(2026, 12, 25), date(2026, 12, 31)),
])
def test_a_week_of_a_named_month(question, first, last):
    assert asked.due(question, MONDAY).spans == ((first, last),)


def test_a_week_of_a_month_is_not_last_week():
    days, _said = asked.period("what is on in the last week of March?", MONDAY)
    assert (days[0], days[-1]) == (date(2027, 3, 25), date(2027, 3, 31))
    came = asked.came("what came in the last week of December?", MONDAY)
    assert came is None or came.spans != ((date(2026, 12, 28), MONDAY),)
    assert asked.came("what came in the last week?", MONDAY).spans
    assert asked.period("what meetings did I have last week?", MONDAY)[1] == "last week"


def _discounts(question, day_it_ends="2027-01-05", today=SUNDAY):
    row = {"id": "N", "vendor": "Northwind Lumber", "invoice": "NL-550", "pay_app": "", "amount": 8000.0, "currency": "USD", "counted": True,
           "discount": {"day": day_it_ends, "line": "$160.00 off if paid by Tue Jan 5"}, "key": "k", "away": ""}
    return bills_asked.discounts_answer([row], {"N": 1}, question, today)


@pytest.mark.parametrize("question, said", [
    ("which discounts expire today?", "No discount in Bills to pay ends on Sunday January 3."),
    ("which discounts end this week?", "No discount in Bills to pay ends this week."),
    ("which discounts end next week?", "Early-payment discount ending next week:"),
    ("which discounts end soon?", "still open in Bills to pay"),
    ("is there a discount if we pay today?", "still open in Bills to pay"),
])
def test_a_discount_that_does_not_end_then_is_not_given_as_one_that_does(question, said):
    assert said in _discounts(question)


@pytest.mark.parametrize("question, first, last", [
    ("what was due in the last week of September?", date(2026, 9, 24), date(2026, 9, 30)),
    ("what was due in the first week of June?", date(2026, 6, 1), date(2026, 6, 7)),
])
def test_a_week_of_a_month_gone_by(question, first, last):
    assert asked.due(question, MONDAY).spans == ((first, last),)


def test_february_gone_by_keeps_its_last_day():
    assert asked.due("what was due in February?", date(2029, 1, 8)).spans == ((date(2028, 2, 1), date(2028, 2, 29)),)
