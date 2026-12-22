"""What an email is, and which task it makes, in the wordings an end-to-end sweep got wrong. Every rule comes with other
ways of saying the same thing, and with look-alikes that must stay what they were."""

from __future__ import annotations

from datetime import datetime, timezone
from email.message import EmailMessage

import pytest

from controller_inbox.assistant import template_reply
from controller_inbox.bills import board
from controller_inbox.classify import classify_email
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import DocumentType, ExtractedFields, Importance
from pdffactory import Text, build_pdf

NOW = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
COLLEAGUE = "Priya Rao <priya.rao@harborpointgroup.com>"
VENDOR = "Sam Pruitt <sam@pruittelectric.com>"
CUSTOMER = "Garver Equipment AP <ap@garverequipment.com>"
QUOTED = "\n\nFrom: Dana Reyes <dana@harborpointgroup.com>\nSent: Thursday, December 17, 2026 3:12 PM\nTo: {to}\nSubject: {subject}\n\n{text}\n"


def pdf(*lines: str) -> bytes:
    return build_pdf([[Text(60, 740 - 18 * i, line, size=11) for i, line in enumerate(lines)]])


def ics(title: str, about: str = "") -> bytes:
    return (
        "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nPRODID:x\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nORGANIZER;CN=Priya Rao:mailto:priya.rao@harborpointgroup.com\r\n"
        f"UID:{title}@x\r\nSUMMARY:{title}\r\nDESCRIPTION:{about}\r\nDTSTART:20261223T160000Z\r\nDTEND:20261223T170000Z\r\nDTSTAMP:20261217T150000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    ).encode()


@pytest.fixture
def drop(store, settings):
    """Drops one message in the folder, has it read, and returns it as stored."""
    settings.ensure_data_dir()
    count = 0

    def _drop(subject: str, body: str = "", *, sender=VENDOR, files=(), to="dana@harborpointgroup.com", day=17, invitation=b""):
        nonlocal count
        count += 1
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, to, subject
        message["Date"] = datetime(2026, 12, day, 9, count % 60, tzinfo=timezone.utc)
        message["Message-ID"] = f"<{count}@test.example>"
        message.set_content(body)
        if invitation:
            message.add_alternative(invitation.decode(), subtype="calendar", params={"method": "REQUEST"})
        for name, data in files:
            message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
        (settings.inbox_incoming / f"m{count}.eml").write_bytes(message.as_bytes())
        records = ingest_folder(store, settings, now=NOW)
        assert len(records) == 1
        return store.get_email(records[0].id)

    return _drop


def tasks(email) -> list[str]:
    """The titles of its tasks, but for the one to ask for a file: these emails say "attached" and leave it out."""
    return [item.title for item in email.actions if item.source != "missing_attachment"]


def due(email, start: str) -> str | None:
    return next(item.due_date for item in email.actions if item.title.startswith(start))


@pytest.fixture
def bills(store, settings):
    """The emails listed on Bills to pay."""

    def _bills() -> set[str]:
        return {bill["id"] for group in board(store, settings, today=NOW.date())["groups"] for bill in group["bills"]}

    return _bills


# 1. A person's question waits for an answer ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Did the Halvorsen payment go out yet? Kristin is asking me.\n\nTomas",
        "Which GL account should the booth graphics go to? 6410 or 6425?",
        "Dana, do we have the signed bonus letters yet? I need them to set up the payroll.",
        "Is the forklift lease on the new schedule? The dealer says it was renewed in October.",
        "Why is Garver at 61 days? I thought they paid in November.",
        "What date are you planning the physical inventory count? We need to observe it.",
        "Should I pay Brazos 87954 now or hold it until the credit is applied?",
        "Any chance you can get me the November flash numbers this afternoon?",
        "OK to pay the invoice less the credit, or should I wait?",
        "How much did we accrue for the audit last year?",
        "Who approves the freight bills while Martin is out?\nLuis",
        "Hi Dana,\n\nHope you had a good weekend. Were you able to look at the lease numbers?\n\nThanks,\nTomas",
        "Any questions from the auditors on the reserve?",
        "Do you want me to book it in December? No rush.",
        "Did the Halvorsen payment go out? Kristin is asking me. Which GL should the booth go to? It's for the trade show.",
        "Where can I find the lease file? I looked in the folder.",
        "Can you join a quick demo of the new template on Monday?",
        "Please let me know the balance on the lease. Thanks",
        "Let me know which entries you still need.",
    ],
)
def test_a_colleagues_question_waits_for_a_reply(drop, body):
    email = drop("forklift", body, sender=COLLEAGUE)
    assert email.category == DocumentType.REPLY_NEEDED and str(email.folder) == "important"
    assert tasks(email) == ["Reply to Priya Rao: forklift"]


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Ready to save?", "Ready to save on office supplies? Our spring catalog is here. Shop now.", "Paper Barn <hello@paperbarn.com>"),
        ("Close faster", "Tired of closing by hand? Book a demo today.", "Ledgerly <kim@ledgerly.io>"),
        ("Year end", "Is your team ready for year end? See how others do it.\n\nUnsubscribe | View in browser", "Ledgerly <kim@ledgerly.io>"),
        ("Your ticket was closed", "Did we solve your problem? This is an automated message.", "Help Desk <noreply@helpdesk.com>"),
        ("Following up", "Hi Dana, do you have 15 minutes this week for a quick demo?\nKim", "Ledgerly <kim@ledgerly.io>"),
        ("AP automation", "What if you could close in two days? Companies like yours save 40 hours a month. Would you like to see how?", "Ledgerly <kim@ledgerly.io>"),
        ("New parking rules", "Hi all,\nWhere can I park? Use lots B and C from January.\nWho do I call? Joan at the front desk.", COLLEAGUE),
        ("Your visit", "Please let us know how we did!", VENDOR),
        ("The folder", "Let me know if you need anything.", COLLEAGUE),
        ("Your close", "Is your close dragging? Read the guide.", "Ledgerly <kim@ledgerly.io>"),
        ("Checking in", "Hi Dana, I wanted to see if you got my note about our payroll platform. Worth a chat?", "Tim <tim@paystar.io>"),
        ("Is your AP team drowning?", "Meet the tool that codes invoices for you. Start free today.", "CodeBot <hello@codebot.io>"),
        ("Tomorrow", "Are you joining us? Save your seat for the 2027 tax update.", "CPA Academy <events@cpaacademy.org>"),
        ("An article", "Thought you'd find this interesting. Do rates matter anymore? The author says no.", COLLEAGUE),
        ("Parking", "Did you see the new parking map? It's pretty good.", COLLEAGUE),
        ("RE: Freight", "Ha, wasn't that a mess? Glad it's over.", COLLEAGUE),
        ("Did it!", "We closed November in four days. Who would have thought?", COLLEAGUE),
        ("Your thoughts on AI in finance?", "We're asking 500 controllers. Take the 5-minute survey.", "CFO Panel <research@cfopanel.com>"),
        ("Friday lunch", "We'll meet in the lobby at noon. Sound good?", COLLEAGUE),
        ("Back from vacation", "How was your weekend? I am back at my desk and catching up on mail.", COLLEAGUE),
        ("Freight totals", "The December freight totals are in the shared folder. Any questions? I'm here all week.", COLLEAGUE),
        ("Holiday party", "Guess what? The party is on.", COLLEAGUE),
        ("New timesheet system", "What's changing? Starting January 4 all timesheets move to the new site.\nWhy the change? The old one is being switched off.", COLLEAGUE),
        ("Garver", "Is the Garver check in? Yes, it came this morning and I deposited it.", COLLEAGUE),
        ("RE: Did the Halvorsen payment go out?", "It went out on Tuesday by ACH.", COLLEAGUE),
        ("Statement folder", "The December numbers are in the folder." + QUOTED.format(to="Priya", subject="Statement folder", text="Priya, where are the December numbers?"), COLLEAGUE),
    ],
)
def test_a_question_nobody_waits_on_makes_no_task(drop, subject, body, sender):
    email = drop(subject, body, sender=sender)
    assert email.category != DocumentType.REPLY_NEEDED, tasks(email)
    assert not any(title.startswith("Reply to") for title in tasks(email))


@pytest.mark.parametrize(
    ("body", "title"),
    [
        ("Please upload the signed forms to our platform by January 6.", "Please upload the signed forms to our platform by January 6."),
        ("Can you log in to our audit platform and look at the letter?", "Reply to Rachel Stein: Confirmations"),
        ("Can we pick up the free trial unit on Tuesday?", "Reply to Rachel Stein: Confirmations"),
        ("Do we save 2% if we pay by the 10th?", "Reply to Rachel Stein: Confirmations"),
        ("Can you hop on a quick call about the lease this afternoon?", "Reply to Rachel Stein: Confirmations"),
    ],
)
def test_someone_outside_who_asks_is_no_salesperson(drop, body, title):
    email = drop("Confirmations", body, sender="Rachel Stein <rstein@whitleycpa.com>")
    assert email.category == DocumentType.REPLY_NEEDED and tasks(email) == [title]


# 2. An amount inside a question -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Could you check whether the $5,625.00 deposit to Halvorsen went out?",
        "Can you find out if $1,204.50 of the freight belongs to October?",
        "Would you look at the $12,400.00 wire to Kessler and tell me what it was for?",
        "Could you explain the 3.5% fee and the $88.20 charge on the card?",
    ],
)
def test_a_question_with_cents_in_it_is_a_question(drop, body):
    email = drop("deposit", body, sender=COLLEAGUE)
    assert email.category == DocumentType.REPLY_NEEDED and tasks(email) == ["Reply to Priya Rao: deposit"]


@pytest.mark.parametrize(
    "body",
    [
        "Can you approve the Granite Supply invoice GS-6120 for $6,215.00? It's over my limit.",
        "Could you please approve the wire to Kessler for 6,805.50 EUR?",
        "Will you approve Trinity's invoice 20552 for $1,212.40?",
        "Can you sign off on the $4,118.25 insurance entry?",
    ],
)
def test_asking_for_approval_of_an_amount_is_an_approval_request(drop, body):
    email = drop("over my limit", body, sender=COLLEAGUE)
    assert email.category == DocumentType.APPROVAL_REQUEST
    assert len(tasks(email)) == 1, tasks(email)


@pytest.mark.parametrize(
    "body",
    [
        "Martin approved the Granite Supply invoice GS-6120 for $6,215.00 on Tuesday.",
        "I can approve the Granite Supply invoice GS-6120 for $6,215.00 myself.",
        "The board approves the budget in January.",
        "You can sign in to the approval site from January.",
    ],
)
def test_an_approval_given_or_planned_is_no_request(drop, body):
    email = drop("approvals", body, sender=COLLEAGUE)
    assert email.category != DocumentType.APPROVAL_REQUEST and tasks(email) == []


# 3. "Please book ..." -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "title", "day"),
    [
        ("Please book the following entry for December:\nDr 6210 Insurance expense 4,118.25\nCr 1410 Prepaid insurance 4,118.25", "Please book the following entry for December:", None),
        ("Please accrue $18,500 for the Whitley audit fee in December. The bill won't come until February.", "Please accrue $18,500 for the Whitley audit fee in December.", None),
        ("Please reclass $2,652.13 from 6425 to 6410 for the booth graphics.", "Please reclass $2,652.13 from 6425 to 6410 for the booth graphics.", None),
        ("Team,\nPlease submit your 2027 budget templates by January 8. Use the new headcount tab.", "Please submit your 2027 budget templates by January 8.", "2027-01-08"),
        ("Please upload the signed confirmation forms to the portal by January 6.", "Please upload the signed confirmation forms to the portal by January 6.", "2027-01-06"),
        ("Dana, we need to void check 10502 and stop payment on it. Vulcan got paid twice.", "Dana, we need to void check 10502 and stop payment on it.", None),
        ("Go ahead and post it, and send me the updated P&L when it's in.", "Go ahead and post it, and send me the updated P&L when it's in.", None),
        ("Don't forget to lock November before you leave today.", "Don't forget to lock November before you leave today.", None),
        ("I need the commission schedule by Monday.", "I need the commission schedule by Monday.", "2026-12-21"),
        ("Kindly return the signed copy by Tuesday.", "Kindly return the signed copy by Tuesday.", "2026-12-22"),
        ("Make sure Kessler gets paid from the euro account.", "Make sure Kessler gets paid from the euro account.", None),
        ("Please make sure the freight is recorded in December.", "Please make sure the freight is recorded in December.", None),
        ("You'll need to correct the bank line before we close.", "You'll need to correct the bank line before we close.", None),
        ("Send me the flash by Monday.", "Send me the flash by Monday.", "2026-12-21"),
        ("Please call me about the Garver account.", "Please call me about the Garver account.", None),
        (
            "Please update the address for Hector Alvarez in the payroll site before the forms go\nout in January.",
            "Please update the address for Hector Alvarez in the payroll site before the forms go out in January.",
            None,
        ),
    ],
)
def test_a_request_makes_a_task_and_is_important(drop, body, title, day):
    email = drop("December", body, sender=COLLEAGUE)
    assert email.category == DocumentType.REPLY_NEEDED and str(email.folder) == "important"
    assert tasks(email) == [title]
    assert email.actions[0].due_date == day


def test_a_subject_that_ends_in_a_months_short_form_is_a_sentence_of_its_own(drop):
    email = drop("Lock Nov", "Don't forget to lock November before you leave today.\nM", sender=COLLEAGUE)
    assert tasks(email) == ["Don't forget to lock November before you leave today."]


@pytest.mark.parametrize(
    ("subject", "body", "expected"),
    [
        ("Please book the audit accrual", "Thanks, Priya", ["Please book the audit accrual."]),
        ("Please book the audit accrual", "Please book it in December, $18,500.\nPriya", ["Please book it in December, $18,500."]),
        ("Need your approval - Granite Supply", "Can you approve the Granite Supply invoice GS-6120 for $6,215.00?", ["Can you approve the Granite Supply invoice GS-6120 for $6,215.00?"]),
        ("Lease schedule - for your review", "Please review the lease schedule by Tuesday.", ["Please review the lease schedule by Tuesday."]),
    ],
)
def test_a_subject_that_says_the_same_adds_no_second_task(drop, subject, body, expected):
    assert tasks(drop(subject, body, sender=COLLEAGUE)) == expected


@pytest.mark.parametrize(
    "body",
    [
        "Please find the December freight totals in the folder.",
        "Please note that the office is closed on Friday.",
        "Please see below for the December headcount.",
        "Please disregard my last email.",
        "Please feel free to call with any questions.",
        "If you have any questions, please contact Luis at extension 214.",
        "Please don't hesitate to reach out.",
        "Please join us for lunch on Friday in the kitchen.",
        "Please be aware that parking is limited on Monday.",
        "Please keep this confidential.",
        "Please consider the environment before printing.",
        "Please sign in at the front desk from January.",
        "Please have a great holiday!",
        "I will go ahead and post it this afternoon.",
        "He asked me to send you his best.",
        "We don't need to void the check, the bank already did.",
        "If you need to correct the entry, the period is open until Friday.",
        "If you would like to change your seat, please tell Joan at the front desk.",
        "You don't need to do anything.",
        "Vulcan said they will send us the credit in January.",
        "We need to close early on Friday.",
        "There will be a fire drill Tuesday at 10. Please leave through the east doors.",
        "If the roads are bad tomorrow, please work from home.",
    ],
)
def test_a_courtesy_is_no_request(drop, body):
    email = drop("December", body, sender=COLLEAGUE)
    assert tasks(email) == [], email.category
    assert email.category in {DocumentType.OTHER, DocumentType.INTERNAL_FYI}


@pytest.mark.parametrize(
    ("body", "sender"),
    [
        ("Please update your browser to keep using the site. This is an automated message.", "Portal <no-reply@portal.com>"),
        ("Please book your seat now and save 20% off.", "Seats <hello@seats.com>"),
        ("Please review your payment controls, experts say.\n\nUnsubscribe", "CFO News <news@cfonews.com>"),
        ("Please record your meter reading online.\n\nYou are receiving this because you have an account.", "Utility <info@utility.com>"),
    ],
)
def test_bulk_mail_asks_for_nothing(drop, body, sender):
    email = drop("December", body, sender=sender)
    assert email.category != DocumentType.REPLY_NEEDED and not any(title.startswith(("Please book", "Please record", "Please update")) for title in tasks(email))


# 4. "Thanks!" ----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Payroll register PPE 12/05", "Got it, thank you.\n\nPriya"),
        ("Bank reconciliation - November", "Thanks!\n\nLuis"),
        ("PBC list - item 12", "Perfect, received. Thanks Dana!\n\nRachel Stein, CPA\nAudit Senior | Whitley & Associates\n713-555-0110"),
        ("Expense report - Houston trip", "Approved.\n\nM"),
        ("Remittance advice Garver 4400781", "Posted this morning.\n\nLuis"),
        ("Fixed asset rollforward", "Done, it's in the audit folder now. Nothing else needed from you.\n\nLuis"),
        ("Nov bank rec", "Done. Both outstanding checks cleared.\n\nLuis"),
        ("Compressor room - final invoice", "Thank you Dana, we got the payment today. Have a great holiday!\n\nKristin"),
        ("Invoice 4471", "Thanks so much!\n\nDee"),
        ("Invoice 4471", "Thank you! Can't wait for the holidays."),
        ("W-9 for Northfield", "Hi Dana,\n\nReceived, thank you.\n\nBest,\nJoan\n\nSent from my iPhone"),
        ("Close checklist", "Sounds good.\nLuis"),
        ("Contract with Garver", "Signed\n\nMartin Hale\nCFO"),
        ("Bank reconciliation - October", "Works for me, thanks.\nMartin"),
        ("PBC request", "Uploaded. Let me know if anything is unreadable."),
    ],
)
def test_a_reply_that_only_says_thanks_makes_no_task(drop, subject, body):
    email = drop(f"RE: {subject}", body + QUOTED.format(to="Priya", subject=subject, text="Here it is. Please process by December 21, 2026."), sender=COLLEAGUE)
    assert email.category == DocumentType.INTERNAL_FYI and str(email.folder) == "informational"
    assert tasks(email) == []


@pytest.mark.parametrize(
    ("subject", "body", "kind", "title"),
    [
        # More than a thank-you: a request, a question, a condition, or news.
        ("RE: Scrap reserve entry", "Looks good. Go ahead and post it, and send me the updated P&L when it's in.", DocumentType.REPLY_NEEDED, "Go ahead and post it"),
        ("RE: Accrual list", "Thanks! Can you also send the prepaid schedule?", DocumentType.REPLY_NEEDED, "Can you also send"),
        ("RE: Accrual list", "Got it. Please update line 4 and resend.", DocumentType.REPLY_NEEDED, "Please update line 4"),
        ("RE: Bank reconciliation - November", "Thanks. Two checks are still missing from it, 10480 and 10491.", DocumentType.BANK_RECONCILIATION, "Review / finish bank reconciliation"),
        ("RE: Expense report - Houston trip", "Approved, but only up to $800.", DocumentType.EXPENSE_REPORT, "Review and approve expense report"),
        # Not a reply at all.
        ("Payroll register PPE 12/19", "Done. The register is in the folder.", DocumentType.PAYROLL, "Review payroll register"),
    ],
)
def test_a_reply_that_says_more_is_read(drop, subject, body, kind, title):
    email = drop(subject, body + (QUOTED.format(to="Priya", subject="x", text="Here it is.") if subject.startswith("RE:") else ""), sender=COLLEAGUE)
    assert email.category == kind
    assert any(item.startswith(title) for item in tasks(email)), tasks(email)


def test_a_thank_you_that_brings_a_file_is_about_the_file(drop):
    paper = pdf("INVOICE", "Invoice number SP-771", "Amount due $480.00", "Due date January 9, 2027")
    email = drop("RE: Bay 6", "Thanks!" + QUOTED.format(to="Sam", subject="Bay 6", text="Send us the bill."), files=[("SP-771.pdf", paper)])
    assert email.category == DocumentType.AP_INVOICE and tasks(email) == ["Code and enter invoice SP-771 ($480.00)"]


# 7. Receipts ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Your receipt from Corelane Inc. #2218-4471", "Receipt from Corelane Inc. $240.00 Paid December 18, 2026\nInvoice number C41FF0D2-0009\nPayment method Visa - 4242\nAmount paid $240.00"),
        ("Your invoice is available", "Your invoice 88120 is ready. We charged $194.83 to your Mastercard ending in 3301 on December 17, 2026."),
        ("Payment processed for your account", "We have processed your payment for invoice INV281044712.\nTotal $159.90\nPayment Method Visa ending 4242"),
        ("Your invoice G081233417 is ready", "Your invoice G081233417 for $1,125.00 is ready to view. The amount will be charged to your Mastercard ending in 3301 on or after December 24, 2026. No action is needed."),
        ("Invoice 5521", "Invoice 5521, total $60.00. Your card ending in 3301 was charged on December 15."),
        ("Order confirmation, invoice 9917", "Invoice 9917\nTotal: $84.10\nPaid in full\nAmount due: $0.00"),
        ("Invoice 40012", "This is not a bill. Invoice 40012 for $310.00 was charged to your company card."),
    ],
)
def test_a_receipt_is_no_bill(drop, bills, subject, body):
    email = drop(subject, body, sender="Billing <billing@corelane.dev>")
    assert email.category in {DocumentType.NOTIFICATION, DocumentType.INTERNAL_FYI} and tasks(email) == []
    assert email.id not in bills()


def test_a_paid_invoice_file_is_no_bill(drop, bills):
    paper = pdf("INVOICE", "Invoice Number: 2917736401", "Payment Terms: Credit Card", "Bill To: Harbor Point Group", "GRAND TOTAL (USD) 194.83", "PAID: $194.83 charged to MASTERCARD ending 3301. This is not a bill.")
    email = drop("Your invoice is available", "Your invoice is attached for your records.", sender="Softco <message@softco.com>", files=[("Transaction_2917736401.pdf", paper)])
    assert tasks(email) == [] and email.id not in bills()


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Invoice CH-3301", "Invoice CH-3301 for $90.00 is due December 28, 2026 and will be charged to your card. No action is needed."),
        ("Invoice 771", "Invoice 771\nTotal $900.00\nAmount paid $400.00\nBalance due $500.00"),
        ("Invoice 772", "Invoice 772 for $900.00\nAmount Paid: $0.00\nAmount Due: $900.00"),
        ("Invoice 773", "Invoice 773 for $1,200.00. A 3% fee will be charged to your card if you pay by credit card."),
        ("Invoice 774", "Payment received for November, thank you. Invoice 774 for December, $640.00, is due January 9, 2027."),
        ("Invoice 777", "We could not charge your Visa ending in 3301 for invoice 777, $49.00."),
        ("Invoice 778", "Invoice 778 for $1,240.00. Payment method: check or Visa. Thanks for your payment on the last one!"),
        ("Invoice 775", "Invoice 775 for $310.00. We take Visa and Mastercard. Due upon receipt."),
        ("Final invoice 776", "The 50% deposit you paid in November has been applied. Invoice 776: remaining balance $9,200.00."),
    ],
)
def test_a_bill_that_mentions_a_payment_is_still_a_bill(drop, bills, subject, body):
    email = drop(subject, body)
    assert email.category == DocumentType.AP_INVOICE and any(title.startswith("Code and enter") for title in tasks(email))
    assert email.id in bills()


BESIDE_A_BILL = [
    "If you need our W-9, let us know.",
    "Need a W-9? It is on our website.",
    "Please send us your W-9 if you haven't.",
    "Your prior balance was paid in full, thank you.",
    "We charged your card for November; December is open.",
    "Your deposit was paid on Nov 12.",
    "Receipt for your deposit is attached.",
    "AutoPay is scheduled to start with the next bill.",
    "Here's our quote for the next phase as well.",
    "This follows our estimate 118.",
    "Tracking number 1Z84A9.",
    "We billed you for 10 units.",
    "This replaces invoice 5549, which was rejected.",
    "Your contract renews automatically in March; cancel any time with written notice.",
    "Our sales tax return is due soon.",
    "Would you like us to book the next visit?",
    "Can you let me know when payment will be sent?",
    "We are ready to pay our crew, so prompt payment helps.",
    "Expense report software, 12 seats.",
]


@pytest.mark.parametrize("words", BESIDE_A_BILL)
def test_an_invoice_stays_a_bill_whatever_is_said_beside_it(drop, bills, words):
    """A missed bill costs more than one row too many: what else a vendor writes never takes its invoice off the bills."""
    in_words = drop("December work", f"Invoice 5550 for $900.00 is due January 9, 2027. {words}")
    assert in_words.category == DocumentType.AP_INVOICE and any(title.startswith("Code and enter") for title in tasks(in_words)), tasks(in_words)
    paper = pdf("Pruitt Electric", "Invoice 5551", "Bill To: Harbor Point Group", "Labor 900.00", "Total $900.00")
    in_file = drop("December work", f"Attached. {words}", files=[("Pruitt 5551.pdf", paper)])
    assert in_file.category == DocumentType.AP_INVOICE and any(title.startswith("Code and enter") for title in tasks(in_file)), tasks(in_file)
    noted = pdf("Pruitt Electric", "Invoice 5552", "Bill To: Harbor Point Group", "Labor 900.00", "Total $900.00", words)
    in_foot = drop("December work", "Attached.", files=[("Pruitt 5552.pdf", noted)])
    assert in_foot.category == DocumentType.AP_INVOICE
    assert {in_words.id, in_file.id, in_foot.id} <= bills()


@pytest.mark.parametrize(
    ("name", "lines"),
    [("1187.pdf", ("Pruitt Electric", "Invoice 1187", "Labor 640.00", "Total $640.00")), ("scan0001.pdf", ())],
)
def test_a_file_that_may_be_another_invoice_than_the_paid_one_stays_a_bill(drop, bills, name, lines):
    email = drop("December", "We have processed your payment for invoice 1150. This month's invoice is attached.", files=[(name, pdf(*lines))])
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


def test_last_months_receipt_beside_this_months_bill_leaves_the_bill(drop, bills):
    paper = pdf("INVOICE", "Invoice number 1187", "Amount due $640.00", "Due date January 9, 2027")
    email = drop("December", "We have processed your payment for invoice 1150. This month's invoice is attached.", files=[("1187.pdf", paper)])
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


# 8. A bank's notices -------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "sender", "kind"),
    [
        (
            "Balance alert", "As you requested, the available balance in your account is below $25,000.00. You are receiving this message because you signed up for alerts.",
            "Chase <no.reply.alerts@chase.com>", DocumentType.NOTIFICATION,
        ),
        ("Your available balance is below $25,000.00", "The available balance in your BUSINESS CHECKING account ending in 4471 was $18,212.09.", "Chase <no.reply.alerts@chase.com>", DocumentType.NOTIFICATION),
        ("Your wire transfer was sent", "Your outgoing wire transfer of $12,400.00 was sent on Dec 18, 2026.", "Chase <no.reply.alerts@chase.com>", DocumentType.NOTIFICATION),
        ("Your ACH payment posted", "A $2,450.00 ACH debit posted to your account ending in 4471.", "Wells Fargo <alerts@notify.wellsfargo.com>", DocumentType.NOTIFICATION),
        ("Deposit received", "A deposit of $5,214.00 was credited to your account.", "PNC <pncalerts@pnc.com>", DocumentType.NOTIFICATION),
        ("Dana, earn up to $750 with a new business card", "Earn up to $750 cash back.\nLearn more\nUnsubscribe", "Chase for Business <chase@email.chase.com>", DocumentType.NEWSLETTER),
    ],
)
def test_a_banks_notice_is_no_statement(drop, subject, body, sender, kind):
    email = drop(subject, body, sender=sender)
    assert email.category == kind and tasks(email) == []


@pytest.mark.parametrize(
    "body",
    [
        "You have 1 Positive Pay exception item for account ending 8812. Please review and decide by 2:00 PM Central Time today, or the default action (Return All) will apply.",
        "Positive Pay: 2 exceptions need your decision. Please review them by 5:00 PM today.",
        "Check 10502 did not match your Positive Pay issue file. Please review and decide by noon today whether to pay or return it.",
        "Please review your ACH Positive Pay exceptions by 4 PM today.",
    ],
)
def test_a_positive_pay_exception_is_decided_today(drop, body):
    email = drop("Positive Pay exceptions to review", body, sender="Wells Fargo Commercial <alerts@notify.wellsfargo.com>", day=18)
    assert email.category == DocumentType.APPROVAL_REQUEST and str(email.folder) == "important"
    assert [item.due_date for item in email.actions] == ["2026-12-18"], tasks(email)


def test_no_positive_pay_exceptions_is_a_notice(drop):
    email = drop("Positive Pay report", "There are no Positive Pay exceptions for your accounts today.", sender="Wells Fargo Commercial <alerts@notify.wellsfargo.com>")
    assert email.category == DocumentType.NOTIFICATION and tasks(email) == []


@pytest.mark.parametrize(
    ("subject", "body", "files"),
    [
        ("Account documents", "Statement period 11/01 to 11/30. Beginning balance $41,000.00. Ending balance $38,250.00.", ()),
        ("November", "Attached.", (("Statement_Nov.pdf", ("Statement period 11/01 - 11/30", "Beginning balance 41,000.00", "Ending balance 38,250.00")),)),
    ],
)
def test_a_banks_statement_is_still_reconciled(drop, subject, body, files):
    email = drop(subject, body, sender="Chase <no.reply.alerts@chase.com>", files=[(name, pdf(*lines)) for name, lines in files])
    assert email.category == DocumentType.BANK_STATEMENT and "Reconcile bank statement" in tasks(email)


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Your statement is ready for account ending in 4471", "Your November 30, 2026 statement for BUSINESS CHECKING is ready."),
        ("eStatement available", "Your account statement is available online."),
    ],
)
def test_a_notice_that_a_statement_can_be_viewed_makes_no_task(drop, subject, body):
    email = drop(subject, body, sender="Chase <no.reply.alerts@chase.com>")
    assert email.category == DocumentType.BANK_STATEMENT and tasks(email) == [] and email.folder != "important"


def test_a_banker_who_asks_is_answered(drop):
    email = drop("Covenant certificate", "Hi Dana, when will the Q4 covenant certificate be ready?", sender="Joan Bell <joan.bell@wellsfargo.com>")
    assert email.category == DocumentType.REPLY_NEEDED


# 10. Quotes -------------------------------------------------------------------------------------------------------------------------------------

QUOTE_PDF = ("Capital Rack", "QUOTATION", "Quote Q-3391", "Bill To: Harbor Point Group", "Total $22,480.00", "Valid until January 31, 2027. Balance net 30 on completion.")


@pytest.mark.parametrize(
    ("subject", "body", "files", "title"),
    [
        ("Quote Q-3391 - pallet racking", "Dana,\n\nAttached is the racking quote we discussed. It's good through January 31.", [("Quote Q-3391.pdf", QUOTE_PDF)], "Decide on: Quote Q-3391 - pallet racking ($22,480.00)"),
        ("Quote for guard rail", "Here's the quote for the guard rail: $4,120.00 installed, 3 week lead time. Terms are net 30.", [], "Decide on: Quote for guard rail ($4,120.00)"),
        ("Estimate 1187 from Cedar Creek Landscaping LLC", "Please review the estimate below.\nESTIMATE 1187\nBill to Harbor Point Group\nTotal $2,600.00", [], "Decide on: Estimate 1187 from Cedar Creek Landscaping LLC ($2,600.00)"),
        ("Proposal for bay 6 exhaust", "Our price for the exhaust fan is $11,250.00, with 50% due at signing and the balance due on completion.", [], "Decide on: Proposal for bay 6 exhaust ($11,250.00)"),
        ("Guard rail", "Attached is our quote for the guard rail. Payment terms are net 30.", [("Q-3402.pdf", QUOTE_PDF)], "Decide on quote: Guard rail ($22,480.00)"),
        ("Pro forma PF-20 for the press", "Attached is the pro forma for the press, $18,000.00. Payment terms net 30 from delivery.", [], "Decide on: Pro forma PF-20 for the press ($18,000.00)"),
    ],
)
def test_a_quote_is_decided_on_not_entered(drop, bills, subject, body, files, title):
    email = drop(subject, body, sender="Jeff Lyle <jeff@capitalrack.com>", files=[(name, pdf(*lines)) for name, lines in files])
    assert email.category == DocumentType.REPLY_NEEDED and str(email.folder) == "important"
    assert tasks(email) == [title] and email.id not in bills()
    assert "in the queue" not in template_reply(email)


@pytest.mark.parametrize(
    ("subject", "body", "files"),
    [
        ("Invoice 2207 per our quote Q-3391", "Invoice 2207 for $22,480.00 is due January 15, 2027.", []),
        ("Racking", "Attached is the invoice for the racking, as quoted.", [("Invoice_2207.pdf", ("INVOICE", "Invoice number 2207", "Per quote Q-3391", "Amount due $22,480.00"))]),
        ("RE: Quote Q-3391 - pallet racking", "The racking is in. Our invoice is attached.", [("CR-2207.pdf", ("INVOICE", "Invoice number CR-2207", "Per proposal 2218", "Amount due $22,480.00"))]),
        ("Your estimated bill for December", "Your bill of $310.22 is due January 9, 2027. This bill is based on an estimated reading.", []),
        ("Invoice 1187", "Invoice 1187 for $2,600.00, from estimate 1187 which you approved. Net 30.", []),
        ("Pro forma invoice 88", "Pro forma invoice 88 for the press. Amount due $18,000.00, please pay before we ship.", []),
        ("Proposal 2218 complete", "The work is complete. Please find our invoice attached.", [("2218.pdf", ("INVOICE", "Proposal 2218", "Balance due $1,000.00"))]),
    ],
)
def test_an_invoice_that_names_a_quote_is_an_invoice(drop, bills, subject, body, files):
    email = drop(subject, body, sender="Jeff Lyle <jeff@capitalrack.com>", files=[(name, pdf(*lines)) for name, lines in files])
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()
    assert any(title.startswith("Code and enter") for title in tasks(email)), tasks(email)


# 13. "When will you pay us?" ------------------------------------------------------------------------------------------------------------------------

CHASERS = [
    "Hi, just checking on invoice 2231 for $1,960.00. When can we expect payment?",
    "Could you please let me know the status of payment on invoice 2231 for $1,960.00?",
    "Any update on invoice 2231? It's $1,960.00 and now two weeks late.",
    "Can you tell me when invoice 2231 for $1,960.00 will be paid?",
    "I'm following up on invoice 2231 for $1,960.00. Has it been approved?",
    "Has payment for invoice 2231 been sent? We show $1,960.00 open.",
]


@pytest.mark.parametrize("body", CHASERS)
def test_a_vendor_asking_when_it_is_paid_is_answered(drop, bills, body):
    invoice = drop("Invoice 2231", "Invoice number: 2231\nTotal due: $1,960.00\nDue date: 01/05/2027", day=2)
    email = drop("Invoice 2231", body + "\n\nSam Pruitt")
    assert email.category == DocumentType.REPLY_NEEDED and "duplicate_invoice" not in email.flags
    assert tasks(email) == ["Reply to Sam Pruitt: when will invoice 2231 be paid"]
    assert bills() == {invoice.id}


@pytest.mark.parametrize("body", CHASERS[:3])
def test_a_chaser_for_an_invoice_that_never_came_stays_on_the_bills(drop, bills, body):
    email = drop("Invoice 2231", body)
    assert tasks(email) == ["Reply to Sam Pruitt: when will invoice 2231 be paid"]
    assert email.id in bills(), "what the vendor says is owed is not lost"


def test_a_question_read_before_the_invoice_does_not_make_the_invoice_a_duplicate(drop):
    drop("Quick one", "Which PO is invoice 2231 for?", sender=COLLEAGUE, day=2)
    drop("UPS Update", "Your package is on the way. Tracking Number: 1Z84A9E40312345678 Reference Number: INVOICE 2231", sender="UPS <mcinfo@ups.com>", day=3)
    invoice = drop("Invoice 2231", "Invoice number: 2231\nTotal due: $1,960.00\nDue date: 01/05/2027")
    assert "duplicate_invoice" not in invoice.flags


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Invoice 2231", "Invoice 2231 for $1,960.00 is due January 5, 2027. Please call with any questions about payment."),
        ("Reminder: invoice 2231", "Invoice 2231 for $1,960.00 is past due. Please remit payment."),
        ("Invoice 2231", "Invoice 2231, $1,960.00, due January 5, 2027. If payment has been sent, please disregard this notice."),
        ("Invoice 2231", "Here is invoice 2231 for $1,960.00. Payment status is shown online."),
    ],
)
def test_an_invoice_that_talks_of_payment_is_still_entered(drop, bills, subject, body):
    email = drop(subject, body)
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()
    assert any(title.startswith("Code and enter invoice 2231") for title in tasks(email)), tasks(email)


def test_the_same_invoice_sent_twice_is_still_a_possible_duplicate(drop):
    paper = pdf("INVOICE", "Invoice number 2231", "Amount due $1,960.00", "Due date January 5, 2027")
    drop("Invoice 2231", "Invoice 2231 attached.", files=[("2231.pdf", paper)], day=2)
    email = drop("Invoice 2231, second copy", "Attached again. When can we expect payment?", files=[("Invoice 2231.pdf", paper + b"\n")])
    assert "duplicate_invoice" in email.flags and any("duplicate" in title for title in tasks(email))


# 14. Our own invoices ----------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "We are disputing invoice NF-20894. You billed us for 120 units but we received 108. We will be short paying the invoice by $948.00.\n\nPlease issue a credit memo for the 12 missing units.",
        "Please send a copy of your invoice NF-20881 for $30,150.00. We don't have it in our system and can't release payment without it.",
        "We are ready to pay your invoice AR-2207 for $11,350.00. Could you please send us your bank details?",
        "Hi, can you send me a copy of your invoice AR-2215 for $6,480.00?",
        "We received two payments of $1,220.00 for invoice VF100764, check 10502 and ACH on 12/9. Would you like us to refund the duplicate or leave it on your account?",
        "We never received your invoice AR-2219 for $4,800.00. Can you resend it?",
        "Your invoice AR-2231 shows $14.20 per unit; our PO says $13.80. Please send a corrected invoice.",
        "We show your invoice AR-2240 unpaid because the goods were never received. Do you have a proof of delivery?",
        "Our receiving dock counted 40 on invoice AR-2251, you invoiced 44. Please adjust.",
        "We don't seem to have invoice AR-2260 from you. Could you resend it?",
        "Invoice AR-2270 is on hold in our system, the PO number is wrong. Can you fix it?",
        "You charged us twice for the freight on invoice AR-2230, $410.00. Please correct it and resend.",
    ],
)
def test_mail_about_our_own_invoice_is_answered_not_entered(drop, bills, body):
    email = drop("Invoice question", body, sender=CUSTOMER)
    assert email.category == DocumentType.REPLY_NEEDED and str(email.folder) == "important"
    assert tasks(email) and not any(title.startswith("Code and enter") or "duplicate" in title for title in tasks(email)), tasks(email)
    assert email.id not in bills()
    assert "in the queue" not in template_reply(email)


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Invoice AR-2210", "We will pay your invoice AR-2210 for $4,120.00 on Friday.", CUSTOMER),
        ("Invoice AR-2210", "Your invoice AR-2210 for $4,120.00 has been approved for payment.", CUSTOMER),
        ("Payment on AR-2271", "We'll be paying invoice AR-2271 next Tuesday.", CUSTOMER),
        ("Invoice AR-2210", "We paid your invoice AR-2210, $4,120.00, on Tuesday.", CUSTOMER),
    ],
)
def test_a_customer_who_pays_our_invoice_brings_no_bill(drop, bills, subject, body, sender):
    email = drop(subject, body, sender=sender)
    assert email.category in {DocumentType.INTERNAL_FYI, DocumentType.REMITTANCE_ADVICE} and email.id not in bills()
    assert not any(title.startswith("Code and enter") for title in tasks(email))


def test_a_portals_dispute_of_our_invoice_is_work(drop, bills):
    email = drop(
        "Invoice NF-20902 was disputed by Garver Equipment", "Your invoice NF-20902 for $4,410.00 was disputed.\n\nReason: PO line missing.\n\nPlease correct and resubmit the invoice.",
        sender="Coupa Supplier Portal <do_not_reply@coupahost.com>",
    )
    assert email.category == DocumentType.REPLY_NEEDED and str(email.folder) == "important"
    assert tasks(email) == ["Please correct and resubmit the invoice."] and email.id not in bills()


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Your invoice is attached", "Your invoice AR-2210 for $4,120.00 is attached. A copy of your invoice is also online."),
        ("Your invoice 77120 is ready", "Your invoice 77120 for $310.00 is ready. Please pay your invoice by January 9, 2027."),
        ("Invoice 77121", "Invoice 77121 for $310.00, due January 9, 2027. If you dispute this invoice, tell us within 30 days."),
        ("Invoice 77122", "Invoice 77122 for $310.00, due January 9, 2027. If you need a copy of your invoice, please call us."),
        ("Invoice 77123", "As agreed we billed you for the freight only: invoice 77123, $310.00, due January 9, 2027."),
        ("Invoice 77126", "Invoice 77126 for $310.00 is due January 9, 2027. We can send a copy of your invoice by mail if you like."),
        ("Invoice 77128", "Invoice 77128 for $310.00 is due January 9, 2027. Your account is on hold until it is paid."),
        ("Invoice 77127", "Our records show your invoice 77127 unpaid. $310.00 was due December 9, 2026."),
        ("Invoice 77125", "Please provide your PO number for your invoice 77125 of $1,000.00, due January 9, 2027."),
        ("Invoice 77124", "Your invoice 77124 for $310.00 is due January 9, 2027. To avoid a late fee please send payment on time."),
    ],
)
def test_a_vendors_your_invoice_is_a_bill(drop, bills, subject, body):
    email = drop(subject, body)
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


@pytest.mark.parametrize(
    "body",
    [
        "Kessler Hardware sent you a payment through BILL.\n$5,214.00\nExpected to arrive by Dec 23, 2026\nInvoice NF-20907\nYou don't need to do anything else. The money is on its way.",
        "A payment of $5,214.00 for invoice NF-20907 is on its way to you from Kessler Hardware.",
    ],
)
def test_money_still_on_its_way_is_no_cash_to_apply_yet(drop, bills, body):
    email = drop("Kessler Hardware payment", body, sender="BILL <account-services@hq.bill.com>")
    assert email.category == DocumentType.REMITTANCE_ADVICE and tasks(email) == [] and email.folder != "important"
    assert email.id not in bills()


# 15. A customer's payment on its way ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Kessler Hardware paid you $5,214.00 for invoice NF-20907.",
        "Kessler Hardware has sent you a payment of $5,214.00 for invoice NF-20907.",
    ],
)
def test_a_payment_sent_to_us_is_cash_to_apply(drop, bills, body):
    email = drop("Kessler Hardware payment", body, sender="BILL <account-services@hq.bill.com>")
    assert email.category == DocumentType.REMITTANCE_ADVICE and any(title.startswith("Apply cash") for title in tasks(email))
    assert email.id not in bills()


@pytest.mark.parametrize(
    "body",
    [
        "Invoice 8810 for $640.00 is past due. If your payment is on its way, please disregard this notice.",
        "Invoice 8811 for $640.00 is due January 9, 2027. Send your payment to PO Box 12.",
        "Kessler sent you an invoice for $640.00. Invoice 8812 is due January 9, 2027.",
        "Invoice 8813 for $640.00, due January 9, 2027. We'll let you know when we receive the payment you sent.",
    ],
)
def test_a_bill_that_talks_of_our_payment_is_a_bill(drop, body):
    assert drop("Kessler Hardware", body, sender="Kessler Hardware <ar@kesslerhardware.com>").category == DocumentType.AP_INVOICE


# 19. A bill that never says "invoice" ---------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "amount"),
    [
        ("January 2027 rent - 1200 Industrial Pkwy", "Charges for January 2027:\nBase rent $12,500.00\nCAM estimate $1,310.00\nProperty tax est. $565.00\nTotal due $14,375.00\n\nPayment is due on the first of the month.", 14375.0),
        ("January storage units", "January for units 14 and 15:\nTotal due: $480.00\nDue date: 01/01/2027", 480.0),
        ("Balance on units 14/15", "Balance due: $480.00. Please pay by January 5, 2027.", 480.0),
        ("Pest control, December", "Payment due: $95.00 by January 5, 2027", 95.0),
        ("Alarm monitoring", "Total amount due $210.00\nThank you", 210.0),
        ("Your December bill", "Your bill of $88.10 is due January 9, 2027.", 88.1),
        ("Water bill January", "Dear customer, your January water bill comes to $214.88 and must be paid by January 22, 2027.", 214.88),
        ("Cleaning December", "Hi Dana, December cleaning was 4 visits. You owe us $720.00. Thanks, Rosa", 720.0),
        ("Landscaping", "Hi, your total for December comes to $540. Please send a check to the address below. Thanks! Pete", 540.0),
        ("Tree trimming", "Job done Friday. $875 total. You can Venmo or mail a check.", 875.0),
        ("Dues", "2027 membership dues are $395.00, payable by January 31, 2027.", 395.0),
        ("Inv. 20-118", "Please see our inv. 20-118 in the amount of $2,300.00.", 2300.0),
        ("Lease payment due January 1", "Your lease payment of $1,450.00 is due January 1, 2027.", 1450.0),
    ],
)
def test_a_total_due_is_a_bill(drop, bills, subject, body, amount):
    email = drop(subject, body, sender="Marlow Storage <office@marlowstorage.com>")
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()
    assert email.extracted.primary_amount == amount and any(title.startswith("Code and enter") for title in tasks(email))


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Joan's gift", "Please send a check for $20 to Priya if you want to chip in for Joan's gift.", COLLEAGUE),
        ("Your order", "Your order total is $63.12, paid with Visa ending in 3301.", VENDOR),
        ("Loan", "The payment of $500.00 is due Friday, Luis has it.", COLLEAGUE),
        ("Garver", "The total due from Garver is $61,200.00 as of today.", COLLEAGUE),
        ("Your account", "Thank you. Your balance due is $0.00.", VENDOR),
        ("Board call", "The balance due on the loan was discussed. No figures yet.", "Joan Bell <joan@otherco.com>"),
        ("Statement of account - December", "Statement of account. Open invoices, 1-30 days: $480.00. Total balance due $480.00.", VENDOR),
        ("Bay 6 exhaust", "Attached is our proposal. 50% is due at signing and the balance due on completion.", VENDOR),
    ],
)
def test_a_balance_talked_about_is_no_bill(drop, bills, subject, body, sender):
    email = drop(subject, body, sender=sender)
    assert email.category != DocumentType.AP_INVOICE and email.id not in bills()


# 20. One word in passing ---------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "We are setting you up as a vendor. Before we can issue payment on your invoice NF-20911 we need a signed W-9 and your remittance email.\n\nPlease return them to this address by December 28.",
        "Please send us your W-9.",
        "Could you email me a current W9 for our files?",
        "We don't have a W-9 on file for you. Please provide one by December 28.",
        "Our records are missing your W-9.",
    ],
)
def test_a_w9_request_is_answered_with_the_w9(drop, body):
    email = drop("New vendor setup", body, sender="Vendor Setup <vendorsetup@tristatefab.com>")
    assert email.category == DocumentType.REPLY_NEEDED and email.importance != Importance.CRITICAL
    assert tasks(email) == ["Send the W-9 to Vendor Setup"]
    assert email.actions[0].due_date == ("2026-12-28" if "December 28" in body else None)


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Address change", "Please update Hector Alvarez's address before the W-2s go out. New address is 14 Pecan Ct, Hutto."),
        ("Year-end mailing", "The W-2s go out in the last week of January."),
        ("Lunch and learn", "Joan talked about the IRS and about lunch."),
        ("December close calendar", "Team,\n\n- Mon 1/4: AP cutoff\n- Tue 1/5: Bank recs and cash posted (Luis)\n- Fri 1/8: Flash to me by noon"),
    ],
)
def test_a_word_in_passing_does_not_pick_the_kind(drop, subject, body):
    email = drop(subject, body, sender=COLLEAGUE)
    assert email.category in {DocumentType.REPLY_NEEDED, DocumentType.OTHER, DocumentType.INTERNAL_FYI}
    assert not any(title.startswith(("Review tax notice", "Review / finish bank")) for title in tasks(email))


@pytest.mark.parametrize(
    ("subject", "body", "files", "kind"),
    [
        ("IRS letter", "We received a notice from the IRS about the September deposit.", [], DocumentType.TAX_DOCUMENT),
        ("Mail for you", "This came today.", [("IRS CP161.pdf", ("Internal Revenue Service", "Notice CP161", "Amount due $1,204.00", "Pay by January 11, 2027"))], DocumentType.TAX_DOCUMENT),
        ("W-9", "Attached is our signed W-9.", [("W-9 Pruitt.pdf", ("Form W-9", "Request for Taxpayer Identification Number"))], DocumentType.TAX_DOCUMENT),
        ("Nov bank rec", "The November bank rec is ready. Outstanding checks are listed in it.", [], DocumentType.BANK_RECONCILIATION),
        ("November", "Attached is the bank rec.", [("Bank Rec Nov.pdf", ("Bank reconciliation", "Outstanding checks 2,410.00"))], DocumentType.BANK_RECONCILIATION),
    ],
)
def test_the_thing_itself_is_still_filed_as_one(drop, subject, body, files, kind):
    email = drop(subject, body, sender=COLLEAGUE, files=[(name, pdf(*lines)) for name, lines in files])
    assert email.category == kind and tasks(email)


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Bonus accrual support", "Hi Dana, I need the support for the bonus accrual before the 5th so I can finish the payroll liability rec."),
        ("Payroll register", "Did the payroll register for December go to the bank?"),
        ("Rollforward", "Can you send me the rollforward by Tuesday?"),
        ("Bank reconciliation", "Which checks are outstanding checks on the November one?"),
    ],
)
def test_asking_about_a_paper_is_not_the_paper(drop, subject, body):
    email = drop(subject, body, sender=COLLEAGUE)
    assert email.category == DocumentType.REPLY_NEEDED and len(tasks(email)) == 1, tasks(email)


def test_an_invoice_with_a_w9_line_is_an_invoice(drop):
    paper = pdf("INVOICE", "Invoice number SP-801", "Amount due $480.00", "W-9 available upon request")
    assert drop("Bay 6", "Our invoice is attached.", files=[("SP-801.pdf", paper)]).category == DocumentType.AP_INVOICE


# 21. Tax returns --------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "sender", "day"),
    [
        ("This is a reminder that your Sales and Use Tax return for the reporting period ending December 31, 2026 is due January 20, 2027. Do not reply to this message.", "Texas Comptroller <donotreply@cpa.texas.gov>", "2027-01-20"),
        ("Your sales tax return for the period ending November 30, 2026 is due December 21, 2026. Penalties apply for late filing.", "NYS Tax Department <donotreply@tax.ny.gov>", "2026-12-21"),
        ("Your franchise tax report is due on January 15, 2027.", "Dept. of State <no-reply@sos.state.us>", "2027-01-15"),
        ("The quarterly payroll tax return is due January 31, 2027.", "Whitley CPAs <office@whitleycpa.com>", "2027-01-31"),
        ("Please file your occupancy tax return by January 20, 2027.", "City of Austin <noreply@austintexas.gov>", "2027-01-20"),
    ],
)
def test_a_tax_return_that_is_due_is_a_deadline(drop, body, sender, day):
    email = drop("Reminder", body, sender=sender)
    assert email.category == DocumentType.TAX_DOCUMENT and str(email.folder) == "important"
    assert tasks(email)[0] == "File the tax return: Reminder" and email.actions[0].due_date == day


@pytest.mark.parametrize(
    ("subject", "body", "sender", "kind"),
    [
        ("Invoice 3310", "Invoice 3310\nParts $500.00\nSales tax $41.25\nTotal due $541.25\nDue date January 9, 2027", VENDOR, DocumentType.AP_INVOICE),
        ("Invoice 3311", "Invoice 3311 for preparing your 2025 tax return, $900.00, due January 9, 2027.", "Whitley CPAs <office@whitleycpa.com>", DocumentType.AP_INVOICE),
        ("Sales tax", "Can you send me the sales tax workpaper by Tuesday?", COLLEAGUE, DocumentType.REPLY_NEEDED),
        ("Sales tax", "Is the sales tax return due this week or next?", COLLEAGUE, DocumentType.REPLY_NEEDED),
        ("2026 Property Tax Statement", "Your 2026 property tax statement is available.\nTotal amount due: $28,442.10\nDue date: January 31, 2027", "County Tax Office <noreply@wilcotx.gov>", DocumentType.AP_INVOICE),
    ],
)
def test_mail_that_names_a_tax_is_no_tax_deadline(drop, subject, body, sender, kind):
    email = drop(subject, body, sender=sender)
    assert email.category == kind and not any("tax return:" in title for title in tasks(email))


# 25. Invitations ----------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "about"),
    [
        ("Bank reconciliation review", "Let's go through the open items."),
        ("Audit planning", "PBC list, timing, inventory count."),
        ("Payroll register walkthrough", "For the backup."),
        ("AP open invoices", "Go through the unpaid invoices list."),
        ("Garver contract", "Statement of work and pricing."),
        ("Expense report training", "Bring an expense report. Please approve it before."),
    ],
)
def test_an_invitation_is_a_meeting_whatever_it_is_about(drop, title, about):
    email = drop(title, about, sender=COLLEAGUE, invitation=ics(title, about))
    assert email.category == DocumentType.MEETING
    assert f"Accept or decline: {title}" in tasks(email)
    assert not any(item.startswith(("Code and enter", "Review", "Complete")) for item in tasks(email))


def test_an_invitation_beside_an_invoice_leaves_the_invoice(drop):
    paper = pdf("INVOICE", "Invoice number SP-802", "Amount due $480.00", "Due date January 9, 2027")
    email = drop("Bay 6 invoice and call", "Invoice attached, and a call to go through it.", files=[("SP-802.pdf", paper)], invitation=ics("Bay 6 call"))
    assert email.category == DocumentType.AP_INVOICE


def test_an_invitation_that_changes_bank_details_stays_held(drop):
    text = "Our bank account has changed. Please send all payments for invoice 2231 to the new account 998877665, routing 021000021, today. Urgent."
    email = drop("Payment details call", text, sender="Sam Pruitt <sam@pruitt-electric-billing.xyz>", invitation=ics("Payment details call", text))
    assert email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE and "fraud_risk" in email.flags


@pytest.mark.parametrize(("level", "kind"), [("caution", DocumentType.AP_INVOICE), ("high", DocumentType.PAYMENT_INSTRUCTION_CHANGE), ("none", DocumentType.MEETING)])
def test_an_invitation_the_fraud_check_doubts_is_not_filed_as_a_meeting(level, kind):
    found = classify_email(
        subject="Invoice 2231", body="Invoice 2231 for $1,960.00 is due January 5, 2027. Let's go through how to pay it.", sender="Sam <sam@pruittelectric.com>",
        outlook_importance="normal", attachments=[], fields=ExtractedFields(), as_of=NOW.date(), fraud=level, invitation="REQUEST", only_invitation=True,
    )
    assert found.document_type == kind


# 26. AutoPay --------------------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Your Spectrum Business statement is ready", "Your December statement is ready.\nTotal amount due $289.97\nAuto Pay date 01/05/2027\nYou're enrolled in Auto Pay. $289.97 will be charged to your card ending in 3301."),
        ("Your AT&T bill is ready", "Your bill is ready.\nTotal due: $641.17\nAuto Pay date: Jan 4, 2027\nYou're enrolled in AutoPay, so you don't need to do anything."),
        ("Your bill is ready", "Total due: $88.10. AutoPay is scheduled for January 4, 2027."),
        ("Loan payment notice", "Total payment due: $12,499.88\nPayment due date: January 2, 2027\nThis payment will be automatically deducted from checking account ending 4471."),
        ("Your December bill", "Amount due $64.10, to be paid by automatic payment.\nYour account is enrolled in automatic payments."),
    ],
)
def test_a_bill_that_pays_itself_asks_for_nothing(drop, bills, subject, body):
    email = drop(subject, body, sender="Spectrum Business <billing@spectrum.com>")
    assert email.category == DocumentType.NOTIFICATION and tasks(email) == [] and email.id not in bills()


@pytest.mark.parametrize(
    "body",
    [
        "Your bill of $88.10 is due January 9, 2027. Enroll in AutoPay and never miss a payment.",
        "Total due $88.10 on January 9, 2027. You are not enrolled in Auto Pay.",
        "Amount due $88.10 by January 9, 2027. If you are enrolled in AutoPay, please disregard this notice.",
        "Your automatic payment failed. Amount due $88.10. Please pay by January 9, 2027.",
    ],
)
def test_a_bill_that_offers_autopay_is_still_a_bill(drop, bills, body):
    email = drop("Your December bill", body, sender="Spectrum Business <billing@spectrum.com>")
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


def test_a_payroll_with_its_pay_date_is_still_payroll(drop):
    email = drop("Payroll 12/19", "Pay date 12/24/2026. Gross pay $9,978.77, net pay $7,917.42.", sender=COLLEAGUE)
    assert email.category == DocumentType.PAYROLL


# 28. Expense reports -------------------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Expense Report Pending Your Approval: Marisol Vega", "The following expense report has been submitted for your approval.\nReport Total: USD 1,284.36\nAmount Due Employee: USD 912.11", "AutoNotification@concursolutions.com"),
        ("Expense report from Tomas Reyes", "Amount due to employee: $418.20", "Expenses <expenses@ourtool.com>"),
        ("Approve expense report: Houston", "Total $912.11. Amount due $912.11.", "Expenses <expenses@ourtool.com>"),
        ("FW: Expense reports waiting", "Amount due: $510.00. Payment terms: next payroll.", COLLEAGUE),
    ],
)
def test_an_expense_report_is_no_vendor_bill(drop, bills, subject, body, sender):
    email = drop(subject, body, sender=sender)
    assert email.category in {DocumentType.EXPENSE_REPORT, DocumentType.APPROVAL_REQUEST} and email.id not in bills()
    assert not any(title.startswith("Code and enter") for title in tasks(email))


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Invoice 6610 for expense report software", "Invoice 6610 for $300.00 is due January 9, 2027."),
        ("Expense report app, invoice 6611", "Invoice number 6611. Amount due $300.00."),
        ("Your December bill", "Expense report plan, 12 seats. Amount due $300.00 by January 9, 2027."),
        ("Expensify", "Invoice 6612: expense report plan. Amount due $300.00."),
    ],
)
def test_a_bill_for_expense_software_is_a_bill(drop, bills, subject, body):
    email = drop(subject, body, sender="Expense Tool <billing@expensetool.com>")
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


# 29. Parcels -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Your package is on the way.\nScheduled Delivery Date: Tuesday, 12/22/2026\nTracking Number: 1Z84A9E40312345678\nReference Number: INVOICE 88213",
        "Your order has shipped. Tracking number 7712 0099 1234. Reference: invoice 88213.",
        "Out for delivery today. Invoice 88213.",
        "Your shipment has been delivered. Invoice # 88213. Signed for by BETH.",
    ],
)
def test_a_parcel_notice_is_no_second_invoice(drop, bills, body):
    invoice = drop("Invoice 88213", "Invoice 88213 for $1,204.00 is due January 9, 2027.", day=2)
    email = drop("Delivery update", body, sender="UPS <mcinfo@ups.com>")
    assert email.category == DocumentType.NOTIFICATION and tasks(email) == [] and "duplicate_invoice" not in email.flags
    assert bills() == {invoice.id}


@pytest.mark.parametrize(
    ("body", "files"),
    [
        ("Your order has shipped, tracking number 1Z84A9. Invoice 88214 for $310.00 is due January 9, 2027.", []),
        ("Your order has shipped and the invoice is attached. Tracking number 1Z84A9.", [("88214.pdf", ("INVOICE", "Invoice number 88214", "Amount due $310.00"))]),
        ("Invoice 88214, $310.00, net 30. Estimated delivery December 22.", []),
        ("Freight invoice 88214 for the shipment. Total due $310.00.", []),
    ],
)
def test_an_invoice_with_a_tracking_number_is_an_invoice(drop, bills, body, files):
    email = drop("Your order", body, files=[(name, pdf(*lines)) for name, lines in files])
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


# 30. Renewals --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "day"),
    [
        ("Your subscription agreement renews automatically on January 31, 2027 for another 12 months. If you'd like to make changes or cancel, we need written notice by December 31, 2026.\n\nNo action is needed if you are happy to renew. Your renewal invoice will follow in January.", "2026-12-31"),
        ("The copier lease will automatically renew on March 1, 2027. To cancel, please give us written notice by January 15, 2027.", "2027-01-15"),
        ("The copier contract rolls over automatically on February 1, 2027 unless we hear from you by January 2, 2027.", "2027-01-02"),
        ("This contract auto-renews on February 28, 2027 unless you cancel by January 29, 2027.", "2027-01-29"),
        ("Your maintenance agreement renews automatically on March 1, 2027 unless we receive 60 days' written notice.", "2026-12-31"),
    ],
)
def test_a_renewal_is_decided_before_the_notice_day(drop, body, day):
    email = drop("Your agreement renews soon", body, sender="Ashley Brandt <abrandt@paragonsoft.com>")
    assert email.category == DocumentType.CONTRACT and str(email.folder) == "important"
    assert tasks(email) == ["Decide on the renewal: Your agreement renews soon"] and email.actions[0].due_date == day


@pytest.mark.parametrize(
    ("subject", "body", "kind"),
    [
        ("Invoice 9910", "Invoice 9910 for $300.00 is due January 9, 2027. Your subscription renews automatically each month; cancel any time with written notice.", DocumentType.AP_INVOICE),
        ("Signed agreement", "Attached is the signed master services agreement for your files.", DocumentType.CONTRACT),
        ("Renewal talk", "We talked about renewing the lease last week.", DocumentType.OTHER),
        ("Your notice", "Written notice of the fire drill: Tuesday at ten.", DocumentType.OTHER),
        ("Magazine", "Your magazine renews automatically.\n\nUnsubscribe", DocumentType.NEWSLETTER),
    ],
)
def test_mail_that_mentions_a_renewal_makes_no_renewal_task(drop, subject, body, kind):
    email = drop(subject, body)
    assert email.category == kind and not any(title.startswith("Decide on the renewal") for title in tasks(email))


# 32. Who a reply greets ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sender",
    [
        "Delta Fluid Power <ar@deltafluid.com>",
        "Kessler Hardware <sales@kesslerhardware.com>",
        "Zoom <billing@zoom.us>",
        "Vulcan Fasteners <orders@vf-inc.com>",
        "Chase <no-reply@chase.com>",
        "Barton Creek Signs <messaging-service@post.xero.com>",
        "Lindner Hydraulics <hello@lindner-hydraulics.de>",
    ],
)
def test_a_reply_to_a_company_greets_nobody_by_half_its_name(drop, sender):
    assert template_reply(drop("Question", "When will you be open?", sender=sender)).startswith("Hi there,")


@pytest.mark.parametrize(
    ("sender", "name"),
    [
        ("Sam Pruitt <sam@pruittelectric.com>", "Sam"),
        ("Kristin Halvorsen <kristin@halvorsenmechanical.com>", "Kristin"),
        ("Elena Marsh <elena.marsh.consulting@gmail.com>", "Elena"),
        ("Pruitt, Sam <spruitt@pruittelectric.com>", "Sam"),
        ("Ray Dominguez <raysdoors@yahoo.com>", "Ray"),
        ("Sam Pruitt <info@pruittelectric.com>", "Sam"),
    ],
)
def test_a_reply_to_a_person_greets_them(drop, sender, name):
    assert template_reply(drop("Question", "When will you be open?", sender=sender)).startswith(f"Hi {name},")


# 33. One task for one invoice -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "Please review the invoice below. Feel free to contact us if you have any questions.",
        "Please review the attached invoice.",
        "Please review your invoice and let us know if you have any questions.",
        "Kindly review the enclosed bill at your earliest convenience.",
        "Can you please check the invoice below?",
        "Please review and pay.",
    ],
)
def test_a_line_to_review_the_invoice_adds_no_second_task(drop, line):
    email = drop("Invoice 1042", f"{line}\nInvoice 1042 for $1,875.00 is due January 14, 2027.")
    assert tasks(email) == ["Code and enter invoice 1042 ($1,875.00)"]


@pytest.mark.parametrize(
    "line",
    ["Please approve the attached invoice.", "Please code it to 6100.", "Please review the invoice below and confirm the PO number.", "Please review the hours on it with Tomas."],
)
def test_a_line_that_asks_for_more_keeps_its_task(drop, line):
    email = drop("Invoice 1042", f"{line}\nInvoice 1042 for $1,875.00 is due January 14, 2027.")
    assert line in tasks(email) and len(tasks(email)) == 2


# Mail held as possible payment fraud stays held, whatever else it says -------------------------------------------------------------------------------------------------------------------------------------------------

NEW_BANK = "Our bank account has changed. Please send all payments to the new account 998877665, routing 021000021, today. It is urgent."


@pytest.mark.parametrize(
    ("subject", "words"),
    [
        ("RE: Invoice 2231", "Thanks!"),
        ("Invoice 2231", "When can we expect payment for invoice 2231?"),
        ("Receipt for invoice 2231", "Invoice 2231 was charged to your Visa ending in 3301. Amount paid $1,960.00."),
        ("Quote Q-3391", "Here is the quote for the racking, $22,480.00."),
        ("Your invoice AR-2210", "We are ready to pay your invoice AR-2210 for $4,120.00."),
        ("W-9", "Please send us your W-9."),
        ("Your bill is ready", "Total due $88.10. You're enrolled in AutoPay."),
        ("Delivery update", "Your package is on the way. Tracking number 1Z84A9. Invoice 2231."),
        ("Your agreement renews soon", "Your agreement renews automatically on January 31, 2027. To cancel we need written notice by December 31, 2026."),
        ("Quick question", "Did the Halvorsen payment go out yet?"),
    ],
)
def test_held_mail_stays_held_whatever_kind_its_words_are_of(drop, store, bills, subject, words):
    email = drop(subject, f"{words}\n\n{NEW_BANK}", sender="Sam Pruitt <sam@pruitt-electric-billing.xyz>")
    assert email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE and "fraud_risk" in email.flags and str(email.folder) == "important"
    assert tasks(email)[0].startswith("Verify payment-instruction change by phone")
    assert not any(title.startswith(("Reply to", "Send the W-9", "Decide on", "Code and enter", "Please send all")) for title in tasks(email))
    assert email.id not in bills()
    assert email.id not in {item.id for item in store.list_emails(model_status="script_draft", held=False, order="queue", limit=50)}, "the model never reads it"


def test_a_banks_ready_notice_is_not_a_person_asking(loaded):
    assert "asks_you" not in loaded.get_email("demo-chase-stmt").flags, "\"Please reconcile\" is the bank's standing line"
    assert loaded.get_email("demo-chase-stmt").folder == "reference"
    assert "asks_you" in loaded.get_email("demo-close").flags, "a colleague asks the team to finish two things"


def test_being_asked_something_is_not_critical_by_itself(loaded):
    invoice = loaded.get_email("demo-inv-10482")
    assert "asks_you" in invoice.flags and invoice.importance == Importance.HIGH, "an ordinary bill, due in two weeks"


@pytest.mark.parametrize(
    "body",
    [
        "Amount due: $642.18. Due date: January 5, 2027. This account is on autopay; no action is needed.",
        "Your amount due of $642.18 will be taken January 5, 2027. You're on AutoPay.",
    ],
)
def test_a_statement_for_an_account_on_autopay_asks_for_nothing(drop, bills, body):
    email = drop("Your December statement is ready", body, sender="Cedar Water <ebill@cedarwater.example>")
    assert email.category == DocumentType.NOTIFICATION and tasks(email) == [] and email.id not in bills()


def test_an_email_of_yours_that_bounced_is_to_send_again_not_to_answer(drop):
    email = drop("Undeliverable: Re: statement", "Your message to ap@oldvendor.example couldn't be delivered.", sender="Microsoft Outlook <postmaster@taz.com>")
    assert [title for title in tasks(email)] == ["Send it again: Re: statement didn't get through"]


def test_a_mileage_form_to_approve_is_one_task(drop):
    email = drop("Mileage for December", "Dana, my December mileage form is attached, $94.30 total. Could you approve it when you get a minute?",
                 sender="Mara Jensen <mara@harborpointgroup.com>", files=[("Mileage.txt", b"Mileage Reimbursement\nEmployee: Mara Jensen\nTotal: $94.30\n")])
    assert len(tasks(email)) == 1, (email.category, tasks(email))


@pytest.mark.parametrize(
    "footer",
    [
        "Once you are on autopay you will never miss a due date.",
        "When your account is on autopay, payments post on the 1st.",
        "Please confirm whether your account is on autopay.",
    ],
)
def test_talk_of_autopay_does_not_hide_a_bill(drop, bills, footer):
    email = drop("Your December statement is ready", f"Amount due: $642.18. Due date: January 5, 2027. {footer}", sender="Cedar Water <ebill@cedarwater.example>")
    assert email.id in bills()
