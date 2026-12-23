"""Without a model: does an email put something on the reader, or on somebody else, or is it done; who owes whom; and which
day belongs to it. Each question comes with look-alikes that ask for nothing."""

from __future__ import annotations

import time
from datetime import date

import pytest

from controller_inbox import for_whom, mail_words, the_day, who_owes
from test_mail_kinds import COLLEAGUE, CUSTOMER, VENDOR, bills, drop, pdf, tasks  # noqa: F401

AS_OF = date(2026, 12, 17)  # a Thursday
ME = ["dana@harborpointgroup.com"]


def days(email) -> list[str | None]:
    return [item.due_date for item in email.actions if item.source != "missing_attachment"]


def important(email) -> bool:
    return str(email.folder) == "important"


# For whom -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Tomas, please send me the paint samples by Tuesday so we can order.\n\nCopying Dana so she has the dates.\n\nPriya",
        "Tomas,\n\nCan you sign off on version 3 of the price list? I want it at the printer tomorrow.\n\ncc Dana for the numbers",
        "Hi Dana, Tomas,\n\nTomas - please draft the lease letter and get it to me by Friday.\nDana - copying you since you wrote the last one.\n\nPriya",
    ],
)
def test_what_is_asked_of_somebody_else_is_no_task(drop, body):  # noqa: F811
    email = drop("Samples", body, sender=COLLEAGUE)
    assert not tasks(email) and not important(email)


@pytest.mark.parametrize(
    "body",
    [
        "Tomas, please send me the paint samples.\n\nDana, can you raise a PO for them?\n\nPriya",
        "Dana, copying Tomas. Can you raise a PO for the samples?",
        "Hi Dana,\n\nTomas said to ask you. Can you raise a PO for the samples?",
    ],
)
def test_the_part_that_is_the_readers_still_is(drop, body):  # noqa: F811
    email = drop("Samples", body, sender=COLLEAGUE)
    assert important(email) and len(tasks(email)) == 1 and "paint samples" not in tasks(email)[0]


def test_a_plan_that_gives_the_reader_a_job_does(drop):  # noqa: F811
    email = drop("Close plan", "Here is how December closes.\n\nTomas to count the yard on the 30th.\nDana to have the accruals posted by December 29.\n\nPriya", sender=COLLEAGUE)
    assert important(email) and any("accruals" in title for title in tasks(email)) and not any("yard" in title for title in tasks(email))


# Settled --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("RE: Past due - invoice 6120", "Hi Dana,\n\nNever mind, I located your check, it was filed under another account. 6120 is cleared and nothing is past due.\n\nSam", VENDOR),
        ("RE: Invoice 6120", "Your ACH for invoice 6120 posted yesterday, so the account is current. Please ignore the reminder.", VENDOR),
        ("Credit memo CR-88 applied", "We applied credit CR-88 ($64.10) to invoice 6120. That invoice is now at zero.", VENDOR),
    ],
)
def test_what_is_paid_or_taken_back_asks_for_nothing(drop, bills, subject, body, sender):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert not tasks(email) and not important(email) and email.id not in bills()


@pytest.mark.parametrize(
    "body",
    [
        "Your payment for invoice 6120 posted, thank you. Invoice 6121 for $410.00 is due December 30, 2026.",
        "We applied your credit to invoice 6120. Remaining balance on invoice 6121 is $410.00, please remit by December 30.",
        "If your payment has cleared, ignore this. Invoice 6121 for $410.00 is past due.",
    ],
)
def test_what_is_still_owed_beside_it_is_a_bill(drop, bills, body):  # noqa: F811
    email = drop("Your account", body)
    assert important(email) and email.id in bills()


def test_a_statement_that_ends_at_zero_asks_for_nothing(drop):  # noqa: F811
    paper = pdf("PRUITT ELECTRIC   STATEMENT", "Account 118", "12/02 Invoice 7714  212.00", "12/11 Payment, thank you  -212.00", "BALANCE DUE  0.00")
    email = drop("Statement of account - December", "Attached is your monthly statement.", files=[("Statement.pdf", paper)])
    assert not tasks(email) and not important(email)
    owed = pdf("PRUITT ELECTRIC   STATEMENT", "Account 118", "Previous balance 0.00", "12/02 Invoice 7715  212.00", "BALANCE DUE  212.00")
    assert tasks(drop("Statement of account - December", "Attached is your monthly statement.", files=[("Statement2.pdf", owed)]))


def test_a_payment_to_hold_is_never_filed_away(drop):  # noqa: F811
    email = drop("Kern Electric", "fyi, Kern came back and redid the panel wrong again. Hold their check until I say so.", sender=COLLEAGUE)
    assert any(title.startswith("Hold") for title in tasks(email)) and important(email)


# Who owes whom -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Dana,\n\nWe can't release your pay app 7 ($51,200.00) until we have the waiver from your steel supplier.",
        "We received your invoice 3318 for $5,040.00, but our agreement was $4,600.00. Can you send a corrected one?",
        "I got the bill for $1,140 and it is $300 more than last spring. What is it for?",
    ],
)
def test_money_owed_to_you_is_no_bill_and_is_answered(drop, bills, body):  # noqa: F811
    email = drop("Before we pay", body, sender=CUSTOMER)
    assert important(email) and tasks(email) and email.id not in bills()


@pytest.mark.parametrize(
    "body",
    [
        "I paid the parking permits on my own card, $85.00. Can I get reimbursed with the next check run?",
        "The fuel for the rental was $62.40 and I covered it out of pocket. How do I get paid back?",
    ],
)
def test_a_colleague_who_wants_money_back_is_owed_it(drop, bills, body):  # noqa: F811
    email = drop("Parking and fuel", body, sender=COLLEAGUE)
    assert important(email) and tasks(email) and email.id in bills()


def test_a_colleague_who_has_it_back_is_not(drop, bills):  # noqa: F811
    email = drop("Permits", "Got reimbursed for the permits I paid on my own card, $85.00. Thanks!", sender=COLLEAGUE)
    assert not important(email) and email.id not in bills()


def test_a_declined_charge_is_still_owed(drop, bills):  # noqa: F811
    email = drop("Card declined", "We tried to charge $149.00 for your December plan and your card was declined. We will try again on December 22, 2026.", sender="Planroom <billing@planroom.example>")
    assert important(email) and email.id in bills() and tasks(email)[0].startswith("Pay what couldn't be charged")


# Notices ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Hi Dana,\n\nYour hours for the week ending 12/13 have not been submitted. Payroll locks at 5:00 PM today.",
        "Status: REJECTED\nReason: the employer number does not match.\nCorrect the return and send it again.",
        "Your bank connection has stopped. Sign in and reauthorize to keep transactions up to date.",
    ],
)
def test_a_notice_that_leaves_something_open_is_brought_up(drop, body):  # noqa: F811
    assert important(drop("Status notice", body, sender="FieldClock <no-reply@fieldclock.example>"))


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Hours approved", "Hi Dana,\n\nYour hours for the week ending 12/13 were approved by Tomas Vela."),
        ("Return accepted", "Status: ACCEPTED\nNo further action is required for this return."),
        ("Positive Pay report", "You have 0 Positive Pay exceptions to review. No decision is needed."),
        ("Maintenance on Saturday", "The portal will be unavailable on December 19 from 10 PM. No action is needed."),
    ],
)
def test_a_notice_of_what_is_done_stays_filed(drop, subject, body):  # noqa: F811
    email = drop(subject, body, sender="FieldClock <no-reply@fieldclock.example>")
    assert not important(email) and not tasks(email)


# When nothing says which it is ----------------------------------------------------------------------------------------------


def test_a_letter_from_outside_that_can_not_be_told_is_to_be_read(drop):  # noqa: F811
    body = "Dear Ms. Reyes,\n\nThe roof inspection found soft decking near the north drain. The crew opened two squares and the plywood under it is black. The change comes to about four sheets, and the rain comes back at the weekend.\n\nSam"
    email = drop("North drain", body)
    assert important(email) and tasks(email) == ["Read what Sam Pruitt wrote: North drain"]


@pytest.mark.parametrize(
    ("body", "sender"),
    [
        ("Just so you know, the roof inspection went well. The crew opened two squares and found dry plywood all the way to the north drain, so we closed it up again on the same day.", VENDOR),
        ("The permit for the north drain has been issued. The card was mailed to the jobsite this morning, and the inspector's office has a copy of it as well as the drawings.", VENDOR),
        ("ok see you then", VENDOR),
        ("The roof inspection is on Tuesday and I will be at the site from eight. The crew opens two squares first and the inspector comes at ten, so I am back in the office after lunch.", COLLEAGUE),
    ],
)
def test_news_stays_filed(drop, body, sender):  # noqa: F811
    assert not important(drop("North drain", body, sender=sender))


@pytest.mark.parametrize(("words", "wanted"), [("This came to me.", True), ("fyi", False), ("Already paid this one.", False), ("Thanks, all set.", False)])
def test_an_email_handed_on_without_a_word_is_the_readers(drop, words, wanted):  # noqa: F811
    under = "\n\n---------- Forwarded message ----------\nFrom: City Water <office@citywater.example>\nSubject: Meter access\n\nPlease call us to set a time for the meter change. We need access by December 29.\n"
    assert important(drop("Fwd: Meter access", words + under, sender=COLLEAGUE)) is wanted


def test_a_second_question_waits_for_its_own_answer(drop):  # noqa: F811
    email = drop("Year end", "Hi Dana,\n\nDoes the scaffold rental count as job cost?\n\nAlso, are we still ok to close on the 8th?\n\nPriya", sender=COLLEAGUE)
    assert tasks(email) == ["Reply to Priya Rao: Year end", "Answer: Also, are we still ok to close on the 8th?"]


def test_a_scanned_letter_that_asks_by_a_day_is_brought_up(drop):  # noqa: F811
    letter = pdf("COUNTY RECORDS OFFICE", "Dear Ms. Reyes,", "Please send us a copy of the site plan by January 13, 2027.", "Records clerk")
    note = "You have received a scanned document from the device FRONT DESK. Pages: 1"
    email = drop("Scan from copier", note, sender="Copier <copier@harborpointgroup.com>", files=[("SKM_1.pdf", letter)])
    assert important(email) and days(email) == ["2027-01-13"]
    plain = pdf("COUNTY RECORDS OFFICE", "Dear Ms. Reyes,", "The site plan is on file since January 13, 2025.", "Records clerk")
    assert not important(drop("Scan from copier", note, sender="Copier <copier@harborpointgroup.com>", files=[("SKM_2.pdf", plain)]))


def test_a_statement_with_a_late_invoice_stays_a_statement(drop, bills):  # noqa: F811
    """The invoice on it comes by itself: it is no second copy, and is entered once."""
    listed = drop("Statement of account", "Statement of account. Invoice 9917 for $1,022.60 is past due, please remit.")
    brought = drop("Invoice 9917", "Invoice 9917 for $1,022.60 is due January 31, 2027.")
    assert listed.id not in bills() and important(listed) and "duplicate_invoice" not in brought.flags


# Trouble, told and not asked -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("told", "over"),
    [
        ("Page 2 of the form for Luis isn't signed. That one has to come from you.", "Page 2 of the form for Luis is signed now, I got it on Friday."),
        ("There is a $212 charge on my card that I didn't make.", "That $212 charge was mine after all, I found the slip. Never mind."),
        ("Journal 4410 is on the wrong job, it belongs to the Canton yard.", "I moved 4410 to the Canton yard, it was on the wrong job by mistake."),
        ("My limit in the order system is still $500 and I'm supposed to have $5,000.", "My limit in the order system works now."),
        ("The broker needs the wages by class to quote next year.", "The broker has the wages by class and sent the quote to the board."),
        ("Bank recs for July are in your folder for review.", "Bank recs for July went to the auditors this morning."),
    ],
)
def test_trouble_told_to_you_is_yours_until_it_is_over(drop, told, over):  # noqa: F811
    assert important(drop("A thing", told, sender=COLLEAGUE)) and not important(drop("A thing", over, sender=COLLEAGUE))


@pytest.mark.parametrize(
    ("subject", "body", "day"),
    [
        ("Fourth quarter assessment", "The fourth quarter assessment for Unit 12 is $375.00. Payment is due January 5, 2027. A late fee applies after January 15.", "2027-01-05"),
        ("Balance due notice", "Withholding tax for November\nTotal $1,375.50\nPay by January 12, 2027 to stop further interest.", "2027-01-12"),
        ("Towing", "Two tows last week. 175 each so 350 total. Venmo or check is fine.\nMike", None),
        ("December mowing", "Hi, attached is my bill for December. Thanks, Dan", None),
        ("Reminder", "Invoice 9917 for $1,022.60 is 40 days past due. Please let us know when it goes out.", None),
    ],
)
def test_a_bill_by_any_name_is_one(drop, bills, subject, body, day):  # noqa: F811
    files = [("mowing.pdf", pdf("DAN'S LANDSCAPE", "December mowing, 4 visits at 85.00", "Amount owed 340.00"))] if "attached" in body else []
    email = drop(subject, body, files=files)
    assert important(email) and email.id in bills() and (day is None or day in days(email))


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Copier lease - payment notice", "Payment 18 of 36: $289.00\nThis payment will be debited from your account on January 15, 2027."),
        ("Payment confirmation", "Your payment of $1,375.50 was received on December 14, 2026. Confirmation number 443120."),
        ("Credit application", "Your account is open with a $10,000 limit and net 30 terms. Welcome aboard."),
        ("Towing", "I got your check for 350 total, thanks. The truck is at the yard."),
    ],
)
def test_a_sum_that_is_not_owed_is_no_bill(drop, bills, subject, body):  # noqa: F811
    assert drop(subject, body).id not in bills()


def test_a_payrolls_own_date_is_not_when_to_submit_it(drop):  # noqa: F811
    email = drop("Submit your payroll", "Payroll for check date 12/23/2026 has not been submitted. Submit by 5 PM on 12/21/2026 so employees are paid on time.", sender="Payworks <no-reply@payworks.example>")
    assert days(email) == ["2026-12-21"]


# The day ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("Can you look at the lease numbers? The board meets soon and I need everything by Tuesday.", "2026-12-22"),
        ("Can you sign the form? It has to be back tmrw.", "2026-12-18"),
        ("Can you sign the form? The deadline is January 8.", "2027-01-08"),
        ("Can you sign the form? It was due Monday.", None),
        ("Can you look at the October 2 run? It is on the shared drive.", None),
        ("Can we meet Monday or Tuesday?", None),
        ("I'd like to take January 11 to 15 off.", None),
        ("The blank ones are on my desk. I close the period Friday.", "2026-12-18"),
    ],
)
def test_the_day_is_the_one_the_email_gives(words, day):
    assert the_day.the_day(words, as_of=AS_OF) == day


def test_a_tax_notice_without_a_day_gets_none(drop):  # noqa: F811
    email = drop("Notice", "We received this sales tax notice. Is it right?", sender=COLLEAGUE)
    assert tasks(email) and set(days(email)) == {None}


# Speed ------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("word", ["your payment ", "Dana to ", "please ", "a, ", "invoice 1 ", "to avoid ", "\n", "Tomas, ", "12/18 ", "$1 ", "need your ", "balance due ", "invoice 1 past due $1 ", "drop a check ", "needs a "])
def test_a_long_email_takes_no_longer_for_its_words(word):
    began = time.process_time()  # what this work took, whatever else a busy computer was doing
    _read_all(word * (100_000 // len(word)))
    half = time.process_time() - began
    began = time.process_time()
    _read_all(word * (200_000 // len(word)))
    spent = time.process_time() - began
    assert spent < 6 or spent < 3 * half  # a slow computer is slow at both; words whose time runs away are not


def _read_all(long):
    the_day.the_day(long, as_of=AS_OF)
    for_whom.for_reader(long, long, ME)
    for_whom.only_copied(long, long, ME)
    for_whom.given_to(long, ME)
    who_owes.settled("", long)
    who_owes.owed_to_you("", long)
    who_owes.ends_at_zero(long)
    mail_words.leans_on_you("", long)
    mail_words.leaves_open("", long)
    mail_words.wants_money_back(long)
    mail_words.questions_beside(long)
    mail_words.says_nothing_is_wanted("", long)
    mail_words.duty("", long)
    mail_words.is_news("", long)
    mail_words.to_everybody(long)
    mail_words.charges_you("", long)
    mail_words.says_what_to_pay(long)
    mail_words.sends_a_bill(long)
    who_owes.demands_a_late_bill("", long)


@pytest.mark.parametrize(
    "body",
    [
        "Hi Dana,\n\nWe were charged for 12 cases of tomatoes on HG-5003 but only received 10. Can you send a credit before we pay?\n\nThanks,\nInes",
        "Hi Dana, we have been billed twice for the pallet on HG-5003. We can't pay it until that is sorted out.",
    ],
)
def test_a_customer_who_questions_what_they_were_charged_owes_you(drop, bills, body):  # noqa: F811
    email = drop("Question on invoice HG-5003", body, sender=CUSTOMER)
    assert email.id not in bills() and not any("Code and enter" in title for title in tasks(email)) and important(email)


@pytest.mark.parametrize(
    "body",
    [
        "Dana, can you confirm nothing is overdue at the half year? Please reply by Monday, December 21.",
        "Dana, can you confirm the cash position?\n\nPlease let me know by Monday, December 21.\n\nThanks,\nPriya",
    ],
)
def test_the_day_to_reply_by_is_the_day_of_what_is_asked(drop, body):  # noqa: F811
    assert days(drop("Half-year question", body, sender=COLLEAGUE)) == ["2026-12-21"]
