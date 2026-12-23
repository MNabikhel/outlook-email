"""Who an email asks, and mail sent to many: what is kept quiet, and the look-alikes that must not be."""

import time
from datetime import date

import pytest

from controller_inbox import mail_words, sent_to_many, the_day, who_is_asked, worth_a_look
from controller_inbox.classify import classify_email
from controller_inbox.models import ExtractedFields
from test_plain_bills import drop, eml

ME = "maren@acme.example"
TESS = "tess@acme.example"


def theirs(body: str, *, me: str = ME, went_to: tuple[str, ...] = (ME, TESS), subject: str = "Room") -> bool:
    return who_is_asked.somebody_else(subject, body, body, me, went_to)


@pytest.mark.parametrize("body", [
    "Tess, can you book the room? Copying Maren so she knows.",
    "Hi Tess,\nPlease send the vendor the signed copy when you have it.",
    "Tess - the plumber is coming at nine, could you let him in?",
])
def test_a_letter_to_a_colleague_is_theirs(body):
    assert theirs(body)


@pytest.mark.parametrize("asks", [
    "All, please send me your timesheets by Friday.",
    "Team - timesheets are due Friday.",
    "Folks: get your expenses in today.",
    "Please all send timesheets by Friday.",
    "Each of you needs to sign the new policy.",
    "Everyone please send your timesheets.",
    "Todos, por favor manden sus horas el viernes.",
    "Maren, send me the rent roll.",
    "Can you both look at it?",
    "I will get the number from Maren.",
    "Maren will send the form.",
])
def test_what_is_put_to_the_reader_or_to_everybody_keeps_it(asks):
    assert not theirs(f"Tess, can you book the room?\n\n{asks}")


@pytest.mark.parametrize("body", [
    "Maren,\ncan you book the room?",
    "Tess and Maren, can you book the room?",
    "Hi all,\ncan someone book the room?",
    "Hola Tess, puedes reservar la sala?",
    "Tess,\nHere is the Granite invoice GS-4471 for $4,200.00, due January 5.",
    "Hi Tess,\nAttached is invoice 4471. Total $420.00.",
    "Tess,\nYour payment of $900.00 is past due. Please pay by January 5.",
])
def test_the_readers_own_and_bills_are_never_somebody_elses(body):
    assert not theirs(body)


def test_nobody_is_told_apart_without_the_readers_address():
    assert not theirs("Tess, can you book the room?", me="")
    assert not theirs("Tess, can you book the room?", went_to=(ME,))


def read(body: str, *, sender: str = "lee@acme.example", subject: str = "Room"):
    return classify_email(
        subject=subject, body=body, sender=sender, outlook_importance="normal", attachments=[], fields=ExtractedFields(),
        as_of=date(2026, 12, 22), me=ME, went_to=(ME, TESS),
    )


def test_end_to_end_only_the_colleagues_letter_is_quiet():
    assert "for_information" in read("Tess, can you book the room? Copying Maren so she knows.").flags
    assert "for_information" not in read("Tess, can you book the room?\n\nAll, please send me your timesheets by Friday.").flags


@pytest.mark.parametrize("body", [
    "Dear customer,\nHand your checks in at the counter.",
    "Dear tenants,\nRead your lease before renewal.",
    "What's new in payroll\nKeep your receipts in one place.\n\nUnsubscribe",
])
def test_advice_to_many_is_quiet(body):
    assert sent_to_many.only_advice("News", body)


@pytest.mark.parametrize("body", [
    "Please pay $450 by January 15.\n\nUnsubscribe",
    "Annual dues: $250\nKindly remit $250.\n\nTo stop receiving these, unsubscribe.",
    "Hi all,\nPlease submit timesheets by Friday.\n\nYou are receiving this because you are a member of staff.",
    "Dear tenants,\nPlease move cars by Friday.",
    "Dear vendors,\nYou must send a new certificate of insurance before January 5.",
    "Dear customers,\nPor favor send the signed form by January 15.",
    "Dear customers,\nWe have changed our bank account.",
    "Invoice 4471\nAmount due: $120.00\n\nUnsubscribe",
])
def test_bills_and_things_to_do_sent_to_many_are_not_quiet(body):
    assert not sent_to_many.only_advice("Notice", body)
    assert not worth_a_look.settled(subject="Notice", own=body, files=[], flags=[])


def test_a_tickets_issue_number_is_no_newsletter():
    assert not sent_to_many.to_many("Ticket update, issue #4521\nReply with the log file.")
    assert sent_to_many.to_many("Vol. 12, Issue 3\nReply with your stories.")


@pytest.mark.parametrize("line", [
    "did the roofer ever get paid", "where are we on the audit", "is the march rec done", "has the deposit cleared yet",
])
def test_a_question_without_its_mark_is_still_asked(line):
    assert mail_words.open_question(line)


@pytest.mark.parametrize("line", [
    "Did the payroll run and pay the vendors this morning.",
    "Was the best quarter we have had in years.",
    "Do the rec today and file it",
    "Where we are on the audit:",
])
def test_a_statement_or_a_heading_is_no_question(line):
    assert not mail_words.open_question(line)


@pytest.mark.parametrize("line", [
    "He'd want the vendor list, and the W-9s for anyone new, by the 4th.",
    "Colin would like your numbers before Friday.",
    "The auditor wants the schedules by January 5.",
    "The bank needs those statements no later than 1/8.",
])
def test_what_somebody_wants_by_a_day_is_asked(line):
    assert mail_words.requests(line)


def test_advert_wordings_want_no_answer_but_a_colleagues_question_does():
    assert not mail_words.open_question("Need to return something?")
    assert not mail_words.open_question("Need to reschedule your delivery?")
    assert mail_words.open_question("Do you need to reschedule the appointment?")
    assert mail_words.sells("Get started for $9 a month.")
    assert not mail_words.sells("Payroll needs to get started on the close.")
    assert not mail_words.sells("We want to get started on the close.")


@pytest.mark.parametrize("body", [
    "We are a manufacturer of pumps. Please send your best price for 40 gaskets.",
    "As your supplier we work to give you the best rates. Please confirm the new order.",
])
def test_a_customer_or_our_own_vendor_is_no_cold_pitch(body):
    assert not mail_words.pitches(body)


@pytest.mark.parametrize("body", [
    "We are a leading manufacturer of valves and offer competitive prices.",
    "I came to know about your company on the internet. We can send free samples.",
    "We found your company online. As an exporter of fittings we would welcome your order.",
])
def test_a_makers_letter_out_of_the_blue_is_a_pitch(body):
    assert mail_words.pitches(body)


@pytest.mark.parametrize("line", [
    "Nothing left to do on this one.", "There is nothing more to do here.", "Just for your files.", "For your tax folder.",
])
def test_nothing_wanted(line):
    assert mail_words.says_nothing_is_wanted("x", line)


def test_nothing_to_do_with_something_is_not_nothing_to_do():
    assert not mail_words._NOTHING_WANTED.search("This has nothing to do with payroll. Send me the lease.")


def test_a_statements_footer_is_no_request_but_paying_off_is():
    assert not mail_words.requests("Please pay from original invoices.")
    assert not mail_words.requests("Pay only from individual invoices.")
    assert "pay off" not in mail_words._COURTESY


def test_a_parcel_on_its_way_and_one_that_is_held():
    assert mail_words.is_on_its_way("Out for delivery", "Your package arrives today. Signature needed. Tracking number 1Z999.")
    assert not mail_words.is_on_its_way("Delivered", "Your package is held at customs. Tracking number 1Z999.")


@pytest.mark.parametrize("body", ["New status: ISSUED", "Current status: Approved"])
def test_a_good_status_ends_it(body):
    assert mail_words.says_it_is_over("Permit", body)


@pytest.mark.parametrize("body", [
    "Invoice 4471\nAmount due: $500.00\nDue date: January 5\nStatus: Approved",
    "Status: Approved\nA signature is still missing.",
])
def test_a_good_status_beside_something_still_wanted(body):
    assert not mail_words.says_it_is_over("Notice", body)


def test_paid_and_told():
    assert mail_words.paid_and_told("I put it on the company card so it's all paid.")
    assert mail_words.paid_and_told("The filing fee is already paid.")
    assert not mail_words.paid_and_told("The deposit is already paid; the balance of $900.00 is due Friday.")
    assert not mail_words.paid_and_told("Invoice 4471 for $900.00 is due January 5. The deposit was already paid with the order.")


def test_found_and_ties():
    assert mail_words.found_and_ties("Rec", "Found it, the voided check. All ties now.")
    assert mail_words.found_and_ties("Rec", "Bank balances to the penny.")
    assert not mail_words.found_and_ties("Rec", "All ties now except the deposit.")


def test_a_visit_is_no_deadline_but_a_vote_is():
    today = date(2026, 12, 22)
    assert not the_day.days_said("I drove by Saturday and the sign is up.", as_of=today)
    assert not the_day.days_said("We stopped by Thursday.", as_of=today)
    assert the_day.days_said("The budget has to be passed by Thursday.", as_of=today)


@pytest.mark.parametrize("unit", ["\n", "\n ", "? ", "wants the ", "status ", "A ", "to our "])
def test_long_odd_input_is_read_quickly(unit):
    text = unit * (200_000 // len(unit))
    started = time.process_time()
    mail_words.open_question(text)
    mail_words.says_it_is_over("x", text)
    sent_to_many.only_advice("x", text)
    who_is_asked.somebody_else("x", "Tess, hi\n" + text, text, ME, (TESS,))
    assert time.process_time() - started < 8


@pytest.mark.parametrize(
    ("body", "day"),
    [
        ("Good afternoon,\n\nTo release your portion we need the attached waiver signed and returned.\n\nWe would need the waiver no later than December 28, 2026 to stay on schedule.\n\nKelli Ransom", "2026-12-28"),
        ("Please confirm directly to us the balance our client owed you at November 30, 2026.\n\nWe would appreciate your answer by January 6, 2027.\n\nBirch & Loomis", "2027-01-06"),
    ],
)
def test_the_day_said_in_a_second_sentence_is_the_only_tasks_day(store, settings, body, day):
    """The second sentence asks for the same thing and makes no task of its own: its day was lost."""
    [email] = drop(store, settings, eml("Paper needed", body, sender="Kelli Ransom <kelli@meridian-title.example>"))
    assert [task.due_date for task in email.actions if task.source == "body"] == [day]


def test_a_payroll_notice_with_a_day_to_submit_by_is_the_readers_own():
    own = "Hi Dana,\n\nYour next payroll needs attention.\n\nPay period: 12/11/2026 - 12/24/2026\nSubmit by: Thursday, 12/24/2026, 5:00 PM ET\nStatus: NOT STARTED\n\nYou are receiving this because you are the payroll administrator."
    assert not sent_to_many.only_advice("Timesheets - payroll cutoff Thursday", own)
    advice = "Tips for a smooth year end.\n\nClose your books early and check your vendors' W-9s.\n\nYou are receiving this because you signed up for our newsletter."
    assert sent_to_many.only_advice("Year-end tips", advice)
