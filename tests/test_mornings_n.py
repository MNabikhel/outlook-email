"""An AP clerk's week at a builder: what the pages said, checked against what came."""

from __future__ import annotations

from datetime import date, datetime, timezone
from io import BytesIO

import openpyxl
import pytest

from controller_inbox import bills_asked, on_hold, services, statements
from controller_inbox.demo import make_pdf
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store


def _workbook(name: str, rows: list) -> RawAttachment:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    data = BytesIO()
    book.save(data)
    return RawAttachment(name, name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", len(data.getvalue()), data.getvalue())


def test_a_statement_that_lists_invoice_numbers_is_a_vendors_not_the_banks(store: Store, settings):
    sheet = _workbook("Cobalt-statement-Feb.xlsx", [
        ["Cobalt Lumber Statement"], ["Account: Ridge Builders"], ["Statement Date: 02/28/2027"],
        ["Invoice No", "Date", "Job", "Amount"],
        ["CL-88050", "01/15/2027", "Maple Court", 2100.00], ["CL-88121", "02/26/2027", "Maple Court", 12480.00],
        ["Total Due", "", "", 14580.00],
    ])
    message = RawMessage(
        id="m1", subject="Cobalt Lumber statement - February", sender_name="Cobalt Lumber", sender_email="billing@cobaltlumber.com",
        received_at=datetime(2027, 3, 1, 8, tzinfo=timezone.utc), body_text="Attached is your February statement. Please review.",
        body_preview="", has_attachments=True, attachments=[sheet],
    )
    email = process_message(message, store, settings)
    assert email.category == DocumentType.VENDOR_STATEMENT


def _mail(store, settings, mail_id: str, subject: str, body: str, sender: str, name: str, *files: RawAttachment):
    message = RawMessage(
        id=mail_id, subject=subject, sender_name=name, sender_email=sender, received_at=datetime(2027, 3, 1, 8, tzinfo=timezone.utc),
        body_text=body, body_preview="", has_attachments=bool(files), attachments=list(files),
    )
    return process_message(message, store, settings, now=datetime(2027, 3, 3, 9, tzinfo=timezone.utc))


@pytest.mark.parametrize("question", ["what is on hold?", "who said OK to pay?"])
def test_a_bill_that_came_twice_is_one_bill_when_the_chat_counts_what_is_held_or_has_an_ok(store: Store, settings, question):
    settings.mailbox = "ap@ours.example"
    pdf = make_pdf([["Cobalt Lumber", "INVOICE", "Invoice No: CL-88122", "Total Due: $3,215.60", "Due Date: 03/05/2027"]])
    for mail_id, subject in (("b1", "Invoice CL-88122"), ("b2", "Reminder: CL-88122")):
        file = RawAttachment(mail_id, "CL-88122.pdf", "application/pdf", len(pdf), pdf)
        _mail(store, settings, mail_id, subject, "Attached is invoice CL-88122.", "billing@cobaltlumber.com", "Cobalt Lumber", file)
    word = "Please hold Cobalt CL-88122." if "hold" in question else "OK to pay Cobalt CL-88122."
    _mail(store, settings, "w", "Lumber", word, "luis@ours.example", "Luis Romero")
    stands = bills_asked.look(store, settings, question, date(2027, 3, 3))
    said = bills_asked.answer("", stands, {row["id"]: n for n, row in enumerate(stands.rows, 1)})
    assert len(stands.rows) == 1, said
    assert "This bill" in said


def test_the_digest_says_that_an_invoice_to_enter_is_another_copy(store: Store, settings):
    settings.mailbox = "ap@ours.example"
    pdf = make_pdf([["Cobalt Lumber", "INVOICE", "Invoice No: CL-88122", "Total Due: $3,215.60", "Due Date: 03/05/2027"]])
    for mail_id, subject in (("b1", "Invoice CL-88122"), ("b2", "Reminder: CL-88122")):
        file = RawAttachment(mail_id, "CL-88122.pdf", "application/pdf", len(pdf), pdf)
        _mail(store, settings, mail_id, subject, "Attached is invoice CL-88122.", "billing@cobaltlumber.com", "Cobalt Lumber", file)
    services.write_digest(store, settings, date(2027, 3, 2), datetime(2027, 3, 2, 9, tzinfo=timezone.utc))
    cards = {card["id"]: card for card in services.digest_view(store, date(2027, 3, 2))["payload"]["invoices_to_enter"]}
    assert sorted("Another copy" in card.get("mark", "") for card in cards.values()) == [False, True]


def test_a_statement_that_calls_a_pay_application_app_3_finds_it(store: Store, settings):
    pdf = make_pdf([["Pine Electric", "APPLICATION AND CERTIFICATE FOR PAYMENT", "Application No: 3", "Application Date: 02/25/2027", "Project: 2402 Cedar Yard",
                     ["1. Original contract sum", "$120,000.00"], ["4. Total completed and stored to date", "$90,000.00"], ["5. Retainage (10%)", "$9,000.00"],
                     ["6. Total earned less retainage", "$81,000.00"], ["7. Less previous certificates for payment", "$35,100.00"],
                     ["8. Current payment due", "$45,900.00"], "Payment due: 03/10/2027"]])
    _mail(store, settings, "app", "Pay Application #3 - Cedar Yard", "Attached is pay application 3.", "ap@pineelectric.com", "Pine Electric",
          RawAttachment("app", "PayApp3.pdf", "application/pdf", len(pdf), pdf))
    sheet = _workbook("Pine-statement.xlsx", [["Pine Electric Statement"], ["Statement Date: 03/04/2027"], ["Invoice No", "Date", "Amount"], ["APP-3", "02/25/2027", 45900.00], ["Total Due", "", 45900.00]])
    email = _mail(store, settings, "stmt", "Pine Electric statement", "Statement attached.", "ap@pineelectric.com", "Pine Electric", sheet)
    found = statements.check(store, settings, email, date(2027, 3, 3))
    assert [(row["number"], row["state"]) for row in found["rows"]] == [("APP-3", statements.SAME)]


def test_the_bill_whose_copy_gives_an_earlier_day_is_still_the_one_to_enter(store: Store, settings):
    settings.mailbox = "ap@ours.example"
    for n, (mail_id, subject, due) in enumerate((("b1", "Invoice CL-88122", "03/20/2027"), ("b2", "Reminder: CL-88122", "03/05/2027"))):
        pdf = make_pdf([["Cobalt Lumber", "INVOICE", "Invoice No: CL-88122", "Total Due: $3,215.60", f"Due Date: {due}"]])
        message = RawMessage(
            id=mail_id, subject=subject, sender_name="Cobalt Lumber", sender_email="billing@cobaltlumber.com",
            received_at=datetime(2027, 3, 1, 8 + n, tzinfo=timezone.utc), body_text="Attached is invoice CL-88122.", body_preview="",
            has_attachments=True, attachments=[RawAttachment(mail_id, "CL-88122.pdf", "application/pdf", len(pdf), pdf)],
        )
        process_message(message, store, settings, now=datetime(2027, 3, 2, 9, tzinfo=timezone.utc))
    services.write_digest(store, settings, date(2027, 3, 2), datetime(2027, 3, 2, 9, tzinfo=timezone.utc))
    cards = services.digest_view(store, date(2027, 3, 2))["payload"]["invoices_to_enter"]
    assert sorted("Another copy of a bill" in card.get("mark", "") for card in cards) == [False, True]
    titles = sorted(task.title.startswith("Another copy") for task in on_hold.titled(store, store.tasks_of("invoice")))
    assert titles == [False, True]
