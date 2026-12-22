"""Vendors the Month-end page must not call missing, and what it says instead. Made-up mail, read as real mail is."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import month_end
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

ME = "dana.reed@horizongoods.example"
NOV, TODAY = date(2026, 11, 1), date(2026, 12, 12)
MIKE = ("Mike Reyes", "mike.reyes@horizongoods.example")
BC = ("Brightline Cleaning", "ar@brightlinecleaning.example")
NAME = "Brightline Cleaning"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 50
BLANK_SCAN = make_pdf([[]])


class Box:
    def __init__(self, store, settings):
        self.store, self.settings, self.n = store, settings, 0
        day = date(2026, 6, 2)
        while day <= date(2026, 12, 11):  # mail every few days, so no gap is taken for unread mail
            self.add(str(day), "Lunch on Friday", "Notes from today. Nothing needed.", ("Pat Lee", "pat.lee@otherco.example"))
            day = date.fromordinal(day.toordinal() + 5)

    def add(self, day, subject, body, sender=BC, files=()):
        self.n += 1
        name = f"m{self.n}"
        atts = [RawAttachment(id=f"a-{name}-{i}", filename=f, content_type="application/octet-stream", size_bytes=9, content=make_pdf([c]) if isinstance(c, list) else c) for i, (f, c) in enumerate(files)]
        raw = RawMessage(id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=datetime.fromisoformat(f"{day}T15:00:00+00:00"), body_text=body, body_preview="",
                         has_attachments=bool(atts), attachments=atts, internet_message_id=f"<{name}@x>", conversation_id=f"c-{name}", threading={"to": [ME]})
        return process_message(raw, self.store, self.settings, now=datetime(2026, 12, 12, 20, tzinfo=timezone.utc))

    @staticmethod
    def paper(number, day, amount, name="Brightline Cleaning LLC", more=()):
        return [name, "12 Mill Road, Dover, NH 03820", "INVOICE", f"Invoice number: {number}", f"Invoice date: {day}", "Bill to: Horizon Goods", *more, f"Total due: ${amount:,.2f}"]

    def pdf(self, number, day, amount, sender=BC, came=None, **more):
        return self.add(came or day, f"Invoice {number}", "Please find our invoice attached.", sender, [(f"{number}.pdf", self.paper(number, day, amount, **more))])

    def history(self, sender=BC, **more):
        for month, amount in zip((8, 9, 10), (1210, 1198, 1240)):
            self.pdf(f"BC-26{month:02}", f"2026-{month:02}-15", amount, sender, **more)

    def page(self):
        return month_end.board(self.store, self.settings, TODAY, NOV)

    def named(self, where):
        return [row["vendor"] for row in self.page()[where]]

    def why(self):
        page = self.page()
        assert not page["expected"], [row["vendor"] for row in page["expected"]]
        (row,) = page["unsure"]
        return row["why"]


@pytest.fixture
def box(store, settings):
    settings.mailbox, settings.timezone = ME, "America/New_York"
    return Box(store, settings)


def test_nothing_from_them_is_missing(box):
    box.history()
    assert box.named("expected") == [NAME]


@pytest.mark.parametrize("name,content", [("IMG_0123.jpg", PNG), ("november.xls", b"\xd0\xcf\x11\xe0junk"), ("november.zip", b"PKjunk"), ("scan.pdf", BLANK_SCAN)])
def test_their_file_that_couldnt_be_read_as_a_bill(box, name, content):
    box.history()
    box.add("2026-11-16", "November cleaning", "Hi, attached. Thanks!", files=[(name, content)])
    assert "Nov 16" in box.why()


@pytest.mark.parametrize("files", [[("lt.pdf", Box.paper("LT-9", "2026-11-14", 88, name="Lakeside Telecom Inc")), ("scan2.pdf", BLANK_SCAN)]])
def test_a_file_nobody_can_place_beside_another_vendors_bill(box, files):
    box.history()
    box.add("2026-11-16", "Bills", "Two bills attached.", MIKE, files)
    assert "may be theirs" in box.why()


def test_a_colleague_who_only_names_them(box):
    box.history()
    box.add("2026-11-16", "Brightline Cleaning", "The November bill is on the portal, please download it.", MIKE)
    assert box.why() == "Mike Reyes wrote on Nov 16 and names them"


def test_a_colleague_who_names_them_about_lunch_says_nothing(box):
    box.history()
    box.add("2026-11-16", "Lunch", "The people from Brightline Cleaning are joining us for lunch.", MIKE)
    assert box.named("expected") == [NAME]


@pytest.mark.parametrize("subject,body", [
    ("Reminder: invoice BC-2611 is due", "Hello,\n\nThis is a friendly reminder that invoice BC-2611 for $1,205.00 is due on December 1, 2026. When will it be paid?\n\nThanks, Brightline Cleaning"),
    ("Past due: BC-2611", "Invoice BC-2611\nAmount due: $1,205.00\nThis is a reminder that your invoice is past due."),
])
def test_a_reminder_of_an_invoice_never_received(box, subject, body):
    box.history()
    box.add("2026-11-28", subject, body)
    assert box.why() == "They wrote about BC-2611"


def test_a_notice_that_gives_only_the_account_number(box):
    for month in (8, 9, 10):
        box.pdf("88421", f"2026-{month:02}-08", 88 + month, ("Lakeside Telecom", "billing@lakesidetelecom.example"), name="Lakeside Telecom Inc")
    box.add("2026-11-08", "Your bill for account 88421 is ready", "Sign in to view it.", ("Lakeside Telecom", "billing@lakesidetelecom.example"))
    assert "account 88421" in box.why()


def test_dropped_files_are_named_by_what_they_print(box):
    for month in (8, 9, 10):
        box.pdf(f"BC-26{month:02}", f"2026-{month:02}-15", 1210, ("", ""), came="2026-12-05")
    assert [name.startswith(NAME) for name in box.named("expected")] == [True]


def test_bills_from_a_persons_address_name_the_company(box):
    box.history(sender=("Pat Lee", "pat@blcsvc.example"))
    assert [name.startswith(NAME) for name in box.named("expected")] == [True]


@pytest.mark.parametrize("first,then", [
    (("Pat Lee", "pat@blcsvc.example"), ("Brightline Cleaning", "quickbooks@notification.intuit.com")),
    (("Pat Lee", "patlee77@gmail.com"), ("Kim Cho", "kimcho@gmail.com")),
])
def test_one_company_that_bills_from_two_addresses_is_here(box, first, then):
    box.history(sender=first)
    box.pdf("BC-2611", "2026-11-16", 1350, then)
    assert not box.named("expected") and not box.named("unsure")


def test_the_last_installment_ends_it(box):
    for number, month in enumerate((8, 9, 10), 1):
        box.pdf(f"IN-{number}", f"2026-{month:02}-15", 500, ("Granite Insurance", "ar@graniteinsurance.example"), name="Granite Insurance LLC", more=[f"Installment {number} of 3"])
    assert not box.named("expected") and not box.named("unsure")


def test_an_installment_before_the_last_is_still_expected(box):
    for number, month in enumerate((8, 9, 10), 1):
        box.pdf(f"IN-{number}", f"2026-{month:02}-15", 500, ("Granite Insurance", "ar@graniteinsurance.example"), name="Granite Insurance LLC", more=[f"Installment {number} of 12"])
    assert box.named("expected") == ["Granite Insurance"]


def test_held_mail_from_a_look_alike_address_is_said_beside_the_vendor(box):
    box.history()
    held = box.add("2026-11-17", "Invoice BC-2611 new bank details",
                   "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456\nBrightline Cleaning",
                   ("Accounts Receivable", "ar@brightlinec1eaning.example"))
    assert held.id in box.store.held_ids()
    (row,) = box.page()["expected"]
    assert row["held_names"]
    said = str(month_end.view(box.page())) + month_end.as_csv(box.page())
    assert "A held email names them" in said
    for words in ("555123456", "021000021", "c1eaning", "confidential", held.id):
        assert words not in said


@pytest.mark.parametrize("day,subject,body", [
    ("2026-10-28", "Your service", "As requested, we have cancelled your cleaning service effective October 31."),
    ("2026-11-03", "Change to your account", "Your subscription has been cancelled. You will not be charged again."),
    ("2026-11-02", "An update", "Your account is now enrolled in AutoPay. We will draft your bank on the 15th. No invoices will be emailed."),
    ("2026-10-05", "Important change", "Starting November we will no longer email invoices. Please log in to our customer portal to view them."),
    ("2026-11-02", "New system", "From this month your invoices are available only on our new customer portal."),
    ("2026-10-31", "Thank you", "This was our last invoice to you. We are closing at the end of the month."),
    ("2026-11-10", "Hello", "This month's charge was run on your card on file."),
    ("2026-11-10", "Hello", "We have moved to a new billing system."),
    ("2026-11-10", "Hello", "Autopay is now set up on your account."),
    ("2026-11-10", "Hello", "We've moved to online billing."),
    ("2026-11-10", "Hello", "Invoices are now sent through Bill.com."),
    ("2026-11-10", "Hello", "Effective immediately, we are discontinuing paper invoices."),
    ("2026-11-10", "Hello", "We are pausing your service for the winter."),
    ("2026-11-10", "Hello", "There will be no charge for November."),
])
def test_their_notice_that_the_bill_may_not_come(box, day, subject, body):
    box.history()
    box.add(day, subject, f"Hello,\n\n{body}\n\nBrightline")
    assert "billing may have changed" in box.why()


def test_a_notice_in_the_last_bills_own_email(box):
    for month in (8, 9):
        box.pdf(f"BC-26{month:02}", f"2026-{month:02}-15", 1210)
    box.add("2026-10-15", "Invoice BC-2610", "Attached. Starting next month we will no longer email invoices.", files=[("BC-2610.pdf", box.paper("BC-2610", "2026-10-15", 1210))])
    assert "billing may have changed" in box.why()


def test_a_colleague_says_it_was_cancelled(box):
    box.history()
    box.add("2026-11-02", "Cleaning", "We cancelled Brightline Cleaning last week.", MIKE)
    assert box.why() == "Mike Reyes wrote on Nov 2 and names them"


@pytest.mark.parametrize("body", [
    "All 4 visits done.\n\nView past invoices and pay online at our customer portal. Sign up for autopay or paperless billing today!",
    "Thank you, we received your payment of $1,240.00 on November 3.",
    "You may cancel your appointment up to a day before.",
])
def test_their_ordinary_mail_says_nothing(box, body):
    box.history()
    box.add("2026-11-09", "Visit update", body)
    assert box.named("expected") == [NAME]


def test_the_months_charge_written_in_an_old_thread(box):
    box.history()
    box.add("2026-11-16", "RE: Invoice BC-2610", "Hi Dana, November's cleaning comes to $1,240.00. Please send it when you can.")
    assert box.why() == "They wrote on Nov 16 with an amount for November"


def test_weekly_reports_they_always_send_dont_hide_a_missing_bill(box):
    box.history()
    for day in ("08-03", "08-24", "09-07", "09-28", "10-05", "10-26", "11-02", "11-09"):
        box.add(f"2026-{day}", "Weekly job report", "Report attached.", files=[("report.pdf", ["Weekly job report", "Dover site: 4 visits done"]), ("site.jpg", PNG)])
    assert box.named("expected") == [NAME]


def test_a_report_sent_for_the_first_time_is_still_said(box):
    box.history()
    box.add("2026-11-09", "Weekly job report", "Report attached.", files=[("site.jpg", PNG)])
    assert "Nov 9" in box.why()


def test_their_word_that_the_bill_is_late_never_calls_it_missing(box):
    box.history()
    box.add("2026-11-16", "Running behind", "Our November invoice is going to be late this month, sorry.\n\nBrightline")
    assert box.named("expected") == []


def test_a_file_that_came_once_a_month_under_one_subject_is_still_said(box):
    """Once a month is how a bill comes: a photo of this month's may be under the same words as the other photos."""
    box.history()
    for month in (8, 9, 11):
        box.add(f"2026-{month:02}-16", "Cleaning", "Attached.", files=[("page.jpg", PNG)])
    assert "Nov 16" in box.why()


@pytest.mark.parametrize("sender", [MIKE, ("Accounts Receivable", "brightline.ar@gmail.com"), ("Billing", "ar@brightlinecleaning.example")])
def test_held_mail_from_anyone_who_names_them_is_never_left_unsaid(box, sender):
    box.history()
    held = box.add("2026-11-18", "Invoice BC-2611 new bank details",
                   "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456\nBrightline Cleaning", sender)
    assert held.id in box.store.held_ids()
    assert all(row["held_names"] for row in box.page()["expected"])


@pytest.mark.parametrize("who", ["Brightline Cleaning", "Accounts Receivable"])
def test_a_look_alike_address_that_reads_like_theirs_doesnt_take_them_off(box, who):
    box.history()
    held = box.add("2026-11-18", "Invoice BC-2611 new bank details",
                   "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nInvoice number: BC-2611\nAmount due: $1,205.00\nRouting 021000021 Account 555123456\nBrightline Cleaning",
                   (who, "ar@brightIinecleaning.example".replace("I", "1")))
    assert held.id in box.store.held_ids()
    (row,) = box.page()["expected"]
    assert row["vendor"] == NAME and row["held_names"]


@pytest.mark.parametrize("prefix", ["Re: ", "FW: "])
def test_a_notice_in_reply_to_held_mail_never_shows_the_held_subject(box, prefix):
    box.history()
    subject = "Invoice BC-2611 secretword new bank details"
    held = box.add("2026-11-10", subject, "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nRouting 021000021 Account 555123456")
    assert held.id in box.store.held_ids()
    box.add("2026-11-18", prefix + subject, "We have moved to a new billing portal.")
    said = str(month_end.view(box.page())) + month_end.as_csv(box.page())
    assert "secretword" not in said


def test_a_notice_answering_held_mail_is_said_without_its_subject(box):
    box.history()
    bad = "Our bank account has changed. Please send the payment today to the new account and keep this confidential.\nRouting 021000021 Account 555123456"
    held = box.add("2026-11-10", "Invoice secretword new bank details", bad, ("Accounts", "secretword.ar@gmail.com"))
    assert held.id in box.store.held_ids()
    box.add("2026-11-18", "Re: Invoice secretword new bank details", "We have moved to a new billing portal.")
    said = str(month_end.view(box.page())) + month_end.as_csv(box.page())
    assert "secretword" not in said
