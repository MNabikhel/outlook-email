"""Payroll and tax mail in filing week: the day to act by is the one the email means."""

from datetime import date, datetime, timezone

from controller_inbox.extract import within_days
from controller_inbox.mail_asks import day_for_it
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

MONDAY = date(2027, 3, 8)
NOW = datetime(2027, 3, 8, 13, 0, tzinfo=timezone.utc)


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


def test_a_tax_notice_with_a_penalty_keeps_its_day_to_file(store, settings):
    body = (
        "Our records show the Q4 withholding reconciliation (IT 941) has not been received. "
        "You have 10 days from the date of this notice to file or a penalty of $500.00 will be assessed."
    )
    raw = RawMessage(
        id="notice", subject="Notice: withholding return overdue", sender_name="Ohio Department of Taxation",
        sender_email="noreply@tax.ohio.example", received_at=NOW, body_text=body, body_preview="",
        has_attachments=False, attachments=[], internet_message_id="<notice@x>",
    )
    email = process_message(raw, store, settings, now=NOW)
    assert [task.due_date for task in email.actions] == ["2027-03-18"]


def test_so_many_days_of_a_date_is_not_that_date(store, settings):
    sentence = "We need a response to this inquiry within 30 days of March 8, 2027 regarding your withholding account."
    assert within_days(sentence, as_of=MONDAY) == "2027-04-07"
    raw = RawMessage(
        id="inquiry", subject="Letter of inquiry - withholding", sender_name="Michigan Treasury",
        sender_email="notice@treasury.mi.example", received_at=NOW, body_text=sentence, body_preview="",
        has_attachments=False, attachments=[], internet_message_id="<inquiry@x>",
    )
    email = process_message(raw, store, settings, now=NOW)
    assert [task.due_date for task in email.actions] == ["2027-04-07"]
