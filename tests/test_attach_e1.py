"""More bills read wrong or not at all, each by why."""

from __future__ import annotations

from datetime import date, datetime, timezone

import conftest
import pytest

from controller_inbox import bills, invoices
from controller_inbox.extract import extract_fields
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store

AS_OF = date(2026, 12, 22)


def _fields(text):
    return extract_fields(text, as_of=AS_OF)


@pytest.mark.parametrize("label", ["Retainage now due", "Retention now due", "Retainage now payable"])
def test_the_retainage_now_due_is_what_to_pay_not_the_contract(label):
    text = f"Invoice HB-77\n\nContract completed | $51,000.00\nPreviously paid | $45,900.00\n{label} | $5,100.00"
    assert _fields(text).payable == 5100.0


def test_a_retainage_line_on_an_application_is_not_what_is_due():
    text = "Invoice HB-78\nCurrent payment due: $8,000.00\nRetainage due: $1,200.00"
    assert _fields(text).payable == 8000.0


def test_an_application_date_is_the_bills_own_day():
    text = "APPLICATION NO: 2 PERIOD TO: 11/30/2026 APPLICATION DATE: 12/03/2026\nPayment due within 30 days of application date."
    assert invoices.invoice_date(text, AS_OF) == date(2026, 12, 3)
    assert invoices.terms_due(text, AS_OF)[0] == date(2027, 1, 2)


def test_a_day_in_the_cell_after_the_number_is_the_bills_day():
    text = "NORTHSIDE HOIST SERVICE: Lifting and rigging work | Invoice NH-204: 12/03/2026\nTerms: 2% 10 days, net 30."
    assert invoices.invoice_date(text, AS_OF, "NH-204") == date(2026, 12, 3)
    assert invoices.terms_due(text, AS_OF, "NH-204")[0] == date(2027, 1, 2)


def test_a_due_day_written_after_the_number_is_not_the_bills_day():
    text = "Please pay invoice NH-204: 12/30/2026 is the last day."
    assert invoices.invoice_date(text, AS_OF, "NH-204") is None


def _listed(tmp_path, filename, data, subject="Papers", sender="Lee Vance <lee@vancepipe.invented.example>", body="Attached."):
    now = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
    message = RawMessage(
        id="e1", subject=subject, sender_name=sender.split(" <")[0], sender_email=sender.split("<")[1][:-1], received_at=now, body_text=body,
        body_preview="", has_attachments=True, internet_message_id="<e1@x>",
        attachments=[RawAttachment(id="a1", filename=filename, content_type="", size_bytes=len(data), content=data)],
    )
    settings = conftest._test_settings(tmp_path)
    settings.ensure_data_dir()
    store = Store(settings.db_path)
    process_message(message, store, settings, now=now)
    return [one for group in bills.board(store, settings, AS_OF)["groups"] for one in group["bills"]]


def test_a_pay_request_sheet_is_listed_with_what_is_due_this_time(tmp_path):
    rows = (
        "Vance Pipe Works LLC\nPayment Request #2,,Date,12/07/2026\nJob: Mill Row,,Terms,Net 30\n"
        "Item,Contract,Earned,This request\nTrench,\"40,000.00\",\"20,000.00\",\"12,000.00\"\n"
        "Total,\"90,000.00\",\"20,000.00\",\"12,000.00\"\nNET DUE THIS REQUEST,,,\"11,400.00\"\n"
    )
    listed = _listed(tmp_path, "request2.csv", rows.encode(), subject="Mill Row payment request 2")
    assert [(one["amount"], one["due"]) for one in listed] == [(11400.0, "2027-01-06")]


def test_a_scan_that_runs_charge_and_invoice_together_is_listed(tmp_path):
    page = (
        "PINE HOLLOW LUMBER\nCHARGEINVOICE PH-20931\n12/18/2026\n2x6 STUD 20 @6.00 120.00\n"
        "SUBTOTAL 120.00 TAX 9.90\nTOTAL 129.90\nCHARGETOACCOUNT-NOT PAID\n"
    )
    listed = _listed(tmp_path, "ticket.txt", page.encode(), subject="ticket from the yard", body="For AP, on account.")
    assert [one["amount"] for one in listed] == [129.9]


def test_a_notice_that_says_there_is_nothing_to_pay_with_it_is_not_listed(tmp_path):
    body = "From January the lift rate goes from $210.00 to $225.00. Nothing to pay with this notice; see your January invoice."
    assert _listed(tmp_path, "rates.txt", b"Holiday hours\n", subject="New rates", body=body) == []


@pytest.mark.parametrize("line", ["Total due $318.40 on 2027-01-08", "Amount due $318.40 on January 8, 2027"])
def test_the_day_after_the_sum_that_is_due_is_read(line):
    assert _fields(f"Invoice TL-55\n{line}").due_dates == ["2027-01-08"]


def test_the_day_a_sum_was_paid_or_billed_is_not_the_due_day():
    assert _fields("Invoice TL-56\nTotal paid $318.40 on 2027-01-08").due_dates == []


@pytest.mark.parametrize("text, name", [
    ('Workbook with 1 sheet: "Req"\n\n[sheet "Req" A1:D4]\n(3 rows with data)\nA1: Vance Pipe Works LLC\nA2: Request #2 | C2: Date | D2: 12/07/2026', "Vance Pipe Works LLC"),
    ("APPLICATION FOR PAYMENT TO: Harbor Ridge Builders FROM SUBCONTRACTOR: Vance Pipe Works LLC, 4 Mill Row CONTRACT FOR: Piping", "Vance Pipe Works LLC"),
])
def test_the_vendor_of_a_pay_request_is_read(text, name):
    assert invoices.vendor_name(text, {"harborridge.example"}) == name


def test_the_users_own_company_as_subcontractor_is_no_vendor():
    text = "APPLICATION FOR PAYMENT FROM SUBCONTRACTOR: Harbor Ridge Builders Inc, 4 Mill Row"
    assert invoices.vendor_name(text, {"harborridge.example"}) == ""
