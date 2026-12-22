"""The day a bill is due, as its email says it: in a sentence, in a small table, or by terms that count from a day that has been."""

from __future__ import annotations

import csv
import io
from datetime import date

import pytest

from fastapi.testclient import TestClient

from controller_inbox import asked, assistant, mail_asks, mail_words, plain_bills, services, who_owes
from controller_inbox.bills import board
from controller_inbox.services import digest_now
from controller_inbox.extract import asked_by, extract_fields, parse_due_date, within_days, written_on
from controller_inbox.invoices import invoice_date, terms_due
from controller_inbox.models import ActionStatus, DocumentType
from controller_inbox.pay_word import holds_asked
from controller_inbox.web import create_app
from controller_inbox.web_api import task_day
from test_mail_kinds import COLLEAGUE, NOW, drop  # noqa: F401

AS_OF = date(2026, 9, 22)  # a Tuesday
TODAY = date(2026, 12, 22)


@pytest.fixture
def board_of(store, settings):
    return lambda: board(store, settings, today=NOW.date())


def printed(text: str) -> str | None:
    return extract_fields(text, as_of=AS_OF).primary_due


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("Invoice 7712 for $900.00 was due Friday.", "2026-09-18"),
        ("Invoice 7712 for $900.00 was due on Monday and is still open.", "2026-09-21"),
        ("Invoice 7712 for $900.00 is due Friday.", "2026-09-25"),
        ("Invoice 7712, $900.00. It came due yesterday.", "2026-09-21"),
        ("Invoice 7712, $900.00, was due last Friday.", "2026-09-18"),
        ("Invoice 7712, $900.00. It comes due tomorrow.", "2026-09-23"),
        ("Invoice 7712, $900.00. We spoke yesterday, and last Friday.", None),
        ("Invoice 7712 $900.00\nPay within 10 days (Oct 1). Thank you.", "2026-10-01"),
        ("Invoice 7712 $900.00\nDispute it within 10 days (Oct 1).", None),
        ("Invoice 7712 $900.00\nPay within 10 days (Oct 1) for a 2% discount.", None),
    ],
)
def test_a_day_that_has_been_is_read_as_one(text, day):
    assert printed(text) == day


def test_a_day_with_no_year_that_was_due_is_the_one_gone_by():
    december = date(2026, 12, 22)
    assert extract_fields("Invoice 7712, $900.00, was due August 10.", as_of=december).primary_due == "2026-08-10"
    assert parse_due_date("December 28", as_of=december, past=True) == "2026-12-28", "a few days ahead is this year's all the same"
    assert parse_due_date("August 10", as_of=december) == "2027-08-10"


@pytest.mark.parametrize(
    ("text", "day"),
    [
        ("INVOICE      INV DATE   DUE DATE   PO         AMOUNT\nS5522108.1   07/17/26   08/16/26   RB-4390    1,733.26", "2026-08-16"),
        ("| Invoice | Ship date | Due | Open |\n| --- | --- | --- | --- |\n| 77-2041 | Aug 18 | Sep 17 | $21,390.00 |", "2026-09-17"),
        ("| Invoice | Ship date | Due | Open |\n| 77-2041 | Aug 18 | Sep 17 | $100.00 |\n| 77-2042 | Aug 19 | Sep 18 | $200.00 |", None),  # a list
        ("| Invoice | Shipped | Due |\n| 77-2041 | Aug 18 | $21,390.00 |", None),  # what is due, not when
        ("| Invoice | Shipped | Past due |\n| 77-2041 | Aug 18 | Sep 17 |", None),
    ],
)
def test_a_due_column_of_a_small_table(text, day):
    assert printed(text) == day


@pytest.mark.parametrize(
    ("text", "number", "day", "note"),
    [
        ("Invoice NE-615 for the panel upgrade is still open. $7,340.00, dated 8/11, net 30.", "NE-615", "2026-09-10", "Net 30 from Aug 11"),
        ("Nolan Electric\nInvoice NE-615    8/11/2026    Net 30\nTotal   $7,340.00", "NE-615", "2026-09-10", "Net 30 from Aug 11"),
        ("Nolan Electric\nInvoice NE-615 8/11/2026 Net 30\nTotal $7,340.00", "NE-615", "2026-09-10", "Net 30 from Aug 11"),
        ("Invoice BM-7716, $185.00, retest of cylinder set 14. Dated August 20, net 30.", "BM-7716", "2026-09-19", "Net 30 from Aug 20"),
        ("08/05/26  Inv 55102       246.80   terms net 30\n\nBALANCE DUE   $246.80", "55102", "2026-09-04", "Net 30 from Aug 5"),
        ("Additional Services Invoice 4, $3,712.50. It was sent on August 10 and our agreement calls for payment within 30 days.", "4", "2026-09-09", "Net 30 from Aug 10"),
        ("COBB EQUIPMENT\nTicket 4452\nRidgeline Build                         9/21/26\n\nMini excavator   1,725.00\nNet 10", "", "2026-10-01", "Net 10 from Sep 21"),
        ("Delivered    08/18/26\nTotal        $1,615.00\n\nTerms are 15 days from delivery.", "", "2026-09-02", "15 days from Aug 18"),
        ("There's $3,460 left. Net 10 if you can, we finished up yesterday.", "", "2026-10-01", "Net 10 from Sep 21, when the work was done"),
        # Look-alikes: the date is another paper's, or nothing says the terms count from it.
        ("Per our agreement dated March 3, 2026. Invoice 7712 for $900.00. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("Invoice 7712 for $900.00 replaces the statement dated 8/11. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("Your check was sent on August 10. Invoice 7712 for $900.00. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("We finished the job on August 3. Invoice 7712 for $900.00 is attached. Net 30.", "7712", "2026-10-22", "Net 30 from the day it came"),
        ("Net 10 please. We finish up on Friday.", "", "2026-10-02", "Net 10 from the day it came"),
        ("Ridgeline Build, due      10/1/26\nTotal 1,725.00\nNet 10", "", "2026-10-02", "Net 10 from the day it came"),
        ("Invoice date: 09/01/2026\nDelivered 08/18/26\nTerms: Net 30", "", "2026-10-01", "Net 30 from Sep 1"),
    ],
)
def test_terms_count_from_the_day_the_email_gives(text, number, day, note):
    due, said = terms_due(text, AS_OF, number)
    assert (due and due.isoformat(), said) == (day, note)


def test_a_contracts_date_is_not_the_invoices():
    assert invoice_date("Subcontract dated March 3, 2026\nInvoice 7712", AS_OF, "7712") is None
    assert invoice_date("Invoice 7712 dated March 3, 2026", AS_OF, "7712") == date(2026, 3, 3)


# The last day a late bill can be paid ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("If we do not receive $27,866.92 by October 6, 2026, we will record a claim of lien without further notice.", "2026-10-06"),
        ("Water service will be disconnected on 09/24/2026 unless the past due amount is paid by 5:00 p.m. that day.", "2026-09-24"),
        ("Service will be interrupted on September 30, 2026 if the invoice remains unpaid. A $75 reconnection fee applies.", "2026-09-30"),
        ("To avoid suspension of your cards, pay at least the full past-due amount by September 28, 2026.", "2026-09-28"),
        ("An additional 10% penalty will be added if payment is not postmarked by September 30, 2026.", "2026-09-30"),
        ("Please bring the lease current by September 30, 2026.", "2026-09-30"),
        ("It would be appreciated if you would send your payment within the next 8 days.", "2026-09-30"),
        ("If the total is not received in our office within ten (10) calendar days of the date of this letter, the account will be referred to a collection agency.", "2026-10-02"),
        ("Otherwise please get it out by Friday, September 25.", "2026-09-25"),
        # Look-alikes: days that are not for paying this bill.
        ("Pay by September 28 and take a 2% discount.", None),
        ("If this amount is in error, tell us in writing by September 30 before you pay.", None),
        ("If you've set up a payment already, thank you. It can take up to 3 business days to show.", None),
        ("Your October payment will be billed on October 1.", None),
        ("Invoices not paid within 30 days bear interest at 1.5%.", None),
        ("We will ship the balance of the order by Friday.", None),
        ("Payment terms are within 10 days.", None),
        ("The invoice was paid by September 10.", None),
        ("Pay by September 28, or by October 5 if you pay online.", None),  # which one, it doesn't say
    ],
)
def test_the_day_money_is_wanted_by(words, day):
    assert who_owes.wanted_by(words, as_of=AS_OF) == day


def test_a_late_bill_with_a_last_day_is_for_that_day_and_still_overdue(drop, board_of):  # noqa: F811
    email = drop("Invoice ICS-9174", "Invoice ICS-9174\nDue December 1, 2026\nAmount $549.00\n\nService will be interrupted on December 28, 2026 if the invoice remains unpaid.")
    (task,) = email.actions
    assert (task.due_date, task.own_day, email.due_day) == ("2026-12-28", "2026-12-01", "2026-12-01")
    assert task.detail.endswith("Due Dec 1, 2026. They ask for it by Dec 28, 2026.")
    assert [(group["key"], bill["due"]) for group in board_of()["groups"] for bill in group["bills"]] == [("overdue", "2026-12-01")]


def test_a_bill_still_to_come_due_keeps_its_day(drop):  # noqa: F811
    email = drop("Invoice ICS-9174", "Invoice ICS-9174\nDue December 24, 2026\nAmount $549.00\n\nService will be interrupted on January 8, 2027 if the invoice remains unpaid.")
    assert [task.due_date for task in email.actions] == ["2026-12-24"]


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("Could you please cut that check this week?", "2026-09-25"),
        ("Can you ask Victor's office for the rider this week?", "2026-09-25"),
        ("Can you look at the invoice I sent this week?", None),
        ("Can you check what we paid out this week?", None),
        ("We will ship it this week.", None),
    ],
)
def test_this_week_is_by_its_friday(words, day):
    assert asked_by(words, as_of=AS_OF) == day


# So many days to answer in -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("Correct and resubmit within 7 calendar days of this message.", "2026-09-29"),
        ("Reply with the completed form within 10 days of the date of this email.", "2026-10-02"),
        ("Please respond within 48 hours.", "2026-09-24"),
        ("Please return the signed form within ten business days.", "2026-10-06"),
        # Look-alikes: a refund's days, a rule, a dispute, days from something that isn't given.
        ("You will receive your refund within 10 days.", None),
        ("We will respond to your request within 2 business days.", None),
        ("If you do not reply within 10 days the case is closed.", None),
        ("You may dispute the audit in writing within 60 days.", None),
        ("Complete I-9 Section 2 within three business days of the start date.", None),
        ("Report any shortages within 5 days.", None),
        ("The course was completed within 7 days.", None),
        ("I'll send it to you by Friday.", None),
    ],
)
def test_days_to_answer_in_count_from_the_email(words, day):
    assert asked_by(words, as_of=AS_OF) == day


def test_days_count_from_the_letters_own_date():
    letter = "Letter ID: L1177340928\nDate: September 17, 2026\n\nComplete the questionnaire and return it within 30 days of the date of this letter."
    written = written_on(letter, as_of=AS_OF)
    assert written == date(2026, 9, 17) and within_days(letter, as_of=AS_OF, written=written) == "2026-10-17"
    assert written_on("Served electronically 09/21/2026 on the employer.", as_of=AS_OF) == date(2026, 9, 21)
    assert written_on("Date: September 17, 2026\nDate: September 18, 2026", as_of=AS_OF) is None


@pytest.mark.parametrize(
    ("body", "day"),
    [
        ("The budget kickoff is Wednesday, December 30.\n\nCould you put the overhead by account together? Send me your piece the day before so I can put it in one deck.", "2026-12-29"),
        ("Could you send me the August revenue split by taxable and exempt? I need it by Tuesday so I can file on Wednesday.", "2026-12-22"),
        ("Please reissue the schedule of values with that change before the pencil draw meeting on 12/22.", "2026-12-22"),
        ("Could you get me current addresses for the four of them? No rush, but please don't let it slide past the 9th of January.", "2027-01-09"),
        ("Could you send me the lease schedule? We talked about it the day before you left.", None),
    ],
)
def test_the_day_is_read_from_the_sentence_that_has_it(drop, body, day):  # noqa: F811
    email = drop("Prep", body, sender=COLLEAGUE)
    assert {task.due_date for task in email.actions} == {day}, [(task.title, task.due_date) for task in email.actions]


# What waits for the reader, and what does not ---------------------------------------------------------------------------------

NOTICES = "Learning Center <learning@harborpointgroup.com>"
MACHINE = "Portal <no-reply@portal.example>"
OUTSIDE = "Carrier Registry <service@registry.example>"


@pytest.mark.parametrize(
    ("sender", "subject", "body", "day"),
    [
        (NOTICES, "Reminder: complete the safety training", "Hi Dana,\n\nCourse: Safety for supervisors (55 min)\nAssigned: 24 Nov\nDue: 30 Dec\nProgress: 0%\n\nYou'll get this reminder each week until you finish.", "2026-12-30"),
        (OUTSIDE, "Hours report: November", "EMPLOYER #4471\n\nNo hours report has been received for the month above. Report covered hours by member through the employer portal by December 22, 2026.", "2026-12-22"),
        (OUTSIDE, "Fuel cards: new PINs", "Hi,\n\nAll cards need a six-digit PIN on December 28, 2026. Three of your cards still have four digits and will stop working at the pump that day:\n\nCard 0934   Whitfield\nCard 1007   Shop spare\n\nYou are receiving this because you administer an account.", "2026-12-28"),
        ("Neil Abernathy <neil@district.example>", "Question on Application 5", "Line 14 shows 85% and change order 3 doesn't tie.\n\nThe packet closes Tuesday the 22nd. If I can have a corrected application by then, payment will go out on the normal cycle.", "2026-12-22"),
    ],
)
def test_a_notice_that_gives_the_reader_a_day_is_brought_up(drop, sender, subject, body, day):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert str(email.folder) == "important" and [task.due_date for task in email.actions] == [day], [(task.title, task.due_date) for task in email.actions]


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        (NOTICES, "Course finished", "Hi Dana,\n\nCourse: Safety for supervisors\nDue: 30 Dec\nProgress: 100%\n\nWell done."),
        (COLLEAGUE, "Hours", "The report will be out by Friday."),
        (OUTSIDE, "Network news", "Older phones will stop working on our network next year. Read more on our site.\n\nYou are receiving this because you subscribed."),
    ],
)
def test_news_that_gives_no_work_stays_filed(drop, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert str(email.folder) != "important" and not email.actions, [(task.title, task.due_date) for task in email.actions]


def test_what_the_writer_hopes_to_have_is_a_request_only_for_a_paper():
    assert mail_words.asks_for_something("If I can have a corrected application by then, payment will go out.")
    assert not mail_words.asks_for_something("If we can get the crew there by Friday we will be done before the snow.")
    assert not mail_words.asks_for_something("If I can get a copy from my boss I will bring it.")


def test_mileage_named_on_a_form_is_no_expense_report(drop):  # noqa: F811
    form = drop("Biennial update", "The biennial update was due 11/30/2026 and has not been filed.\n\nYou will need: mileage for the last calendar year, number of vehicles, and number of drivers.", sender=OUTSIDE)
    assert form.category != DocumentType.EXPENSE_REPORT and not any("expense" in task.title.lower() for task in form.actions)
    mine = drop("November mileage", "Here is my mileage for November, 212 miles, please reimburse me.", sender=OUTSIDE)
    assert mine.category == DocumentType.EXPENSE_REPORT


def test_how_late_cards_are_paid_is_no_bill_to_hold():
    assert holds_asked("Timecards", "Timecards are due tomorrow. Anything not approved gets paid on the following check.") == []
    assert holds_asked("Invoice 7712", "Please hold invoice 7712 until the credit is in.", ["7712"])


# What is asked about a month ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "first", "last"),
    [
        ("Which bills are not due until January?", date(2027, 1, 1), date.max),
        ("What isn't due before January 5?", date(2027, 1, 5), date.max),
        ("What's due until January 5?", TODAY, date(2027, 1, 5)),
        ("Who do we owe for November?", date(2026, 11, 1), date(2026, 11, 30)),
        ("What is due in October?", date(2026, 10, 1), date(2026, 10, 31)),
        ("What is due in January?", date(2027, 1, 1), date(2027, 1, 31)),
        ("What is due in April?", date(2027, 4, 1), date(2027, 4, 30)),  # long gone by: the next one
    ],
)
def test_a_month_asked_about_is_the_one_meant(question, first, last):
    assert asked.due(question, TODAY).spans == ((first, last),)


def test_in_january_november_is_the_last_one():
    assert asked.due("Who do we owe for November?", date(2027, 1, 12)).spans == ((date(2026, 11, 1), date(2026, 11, 30)),)


def test_terms_from_completion_count_from_the_day_the_work_was_done(drop, board_of):  # noqa: F811
    late = drop("Invoice 5520 - Lot 14 roof", "Invoice 5520 for the Lot 14 roof, $6,400.00. We finished the work on December 8. Net 10 from completion.", sender=OUTSIDE)
    assert [task.due_date for task in late.actions] == ["2026-12-18"]
    # The invoice's own date counts when the terms don't speak of the work, and nothing is made up when no day is given.
    plain = "Invoice date 12/14/2026. Invoice 5522, $900.00. We finished the work on December 8. Net 10 days."
    assert terms_due(plain, TODAY, "5522")[0] == date(2026, 12, 24)
    assert terms_due("Invoice 5521, $900.00. Net 10 from completion.", TODAY, "5521") == (date(2027, 1, 1), "Net 10 from the day it came")


def test_a_statement_is_due_when_the_first_of_its_bills_is(drop, board_of):  # noqa: F811
    listed = "Statement as of 12/18/2026\n\nInvoice   Date        Due         Amount\n3391      11/18/2026  12/18/2026  $240.00\n3420      12/02/2026  01/01/2027  $4,910.00\n\nBalance $5,150.00"
    assert [task.due_date for task in drop("Statement December", listed, sender=OUTSIDE).actions if task.source == "invoice"] == ["2026-12-18"]
    # Its whole sum isn't due that day: Bills to pay gives it no day, and says so.
    (bill,) = [one for group in board_of()["groups"] for one in group["bills"]]
    assert bill["due"] == "" and bill["due_note"] == "It lists several bills, the first due Dec 18, 2026"


@pytest.mark.parametrize(
    ("body", "wanted"),
    [
        ("Your W-2 preview file is ready. Approve it within 5 business days, or it is filed as is.", True),
        ("Confirm your elections within 10 days.", True),
        ("Complete your purchase within 24 hours to keep your price.", False),
        ("Reply within 24 hours if this was not you.", False),
        ("File a claim within 60 days of delivery.", False),
        ("Order within 48 hours and save 20% on toner.", False),
    ],
)
def test_a_notice_with_days_to_act_in_is_a_duty(body, wanted):
    assert bool(mail_words.duty("Notice", body)) is wanted


def test_a_colleagues_own_promise_waits_for_nobody():
    assert not mail_words.leans_on_you("Truck 9", "Took truck 9 in. I'll send the receipt when I get it.")
    assert mail_words.leans_on_you("Parts", "The PO never came. We'll ship the parts when we get it.")


@pytest.mark.parametrize(
    ("body", "day"),
    [
        ("Your business license expires January 31, 2027. Renew at least 14 days before it expires to avoid a late fee.", "2027-01-17"),
        ("Items 4 and 9 are still open. We leave the field on January 8 and need them two days before that.", "2027-01-06"),
        ("The visit is January 8. Please send the list three business days before the visit.", "2027-01-05"),
        # Look-alikes: a day told, and days that are nobody's to keep.
        ("The office closed two days before that. The visit is on January 8.", None),
        ("Crews usually arrive two days before the start date.", None),
    ],
)
def test_so_many_days_before_another_day(body, day):
    assert mail_asks.day_for_it(body, as_of=TODAY) == day


def test_days_to_take_a_discount_in_are_not_the_bills(drop):  # noqa: F811
    bill = drop("Invoice HS-2210", "Invoice HS-2210\nInvoice date: 12/03/2026\nTerms: 2% 10, Net 30\nTotal: $1,882.40\n\nPlease pay within 10 days to take the discount.", sender=OUTSIDE)
    assert [task.due_date for task in bill.actions] == ["2027-01-02"]


def test_a_delivery_day_beside_the_terms_on_one_line():
    line = "Invoice 90231 | $745.00 | delivered 12/14/26 | payment due 15 days after delivery"
    assert terms_due(line, TODAY, "90231")[0] == date(2026, 12, 29)


def test_a_question_without_its_mark_is_one(drop):  # noqa: F811
    lost = drop("card receipt", "lost my receipt for the $64 at the gas station on Friday. what do i do", sender=COLLEAGUE)
    assert str(lost.folder) == "important" and [task.due_date for task in lost.actions] == [None]
    assert not mail_words.open_question("Here is what we do. This is how I do it.")
    assert plain_bills.day_to_pay("Check is fine, but paying before the 15th would be great.", as_of=TODAY) == "2027-01-15"


@pytest.mark.parametrize(
    ("body", "day"),
    [
        ("That works. Post it on the 31st and send me the entry number after.", "2026-12-31"),
        ("Book it to 6400.", None),
        ("Void check 10442 and send me the new number afterwards.", None),
        ("Void check 10442 and reissue it to the new address.", None),
        ("Pay the Harlan bill Tuesday.", "2026-12-22"),
        ("Call Harlan about the credit.", None),
        ("Add Lena to the approval list.", None),
    ],
)
def test_work_a_colleague_gives_without_a_please_is_a_task(drop, body, day):  # noqa: F811
    email = drop("Re: accrual", body, sender=COLLEAGUE)
    assert str(email.folder) == "important" and [task.due_date for task in email.actions] == [day], [(task.title, task.due_date) for task in email.actions]


@pytest.mark.parametrize(
    ("sender", "body"),
    [
        (COLLEAGUE, "Post office is closed Friday."),
        (COLLEAGUE, "Check run went out Thursday."),
        (COLLEAGUE, "Transfer went through this morning."),
        (COLLEAGUE, "Posted it on the 31st."),
        (COLLEAGUE, "I will post it on the 31st."),
        (COLLEAGUE, "Thanks for the help, pay it forward!"),
        (COLLEAGUE, "Record it was not, but a good game."),
    ],
)
def test_words_that_only_look_like_work_are_none(drop, sender, body):  # noqa: F811
    email = drop("Note", body, sender=sender)
    assert str(email.folder) != "important" and not email.actions, [(task.title, task.due_date) for task in email.actions]


def test_a_vendors_standing_line_adds_no_task_to_its_bill(drop):  # noqa: F811
    bill = drop("Invoice 8841", "Invoice 8841 for $140.00 is due January 8, 2027. Send the payment to PO Box 12, Dayton. Add the invoice number to the check.", sender=OUTSIDE)
    assert [task.source for task in bill.actions] == ["invoice"]


# Second look: what the words above must not catch ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "words",
    [
        "Invoice date: 11/1/2026\nPlease pay within 30 days.",
        "Invoice date: 11/1/2026\nPayment is due within 30 days.",
        "Due date: 12/1/2026\nIf payment is not received within 30 days a late fee of 1.5% applies.",
        "Due date: 12/1/2026\nI'll call you by December 29 about the overdue balance.",
        "Due date: 12/1/2026\nPlease return the overdue scaffolding by December 29.",
        "Due date: 12/1/2026\nNew orders over $5,000 placed by December 29 ship free.",
    ],
)
def test_a_late_bill_is_not_put_off_by_its_terms_or_another_day(drop, words):  # noqa: F811
    bill = drop("Invoice 7712", f"Invoice 7712 for $900.00\n{words}", sender=OUTSIDE)
    assert [task.due_date for task in bill.actions if task.source == "invoice"] == ["2026-12-01"]


@pytest.mark.parametrize(
    "rows",
    [
        "Invoice   Date   Due   Amount   Status\n3391   10/1/26   11/1/26   $10.00   Paid\n3420   12/1/26   12/31/26   $20.00   Open",
        "Invoice   Date   Due   Amount   Balance\n3391   10/1/26   11/1/26   $10.00   0.00\n3420   12/1/26   12/31/26   $20.00   20.00",
        "Invoice | Date | Due | Amount\nPmt 88 | 11/1/26 | 11/1/26 | ($10.00)\n3420 | 12/1/26 | 12/31/26 | $20.00",
    ],
)
def test_a_paid_row_of_a_statement_is_not_the_first_to_fall_due(drop, rows):  # noqa: F811
    bill = drop("Statement December", f"Statement\n\n{rows}\n\nBalance due $20.00", sender=OUTSIDE)
    assert [task.due_date for task in bill.actions if task.source == "invoice"] == ["2026-12-31"]


@pytest.mark.parametrize("days", ["9/10/26 and 9/15/26", "9/10/26, 9/15/26", "9/10/26 - 9/15/26"])
def test_goods_delivered_on_two_days_give_no_day_to_count_from(days):
    assert terms_due(f"Invoice 7712 for $900.00. Delivered {days}. Net 10 from delivery.", AS_OF, "7712")[1] == "Net 10 from the day it came"


def test_a_hold_asked_for_after_the_rule_is_still_one():
    assert [number for number, _ in holds_asked("Holds", "All invoices not coded are on hold, please hold 7712 too.", ["7712"])] == ["7712"]


def test_a_claim_for_miles_driven_is_an_expense_report(drop):  # noqa: F811
    assert drop("Mileage", "Ray's December mileage: 212 mi at 0.70 = 148.40", sender=OUTSIDE).category == DocumentType.EXPENSE_REPORT


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        (MACHINE, "Ticket 4471 closed", "Your ticket was resolved. Reply within 7 days to reopen it."),
        (MACHINE, "Ticket 4471", "Ticket solved. To reopen, reply to this email within 5 business days."),
        (MACHINE, "Plans", "Buy one of our plans. Some of your old tools will stop working soon!\n\nUnsubscribe here."),
        (COLLEAGUE, "Steps to run payroll", "For your notes, the steps are:\n\nEnter the hours in Paycom.\nPost the entry to the GL."),
        (COLLEAGUE, "How I did it", "This is how I closed November:\n1. Post the accrual\n2. Reverse the prior month"),
        (COLLEAGUE, "Close", "Post the entry, reconcile the bank, close the month - all done today, great job team."),
        (COLLEAGUE, "Re: check", "Void the check? No, leave it, I took care of it."),
    ],
)
def test_news_and_how_it_is_done_give_no_task(drop, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert str(email.folder) != "important" and not email.actions, [(task.title, task.due_date) for task in email.actions]


@pytest.mark.parametrize(
    ("body", "titles"),
    [
        ("Accrue the Harlan invoice for December. Reverse it on January 4.", ["Accrue the Harlan invoice for December.", "Reverse it on January 4."]),
        ("Here are two things to do. Void check 10442 and reissue it. Call Harlan about the credit.", ["Void check 10442 and reissue it.", "Call Harlan about the credit."]),
    ],
)
def test_each_piece_of_work_told_is_a_task(drop, body, titles):  # noqa: F811
    assert {task.title for task in drop("Re: accrual", body, sender=COLLEAGUE).actions} == set(titles)


@pytest.mark.parametrize(
    ("question", "day", "first", "last"),
    [
        ("What will be due in November?", TODAY, date(2027, 11, 1), date(2027, 11, 30)),
        ("What is coming due in November?", TODAY, date(2027, 11, 1), date(2027, 11, 30)),
        ("What is due next November?", TODAY, date(2027, 11, 1), date(2027, 11, 30)),
        ("What is due next November?", date(2027, 1, 12), date(2027, 11, 1), date(2027, 11, 30)),
        ("Which bills are due before January?", date(2027, 2, 3), date(2027, 2, 3), date(2027, 12, 31)),
        ("Which bills are not due until January?", date(2027, 2, 3), date(2028, 1, 1), date.max),
        ("What is due after November?", TODAY, date(2026, 12, 1), date.max),
        ("What was due in November?", TODAY, date(2026, 11, 1), date(2026, 11, 30)),
    ],
)
def test_a_month_still_to_come_is_not_the_one_gone_by(question, day, first, last):
    assert asked.due(question, day).spans == ((first, last),)


def test_a_late_bill_with_a_last_day_is_overdue_on_today_and_tasks_as_on_bills(drop, store, settings, monkeypatch):  # noqa: F811
    """Bills to pay and the chat said overdue; Today and Tasks counted nothing overdue until the last day had gone by."""
    drop("Invoice ICS-9174", "Invoice ICS-9174\nDue December 1, 2026\nAmount $549.00\n\nService will be interrupted on December 28, 2026 if the invoice remains unpaid.")
    today = date(2026, 12, 22)
    now = digest_now(store, settings, today, whole=True)
    (row,) = now["focus"]
    assert (row["overdue"], row["label"], now["kpis"]["overdue_actions"], now["kpis"]["due_today"]) == (True, "Overdue · asked for by Mon Dec 28", 1, 0)
    assert [card["due_date"] for card in now["overdue_actions"]] == ["2026-12-01"]
    ((action, _email),) = store.list_actions(status="open")
    assert task_day(action, today) == ("2026-12-28", "Overdue · asked for by Mon Dec 28", True)
    assert task_day(action, date(2026, 12, 28))[1:] == ("Overdue · asked for today", True)
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: today)
    assert "1 overdue ·" in TestClient(create_app(settings, store)).get("/actions").text
    # Weeks before the last day it is still on Today, as overdue as the figure above says.
    (row,) = digest_now(store, settings, date(2026, 12, 8), whole=True)["focus"]
    assert (row["overdue"], row["label"]) == (True, "Overdue 7 days")


def test_the_spreadsheet_and_the_model_give_a_bill_asked_for_sooner_its_own_day(drop, store, settings, monkeypatch):  # noqa: F811
    """Once the day asked for had gone by, the download and the model still gave it as the day due: it read as overdue."""
    email = drop("Invoice ICS-9175", "Invoice ICS-9175\nDue December 30, 2026\nAmount $549.00\n\nPlease pay by December 18.")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: date(2026, 12, 22))
    client = TestClient(create_app(settings, store))
    (line,) = csv.DictReader(io.StringIO(client.get("/export/actions.csv").content.decode("utf-8-sig")))
    assert line["due_date"] == "2026-12-30"
    said = assistant._source_block(1, store.get_email(email.id), 500, on_screen=False)
    assert "due Dec 30, 2026, asked for by Dec 18, 2026" in said


@pytest.mark.parametrize(("day", "said"), [(22, "Overdue · asked for by Mon Dec 28"), (28, "Overdue · asked for today")])
def test_an_older_late_bill_with_a_last_day_is_still_left_for_today(drop, store, settings, day, said):  # noqa: F811
    """It was counted overdue, and ranked and filtered as due this week: not one of those left for today."""
    drop("Invoice ICS-9176", "Invoice ICS-9176\nDue December 1, 2026\nAmount $549.00\n\nService will be interrupted on December 28, 2026 if the invoice remains unpaid.", day=10)
    (row,) = digest_now(store, settings, date(2026, 12, day), whole=True)["focus"]
    assert (row["kind"], row["label"], row["overdue"], row["for_today"], row["due_today"]) == ("overdue", said, True, True, False)


def test_a_done_bill_asked_for_sooner_has_one_day_in_both_views_and_the_spreadsheet(drop, store, settings, monkeypatch):  # noqa: F811
    """On the Done tab the workspace gave its own day, and the classic page and the download the day asked for."""
    drop("Invoice ICS-9177", "Invoice ICS-9177\nDue December 30, 2026\nAmount $549.00\n\nPlease pay by December 18.")
    today = date(2026, 12, 22)
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: today)
    client = TestClient(create_app(settings, store))
    ((action, _email),) = store.list_actions(status="open")
    store.set_action_status(action.id, ActionStatus.DONE)
    ((action, _email),) = store.list_actions(status="done")
    assert task_day(action, today)[:2] == ("2026-12-30", "Was due Wed Dec 30")
    assert "Wed Dec 30" in client.get("/actions?status=done").text
    (line,) = csv.DictReader(io.StringIO(client.get("/export/actions.csv").content.decode("utf-8-sig")))
    assert line["due_date"] == "2026-12-30"


def test_the_classic_pages_write_the_day_of_a_late_bill_with_its_capitals():
    from controller_inbox import web
    from controller_inbox.models import ASKED_FOR_BY, ActionItem, Importance

    late = ActionItem("a", "e", "Pay the water bill", f"Due Dec 1, 2026.{ASKED_FOR_BY}Dec 28, 2026.", "2026-12-28", Importance.MEDIUM)
    assert web._task_day({"today": "2026-12-22"}, late) == "Overdue · asked for by Mon Dec 28"
    assert web._task_day({"today": "2026-12-22"}, late, "due ") == "overdue · asked for by Mon Dec 28"
