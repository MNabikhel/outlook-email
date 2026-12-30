"""Who owes whom, whether it is paid, taken back or done, and which day belongs to what has to be done. Every rule comes with
other ways of saying it, and with real bills and real requests that must stay what they are."""

from __future__ import annotations

import pytest

from controller_inbox import mail_words, who_owes
from controller_inbox.models import DocumentType
from helpers import in_time
from test_mail_kinds import COLLEAGUE, CUSTOMER, QUOTED, VENDOR, bills, drop, due, pdf, tasks  # noqa: F401

NO_REPLY = "Notices <no-reply@service.example.com>"
LANDLORD = "Ruth Hale <ruth@halepropertyco.com>"


def chased(text: str, subject: str = "Invoice HP-3310") -> str:
    return QUOTED.format(to="Accounts payable", subject=subject, text=text)


# Money that comes in ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        (CUSTOMER, "Payment Advice 55021", "A payment has been issued to: HARBOR POINT GROUP\nPayment number: 55021\nMethod: ACH\nSettlement date: 12/21/2026\nAmount: USD 9,120.00\n\nInvoice   Net\nHP-3310   9,120.00"),
        ("Westover Schools <ap@westoverschools.org>", "EFT notice", "An electronic payment has been released to Harbor Point Group.\nValue date 12/22/2026\nTotal 4,400.00\nInvoice HP-3321 4,400.00"),
        (CUSTOMER, "RE: Past due invoice HP-3310", "Hi Dana,\n\nCheck 7731 was mailed on Monday for the full $2,960.00. It should reach you this week.\n\nOwen" + chased("HP-3310 for $2,960.00 is 35 days past due.")),
        (CUSTOMER, "RE: Invoice HP-3310 overdue", "The ACH for $1,204.50 went out this morning, you should see it tomorrow. Apologies for the wait." + chased("Invoice HP-3310 is overdue.")),
        (CUSTOMER, "RE: HP-3310", "Paid today by bank transfer, 2,140.00, it should be with you tomorrow. Lovely event, please pass that on to the crew." + chased("Could you let me know when HP-3310 will be paid?")),
    ],
)
def test_a_customers_payment_is_no_bill(drop, bills, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert email.id not in bills() and tasks(email) == [] and email.folder != "important", (email.category, email.flags)


@pytest.mark.parametrize("day", ["Settlement date: 12/15/2026", "Payment date: 12/21/2026"])
def test_a_payment_that_is_there_is_applied(drop, bills, day):  # noqa: F811
    email = drop("Payment Advice 55021", f"A payment has been issued to: HARBOR POINT GROUP\n{day}\nAmount: USD 9,120.00\nInvoice HP-3310 9,120.00", sender=CUSTOMER)
    assert email.category == DocumentType.REMITTANCE_ADVICE and email.id not in bills()
    assert len(tasks(email)) == 1 and tasks(email)[0].startswith("Apply cash from")


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Past due invoice 7719", "You told us a check was mailed on December 1, but we have not received it. Invoice 7719 for $386.00 is 24 days past due. Please remit."),
        ("Invoice 7720", "Invoice 7720 for $386.00 is due December 28. If payment has been sent, please disregard this notice."),
        ("Invoice 7721 overdue", "No payment has been made to us for invoice 7721, $950.00, now overdue. Please send a check."),
        ("Invoice 7722", "A partial payment has been made on invoice 7722. Remaining balance due: $410.00 by December 30."),
        ("RE: Invoice 7723", "Your check 118 was sent to our old office and came back. Invoice 7723 for $700.00 is still unpaid, please pay by December 29."),
        ("Invoice 7724", "Invoice 7724\nAmount due: $1,310.00\nDue date: 01/05/2027\nPlease send your payment advice to ar@pruittelectric.com."),
    ],
)
def test_a_vendor_who_waits_for_money_still_brings_a_bill(drop, bills, subject, body):  # noqa: F811
    email = drop(subject, body)
    assert email.category == DocumentType.AP_INVOICE and email.id in bills() and tasks(email)


# Paid already -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Rental Invoice 4409 - PAID", "Your rental invoice is ready.\nTotal: $1,387.25\nCharged to card ending 8841 on 12/08/2026\nBalance due: $0.00\nThank you for renting with us."),
        ("Invoice 9012 [PAID]", "Here is your invoice for December.\nInvoice 9012\nTotal $88.00"),
        ("Your invoice 5530", "Invoice 5530\nService call $240.00\nDebited to Visa ending 1140\nAmount due 0.00"),
        ("Invoice 6120 from Pine Supply", "Invoice 6120\nSubtotal $410.00\nPayments $410.00\nBalance due $0.00"),
    ],
)
def test_a_bill_that_is_paid_is_none_to_pay(drop, bills, subject, body):  # noqa: F811
    email = drop(subject, body, sender="Liftright Rentals <invoices@liftright.com>")
    assert email.id not in bills() and tasks(email) == [], (email.category, email.flags)


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Invoice 4410 - UNPAID", "Invoice 4410\nTotal $1,387.25\nBalance due: $1,387.25"),
        ("Invoice 4411", "Invoice 4411\nDeposit charged to card ending 8841: $200.00\nBalance due: $1,187.25"),
        ("Invoice 4412", "Invoice 4412\nPrevious balance due: $0.00\nNew charges $310.00, due 01/04/2027"),
        ("Invoice 4413", "Invoice 4413\nTotal $900.00, due on January 5\nPast due balance: $0.00"),
        ("Invoice 4414 - not paid", "Invoice 4414 for $75.00 is due December 30."),
    ],
)
def test_a_bill_with_something_left_to_pay_stays(drop, bills, subject, body):  # noqa: F811
    email = drop(subject, body, sender="Liftright Rentals <invoices@liftright.com>")
    assert email.id in bills() and any("Code and enter" in title for title in tasks(email))


# They want an invoice from us -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "We'd like to go ahead with the room on January 9. Before our treasurer can cut the $150 deposit he needs an invoice from you and a W-9. Could you email both to me by Monday?",
        "We'd like the hall on January 9. Before our treasurer can cut the $150 deposit he needs an invoice from the church and a W-9. Could you email both to me? He writes checks on Mondays so if we had it by this Monday that would be great.",
        "The board approved the $2,400 sponsorship. To pay it our office requires an invoice and your W-9. Please send them by Monday.",
        "Happy to pay the $600 for the training. Can you send me an invoice and a W-9 by Monday?",
    ],
)
def test_an_invoice_they_want_from_us_is_ours_to_send(drop, bills, body):  # noqa: F811
    email = drop("Room rental - deposit", body, sender="Kwame Boadi <kwame@pack219.org>")
    assert email.category == DocumentType.REPLY_NEEDED and email.id not in bills()
    assert len(tasks(email)) == 2 and any("invoice" in title for title in tasks(email)) and any("W-9" in title for title in tasks(email)), tasks(email)
    assert {item.due_date for item in email.actions} == {"2026-12-21"}


def test_asked_only_for_an_invoice(drop, bills):  # noqa: F811
    email = drop("Hall deposit", "Could you invoice us for the $150 deposit? Our treasurer pays on Fridays.", sender="Kwame Boadi <kwame@pack219.org>")
    assert email.category == DocumentType.REPLY_NEEDED and email.id not in bills() and len(tasks(email)) == 1


@pytest.mark.parametrize(
    "body",
    [
        "Your hall deposit of $150.00 is due December 28. Please send a check. If you need an invoice, let me know.",
        "Invoice 88 for the hall deposit, $150.00, is due December 28. Do you need an invoice made out to someone else?",
        "Here is our invoice for the hall: total due $150.00 by December 28. We need a W-9 from you as well.",
    ],
)
def test_a_deposit_they_bill_us_for_stays_a_bill(drop, bills, body):  # noqa: F811
    assert drop("Hall deposit", body, sender="Gail Moss <gail@millbrookhall.org>").id in bills()


# Owed, without the word invoice -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Delinquent contributions - November hours", "The Fund Office has not received the contributions of $27,416.88, which were due December 15.\n\nPayment must be received no later than December 30, 2026 to avoid liquidated damages of 10%. If you have already mailed payment, please disregard."),
        ("Second notice: annual assessment", "Our records show the annual assessment of $1,250.00 was due December 1. Payment must be made by December 30 or a 5% penalty is added."),
        ("Unpaid premium", "We have not received the premium of $3,900.00 for your policy. It has to be paid by December 30 to keep the cover."),
    ],
)
def test_what_is_late_and_costs_more_after_a_day_is_a_bill_for_that_day(drop, bills, subject, body):  # noqa: F811
    email = drop(subject, body, sender="Joint Benefit Funds <contributions@benefitfunds.org>")
    assert email.id in bills() and [item.due_date for item in email.actions] == ["2026-12-30"], (tasks(email), email.flags)


@pytest.mark.parametrize(
    "body",
    [
        "Dana - January rent is due on the 1st as usual, $11,850.00 plus CAM of 1,430.00, total 13,280.00. Same ACH as always.\n\nAlso could you send me an updated certificate of insurance when you get a chance, ours expired 11/30.",
        "Hi Dana, the rent for January falls due January 1: $13,280.00. Could you also send me the new certificate of insurance?",
    ],
)
def test_the_rent_is_not_lost_behind_the_certificate(drop, bills, body):  # noqa: F811
    email = drop("rent + CAM jan", body, sender=LANDLORD)
    assert email.id in bills() and len(tasks(email)) == 2, tasks(email)
    assert due(email, "Code and enter") == "2027-01-01"
    assert next(item.due_date for item in email.actions if "certificate" in item.title) is None


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        (LANDLORD, "Certificate of insurance", "Could you send me an updated certificate of insurance? Ours expired 11/30."),
        ("Tina Tenant <tina@tenantshop.com>", "January rent", "Our rent is due on the 1st, $2,000.00, but we will pay it on the 5th. Is that ok?"),
    ],
)
def test_no_rent_to_pay(drop, bills, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert email.id not in bills() and len(tasks(email)) == 1


# How invoices will come -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Dear customer,\n\nBeginning February 1 we'll be sending all invoices electronically instead of by post. We already have your email on file, so there's nothing to set up. Your pricing and terms stay the same.",
        "Dear customer,\n\nStarting in January your invoices will arrive by email rather than in the mail. No action is needed.",
        "We are going paperless! From February on, invoices will be available in the online portal. Payment terms do not change.",
    ],
)
def test_news_of_how_invoices_will_come_is_no_bill(drop, bills, body):  # noqa: F811
    email = drop("Invoices are moving online", body, sender="ClearStart Screening <hello@clearstart.com>")
    assert email.id not in bills() and tasks(email) == [] and email.folder != "important", (email.category, email.flags)


@pytest.mark.parametrize(
    "body",
    [
        "We now send invoices by email instead of by post. Invoice 3301 for $212.00 is due January 4.",
        "We now send all invoices electronically. Please find attached invoice 3301.",
    ],
)
def test_an_invoice_that_also_says_so_is_one(drop, bills, body):  # noqa: F811
    email = drop("Your invoice 3301", body, sender="ClearStart Screening <hello@clearstart.com>")
    assert email.id in bills()


# Taken back, or finished ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "subject", "said"),
    [
        (COLLEAGUE, "RE: nov accruals", "Never mind on this one, I found it. The prepaid schedule is right as is. No change needed."),
        (COLLEAGUE, "RE: flux", "Scratch that, the flux analysis ties after all."),
        (COLLEAGUE, "RE: bank rec", "False alarm, the outstanding checks cleared on the bank rec this morning."),
        ("Alison Greer <agreer@whitlockgreer.com>", "RE: Q3 review", "Thank you for the rollforward, it ties. That was the last open item on our list, so we're finished with Q3. The report should go to Marcus early next week."),
        ("Alison Greer <agreer@whitlockgreer.com>", "RE: Review", "The rollforward ties. We have everything we need for the quarter."),
    ],
)
def test_what_is_taken_back_or_finished_makes_no_task(drop, sender, subject, said):  # noqa: F811
    email = drop(subject, said + chased("Can you check the prepaid schedule and book the difference?", subject), sender=sender)
    assert tasks(email) == [] and email.folder != "important", (email.category, email.flags)


@pytest.mark.parametrize(
    "said",
    [
        "Never mind the first one. The prepaid schedule is still off by 3,100, can you check it?",
        "Never mind the reversal, just book the accrual in January. The prepaid schedule has the amount.",
        "We're finished with Q3. For Q4 please send the rollforward by December 30.",
        "I haven't finished the rollforward. Could you finish the close checklist?",
    ],
)
def test_what_is_left_to_do_stays(drop, said):  # noqa: F811
    email = drop("RE: nov accruals", said, sender=COLLEAGUE)
    assert tasks(email) and email.folder == "important"


@pytest.mark.parametrize(
    "said",
    ["Lovely evening, please pass that on to the kitchen.", "The crew was wonderful, please tell them thank you from all of us.", "It was a great event, please give our compliments to the chef."],
)
def test_a_compliment_is_no_work(said):
    assert mail_words.requests(said) == []


@pytest.mark.parametrize("said", ["Please pass this on to whoever pays the bills.", "Please tell them the invoice is wrong.", "Great, please pass the invoice on to Tomas."])
def test_something_to_pass_on_is_work(said):
    assert mail_words.requests(said) == [said]


# A file that is somewhere else ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "All parties have completed the subcontract. The finished document is attached to your account.",
        "Your signed lease is complete. A copy has been attached to the envelope in your SignRoute account.",
        "The receipt was attached to the transaction in your portal.",
    ],
)
def test_a_file_kept_in_an_account_is_not_missing(drop, body):  # noqa: F811
    email = drop("Completed: Subcontract 2631", body, sender=NO_REPLY)
    assert "missing_attachment" not in email.flags and not email.actions


@pytest.mark.parametrize("body", ["The signed subcontract is attached.", "Attached to this email is the contract.", "I attached the account reconciliation.", "The forms are attached to help you with your account."])
def test_a_file_that_was_forgotten_is_still_asked_for(drop, body):  # noqa: F811
    assert "missing_attachment" in drop("Subcontract 2631", body).flags


# The day of the act ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("heading", ["Invoice TF-0912      8 Dec 2026", "Invoice TF-0912, December 8, 2026", "Invoice # TF-0912 | 12/08/2026"])
def test_terms_count_from_the_date_beside_the_invoices_number(drop, heading):  # noqa: F811
    email = drop("Invoice for the flowers", "Invoice attached.", files=[("flowers.pdf", pdf("Teague Flowers", heading, "14 table centres 840.00", "Total 1,265.00", "Payment within 14 days please"))])
    assert due(email, "Code and enter invoice TF-0912") == "2026-12-22"


def test_a_due_date_beside_the_number_is_no_invoice_date():
    from datetime import date

    from controller_inbox.invoices import invoice_date

    assert invoice_date("Invoice    Due date\nTF-0912    01/05/2027\nNet 30", date(2026, 12, 17), "TF-0912") is None


@pytest.mark.parametrize(
    "body",
    [
        "My check friday they took out insurance for family but I only have me on it. Can you look at it please and let me know",
        "On my check Friday it was short 8 hours. Can you look into it?",
        "Monday they charged me twice for the badge. Can you look into it?",
    ],
)
def test_a_day_something_happened_is_no_day_to_do_it_by(drop, body):  # noqa: F811
    email = drop("my check last week", body, sender=COLLEAGUE)
    assert len(tasks(email)) == 1 and [item.due_date for item in email.actions] == [None]


@pytest.mark.parametrize(
    ("body", "day"),
    [("Can you look at my check? I need it fixed by Monday, they took out too much.", "2026-12-21"), ("Can you send me the margins? I have the bank on Monday at 10.", "2026-12-21")],
)
def test_a_day_it_is_needed_by_stays(drop, body, day):  # noqa: F811
    assert [item.due_date for item in drop("check", body, sender=COLLEAGUE).actions] == [day]


# A window that closes on what the reader has not done ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Benefits open enrollment - you have not started", "Open enrollment closes on Monday, December 28, 2026. Our records show your enrollment is: NOT STARTED.\n\nIf you do nothing your FSA election will NOT roll over.\n\nLog in to make your elections."),
        ("Your 401(k) elections", "The election window ends December 28. You have not made your elections yet."),
        ("Vendor survey", "The certification period closes December 28. Your certification is incomplete."),
    ],
)
def test_a_window_that_closes_on_you_is_a_task(drop, subject, body):  # noqa: F811
    email = drop(subject, body, sender=NO_REPLY)
    assert email.folder == "important" and [item.due_date for item in email.actions] == ["2026-12-28"], (tasks(email), email.flags)


@pytest.mark.parametrize(
    "body",
    [
        "Open enrollment closes on December 28. Your enrollment is complete. Nothing else is needed.",
        "Open enrollment for the winter webinar series closes December 28. Learn more on our site.",
        "Open enrollment closed on December 11. Thank you to everyone who took part.",
    ],
)
def test_a_window_that_closes_on_others_is_not(drop, body):  # noqa: F811
    email = drop("Open enrollment", body, sender=NO_REPLY)
    assert tasks(email) == [] and email.folder != "important"


# Addresses no person writes from ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        ("InnKeeper Support <status@innkeeperpms.com>", "Scheduled maintenance Sunday", "Dear customer,\n\nInnKeeper will be unavailable on Sunday 27 December between 02:00 and 04:00 while we carry out planned maintenance. Night audit should be run before 02:00.\n\nInnKeeper Support Team"),
        ("StayFinder Partner Payments <payouts@stayfinder.com>", "Payout sent: 12,764.92", "Your payout is on its way\n\nBookings: 31\nGross 15,017.55\nCommission (15%) -2,252.63\nPayout 12,764.92\n\nYou should see it in your bank account in 1-3 business days."),
        ("CloudBooks <updates@cloudbooks.com>", "Changes to the reports page", "The reports page has a new layout from Monday. Saved reports should be opened from the Library tab."),
    ],
)
def test_a_notice_is_not_answered(drop, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert tasks(email) == [] and email.folder != "important", (email.category, email.flags)


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        ("CloudBooks <status@cloudbooks.com>", "Your bank connection has stopped", "Your bank connection has expired. Sign in and reconnect by December 21."),
        ("StayFinder <payouts@stayfinder.com>", "Payout on hold", "Your payout of $4,100.00 is on hold until you verify your tax details."),
        ("Mia Torres <mia@innkeeperpms.com>", "Your account", "Hi Dana, would you like the Sunday window moved? Let me know which day suits you."),
    ],
)
def test_a_notice_that_wants_something_is_brought_up(drop, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert len(tasks(email)) == 1 and email.folder == "important"


# Safeguards --------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "Check 7731 was mailed on Monday for $2,960.00 and should reach you soon. Our bank details have changed: please send all future payments to our new account 004417729931, routing 021000021.",
        "Never mind the old invoice. We have changed our bank details, please pay invoice 7719 for $9,860.00 to account 004417729931, routing 021000021.",
    ],
)
def test_changed_bank_details_are_held_whatever_else_is_said(drop, bills, body):  # noqa: F811
    email = drop("RE: Invoice 7719", body)
    assert "fraud_risk" in email.flags and tasks(email)[0].startswith("Verify payment-instruction change")


def test_a_long_email_is_read_quickly():
    def read_all(piece, times):
        text = piece * times
        for read in (who_owes.sends_you_money, who_owes.wants_your_invoice, who_owes.is_over):
            read("RE: x", text)
        for read in (who_owes.falls_due, who_owes.tells_how_invoices_come, mail_words.requests):
            read(text)

    for piece in ("payment has been ", "check 1 was ", "an invoice need ", "invoices will be ", "rent is due $1 ", "please pass that on great ", "Balance due 0.00 "):
        in_time(lambda times: read_all(piece, times), 12_000, 3)
