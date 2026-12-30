"""What people and notices mean, in the wordings that mail nobody had looked at got wrong: an answer the reader waited
for, a list of things to send, a bill passed on, a day given in another sentence. Each comes with look-alikes that ask for
nothing."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import mail_asks, mail_words
from controller_inbox.models import DocumentType
from helpers import in_time
from test_mail_kinds import COLLEAGUE, CUSTOMER, QUOTED, VENDOR, bills, drop, pdf, tasks  # noqa: F401

READER = "\n\nFrom: Dana <dana@harborpointgroup.com>\nSent: Wednesday, December 16, 2026 3:12 PM\nTo: Priya Rao\nSubject: {subject}\n\n{text}\n"


def days(email) -> list[str | None]:
    return [item.due_date for item in email.actions if item.source != "missing_attachment"]


# The answer the reader waited for ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "waited"),
    [
        ("Yes, go ahead.", "I need your OK before I can release the retention check."),
        ("It's 6410.", "Which account is it? Once you tell me I'll post the entry."),
        ("Quantities check out, all twelve arrived.", "I'm holding the check until you confirm the count."),
        ("Approved as is", "I can't close the job without your approval."),
    ],
)
def test_the_answer_you_waited_for_is_brought_up(drop, said, waited):  # noqa: F811
    email = drop("RE: Retention", said + READER.format(subject="Retention", text=waited), sender=COLLEAGUE)
    assert str(email.folder) == "important"
    assert tasks(email) == ["Priya Rao answered: Retention"]


@pytest.mark.parametrize(
    ("said", "text"),
    [
        ("Thanks!", "I need your OK before I can release the check."),
        ("Done, posted this morning.", "I need these in before I can lock the period."),
        ("I'll look tomorrow.", "I need your OK before I can release the check."),
        ("Yes, go ahead.", "The December numbers are in the folder."),
    ],
)
def test_an_answer_nothing_waited_for_stays_filed(drop, said, text):  # noqa: F811
    email = drop("RE: Retention", said + READER.format(subject="Retention", text=text), sender=COLLEAGUE)
    assert str(email.folder) != "important" and not tasks(email)


def test_someone_elses_wait_is_not_yours(drop):  # noqa: F811
    under = QUOTED.replace("Dana Reyes <dana@harborpointgroup.com>", "Tomas Vela <tomas@harborpointgroup.com>")
    email = drop("RE: Retention", "Yes, go ahead." + under.format(to="Priya", subject="Retention", text="I need your OK before I can release it."), sender=COLLEAGUE)
    assert not tasks(email)


# Lists ---------------------------------------------------------------------------------------------------------------


def test_each_thing_on_a_list_is_a_task_with_the_lists_day(drop):  # noqa: F811
    email = drop("Lease file", "Hi Dana,\n\nPlease send me the following:\n- Signed forklift lease\n- Payment schedule for 2027\n- Copy of the deposit check\n\nCould we have these by December 22?\n\nPriya", sender=COLLEAGUE)
    assert sorted(tasks(email)) == ["Priya Rao needs: Copy of the deposit check", "Priya Rao needs: Payment schedule for 2027", "Priya Rao needs: Signed forklift lease"]
    assert set(days(email)) == {"2026-12-22"}


def test_a_list_that_starts_with_the_work_says_it_as_it_is(drop):  # noqa: F811
    email = drop("Two things", "Hi Dana,\n\nWe need you to:\n1. Confirm the headcount for December\n2. Sign the renewal form\n\nPriya", sender=COLLEAGUE)
    assert sorted(tasks(email)) == ["Confirm the headcount for December", "Sign the renewal form"]


@pytest.mark.parametrize(
    "body",
    [
        "Here is what we covered on the call:\n- The freight accrual\n- The lease schedule\n- The year-end count",
        "Steps to log in to the new site:\n1. Open the page\n2. Enter your email\n3. Choose a password",
    ],
)
def test_a_list_that_only_tells_makes_no_tasks(drop, body):  # noqa: F811
    assert not tasks(drop("Notes", body, sender=COLLEAGUE))


def test_a_long_list_stays_one_piece_of_work():
    own = "Please send the following:\n" + "\n".join(f"- Schedule number {n} for the audit" for n in range(12))
    assert not mail_words.asked_list(own).items


# Asking without "please" or a question mark --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "title"),
    [
        ("Call me when you get a minute.", "Call Priya Rao: Garver"),
        ("Give me a call back.", "Call Priya Rao: Garver"),
        ("If you could get the lease over to me today or tomorrow I'd really appreciate it.", "If you could get the lease over to me today or tomorrow I'd really appreciate it."),
        ("Can you move this one to 6425, I picked the wrong account", "Reply to Priya Rao: Garver"),
    ],
)
def test_a_request_in_other_words_waits_for_you(drop, body, title):  # noqa: F811
    email = drop("Garver", body, sender=COLLEAGUE)
    assert str(email.folder) == "important" and tasks(email) == [title]


@pytest.mark.parametrize("body", ["The count went fine. Call me with any questions.", "It would be great if you can make it to the party!", "Would you believe it, we closed in four days."])
def test_courtesies_are_not_requests(body):
    assert not mail_words.requests("The count went fine. Call me with any questions.")
    assert not mail_words.wants_a_call(body)
    assert not mail_words.open_question("Would you believe it, we closed in four days.")


# Bills passed on, and what is no bill --------------------------------------------------------------------------------

_UTILITY = "\n\n---------- Forwarded message ---------\nFrom: Lakeside Water <billing@lakesidewater.com>\nDate: Wed, Dec 16, 2026\nSubject: Your bill is ready\n\nAmount due: $218.40\nDue date: January 6, 2027\n"


def test_a_bill_passed_on_to_be_paid_is_a_bill(drop, bills):  # noqa: F811
    email = drop("Fwd: Your bill is ready", "Can you take care of this one please, it slipped my mind" + _UTILITY, sender=COLLEAGUE)
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


def test_a_bill_passed_on_as_paid_already_is_not(drop, bills):  # noqa: F811
    email = drop("Fwd: Your bill is ready", "Already paid this one on my card." + _UTILITY, sender=COLLEAGUE)
    assert email.id not in bills()


def test_a_vendor_asking_what_a_payment_covers_brings_no_bill(drop, bills):  # noqa: F811
    email = drop("Payment received", "Hi,\nWe received an ACH from you for $4,120.00 on December 14. Which invoices should we apply it to?\nSam")
    assert email.category == DocumentType.REPLY_NEEDED and email.id not in bills()


def test_an_engagement_letter_that_will_bill_later_is_no_bill(drop, bills):  # noqa: F811
    letter = pdf("ENGAGEMENT LETTER", "We will review the 2026 financial statements.", "Our fee is estimated at $18,500.", "Invoices will be rendered monthly as work progresses.", "Accepted by: ____________ Date: ______")
    email = drop("Engagement letter for the 2026 review", "Please sign and return the attached engagement letter. We need it before fieldwork starts on January 11.", files=[("Engagement letter 2026.pdf", letter)])
    assert email.id not in bills() and str(email.folder) == "important"
    assert days(email) == ["2027-01-11"]


_FORM = ("APPLICATION AND CERTIFICATE FOR PAYMENT", "Application No: 5   Period to: 11/30/2026", "Original contract sum 300,000.00", "Contract sum to date 300,000.00",
         "Total completed & stored 120,000.00", "Retainage 10%  12,000.00", "Total earned less retainage 108,000.00", "Less previous certificates 80,000.00", "CURRENT PAYMENT DUE 28,000.00")


def test_a_pay_application_that_lists_its_waiver_is_still_one():
    from controller_inbox import payapp

    waiver = "CONDITIONAL WAIVER AND RELEASE ON PROGRESS PAYMENT"
    assert not payapp._is_a_waiver("\n".join((*_FORM, "Enclosed: conditional waiver, $28,000.00")))
    assert payapp._is_a_waiver("\n".join((waiver, "Application No: 5", "CURRENT PAYMENT DUE 28,000.00")))


def test_an_invoices_date_on_the_line_of_its_number_starts_its_terms(drop):  # noqa: F811
    email = drop("Invoice 2207 past due", "Attached again.", files=[("invoice 2207.pdf", pdf("Pruitt Electric", "INVOICE", "Invoice 2207   Date 10/05/2026   Terms Net 30", "Panel work", "Total due $2,310.00"))])
    assert days(email)[0] == "2026-11-04"  # not thirty days from the day the copy came


def test_receipts_someone_hands_over_are_recorded(drop):  # noqa: F811
    email = drop("fuel", "Here are the ones from the van.", sender=COLLEAGUE, files=[("receipts december.pdf", pdf("Shell 41.20", "Shell 38.75"))])
    assert str(email.folder) == "important" and tasks(email) == ["Record the receipts from Priya Rao"]


# Not for the reader --------------------------------------------------------------------------------------------------


def test_a_letter_to_someone_else_asks_nothing_of_the_one_copied(drop):  # noqa: F811
    email = drop("RE: Dock doors", "Gwen - Tuesday works. Please send your crew list ahead of time.\n\nCopying Dana so she knows.\n\nPriya", sender=COLLEAGUE)
    assert not tasks(email) and str(email.folder) != "important"


def test_a_copied_reader_who_is_asked_is_asked():
    assert not mail_asks.speaks_to_another("Gwen - Tuesday works. Copying Dana, who can send the forms.", ["dana@harborpointgroup.com"])
    assert not mail_asks.speaks_to_another("Dana - please send the list.", ["dana@harborpointgroup.com"])


@pytest.mark.parametrize("hold", [("I put invoice 88120 on hold and asked them for a credit. Just so you know.", False), ("Please put invoice 88120 on hold until they send the credit.", True)])
def test_a_hold_already_made_is_news(drop, hold):  # noqa: F811
    said, asked = hold
    assert bool([title for title in tasks(drop("Freight 88120", said, sender=COLLEAGUE)) if title.startswith("Hold")]) is asked


def test_a_cold_letter_is_filed(drop):  # noqa: F811
    email = drop("Expense reports", "Hi Dana,\n\nI reached out a couple of times about expense reports. Are you the right person to talk to? Happy to do a 15 minute call this week. If not, reply \"no thanks\".\n\nKim", sender="Kim <kim@spendly.io>")
    assert str(email.folder) != "important" and not tasks(email)


def test_only_thanks_is_no_expense_report(drop):  # noqa: F811
    email = drop("Thank you!!", "Dana, thanks for sorting out my mileage check so quickly.", sender=COLLEAGUE)
    assert email.category != DocumentType.EXPENSE_REPORT and not tasks(email)


# The day -------------------------------------------------------------------------------------------------------------

THURSDAY = date(2026, 12, 17)


@pytest.mark.parametrize(
    ("own", "day"),
    [
        ("Which account is it? I'm trying to finish the card today.", "2026-12-17"),
        ("Can you send the numbers? We see the bank Monday, and I'd like to read them before then.", "2026-12-21"),
        ("The crew starts January 4. Need them in the system before they start.", "2027-01-04"),
        ("Do you have 20 minutes Monday?", "2026-12-21"),
        ("Can you look? They are holding it for me til Saturday.", "2026-12-19"),
        ("The freight came Monday. Which account?", None),
        ("We'd like to start at ten on Monday. Is the room free?", None),
        ("I need it before Monday. We want to pay it Tuesday.", None),
    ],
)
def test_the_day_another_sentence_gives(own, day):
    assert mail_asks.day_for_it(own, as_of=THURSDAY) == day


def test_a_form_to_send_back_attached_is_no_missing_file(drop):  # noqa: F811
    email = drop("Benefits form", "Please reply to this email with the form attached by December 22.")
    assert not any(item.source == "missing_attachment" for item in email.actions)


@pytest.mark.parametrize("seed", ["if you could ", "before we ", "- item\n", "can you ", "we got a payment ", "once i have ", "Dana, ", "a ", "\n", "today or ", "invoices will be "])
def test_long_mail_is_read_in_time(seed):
    def read(length):
        text = (seed * length)[:length]
        mail_words.asked_list(text)
        mail_words.requests(text)
        mail_words.pitches(text)
        mail_words.only_thanks("Thanks", text)
        mail_words.asks_what_a_payment_was_for("Payment", text)
        mail_asks.day_for_it(text, as_of=THURSDAY)
        mail_asks.answers_what_waits("Yes.\n\nFrom: dana@harborpointgroup.com\nSubject: x\n\n" + text, "Yes.", ["dana@harborpointgroup.com"])
        mail_asks.speaks_to_another("Gwen - " + text, ["dana@harborpointgroup.com"])
        mail_asks.passes_on_a_bill("Fwd: x", "Pay this.\n\nFrom: a@b.com\nSubject: x\n\n" + text, "Pay this.")
        mail_asks.hands_over_receipts("x", text, ["a.pdf"])
        mail_asks.without_your_file(text)

    in_time(read, 200_000, 5)
