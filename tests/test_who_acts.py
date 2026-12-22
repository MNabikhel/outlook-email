"""Who has to act on an email, whatever it is about: the reader, whom a person asks something or a notice gives a day, or
nobody, when it tells what is done. And which papers with an invoice's words are bills to pay."""

from __future__ import annotations

import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

from controller_inbox import asked, assistant, mail_words, services
from controller_inbox.web import create_app
from controller_inbox.actions import _close_due
from controller_inbox.models import ActionItem, DocumentType, Importance
from controller_inbox.reading import _with_user_tasks
from controller_inbox.services import digest_now
from controller_inbox.web_api import task_day
from test_mail_kinds import COLLEAGUE, CUSTOMER, bills, drop, due, pdf, tasks  # noqa: F401

NO_REPLY = "Notices <no-reply@service.example.com>"


def file(name: str, *lines: str) -> tuple[str, bytes]:
    return name, pdf(*lines)


# Nothing to do ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "subject", "body"),
    [
        ("Gusto <no-reply@gusto.com>", "Payroll has been processed", "Your payroll for December 1 - 15 has been processed. We'll debit $84,113.07 from your account."),
        ("ADP <do-not-reply@adp.com>", "Your payroll reports are available", "Payroll reports for pay date 12/18/2026 are now available. Sign in to view your payroll register."),
        ("Texas Comptroller <no-reply@cpa.texas.gov>", "Webfile confirmation: return accepted", "Your sales and use tax return for October 2026 was accepted on November 19, 2026. Amount paid: $6,110.32."),
        ("Greg Haines <greg@hainescpa.com>", "2025 return filed", "Your 2025 return was e-filed and accepted on Tuesday. Nothing else needed from you."),
        ("Bill.com <no-reply@inform.bill.com>", "You have a payment on the way from Ridgeline", "Ridgeline has sent you a payment.\n\nAmount: $18,250.00\nInvoice: 1188\nEstimated arrival: December 21, 2026"),
        (CUSTOMER, "Payment notice", "Your payment of $12,400.00 for invoice 1201 is scheduled for 12/30 and will arrive by ACH."),
        ("Donna Pike <dpike@westoverschools.org>", "check in the mail", "We will mail a check for $46,200.00 on Friday for the November draw."),
        (COLLEAGUE, "Office closed Dec 24 and 25", "Just a reminder the office is closed Thursday and Friday next week."),
        (COLLEAGUE, "Budget review Tuesday 10am", "Putting us down for Tuesday at 10 to walk through the budget. No prep needed."),
    ],
)
def test_news_of_what_is_done_makes_no_task(drop, bills, sender, subject, body):  # noqa: F811
    email = drop(subject, body, sender=sender)
    assert tasks(email) == [] and email.folder != "important" and email.id not in bills()


def test_a_payroll_register_that_comes_as_a_file_is_still_reviewed(drop):  # noqa: F811
    email = drop("Payroll register 12/18", "Your payroll register is attached. Payroll was processed today.", sender="ADP <payroll@adp.com>",
                 files=[file("register.pdf", "PAYROLL REGISTER", "Pay date 12/18/2026", "Gross pay 84,113.07", "Net pay 61,220.40")])
    assert email.folder == "important" and tasks(email) == ["Review payroll register and post payroll JE"]


# A notice that wants something --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("subject", "body", "title", "day"),
    [
        ("Reminder: Run payroll by 4pm Tuesday, December 22", "Hi Dana,\n\nTo pay your team on time, please run payroll by 4:00pm PT on Tuesday, December 22.", "Run payroll by 4pm Tuesday, December 22", "2026-12-22"),
        ("Action required: timecards need approval by December 21", "7 timecards are waiting for your approval.", "Timecards need approval by December 21", "2026-12-21"),
        ("Your payment didn't go through", "We couldn't charge your card ending in 1882. Update your payment method by December 24 to keep your account.", "Your payment didn't go through", None),
        ("Your contractor license expires December 30", "License TACLA00118 expires December 30, 2026. Renew online before that date.", "Your contractor license expires December 30", "2026-12-30"),
    ],
)
def test_a_notice_with_a_day_or_a_failure_is_a_task(drop, subject, body, title, day):  # noqa: F811
    email = drop(subject, body, sender=NO_REPLY)
    assert email.folder == "important" and len(tasks(email)) == 1, tasks(email)
    assert tasks(email)[0].endswith(title) and (day is None or due(email, title) == day)


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("Your password will expire in 5 days", "Your password will expire on December 22, 2026. Change it in Settings before then."),
        ("Your offer expires December 20", "Your 20% discount ends December 20."),
        ("Your bill is ready - AutoPay scheduled", "Your new bill of $1,204.88 is ready. AutoPay is on: it will be drafted on December 29. No action is needed."),
        ("Your registration renews next summer", "Your registration expires August 30, 2027."),
    ],
)
def test_a_notice_that_loses_nothing_stays_filed(drop, subject, body):  # noqa: F811
    email = drop(subject, body, sender=NO_REPLY)
    assert email.folder != "important" and tasks(email) == []


def test_a_newsletter_about_tax_returns_is_a_newsletter(drop):  # noqa: F811
    email = drop("Payroll tax returns: what is due by January 31", "Everything that must be filed by January 31. Plus: 5 ways to speed up your close.\n\nUnsubscribe",
                 sender="CFO Dive <editor@divenewsletter.com>")
    assert email.category == DocumentType.NEWSLETTER and tasks(email) == []


# A person who asks --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "subject", "body", "files"),
    [
        ("Westover ISD <facilities@westoverschools.org>", "Expired certificate", "Your general liability certificate expired. Please have your agent send an updated certificate of insurance.", ()),
        ("Westover ISD <ap@westoverschools.org>", "Draw 3", "Please sign the attached lien waiver and send it back so we can release your payment.",
         (("waiver.pdf", ("CONDITIONAL WAIVER AND RELEASE ON PROGRESS PAYMENT", "Claimant Harbor Point Group", "Amount $46,200.00")),)),
        ("Westover ISD <purchasing@westoverschools.org>", "Purchase Order 20270118", "Attached is our purchase order. Kindly acknowledge receipt and confirm the start date.",
         (("PO20270118.pdf", ("PURCHASE ORDER 20270118", "Vendor: Harbor Point Group", "Total $31,400.00")),)),
    ],
)
def test_what_a_person_asks_is_important_whatever_it_is_about(drop, bills, sender, subject, body, files):  # noqa: F811
    email = drop(subject, body, sender=sender, files=[file(name, *lines) for name, lines in files])
    assert email.folder == "important" and len(tasks(email)) == 1 and email.id not in bills()


def test_a_colleagues_dont_pay_is_no_credit_memo(drop, bills):  # noqa: F811
    email = drop("RC-2207", "Don't pay RC-2207 in full. I've asked for a corrected invoice or a credit memo.", sender=COLLEAGUE)
    assert email.category != DocumentType.CREDIT_MEMO and email.folder == "important" and tasks(email) == ["Hold invoice RC-2207: Priya Rao asked"]
    assert email.id not in bills()


# One ask, one task ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("line", ["Please remit payment today to avoid a hold on your account.", "Attached for your review.", "Please pay when you can."])
def test_a_bill_has_one_task(drop, line):  # noqa: F811
    email = drop("Invoice 7110", line, files=[file("7110.pdf", "ACE TOILETS", "INVOICE 7110", "Total due $465.00", "Due 01/20/2027")])
    assert len(tasks(email)) == 1 and tasks(email)[0].startswith("Code and enter invoice 7110")


def test_a_bill_to_pay_sooner_has_its_task_on_that_day(drop):  # noqa: F811
    email = drop("Invoice 7110", "Please pay by December 22.", files=[file("7110.pdf", "ACE TOILETS", "INVOICE 7110", "Total due $465.00", "Due 01/20/2027")])
    assert due(email, "Code and enter") == "2026-12-22" and len(tasks(email)) == 1


def test_a_bill_asked_for_early_says_so_and_is_overdue_only_after_its_own_day(drop, store, settings, monkeypatch):  # noqa: F811
    """"Overdue 1 day" stood on the row that said it is due in two days."""
    email = drop("Invoice CG-901", "Please pay by December 22.", files=[file("CG-901.pdf", "CEDAR GLASS", "INVOICE CG-901", "Total due $6,200.00", "Due 12/24/2026")])
    (task,) = email.actions
    assert task.due_date == "2026-12-22" and "Due Dec 24, 2026" in task.detail and task.detail.endswith("They ask for it by Dec 22, 2026.")

    def shown(day):
        now = digest_now(store, settings, date(2026, 12, day), whole=True)
        row = next(row for row in now["focus"] if row["email_id"] == email.id)
        return row["label"], row["overdue"], now["kpis"]["overdue_actions"], len(now["overdue_actions"])

    assert email.due_day == "2026-12-24"
    late = asked.due("overdue", date(2026, 12, 23))
    assert email.id not in {one.id for one in assistant.due_mail(store, late)}
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: date(2026, 12, 23))
    assert "Asked for by Tue Dec 22" in TestClient(create_app(settings, store)).get("/actions").text
    assert shown(22) == ("Asked for today", False, 0, 0)
    assert shown(23) == ("Asked for by Tue Dec 22", False, 0, 0)
    assert shown(25) == ("Overdue 1 day", True, 1, 1)


def test_a_bill_whose_asked_day_has_gone_by_is_due_on_its_own_day_everywhere(drop, store, settings, monkeypatch):  # noqa: F811
    """The figure at the top of the classic pages left it out, and the chat named no task or gave the day asked for."""
    email = drop("Invoice CG-901", "Please pay by December 22.", files=[file("CG-901.pdf", "CEDAR GLASS", "INVOICE CG-901", "Total due $6,200.00", "Due 12/24/2026")])
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: date(2026, 12, 24))
    page = TestClient(create_app(settings, store)).get("/").text
    assert "<span>Due today</span><b>1</b>" in page
    listed = assistant.Listed(asked.due("what is due today?", date(2026, 12, 24)), None, [email])
    assert "Code and enter invoice CG-901" in assistant._listed_answer("", listed, [email], {email.id: 1})


def test_the_models_wording_of_the_task_keeps_the_day_asked_for():
    kept = ActionItem("a", "e", "Code and enter invoice CG-901", "Vendor invoice ready for AP. Due Dec 24, 2026. They ask for it by Dec 22, 2026.", "2026-12-22", Importance.HIGH, source="invoice", bill="1")
    (task,) = _with_user_tasks([kept], [ActionItem("m", "e", "Code and enter invoice CG-901", "Cedar Glass, two panes.", "2026-12-24", Importance.HIGH, source="model")])
    assert task.detail.startswith("Cedar Glass, two panes.") and (task.due_date, task.own_day) == ("2026-12-22", "2026-12-24")


def test_the_tasks_list_says_a_day_asked_for_too():
    task = ActionItem("a", "e", "Code and enter invoice CG-901", "Vendor invoice ready for AP. Due Dec 24, 2026. They ask for it by Dec 22, 2026.", "2026-12-22", Importance.HIGH, source="invoice")
    said = [task_day(task, date(2026, 12, day)) for day in (21, 22, 23, 24, 25)]
    assert said == [("2026-12-22", "Asked for by Tue Dec 22", False), ("2026-12-22", "Asked for today", False), ("2026-12-24", "Asked for by Tue Dec 22", False),
                    ("2026-12-24", "Due today", False), ("2026-12-24", "Overdue · Thu Dec 24", True)]


@pytest.mark.parametrize(("body", "asks"), [
    ("Please approve and code the attached invoice from Pine Valley Lumber for the Riverside job, $3,480.00, due this week.", 1),
    ("Please approve and code invoice PV-2299 from Pine Valley Lumber too.", 2),  # another one
])
def test_an_invoice_to_approve_is_asked_for_once(drop, body, asks):  # noqa: F811
    """The subject and the body each made a task, because only the subject has the number."""
    paper = file("PV-2208.pdf", "PINE VALLEY LUMBER", "INVOICE PV-2208", "Total due $3,480.00", "Due 12/26/2026")
    email = drop("Please approve and code: Pine Valley Lumber PV-2208", body, sender=COLLEAGUE, files=[paper])
    found = tasks(email)
    assert found[0].startswith("Code and enter invoice PV-2208") and len(found) == 1 + asks, found


@pytest.mark.parametrize(("subject", "body", "kind"), [
    ("Expense report question", "Which cost code should I use for the site trailer rental?", DocumentType.REPLY_NEEDED),
    ("Mileage", "What is the mileage rate for next year?", DocumentType.REPLY_NEEDED),
    ("Expense report", "Could you please approve my expense report for November, $412?", DocumentType.EXPENSE_REPORT),
])
def test_a_colleagues_question_about_expenses_is_a_question(drop, subject, body, kind):  # noqa: F811
    email = drop(subject, body, sender=COLLEAGUE)
    assert email.category == kind and email.folder == "important"
    assert (tasks(email)[0] == "Review and approve expense report") == (kind == DocumentType.EXPENSE_REPORT)


def test_an_auditors_ask_is_one_task_and_has_no_made_up_day(drop):  # noqa: F811
    email = drop("PBC request", "Please complete the prepaid rollforward and AP accruals.", sender="Nora Feld <nora@feldmanrowe.com>")
    assert tasks(email) == ["Please complete the prepaid rollforward and AP accruals."] and email.actions[0].due_date is None


def test_a_sentence_without_a_day_isnt_given_anothers(drop):  # noqa: F811
    email = drop("Close", "Please send the bank rec by December 22. Please book the insurance accrual.", sender=COLLEAGUE)
    assert {item.title: item.due_date for item in email.actions} == {"Please send the bank rec by December 22.": "2026-12-22", "Please book the insurance accrual.": None}


def test_a_task_that_only_says_it_names_what(drop):  # noqa: F811
    email = drop("P&L for the bank", "Melissa wants the November numbers. Can you send it by Wednesday?", sender=COLLEAGUE)
    assert tasks(email) == ["P&L for the bank: Can you send it by Wednesday?"]


# Bills, and papers that are none ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sender", "subject", "body", "files"),
    [
        ("American Express <AmericanExpress@welcome.americanexpress.com>", "Your statement is ready", "Statement balance: $14,208.66\nMinimum payment due: $142.00\nPayment due date: January 8, 2027", ()),
        ("County Tax Office <noreply@countytax.org>", "2026 Property tax statement", "Your statement is attached.",
         (("tax_statement.pdf", ("2026 PROPERTY TAX STATEMENT", "Total amount due: $21,880.14", "Due by January 31, 2027")),)),
        ("Manny Ortiz <manny.concrete@gmail.com>", "bill for the sidewalk", "heres my bill for the sidewalk\n\ndemo 600\nform and pour 2,250\ntotal 2,850.00", ()),
    ],
)
def test_what_is_owed_by_a_day_is_a_bill(drop, bills, sender, subject, body, files):  # noqa: F811
    email = drop(subject, body, sender=sender, files=[file(name, *lines) for name, lines in files])
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


def test_a_card_statements_bill_is_the_whole_balance(drop):  # noqa: F811
    email = drop("Your statement is ready", "Statement balance: $14,208.66\nMinimum payment due: $142.00\nPayment due date: January 8, 2027", sender=NO_REPLY)
    assert email.extracted.primary_amount == 14208.66 and email.extracted.primary_due == "2027-01-08"


def test_a_lien_waiver_that_names_an_invoice_is_no_bill(drop, bills):  # noqa: F811
    email = drop("Signed lien waiver", "Here's the signed waiver for the November draw.",
                 files=[file("waiver.pdf", "CONDITIONAL WAIVER AND RELEASE ON PROGRESS PAYMENT", "Invoice 3318", "Amount of check $12,850.00")])
    assert email.id not in bills() and tasks(email) == []


def test_our_own_invoice_sent_back_by_a_customer_is_answered_not_paid(drop, bills):  # noqa: F811
    ours = file("Invoice 1210.pdf", "HARBOR POINT GROUP LLC", "INVOICE 1210", "Bill To: Garver Equipment", "Total $7,920.00")
    email = drop("Invoice 1210", "Your attached invoice 1210 is missing our PO number. Please send a corrected copy.", sender=CUSTOMER, files=[ours])
    assert email.category in {DocumentType.REPLY_NEEDED, DocumentType.AR_INVOICE} and email.folder == "important" and email.id not in bills()
    assert len(tasks(email)) == 1 and "corrected copy" in tasks(email)[0]


@pytest.mark.parametrize(
    "lines",
    [
        ("HARBOR POINT GROUP", "Cedar Yard", "LONE STAR REBAR", "INVOICE 88301", "Bill To: Harbor Point Group LLC", "Total Due: $2,100.00"),
        ("Harbor Point Group", "LONE STAR REBAR", "INVOICE 88301", "Total Due: $2,100.00"),
    ],
)
def test_a_vendors_invoice_with_our_name_on_top_is_still_a_bill(drop, bills, lines):  # noqa: F811
    assert drop("Invoice 88301", "Invoice attached.", files=[file("88301.pdf", *lines)]).id in bills()


def test_a_w9_that_arrives_is_a_vendor_to_set_up(drop):  # noqa: F811
    email = drop("W9", "Here is our W-9 as requested.", sender="Summit Roofing <office@summitroofing.net>",
                 files=[file("W9_Summit.pdf", "Form W-9", "Request for Taxpayer Identification Number and Certification")])
    assert tasks(email) == ["Set up vendor: Summit Roofing (W-9 attached)"] and email.importance.value == "medium"


def test_a_certificates_limits_dont_make_it_important(drop):  # noqa: F811
    email = drop("COI", "Attached is the updated certificate of insurance.",
                 files=[file("Certificate.pdf", "CERTIFICATE OF LIABILITY INSURANCE", "EACH OCCURRENCE $1,000,000.00", "GENERAL AGGREGATE $2,000,000.00")])
    assert email.category == DocumentType.INSURANCE and email.importance.value == "low" and "1,000,000" not in email.summary


@pytest.mark.parametrize(("today", "day"), [(date(2026, 10, 1), "2026-10-08"), (date(2027, 1, 4), "2027-01-11"), (date(2026, 10, 14), "2026-10-31")])
def test_close_work_that_comes_early_in_a_month_belongs_to_the_month_before(today, day):
    assert _close_due(today) == day


def test_a_credit_invoice_is_a_credit(drop, bills):  # noqa: F811
    email = drop("Credit issued", "A credit has been issued to your account. Please find a copy attached.",
                 files=[file("CR160.pdf", "SUNBELT RENTALS", "CREDIT INVOICE", "Credit No. 160228841-C1", "Credit amount -$310.00")])
    assert email.category == DocumentType.CREDIT_MEMO and email.id not in bills()


def test_delivery_tickets_are_no_bill(drop, bills):  # noqa: F811
    email = drop("delivery tickets", "Tickets for Tuesday's pour, for when their invoice comes.", sender=COLLEAGUE,
                 files=[file("tickets.pdf", "DELIVERY TICKET 44120", "Texas Ready Mix", "32 CY", "Mill St")])
    assert email.category == DocumentType.PACKING_SLIP and tasks(email) == [] and email.id not in bills()


def test_an_invoice_that_lists_its_delivery_tickets_is_a_bill(drop, bills):  # noqa: F811
    email = drop("Invoice 9120", "Attached.", files=[file("9120.pdf", "TEXAS READY MIX", "INVOICE 9120", "Delivery ticket 44120  32 CY", "Total due $5,280.00")])
    assert email.category == DocumentType.AP_INVOICE and email.id in bills()


def test_an_order_to_withhold_wages_is_important(drop):  # noqa: F811
    email = drop("Income withholding order - employee L. Herrera", "Please see the attached order to withhold income for child support. You must begin withholding no later than the first pay period after 14 days.",
                 sender="Office of the Attorney General <csd-employers@oag.texas.gov>", files=[file("IWO.pdf", "INCOME WITHHOLDING FOR SUPPORT", "Withhold $412.00 per month")])
    assert email.folder == "important" and len(tasks(email)) == 1 and "withholding" in tasks(email)[0]


# How fast ------------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", ["your payment of $1,200.00 is due by the ", "payroll return report is ", "total balance 1,200.00 due 12/1 ", "1,", "please respond by december 22, by the day "])
def test_a_very_long_email_is_read_quickly(seed):
    body = (seed * 200_000)[:200_000]
    began = time.monotonic()
    for read in (mail_words.tells_only, mail_words.duty, mail_words.pays_you, mail_words.sets_a_time, mail_words.chases_an_invoice, mail_words.is_yours):
        read("Invoice 1", body)
    mail_words.owes_by_a_day(body), mail_words.writes_out_a_bill(body), mail_words.only_wants_an_answer(body), mail_words.duty_day(seed, as_of=date(2026, 12, 17))
    assert time.monotonic() - began < 30


@pytest.mark.parametrize("body, is_bill", [
    ("Heres my bill for the sidewalk\n\ndemo 600\nform and pour 2,250\ntotal 2,850.00", True),
    ("Work on the sidewalk is done, bill to follow this week.\n\nThanks, Manny", False),
    ("Thanks for the invoice copy, all good on our end.", False),
])
def test_a_small_vendors_plain_bill_is_a_bill(drop, body, is_bill):  # noqa: F811
    assert (drop("sidewalk", body, sender="Manny Ortiz <manny.concrete@gmail.com>").category == DocumentType.AP_INVOICE) is is_bill


def test_a_question_from_an_automated_address_still_waits_for_an_answer(drop):  # noqa: F811
    asked = drop("Accrual question", "Can you send me the September accrual schedule by tomorrow noon?", sender="Dana Reed <quickbooks@notification.intuit.com>")
    assert asked.category == DocumentType.REPLY_NEEDED and asked.folder == "important"
    told = drop("Your report is ready", "Your weekly report is ready. This mailbox is not monitored, please do not reply.", sender="QuickBooks <no-reply@notification.intuit.com>")
    assert told.category != DocumentType.REPLY_NEEDED
