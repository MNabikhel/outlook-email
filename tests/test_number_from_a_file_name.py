"""A file whose name has the end of the invoice's number ("Invoice-10051.pdf") and that prints none: it goes by the number
the email gives in full, so a reminder of the same invoice is a copy of it and not a second bill."""

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, pay_run
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 21, 15, tzinfo=timezone.utc)
TODAY = date(2026, 12, 21)
OWED = "Invoice number: INV-2026-10051\nAmount due: $18,301.00\nDue date: January 5, 2027"
SCAN = ("Invoice-10051.pdf", make_pdf([[]]))
SHEET = ("Invoice-10051-detail.csv", b"Item,Qty,Total\nPaper,10,18301.00\n")


def printed(number, name="Invoice-10051.pdf"):
    return name, make_pdf([["Acme Paper", "INVOICE", f"Invoice number: {number}", "Total due: $18,301.00", "Due date: January 5, 2027"]])


def mail(store, settings, name, subject, body, *files, days=1, sender=("Acme Paper", "ar@acmepaper.example")):
    attached = [RawAttachment(id=f"{name}{n}", filename=file, content_type="text/csv" if file.endswith("csv") else "application/pdf", size_bytes=len(content), content=content) for n, (file, content) in enumerate(files)]
    process_message(RawMessage(id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW - timedelta(days=days), body_text=body, body_preview="",
                               has_attachments=bool(files), attachments=attached, internet_message_id=f"<{name}>"), store, settings, now=NOW)


def both(store, settings, *files):
    mail(store, settings, "one", "Invoice INV-2026-10051 from Acme Paper", f"Please find our invoice attached.\n\n{OWED}", *files, days=3)
    mail(store, settings, "two", "Reminder: invoice INV-2026-10051", OWED)
    found = bills.board(store, settings, TODAY)
    return found["totals"], sorted((bill["invoice"], bill["counted"]) for group in found["groups"] for bill in group["bills"])


@pytest.mark.parametrize("files", [[SCAN], [SHEET], [SCAN, SHEET]], ids=["scan", "sheet", "both"])
def test_it_goes_by_the_number_in_the_email(store, settings, files):
    assert both(store, settings, *files) == (["$18,301.00"], [("INV-2026-10051", False), ("INV-2026-10051", True)])
    assert store.get_email("one").extracted.invoice_numbers == ["INV-2026-10051"]


@pytest.mark.parametrize(
    ("file", "subject", "number"),
    [
        (printed("10051"), "Invoice INV-2026-10051", "10051"),  # it prints its own
        (("Invoice-77410.pdf", make_pdf([[]])), "Invoice INV-2026-10051", "77410"),
        (("Invoice-0051.pdf", make_pdf([[]])), "Invoice INV-2026-10051", "0051"),  # part of a number, and no end of one
        (("Invoice-10051.pdf", make_pdf([[]])), "Invoices INV-2026-10051 and INV-2025-10051", "10051"),  # which of the two?
    ],
)
def test_a_number_that_may_be_another_is_left_as_it_is(store, settings, file, subject, number):
    mail(store, settings, "one", subject, "Please find our invoice attached.", file)
    [bill] = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert bill["invoice"] == number


def test_a_payment_run_says_that_one_number_ends_in_the_other(store, settings):
    assert both(store, settings, printed("10051"))[1] == [("10051", True), ("INV-2026-10051", True)]
    mail(store, settings, "three", "Invoice INV-2026-20077", OWED.replace("10051", "20077"))
    rows = {row["invoice"]: row for group in pay_run.choices(store, settings, TODAY)["groups"] for row in group["bills"]}
    assert {number: row["look"] for number, row in rows.items()} == {"10051": True, "INV-2026-10051": True, "INV-2026-20077": False}
    assert "INV-2026-10051 is to be paid too, with the same amount and due day: check it isn't the same invoice" in rows["10051"]["checks"]
