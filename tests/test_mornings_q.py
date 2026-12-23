"""Payroll and tax mail in filing week: the day to act by is the one the email means."""

from datetime import date

from controller_inbox.extract import within_days
from controller_inbox.mail_asks import day_for_it

MONDAY = date(2027, 3, 8)


def test_before_then_is_the_cut_off_not_the_pay_run():
    own = "Payroll cut-off for the March 12 pay run is Wednesday March 10 at 12:00 noon. Please have all changes keyed before then."
    assert day_for_it(own, as_of=MONDAY, asked=["Please have all changes keyed before then."]) == "2027-03-10"


def test_before_then_still_takes_the_only_day_named():
    own = "The March 12 payroll closes early. Please have all changes keyed before then."
    assert day_for_it(own, as_of=MONDAY, asked=["Please have all changes keyed before then."]) == "2027-03-12"


def test_you_have_so_many_days_to_file():
    sentence = "You have 10 days from the date of this notice to file or a penalty of $500.00 will be assessed."
    assert within_days(sentence, as_of=MONDAY) == "2027-03-18"
    assert within_days("You have 10 days from the date of this notice to file.", as_of=MONDAY, written=date(2027, 3, 1)) == "2027-03-11"
    assert within_days("We have 10 days to respond.", as_of=MONDAY) is None
