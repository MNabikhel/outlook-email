"""Bills to pay (bills.py): the invoices not marked done, by when they are due, with what each week adds up to; and the
currency an amount is printed in, which its totals and every page say."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, cancelled, fraud, invoices, on_hold, services
from controller_inbox.demo import make_pdf
from controller_inbox.extract import currencies_in, extract_fields
from controller_inbox.models import ActionItem, ActionStatus, DocumentType, ExtractedFields, Importance, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.teach import with_taught
from controller_inbox.web import create_app
from helpers import PAGE

TODAY = date(2026, 9, 22)  # a Tuesday
NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)


def _bill(store, settings, number, body, *, sender="ap@harbor.example", name="Harbor Packaging", days=1, subject="", files=()):
    raw = RawMessage(
        id=f"b-{number}-{days}-{len(files)}", subject=subject or f"Invoice {number}", sender_name=name, sender_email=sender,
        received_at=NOW - timedelta(days=days), body_text=f"Invoice number: {number}\n{body}", body_preview="", has_attachments=bool(files),
        attachments=list(files), internet_message_id=f"<{number}-{days}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


def _groups(store, settings, today=TODAY):
    found = bills.board(store, settings, today)
    return found, {group["key"]: [bill["invoice"] for bill in group["bills"]] for group in found["groups"]}


# The currency of an amount -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, amount, said",
    [
        ("Total: €12,400.00", 12400.0, "€12,400.00"),
        ("Total due 1.234,50 EUR", 1234.5, "€1,234.50"),
        ("Amount due: £4,250.00 net 30", 4250.0, "£4,250.00"),
        ("Total: CA$2,210.75", 2210.75, "CA$2,210.75"),
        ("Amount due C$1,200", 1200.0, "CA$1,200.00"),
        ("Total: $980.00 CAD", 980.0, "CA$980.00"),
        ("All amounts are in Canadian dollars.\nTotal: $980.00", 980.0, "CA$980.00"),
        ("Currency: EUR\nTotal: 980.00", 980.0, "€980.00"),
        ("Subtotal €900.00\nTotal: 980.00", 980.0, "€980.00"),
        ("Total: $980.00", 980.0, "$980.00"),
        ("Total: USD 980.00", 980.0, "$980.00"),
        ("Total: 980.00", 980.0, "$980.00"),
    ],
)
def test_an_amount_is_shown_in_the_currency_it_is_printed_in(text, amount, said):
    fields = extract_fields(text, as_of=TODAY)
    assert fields.primary_amount == amount and fields.primary_amount_text == said
    assert currencies_in(text) == fields.currencies


def test_a_drawing_program_is_not_canadian_dollars():
    assert extract_fields("The CAD 2024 drawings are attached.", as_of=TODAY).amounts == []


def test_a_total_you_showed_has_the_currency_of_the_other_amounts():
    fields = extract_fields("Net €900.00, VAT €180.00", as_of=TODAY)
    assert with_taught(fields, "total", "1080.0", by="you").primary_amount_text == "€1,080.00"
    mixed = ExtractedFields(amounts=[10.0, 20.0], currencies={"10.00": "EUR"})
    assert with_taught(mixed, "total", "30.0", by="you").primary_amount_text == "$30.00", "no one currency to go by"


def test_every_page_says_the_currency(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    email = _bill(store, settings, "KM-20931", "Total: €12,400.00\nDue date: September 24, 2026", name="Kessler", sender="r@kessler.example")
    assert any("€12,400.00" in action.title for action in email.actions) and "€12,400.00" in (email.summary or "")
    client = TestClient(create_app(settings, store), headers=PAGE)
    for path in ("/", f"/inbox/{email.id}", "/inbox", "/coding", "/bills", "/api/mail", f"/api/mail/{email.id}", "/api/focus", "/api/bills"):
        text = client.get(path).text
        assert "€12,400.00" in text and "$12,400.00" not in text, path


def test_mail_read_by_an_older_version_gets_its_currency(store, settings):
    from controller_inbox import links

    _bill(store, settings, "KM-101", "Total: €12,400.00")
    _bill(store, settings, "US-101", "Total: $75.00", sender="a@us.example")
    with store.connect() as conn:  # as an older version stored them
        conn.execute("UPDATE emails SET extracted = json_remove(extracted, '$.currencies')")
    emails = {e.extracted.primary_invoice: e for e in store.list_emails()}
    assert emails["KM-101"].extracted.primary_amount_text == "$12,400.00"
    links.catch_up(store, settings)
    emails = {e.extracted.primary_invoice: e for e in store.list_emails()}
    assert [emails[k].extracted.primary_amount_text for k in ("KM-101", "US-101")] == ["€12,400.00", "$75.00"]


# The bills ---------------------------------------------------------------------------------------------


def test_bills_are_grouped_by_the_week_they_are_due_and_added_up_a_currency_at_a_time(store, settings):
    _bill(store, settings, "A-101", "Amount due: $100.10\nDue date: September 18, 2026")
    _bill(store, settings, "A-102", "Amount due: $200.20\nDue date: September 22, 2026")
    _bill(store, settings, "A-103", "Amount due: €300.00\nDue date: September 27, 2026")  # Sunday, still this week
    _bill(store, settings, "A-104", "Amount due: $400.00\nDue date: September 28, 2026")
    _bill(store, settings, "A-105", "Amount due: $500.00\nDue date: October 5, 2026")
    _bill(store, settings, "A-106", "Amount due: $600.00")
    _bill(store, settings, "A-107", "Amount due: $700.00\nDue date: August 1, 2026", days=60)
    found, groups = _groups(store, settings)
    assert groups == {
        "overdue": ["A-101"], "this_week": ["A-102", "A-103"], "next_week": ["A-104"], "after": ["A-105"], "undated": ["A-106"], "hold": [], "old": ["A-107"],
    }
    assert {g["key"]: g["totals"] for g in found["groups"]}["this_week"] == ["$200.20", "€300.00"]
    assert found["totals"] == ["$1,800.30", "€300.00"], "what was due more than 30 days ago isn't in it"
    assert found["count"] == 6 and found["old"] == 1


def test_a_bill_leaves_when_it_is_marked_done_and_stays_while_it_is_put_away(store, settings):
    from controller_inbox import later

    email = _bill(store, settings, "A-101", "Amount due: $100.00\nDue date: September 25, 2026")
    later.put_away(store, email.id, "2026-09-24", TODAY)
    assert bills.board(store, settings, TODAY)["groups"][1]["bills"][0]["later"] == "Thu Sep 24", "a bill is still owed meanwhile"
    store.set_done(email.id, True)
    assert bills.board(store, settings, TODAY)["count"] == 0


def test_terms_give_the_day_when_no_due_date_is_printed(store, settings):
    _bill(store, settings, "T-101", "Invoice date: September 1, 2026\nPayment terms: Net 30\nTotal: $10.00", days=20)
    _bill(store, settings, "T-102", "Terms: net 15\nTotal: $20.00", days=2)
    _bill(store, settings, "T-103", "Payable on receipt.\nTotal: $30.00", days=0)
    _bill(store, settings, "T-104", "Net 30 or net 45 with approval.\nTotal: $40.00")
    _bill(store, settings, "T-105", "Weight net 30 kg.\nTotal: $50.00")
    found = {b["invoice"]: (b["due"], b["due_note"]) for g in bills.board(store, settings, TODAY)["groups"] for b in g["bills"]}
    assert found == {
        "T-101": ("2026-10-01", "Net 30 from Sep 1"), "T-102": ("2026-10-05", "Net 15 from the day it came"), "T-103": ("2026-09-22", "Due on receipt"),
        "T-104": ("", ""), "T-105": ("", ""),
    }


def test_a_bill_they_say_is_past_due_is_overdue_everywhere(store, settings):
    from controller_inbox.digest import build_digest

    email = _bill(store, settings, "P-101", "This invoice is 41 days past due.\nTotal: $10.00")
    found, by_group = _groups(store, settings)
    assert by_group["overdue"] == ["P-101"] and found["groups"][0]["bills"][0]["due_note"] == "They say 41 days past due"
    task = next(task for task in email.actions if task.source == "invoice")
    assert task.due_date == email.due_day == "2026-08-11" and task.detail.endswith("Due Aug 11, 2026 (They say 41 days past due).")
    assert len(build_digest(store, as_of=TODAY, generated_at=NOW, tz=settings.tz)["overdue_actions"]) == 1


def test_a_bill_with_no_day_says_so(store, settings):
    email = _bill(store, settings, "P-102", "Total: $10.00")
    assert next(task for task in email.actions if task.source == "invoice").detail == "Vendor invoice ready for AP. No due date on it."


def test_a_reminder_of_an_invoice_you_reported_as_fraud_is_not_counted(store, settings):
    def mail(name, subject, body, *, address="ar@tricounty.example", hours=0):
        raw = RawMessage(
            id=name, subject=subject, sender_name="Tricounty Electrical", sender_email=address, received_at=NOW - timedelta(days=2) + timedelta(hours=hours),
            body_text=body, body_preview="", has_attachments=False, attachments=[],
        )
        return process_message(raw, store, settings, now=NOW)

    mail("bill", "Invoice TR-1740", "Invoice number: TR-1740\nAmount due: $33,695.41\nDue date: January 9, 2027")
    mail("late", "Past due: TR-1740", "Invoice TR-1740 for $33,695.41 is past due. When can we expect payment?", hours=3)
    today = NOW.date()
    assert bills.board(store, settings, today)["totals"] == ["$33,695.41"]
    services.fraud_verdict(store, settings, "bill", "fraud", now=NOW)
    found = bills.board(store, settings, today)
    assert found["totals"] == [] and [bill["invoice"] for bill in found["held"]] == ["TR-1740"]
    (late,) = [bill for group in found["groups"] for bill in group["bills"]]
    assert late["note"] == "The invoice it asks about is held as possible fraud: not added up"


def test_another_copy_is_counted_once_and_a_different_amount_or_a_paid_one_is_pointed_out(store, settings):
    first = _bill(store, settings, "D-100", "Amount due: $100.00\nDue date: September 25, 2026", days=5)
    _bill(store, settings, "D-100", "Amount due: $100.00\nDue date: September 25, 2026", days=1, subject="Second notice: invoice D-100")
    _bill(store, settings, "D-200", "Amount due: $50.00\nDue date: September 25, 2026", days=3)
    _bill(store, settings, "D-200", "Amount due: $55.00\nDue date: September 25, 2026", days=2, subject="Corrected invoice D-200")
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$155.00"] and found["uncounted"] == 2
    notes = {(b["invoice"], b["subject"]): (b["counted"], b["note"]) for g in found["groups"] for b in g["bills"]}
    assert notes[("D-100", "Invoice D-100")] == (True, "")
    assert notes[("D-100", "Second notice: invoice D-100")] == (False, "Another copy, counted once")
    assert notes[("D-200", "Corrected invoice D-200")] == (True, "")
    assert notes[("D-200", "Invoice D-200")] == (False, "Replaced by the corrected one of Sep 20: not added up")
    # The first is paid and marked done: its copy, which was here then, is no more to pay than it was.
    store.set_done(first.id, True)

    def left():
        return [(b["counted"], b["note"]) for g in bills.board(store, settings, TODAY)["groups"] for b in g["bills"] if b["invoice"] == "D-100"]

    assert left() == [(False, "Another copy of one you marked done: not added up")]
    # One that comes after that may ask for the money again, and so may one with another amount.
    marked = "You marked an email with this invoice number done: check it isn't paid already"
    with store.connect() as conn:
        conn.execute("UPDATE emails SET done_at = ? WHERE id = ?", ((NOW - timedelta(days=3)).isoformat(), first.id))
    assert left() == [(True, marked)]
    with store.connect() as conn:
        conn.execute("UPDATE emails SET done_at = ? WHERE id = ?", (NOW.isoformat(), first.id))
    _bill(store, settings, "D-100", "Amount due: $103.00\nDue date: September 25, 2026", days=2, subject="Invoice D-100 with late fee")
    assert (True, marked) in left()


def test_an_email_with_several_invoices_is_a_bill_for_each(store, settings):
    def file(number, amount):
        text = f"INVOICE\nHarbor Packaging\nBill to: Acme\nRemit to: Harbor Packaging\nInvoice number: {number}\nAmount due: ${amount}\nDue date: September 24, 2026\nPayment terms: Net 30"
        return RawAttachment(id=number, filename=f"{number}.txt", content_type="text/plain", size_bytes=len(text), content=text.encode())

    email = _bill(store, settings, "M-1001", "Three invoices attached.", files=[file("M-1001", "10.00"), file("M-1002", "20.00"), file("M-1003", "30.00")])
    assert {att.document_type for att in email.attachments} == {DocumentType.AP_INVOICE}
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$60.00"] and sorted(b["file"] for b in found["groups"][1]["bills"]) == ["M-1001.txt", "M-1002.txt", "M-1003.txt"]


def test_an_invoice_that_says_nothing_is_due_is_not_added_up(store, settings):
    _bill(store, settings, "P-101", "Total: $80.00\nPaid by card.\nBalance due: $0.00\nDue date: September 24, 2026")
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == [] and [b["note"] for b in found["groups"][1]["bills"]] == ["It says nothing is due"]


def test_held_mail_is_never_added_up_and_the_bill_it_names_says_so(store, settings):
    _bill(store, settings, "RE-4471", "Amount due: $8,450.00\nDue date: September 25, 2026")
    scam = _bill(
        store, settings, "RE-4471", "Our bank account has changed. Update our remittance information and wire $8,450.00 today to the new account.\n"
        "Routing number 021000021, account number 9876543210. Do not call.", sender="billing@harbor-pay.example", days=0,
        subject="URGENT: updated bank details for invoice RE-4471",
    )
    assert fraud.attachments_locked(scam)
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$8,450.00"] and [b["id"] for b in found["held"]] == [scam.id]
    assert [b["warned"] for b in found["groups"][1]["bills"]] == [True]
    rows = list(csv.DictReader(io.StringIO(bills.as_csv(found))))
    assert [(row["when"], row["in_total"]) for row in rows] == [("This week", "yes"), ("Held", "no")]
    assert "verify by phone" in rows[1]["note"] and "021000021" not in bills.as_csv(found)


@pytest.mark.parametrize("how", ["forward", "attached"])
@pytest.mark.parametrize("own", [False, True])
def test_a_held_invoice_a_colleague_passes_on_is_not_to_pay_either(store, settings, how, own):
    """Forwarded with its file, or attached as an email: the invoice is the held email's, whoever sends it on. A bill
    of the colleague's own beside it is counted."""
    from email.message import EmailMessage

    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    theirs = b"INVOICE\nInvoice number: INV-90210\nDue date: September 25, 2026\nTotal due $73,415.22"
    ours = b"INVOICE\nInvoice number: LX-4410\nDue date: September 25, 2026\nTotal due $1,250.00"
    asks = "Our invoice is attached. Our bank details have changed: please pay the new account 5566773322."
    write_msg(settings.inbox_incoming / "b.msg", "Invoice INV-90210", asks, sender_name="Dana Ortiz", sender_email="dana@northwind-payments.net",
              sent=datetime(2026, 9, 21, 14, tzinfo=timezone.utc), message_id="<q1@x.net>", attachments=[("invoice.txt", theirs, "text/plain")])
    if how == "forward":
        files = [("invoice.txt", theirs, "text/plain")] + ([("lee.txt", ours, "text/plain")] if own else [])
        write_msg(settings.inbox_incoming / "c.msg", "FW: Invoice INV-90210", "Please process.\n\nFrom: Dana Ortiz <dana@northwind-payments.net>\n"
                  f"Subject: Invoice INV-90210\n\n{asks}", sender_name="Priya Raman", sender_email="priya@taz.com",
                  sent=datetime(2026, 9, 22, 14, tzinfo=timezone.utc), message_id="<q2@taz.com>", attachments=files)
    else:
        inner = EmailMessage()
        inner["From"], inner["Subject"] = "Dana Ortiz <dana@northwind-payments.net>", "Invoice INV-90210"
        inner.set_content(asks)
        inner.add_attachment(theirs, maintype="text", subtype="plain", filename="invoice.txt")
        outer = EmailMessage()
        outer["From"], outer["Subject"], outer["Message-ID"] = "Priya Raman <priya@taz.com>", "Invoice for payment", "<q2@taz.com>"
        outer["Date"] = "Tue, 22 Sep 2026 10:00:00 -0400"
        outer.set_content("Please process the attached.")
        outer.add_attachment(inner)
        if own:
            outer.add_attachment(ours, maintype="text", subtype="plain", filename="lee.txt")
        (settings.inbox_incoming / "c.eml").write_bytes(outer.as_bytes())
    ingest_folder(store, settings)
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == (["$1,250.00"] if own else []) and found["count"] == (1 if own else 0)
    assert [bill["invoice"] for bill in found["held"]] == ["INV-90210"]


def test_the_long_past_due_are_marked_done_together_and_put_back(store, settings, monkeypatch):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: TODAY)
    old = [_bill(store, settings, f"O-{n}00", f"Amount due: $1{n}.00\nDue date: July {n}, 2026", days=80) for n in (1, 2)]
    _bill(store, settings, "N-101", "Amount due: $5.00\nDue date: September 25, 2026")
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert client.get("/api/bills").json()["old"] == 2
    said = client.post("/api/bills/old/done", json={}).json()
    assert sorted(bill["id"] for bill in said["bills"]) == sorted(email.id for email in old) and client.get("/api/bills").json()["old"] == 0
    client.post("/api/bills/old/done", json={"undo": said["bills"]})
    found = client.get("/api/bills").json()
    assert found["old"] == 2 and found["count"] == 1
    page = client.get("/bills").text
    assert "Mark all 2 done" in page and "$5.00" in page
    assert client.post("/bills/old/done", follow_redirects=False).headers["location"] == "/bills?notice=bills-cleared"
    assert services.clear_old_bills(store, settings, TODAY) == []


def test_the_spreadsheet_download_reads_in_excel_and_runs_no_formula(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    _bill(store, settings, "X-101", "Amount due: €5.00", name="=HYPERLINK(1)")
    reply = TestClient(create_app(settings, store)).get("/bills.csv")
    assert reply.content.startswith(b"\xef\xbb\xbf") and "closedesk-bills.csv" in reply.headers["content-disposition"]
    row = next(csv.DictReader(io.StringIO(reply.content.decode("utf-8-sig"))))
    assert row["vendor"] == "'=HYPERLINK(1)" and (row["amount"], row["currency"]) == ("5.00", "EUR")


def test_the_sample_has_its_bills(client):
    found = client.get("/api/bills", headers=PAGE).json()
    assert found["totals"] == ["$14,830.00"] and found["uncounted"] == 1, "INV-10482 came twice"


# One bill of several ---------------------------------------------------------------------------------------


def _file(number, amount, *, vendor="Harbor Packaging", due="September 24, 2026", name=""):
    lines = [vendor, "INVOICE", "Bill to: Acme Builders", *([f"Invoice number: {number}"] if number else []), f"Amount due: ${amount}", *([f"Due date: {due}"] if due else []), "Please remit payment to the address above."]
    text = "\n".join(lines)
    return RawAttachment(id=name or number, filename=name or f"{number}.txt", content_type="text/plain", size_bytes=len(text), content=text.encode())


def _three(store, settings):
    return _bill(store, settings, "M-1001", "Three invoices attached.", files=[_file("M-1001", "10.00"), _file("M-1002", "20.00"), _file("M-1003", "30.00")])


def _to_pay(store, settings):
    return {bill["invoice"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}


def _open(store, email):
    return sorted(task.title for task in store.get_email(email.id).actions if task.source == "invoice" and task.status.value == "open")


def _mark(store, settings, bill, mark):
    return services.mark_bill(store, settings, bill["id"], bill["key"], mark, TODAY)


def test_done_on_one_of_several_bills_is_about_that_one(store, settings):
    email = _three(store, settings)
    rows = _to_pay(store, settings)
    assert sorted(rows) == ["M-1001", "M-1002", "M-1003"]
    said = _mark(store, settings, rows["M-1002"], "done")
    assert (said["email_done"], said["left"], said["tasks"]) == (False, 2, 1)
    assert sorted(_to_pay(store, settings)) == ["M-1001", "M-1003"] and email.id not in store.done_ids()
    assert _open(store, email) == ["Code and enter invoice M-1001 ($10.00)", "Code and enter invoice M-1003 ($30.00)"]
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$40.00"] and [(bill["invoice"], bill["mark"]) for bill in found["off"]] == [("M-1002", "done")]

    # Put back, it is as it was; the others weren't touched.
    _mark(store, settings, found["off"][0], "")
    assert bills.board(store, settings, TODAY)["totals"] == ["$60.00"] and len(_open(store, email)) == 3


def test_the_email_is_done_with_its_last_bill_and_undo_takes_back_that_one(store, settings):
    email = _three(store, settings)
    rows = _to_pay(store, settings)
    for number in ("M-1001", "M-1002"):
        assert not _mark(store, settings, rows[number], "done")["email_done"]
    last = _mark(store, settings, rows["M-1003"], "done")
    assert last["email_done"] and last["left"] == 0 and email.id in store.done_ids() and _to_pay(store, settings) == {}
    _mark(store, settings, rows["M-1003"], "")
    assert sorted(_to_pay(store, settings)) == ["M-1003"] and email.id not in store.done_ids()
    assert _open(store, email) == ["Code and enter invoice M-1003 ($30.00)"]


def test_undo_on_a_bill_done_with_its_whole_email_leaves_the_others_done(store, settings):
    email = _three(store, settings)
    rows = _to_pay(store, settings)
    store.set_done(email.id, True)  # from the inbox
    _mark(store, settings, rows["M-1001"], "")
    assert sorted(_to_pay(store, settings)) == ["M-1001"] and _open(store, email) == ["Code and enter invoice M-1001 ($10.00)"]


def test_an_email_with_one_bill_is_done_with_it(store, settings):
    email = _bill(store, settings, "A-101", "Amount due: $100.00\nDue date: September 25, 2026")
    said = _mark(store, settings, _to_pay(store, settings)["A-101"], "done")
    assert said["email_done"] and email.id in store.done_ids() and store.bill_marks([email.id]) == {}
    _mark(store, settings, {"id": email.id, "key": ""}, "")
    assert email.id not in store.done_ids() and list(_to_pay(store, settings)) == ["A-101"] and len(_open(store, email)) == 1


def test_not_a_bill_is_taken_off_and_stays_off_when_the_mail_is_read_again(store, settings):
    receipt = _bill(store, settings, "R-101", "Amount due: $80.00\nDue date: September 25, 2026", files=[_file("R-101", "80.00")])
    said = _mark(store, settings, _to_pay(store, settings)["R-101"], "not_bill")
    assert said == {"mark": "not_bill", "email_done": False, "tasks": 1, "left": 0}
    found = bills.board(store, settings, TODAY)
    assert (found["count"], found["totals"], [bill["mark"] for bill in found["off"]]) == (0, [], ["not_bill"])
    assert receipt.id not in store.done_ids() and _open(store, receipt) == []

    # Read again, also when its amount reads differently now: still off, its task still closed.
    for amount in ("80.00", "85.00"):
        again = _bill(store, settings, "R-101", f"Amount due: ${amount}\nDue date: September 25, 2026", files=[_file("R-101", "80.00")])
        assert again.id == receipt.id and _to_pay(store, settings) == {} and _open(store, receipt) == []

    # Nothing is learnt about who sent it.
    with store.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM corrections").fetchone()[0] == 0
    assert store.get_email(receipt.id).category == DocumentType.AP_INVOICE
    _bill(store, settings, "R-102", "Amount due: $90.00\nDue date: September 25, 2026", files=[_file("R-102", "90.00")])
    assert list(_to_pay(store, settings)) == ["R-102"]

    _mark(store, settings, found["off"][0], "")
    assert sorted(_to_pay(store, settings)) == ["R-101", "R-102"] and len(_open(store, receipt)) == 1


def test_an_email_of_bills_and_none_is_done_when_its_bills_are(store, settings):
    email = _three(store, settings)
    rows = _to_pay(store, settings)
    _mark(store, settings, rows["M-1001"], "not_bill")
    _mark(store, settings, rows["M-1002"], "done")
    assert _mark(store, settings, rows["M-1003"], "not_bill")["email_done"] and email.id in store.done_ids()
    _mark(store, settings, rows["M-1003"], "")
    assert email.id not in store.done_ids() and sorted(_to_pay(store, settings)) == ["M-1003"]
    # None of them a bill: the email isn't done, only off the page.
    other = _bill(store, settings, "Q-1", "Two quotes attached.", files=[_file("Q-1001", "10.00"), _file("Q-1002", "20.00")])
    rows = _to_pay(store, settings)
    assert not any(_mark(store, settings, rows[number], "not_bill")["email_done"] for number in ("Q-1001", "Q-1002")) and other.id not in store.done_ids()


def test_a_mark_made_before_the_file_could_be_read_is_kept(store, settings):
    """Its text came later (a scan read since): what was marked is the whole email."""
    email = _bill(store, settings, "S-101", "Amount due: $80.00")
    _mark(store, settings, _to_pay(store, settings)["S-101"], "not_bill")
    _bill(store, settings, "S-101", "Amount due: $80.00", files=[])
    with store.connect() as conn:
        conn.execute("UPDATE bill_marks SET bill = 'email'")
    raw = _file("S-101", "80.00")
    from controller_inbox.pipeline import process_message as read

    read(RawMessage(id="b-S-101-1-0", subject="Invoice S-101", sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(days=1),
                    body_text="Attached.", body_preview="", has_attachments=True, attachments=[raw], internet_message_id="<S-101-1@x>"), store, settings, now=NOW)
    assert _to_pay(store, settings) == {} and _open(store, email) == []
    off = bills.board(store, settings, TODAY)["off"][0]
    assert off["key"] != "email"
    _mark(store, settings, off, "")
    assert list(_to_pay(store, settings)) == ["S-101"] and len(_open(store, email)) == 1 and store.bill_marks([email.id]) == {}


def test_what_cannot_be_marked_says_so(store, settings):
    held = _bill(store, settings, "H-101", "Our bank details have changed. Please wire the payment to our new account 9912345678, routing 021000021, today.\nAmount due: $900.00", sender="ap@harb0r.example")
    assert fraud.attachments_locked(held)
    for mark in ("done", "not_bill"):
        with pytest.raises(services.Invalid) as error:
            services.mark_bill(store, settings, held.id, "", mark, TODAY)
        assert error.value.notice == "bill-held"
    email = _bill(store, settings, "A-101", "Amount due: $100.00")
    with pytest.raises(services.Invalid) as error:
        services.mark_bill(store, settings, email.id, "another", "done", TODAY)
    assert error.value.notice == "bill-changed"
    with pytest.raises(services.Invalid):
        services.mark_bill(store, settings, email.id, "", "paid", TODAY)
    with pytest.raises(services.Missing):
        services.mark_bill(store, settings, "nobody", "", "done", TODAY)


def test_marking_one_bill_on_both_pages(store, settings, monkeypatch):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: TODAY)
    email = _three(store, settings)
    client = TestClient(create_app(settings, store), headers=PAGE)
    rows = {bill["invoice"]: bill for group in client.get("/api/bills").json()["groups"] for bill in group["bills"]}
    said = client.post("/api/bills/mark", json={"id": email.id, "bill": rows["M-1001"]["key"], "mark": "not_bill"}).json()
    assert said["ok"] and said["left"] == 2 and "counts" in said
    assert client.post("/api/bills/mark", json={"id": email.id, "bill": "x", "mark": "done"}).status_code == 400
    assert client.post("/api/bills/mark", json={"id": "x", "bill": "x", "mark": "done"}).status_code == 404

    page = client.get("/bills").text
    assert "Taken off this list" in page and page.count(">Not a bill</button>") == 2 and page.count(">Put back</button>") == 1
    off = lambda mark: client.post(f"/bills/{email.id}/mark", data={"bill": rows["M-1001"]["key"], "mark": mark}, follow_redirects=False).headers["location"]  # noqa: E731
    assert off("") == "/bills?notice=bill-back" and client.get("/api/bills").json()["totals"] == ["$60.00"]
    assert off("not_bill") == "/bills?notice=bill-off" and off("") == "/bills?notice=bill-back" and off("done") == "/bills?notice=bill-done&closed=1"
    assert "Put back" in client.get("/bills?notice=bill-off").text
    refused = client.post(f"/bills/{email.id}/mark", data={"bill": "x", "mark": "done"}, headers={"accept": "text/html"}, follow_redirects=False)
    assert refused.headers.get("location") == "/bills?notice=bill-changed", "it says why, on the page it was sent from"


@pytest.mark.parametrize("call", [True, False])
def test_a_bill_marked_done_says_the_call_before_paying_is_still_to_make(store, settings, call):
    """As marking its email done does: its task to enter it goes with it, the call to make before the money moves doesn't."""
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    email = _bill(store, settings, "A-101", "Amount due: $100.00\nDue date: September 25, 2026")
    if call:
        with store.connect() as conn:
            conn.execute("INSERT INTO action_items (id, email_id, title, source, status, priority) VALUES ('call', ?, 'Call them first', 'caution_rule', 'open', 'high')", (email.id,))
    client, key = TestClient(create_app(settings, store), headers=PAGE, follow_redirects=False), _to_pay(store, settings)["A-101"]["key"]
    said = client.post("/api/bills/mark", json={"id": email.id, "bill": key, "mark": "done"}).json()
    assert said["email_done"] and said["tasks"] == 1 and said["call"] is call
    assert client.post("/api/bills/mark", json={"id": email.id, "bill": key, "mark": ""}).json()["call"] is False
    back = client.post(f"/bills/{email.id}/mark", data={"bill": key, "mark": "done"}).headers["location"]
    assert back == "/bills?notice=bill-done&closed=1" + ("&call=1" if call else "")


# The same number, another vendor ----------------------------------------------------------------------------


def test_a_number_of_digits_alone_is_its_senders(store, settings):
    due = "Amount due: $500.00\nDue date: September 25, 2026"
    _bill(store, settings, "1001", due, sender="ar@vale.example", name="Vale Security")
    _bill(store, settings, "1001", due, sender="billing@wren.example", name="Wren Glass", days=2)
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$1,000.00"] and found["uncounted"] == 0
    assert [bill["note"] for bill in _notes(found)] == ["", "Another sender has a bill with this number and amount: check it isn't the same one"]
    # From the same company, or as the same file, it is a copy.
    _bill(store, settings, "1001", due, sender="ar@vale.example", name="Vale Security", days=0)
    _bill(store, settings, "1001", due, sender="reminders@vale.example", name="Vale reminders", days=3)
    assert bills.board(store, settings, TODAY)["totals"] == ["$1,000.00"]


def _notes(found):
    return sorted((bill for group in found["groups"] for bill in group["bills"]), key=lambda bill: bill["received_at"])


def test_the_same_file_from_another_sender_is_a_copy(store, settings):
    one = _file("1001", "500.00")
    _bill(store, settings, "1001", "Attached.", sender="ar@vale.example", files=[one], days=2)
    _bill(store, settings, "1001", "Sending this on.", sender="maya@partner.example", name="Maya", files=[one], days=1)
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$500.00"] and found["uncounted"] == 1


def test_a_number_with_a_vendors_letters_is_a_copy_from_anyone(store, settings):
    due = "Amount due: $500.00\nDue date: September 25, 2026"
    _bill(store, settings, "HP-10482", due)
    _bill(store, settings, "HP-10482", due, sender="invoices@billing.example", name="Billing service", days=0)
    assert bills.board(store, settings, TODAY)["totals"] == ["$500.00"]


def test_another_vendors_done_invoice_says_nothing_about_this_one(store, settings):
    due = "Amount due: $500.00\nDue date: September 25, 2026"
    done = _bill(store, settings, "1001", due, sender="ar@vale.example")
    store.set_done(done.id, True)
    _bill(store, settings, "1001", due, sender="billing@wren.example", name="Wren Glass", days=0)
    assert _to_pay(store, settings)["1001"]["note"] == ""
    _bill(store, settings, "1001", due, sender="billing@vale.example", name="Vale Security", days=2)
    assert [bill["note"][:28] for bill in _notes(bills.board(store, settings, TODAY))] == ["Another copy of one you mark", "Another sender has a bill wi"]


def test_the_done_invoices_are_looked_up_once_however_many_bills_there_are(store, settings, monkeypatch):
    connect, asked = store.connect, []
    monkeypatch.setattr(store, "connect", lambda: asked.append(1) or connect())

    def lookups(start, stop):
        for n in range(start, stop):
            email = _bill(store, settings, f"Z-{n}00", f"Amount due: ${n}.00\nDue date: September 25, 2026", sender=f"ar@v{n}.example")
            if n % 4 == 0:
                store.set_done(email.id, True)
        asked.clear()
        assert bills.board(store, settings, TODAY)["count"] == sum(1 for n in range(1, stop) if n % 4)
        return len(asked)

    assert lookups(1, 7) == lookups(7, 40) <= 25  # one of them: whether Outlook's mail is still being read, one: which bills are in a payment run, and one: those found since you marked another


# Whose bill it is ------------------------------------------------------------------------------------------


def _passed_on(store, settings, text, *, body="Please pay.", sender="maya@acme.example", name="Maya Chen", n=1):
    data = text.encode()
    raw = RawMessage(
        id=f"p-{n}", subject="FW: bill", sender_name=name, sender_email=sender, received_at=NOW, body_text=body, body_preview="", has_attachments=True,
        attachments=[RawAttachment(id=f"p-{n}", filename="scan.txt", content_type="text/plain", size_bytes=len(data), content=data)],
        internet_message_id=f"<p-{n}@x>", threading={"to": ["ap@acme.example"]},
    )
    process_message(raw, store, settings, now=NOW)
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"] if bill["id"] == f"p-{n}"][0]


PAPER = "INVOICE\nInvoice number: TT-88\nBill to: Acme Builders\nAmount due: $180.00\n"


@pytest.mark.parametrize(
    "paper, vendor",
    [
        ("Tidal Towing LLC\n" + PAPER, "Tidal Towing LLC"),
        ("Tidal Towing\n1200 Shore Rd, Austin, TX 78701\n" + PAPER, "Tidal Towing"),
        (PAPER + "Make checks payable to: Tidal Towing\n", "Tidal Towing"),
        (PAPER + "Remit to:\nTidal Towing\nPO Box 1180, Dayton OH 45401\n", "Tidal Towing"),
        ("Vendor: Tidal Towing\n" + PAPER, "Tidal Towing"),
        ("Tidal Towing\n" + PAPER + "Questions: billing@tidaltowing.example\n", "Tidal Towing"),
    ],
)
def test_a_bill_a_colleague_passes_on_goes_by_the_name_on_it(store, settings, paper, vendor):
    bill = _passed_on(store, settings, paper)
    assert (bill["vendor"], bill["via"]) == (vendor, "from Maya Chen")


@pytest.mark.parametrize(
    "paper",
    [
        PAPER,  # no name but the customer's
        "Acme Builders\n400 Commerce St, Austin, TX 78701\n" + PAPER,  # the user's own company at the top
        "SERVICE INVOICE\nWork Order 4471\n" + PAPER,
        "Thank you for your business\n" + PAPER,
        "Tidal Towing LLC\n" + PAPER + "Remit to: Harbor Factoring Inc\n",  # one or the other
        "512-555-0148\n1200 Shore Rd\n" + PAPER,
        "Original\nCopy 2 of 3\n" + PAPER,
    ],
)
def test_a_name_that_cannot_be_told_is_not_guessed(store, settings, paper):
    bill = _passed_on(store, settings, paper)
    assert (bill["vendor"], bill["via"]) == ("Vendor not read (from Maya Chen)", "")


def test_a_forward_names_who_sent_the_bill(store, settings):
    body = "Please pay.\n\nFrom: Tidal Towing Billing <billing@tidaltowing.example>\nSent: Monday\nTo: Maya Chen <maya@acme.example>\nSubject: Bill\n\nAttached."
    assert _passed_on(store, settings, PAPER, body=body)["vendor"] == "Tidal Towing Billing"
    two = body + "\n\nFrom: Bob <bob@elsewhere.example>\nSubject: Re: Bill"
    assert _passed_on(store, settings, PAPER, body=two, n=2)["vendor"].startswith("Vendor not read"), "one of two, which can't be told"


def test_a_vendors_own_email_goes_by_its_sender(store, settings):
    bill = _passed_on(store, settings, "Holding Company Inc\n" + PAPER, sender="ar@tidal.example", name="Tidal Towing AR")
    assert (bill["vendor"], bill["via"]) == ("Tidal Towing AR", "")


def test_a_dropped_file_goes_by_the_name_on_it(store, settings):
    from controller_inbox.folder_mail import ingest_folder

    settings.ensure_data_dir()
    (settings.inbox_incoming / "tow.txt").write_text("Tidal Towing LLC\n" + PAPER)
    (settings.inbox_incoming / "other.txt").write_text(PAPER.replace("TT-88", "TT-89"))
    ingest_folder(store, settings, now=NOW)
    found = _to_pay(store, settings)
    assert (found["TT-88"]["vendor"], found["TT-88"]["via"]) == ("Tidal Towing LLC", "dropped file")
    assert found["TT-89"]["vendor"] == "Vendor not read (dropped file)"


# The cost code -------------------------------------------------------------------------------------------


def test_a_suggested_cost_code_says_so_on_the_row_and_in_the_spreadsheet(store, settings, monkeypatch):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: TODAY)
    for number, status in (("C-101", "suggested"), ("C-102", "confirmed")):
        email = _bill(store, settings, number, "Amount due: $5.00\nDue date: September 25, 2026")
        store.save_cost_coding(email.id, status=status, codes=[{"code": "03-300"}])
    _bill(store, settings, "C-103", "Amount due: $5.00\nDue date: September 25, 2026", sender="ar@quill.example")
    assert {number: bill["codes_status"] for number, bill in _to_pay(store, settings).items()} == {"C-101": "suggested", "C-102": "confirmed", "C-103": ""}
    rows = csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, TODAY))))
    assert {row["invoice"]: (row["cost_codes"], row["cost_code_status"]) for row in rows} == {"C-101": ("03-300", "suggested"), "C-102": ("03-300", "confirmed"), "C-103": ("", "")}
    page = TestClient(create_app(settings, store), headers=PAGE).get("/bills").text
    assert page.count('<small class="muted">suggested</small>') == 1


# In the browser ----------------------------------------------------------------------------------------


@pytest.mark.browser
def test_bills_in_the_browser_done_undone_and_narrowed_to_a_week(site, page):
    page.goto(f"{site}/app")
    page.wait_for_selector(".item")
    page.keyboard.press("g")
    page.keyboard.press("b")
    page.wait_for_url("**/app/bills")
    page.wait_for_selector(".bills-overview h1:has-text('$14,830.00 in 2 bills')")
    page.click(".bills-overview .bill-week:has-text('Next week')")
    assert page.locator(".item").count() == 1 and "Harbor Packaging" in page.locator(".item").inner_text()
    page.locator(".item .item-done").click()
    page.wait_for_selector(".bills-overview h1:has-text('$12,850.00 in 1 bill')")
    page.click(".toast .toast-action")
    page.wait_for_selector(".bills-overview h1:has-text('$14,830.00 in 2 bills')")


@pytest.mark.browser
def test_bills_fit_a_phone_on_both_views(site, page):
    page.set_viewport_size({"width": 390, "height": 844})
    for path, sel in (("/app/bills", ".list-brief .bill-week"), ("/bills", ".bill-totals")):
        page.goto(site + path)
        page.wait_for_selector(sel)
        assert page.evaluate("document.documentElement.scrollWidth") == 390, path


@pytest.mark.browser
def test_one_bill_of_several_and_what_is_no_bill_in_the_browser(site, page, loaded, settings):
    now = datetime.now(timezone.utc)
    files = [_file(number, amount, due="") for number, amount in (("M-1001", "10.00"), ("M-1002", "20.00"), ("M-1003", "30.00"))]
    raw = RawMessage(id="three", subject="Three invoices", sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=now, body_text="Attached.", body_preview="",
                     has_attachments=True, attachments=files, internet_message_id="<three@x>")
    process_message(raw, loaded, settings, now=now)
    asked = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith("/api/bills") else None)
    page.goto(f"{site}/app/bills")
    page.wait_for_selector(".item:has-text('M-1002')")
    rows = page.locator(".item").count()

    # Done, then Not a bill, on two of the three: each takes its own row, and the page is read again once for each.
    for number, button in (("M-1002", ".item-done"), ("M-1003", ".item-off")):
        asked.clear()
        row = page.locator(f".item:has-text('{number}')")
        row.hover()
        row.locator(button).click()
        page.wait_for_selector(f".bills-overview .taken-off li:has-text('{number}')", state="attached")
        page.wait_for_timeout(900)
        assert len(asked) == 1, "the bills are worked out once for each change"
    assert page.locator(".item").count() == rows - 2 and page.locator(".item:has-text('M-1001')").count() == 1
    assert "stays to pay" in page.locator(".toast").last.inner_text()
    assert [bill["mark"] for bill in bills.board(loaded, settings, now.date())["off"]] == ["not_bill", "done"] and "three" not in loaded.done_ids()

    page.click(".toast .toast-action >> nth=-1")  # Undo: the last one only
    page.wait_for_selector(".item:has-text('M-1003')")
    page.click(".bills-overview .taken-off summary")
    page.click(".bills-overview .taken-off li:has-text('M-1002') button:has-text('Put back')")
    page.wait_for_selector(".item:has-text('M-1002')")
    assert page.locator(".item").count() == rows and page.locator(".taken-off").count() == 0

    # The classic page has the same.
    page.goto(f"{site}/bills")
    with page.expect_navigation():
        page.click("tr:has-text('M-1003') button:has-text('Not a bill')")
    page.wait_for_selector("#toast:has-text('Taken off, not a bill: M-1003') button:has-text('Undo')")
    assert page.locator("#bills-off").inner_text().startswith("Taken off this list")
    page.click("#bills-off summary")
    page.click("#bills-off tr:has-text('M-1003') button:has-text('Put back')")
    page.wait_for_selector("#toast:has-text('Put back: M-1003')")
    assert page.locator("#bills-off").count() == 0


@pytest.mark.browser
def test_the_total_and_the_spreadsheet_stay_in_a_narrow_window(site, page, loaded, settings):
    _bill(loaded, settings, "BIG-1", "Amount due: $1,234,567.89", days=(NOW - datetime.now(timezone.utc)).days)  # it came today
    for width in (390, 900):
        page.set_viewport_size({"width": width, "height": 844})
        page.goto(f"{site}/app/bills")
        page.wait_for_selector(".list-brief .bills-total:visible")
        assert page.locator(".list-brief .bills-total").inner_text().startswith("$1,234,567.89 in 1 bill")
        assert page.locator(".list-brief a[href='/bills.csv']").is_visible()
    for width, box in ((390, ".list-brief .bill-week"), (1024, ".bills-overview .bill-week"), (1366, ".bills-overview .bill-week")):
        page.set_viewport_size({"width": width, "height": 844})
        page.goto(f"{site}/app/bills")
        page.wait_for_selector(f"{box}:visible")
        broken = page.evaluate(
            "(box) => [...document.querySelectorAll(box + ' b')].filter((b) => b.getClientRects().length && (b.offsetHeight > 30 || b.scrollWidth > b.closest('.bill-week').clientWidth)).map((b) => b.textContent)", box
        )
        assert broken == [], f"a total on two lines, or out of its box, at {width}px"


@pytest.mark.browser
def test_a_day_in_another_year_stays_in_its_column_on_the_classic_page(site, page, loaded, settings):
    ahead = date(datetime.now(timezone.utc).year + 1, 9, 22)
    _bill(loaded, settings, "FAR-1", f"Amount due: $10.00\nDue date: {ahead:%B} {ahead.day}, {ahead.year}", days=(NOW - datetime.now(timezone.utc)).days)
    for width in (1000, 1366):
        page.set_viewport_size({"width": width, "height": 900})
        page.goto(f"{site}/bills")
        row = page.locator("table.bills tr:has-text('FAR-1')")
        cells = row.evaluate("(row) => [...row.cells].map((cell) => [cell.scrollWidth - cell.clientWidth, cell.textContent.trim().slice(0, 20)])")
        assert [text for over, text in cells if over > 0] == [], f"runs into the next column at {width}px"
    done, off = row.locator("button:has-text('Done')").bounding_box(), row.locator("button:has-text('Not a bill')").bounding_box()
    assert done["y"] == off["y"], "side by side where there is room"


@pytest.mark.parametrize(
    "text",
    [
        "Total (450.00 hours)",
        "Net total (450.00 incl. tax)",
        "Total ($450.00) is due January 3.",
        "INVOICE\nCredit memo CM-3\nAmount 500.00\nTotal 450.00",
        "Subtotal $900.00\nTotal credit $450.00\nPlease pay $450.00",
        "Invoice total $900.00\nTotal credit $450.00\nBalance $450.00",
    ],
)
def test_an_invoice_that_only_looks_like_a_credit_is_still_added_up(text):
    assert not invoices.reads_as_credit_total(text, 450.0)


@pytest.mark.parametrize(
    "text",
    [
        "Total ($450.00)",
        "|Total|(450.00)|",
        "Total (450.00) USD",
        "Amount due ($450.00).",
        "CREDIT MEMO\nInvoice no. 88\nTotal 450.00",
        "Credit memo CM-3\nTotal 450.00",
        "Total credit $450.00\nBalance forward $12.00",
    ],
)
def test_a_total_written_as_a_credit_still_reads_as_one(text):
    assert invoices.reads_as_credit_total(text, 450.0)


def _from_them(body):
    return SimpleNamespace(subject="A note", body_text=body, flags=[])


@pytest.mark.parametrize(
    "body",
    [
        "Please ignore invoice BC-2611, it was sent twice.",
        "Ignore BC-2611 - it's a duplicate, the first one stands.",
        "Please disregard invoice BC-2611 sent this morning; the attached copy replaces it.",
        "Invoice BC-2611 was cancelled. That was a mistake - it stands.",
        "Please ignore invoice BC-2611 - already settled.",
    ],
)
def test_a_second_copy_taken_back_is_not_a_cancelled_bill(body):
    assert not cancelled.says(cancelled.pattern("BC-2611"), _from_them(body))


@pytest.mark.parametrize(
    "body",
    ["Please disregard invoice BC-2611, it was issued in error.", "Invoice BC-2611 was voided and reissued as BC-2612.", "Please disregard invoice BC-2611, which duplicates BC-2610."],
)
def test_a_bill_taken_back_is_still_cancelled(body):
    assert cancelled.says(cancelled.pattern("BC-2611"), _from_them(body))


@pytest.mark.parametrize(
    "subject, body",
    [
        ("Please disregard invoice INV-2611", "Please disregard invoice INV-2611, it was issued in error."),
        ("Invoice INV-2611 cancelled", "Invoice INV-2611 for $450.00 has been cancelled."),
    ],
)
def test_an_email_that_only_cancels_an_invoice_is_not_a_bill_to_pay(store, settings, subject, body):
    raw = RawMessage(id="void", subject=subject, sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(days=1),
                     body_text=body, body_preview="", has_attachments=False, attachments=[], internet_message_id="<void@x>")
    email = process_message(raw, store, settings, now=NOW)
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == [] and all(not bill["counted"] and "cancelled" in bill["note"] for group in found["groups"] for bill in group["bills"])
    assert not [task for task in email.actions if task.title.startswith("Code and enter")]


def test_a_bill_that_takes_back_another_number_is_still_to_pay(store, settings):
    _bill(store, settings, "INV-2612", "Please disregard invoice INV-2611, it was issued in error.\nAmount due: $450.00\nDue date: October 5, 2026")
    found, _ = _groups(store, settings)
    assert [(bill["invoice"], bill["counted"]) for group in found["groups"] for bill in group["bills"]] == [("INV-2612", True)]


def _pdf(text):
    return RawAttachment(id="pdf", filename="invoice.pdf", content_type="application/pdf", size_bytes=1, content=make_pdf([text.splitlines()]))


@pytest.mark.parametrize(
    "tail",
    ["Balance due: -$25.00", "Balance due: ($25.00)", "Balance due: (25.00)", "Balance due: $25.00 CR", "Amount due  -25.00", "Balance due: $-25.00", "Total due: -$25.00"],
)
def test_a_balance_of_nothing_or_less_is_nothing_to_pay(store, settings, tail):
    _bill(store, settings, "BD-401", "", files=(_pdf(f"INVOICE\nInvoice number: BD-401\nTotal $900.00\n{tail}"),))
    found, _ = _groups(store, settings)
    (bill,) = [bill for group in found["groups"] for bill in group["bills"]]
    assert not bill["counted"] and bill["note"].startswith("It says nothing is due")
    assert found["totals"] == []


@pytest.mark.parametrize(
    "tail",
    [
        "Previous balance: -$25.00\nBalance due: $900.00",
        "Previous balance due: -$25.00",
        "Balance due: -$25.00\nAmount due: $900.00",
        "Balance due: $900.00\nBalance due: (25.00)",
        "Balance due: (25 units at 36.00)",
        "Credit balance available: -$25.00",
        "Balance due - $900.00",
        "Balance due-$900.00",
        "Balance due: -$25.00\nBalance due - $900.00",
    ],
)
def test_other_negative_figures_leave_the_bill_to_pay(store, settings, tail):
    _bill(store, settings, "BD-402", "", files=(_pdf(f"INVOICE\nInvoice number: BD-402\nTotal $900.00\n{tail}"),))
    found, _ = _groups(store, settings)
    (bill,) = [bill for group in found["groups"] for bill in group["bills"]]
    assert bill["counted"] and found["totals"] == ["$900.00"]


@pytest.mark.parametrize(
    "text",
    [
        "INVOICE\nTotal - $450.00",
        "INVOICE\nTotal-$450.00",
        "INVOICE\nTotal \u2013 $450.00",
        "INVOICE\nTotal - 450.00",
        "INVOICE\nAmount due-$450.00",
        "INVOICE\nTotal - USD 450.00",
        "INVOICE\nInvoice no. 88\nCredit note\nDate  Ref\nTotal $450.00",
        "INVOICE\nCredit note\nDescription\nAmount\nTotal $450.00",
    ],
)
def test_a_dash_that_separates_or_a_column_heading_is_no_credit(text):
    assert not invoices.reads_as_credit_total(text, 450.0)


@pytest.mark.parametrize(
    "text",
    [
        "Total -$450.00", "Total: -$450.00", "Total: -450.00", "Total $-450.00", "Total ($450.00)", "Total 450.00 CR", "Total 450.00-",
        "CREDIT NOTE\nTotal $450.00", "CREDIT MEMO CM-3\nTotal $450.00", "INVOICE\nCredit note\nTotal -$450.00",
    ],
)
def test_what_is_written_as_a_credit_still_is(text):
    assert invoices.reads_as_credit_total(text, 450.0)


@pytest.mark.parametrize(
    "said",
    [
        "Please ignore invoice INV-2611 ($450.00) - sent in error.",
        "Please disregard invoice INV-2611 for $450.00, it was sent in error.",
        "Please ignore invoice INV-2611 (USD 450.00).",
    ],
)
def test_the_amount_beside_the_number_doesnt_hide_a_cancellation(said):
    assert cancelled.takes_back("INV-2611", "Sent in error", said, [])


@pytest.mark.parametrize(
    "said",
    [
        "Please ignore invoice INV-2611 ($450.00) reminders.",
        "Please ignore invoice INV-2611 (copy) - sent twice.",
        "If you paid, please ignore invoice INV-2611 ($450.00).",
        "Please don't ignore invoice INV-2611 ($450.00).",
        "Please ignore invoice INV-2611 ($450.00 is wrong, the right figure is $500.00).",
        "Please ignore invoice INV-2611 for the second shipment.",
    ],
)
def test_words_around_the_amount_that_arent_a_cancellation(said):
    assert not cancelled.takes_back("INV-2611", "Sent in error", said, [])


def test_the_original_says_it_was_cancelled(store, settings):
    _bill(store, settings, "INV-2611", "Amount due: $450.00\nDue date: September 30, 2026", days=3)
    _bill(store, settings, "INV-2612", "Please ignore invoice INV-2611 ($450.00) - sent in error.", subject="Sent in error")
    found, _ = _groups(store, settings)
    original = next(bill for group in found["groups"] for bill in group["bills"] if bill["amount"] == 450.0 and bill["counted"])
    assert "that it was cancelled" in original["note"]


def _note(store, settings, body, *, sender="Priya Shah <priya@ourco.example>", subject="RE: Invoice HP-100", to="dana@ourco.example", files=()):
    name, address = sender.rstrip(">").split(" <")
    raw = RawMessage(
        id="note", subject=subject, sender_name=name, sender_email=address, received_at=NOW, body_text=body, body_preview="",
        has_attachments=bool(files), attachments=list(files), internet_message_id="<note@x>", threading={"to": [to]},
    )
    return process_message(raw, store, settings, now=NOW)


def _original(store, settings):
    raw = RawMessage(
        id="b-HP-100-3-0", subject="Invoice HP-100", sender_name="Ann Lee", sender_email="ann@harbor.example", received_at=NOW - timedelta(days=3),
        body_text="Invoice number: HP-100\nAmount due: $450.00", body_preview="", has_attachments=False, internet_message_id="<o@x>",
        threading={"to": ["dana@ourco.example"]},
    )
    process_message(raw, store, settings, now=NOW)


def _listed(store, settings):
    return [bill["id"] for group in _groups(store, settings)[0]["groups"] for bill in group["bills"]]


@pytest.mark.parametrize("mailbox, to", [("dana@ourco.example", "dana@ourco.example"), ("", "dana@ourco.example"), ("", "")])
@pytest.mark.parametrize("body", ["HP-100 has been paid.", "Hi Dana, invoice HP-100 was paid on Friday.", "FYI HP-100 is paid.", "We paid HP-100 last week."])
def test_a_colleagues_word_that_it_is_paid_is_no_bill(store, settings, mailbox, to, body):
    _note(store, settings, body, to=to)  # read first, when nothing told whose company it is
    settings.mailbox = mailbox
    _original(store, settings)
    assert _listed(store, settings) == ["b-HP-100-3-0"]


@pytest.mark.parametrize(
    "body, more",
    [
        ("HP-100 has not been paid.", {}),
        ("HP-100 has been paid in part, please pay the balance of $50.00.", {}),
        ("HP-100 has been paid.\nAmount due: $50.00", {}),
        ("HP-100 has been paid.", {"sender": "Ann Lee <ann@harbor.example>"}),
        ("HP-100 has been paid.", {"sender": "Priya Shah <priya@0urco.example>"}),
        ("HP-100 has been paid.", {"files": (_pdf("INVOICE\nInvoice number: HP-101\nAmount due: $75.00"),)}),
    ],
)
def test_a_reply_that_asks_for_money_or_is_not_a_colleagues_stays(store, settings, body, more):
    _note(store, settings, body, to="", **more)
    _original(store, settings)
    assert "note" in _listed(store, settings)


def _copies(store):
    return [action.email_id for action, *_ in store.list_actions() if action.title.startswith("Review possible duplicate")]


def _cancel(store, settings, *, sender="ap@harbor.example", days=1, body="We have cancelled invoice HB-77."):
    return _bill(store, settings, "HB-77", body, sender=sender, days=days, subject="Invoice HB-77")


@pytest.mark.parametrize("first", ["invoice", "cancellation"])
def test_a_cancellation_beside_its_invoice_is_no_duplicate(store, settings, first):
    steps = [lambda: _bill(store, settings, "HB-77", "Amount due: $450.00", days=3), lambda: _cancel(store, settings)]
    for step in steps if first == "invoice" else reversed(steps):
        step()
    assert _copies(store) == []


@pytest.mark.parametrize(
    "more",
    [
        {"sender": "ap@harb0r.example"},
        {"sender": "billing@other.example"},
        {"body": "Amount due: $450.00"},
        {"body": "We have cancelled invoice HB-77.\nAmount due: $450.00"},
        {"body": "We have not cancelled invoice HB-77."},
    ],
)
def test_another_senders_or_another_word_is_still_looked_at(store, settings, more):
    _bill(store, settings, "HB-77", "Amount due: $450.00", days=3)
    _cancel(store, settings, **more)
    assert _copies(store)


@pytest.mark.parametrize(
    "title, said",
    [
        ("Code and enter invoice HB-5 ($450.00)", "Don't enter invoice HB-5 ($450.00): replaced by the newer one"),
        ("Check credit HB-5 ($450.00)", "Don't enter credit HB-5 ($450.00): replaced by the newer one"),
        ("Check cancelled invoice HB-5", "Don't enter cancelled invoice HB-5: replaced by the newer one"),
    ],
)
def test_a_replaced_credit_or_cancelled_task_is_worded_properly(store, title, said):
    task = ActionItem(id="t", email_id="e", title=title, detail="", due_date=None, priority=Importance.MEDIUM, status=ActionStatus.OPEN, source="invoice", created_at=NOW.isoformat())
    store.set_state(on_hold.STATE_KEY, json.dumps({"replaced": {"t": "replaced by the newer one"}}))
    assert [one.title for one in on_hold.titled(store, [task])] == [said]


@pytest.mark.parametrize("body", ["HP-100 has been paid.", "We paid HP-100 last week."])
def test_a_paid_reply_filed_first_loses_its_task_to_enter_it(store, settings, body):
    settings.mailbox = ""
    _note(store, settings, body, to="")  # nothing tells whose company it is yet
    _original(store, settings)
    assert _listed(store, settings) == ["b-HP-100-3-0"]
    assert not [task for task in store.get_email("note").actions if task.source == "invoice" and task.status.value == "open"]
    assert [task for task in store.get_email("b-HP-100-3-0").actions if task.source == "invoice"]


@pytest.mark.parametrize("number", ["D-300", ""])
def test_marking_a_reminder_done_leaves_the_original_bill_in_the_total(store, settings, number):
    named = f"Invoice number: {number}\n" if number else ""

    def mail(name, body, days, subject):
        raw = RawMessage(
            id=name, subject=subject, sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(days=days),
            body_text=f"{named}{body}", body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{name}@x>",
        )
        process_message(raw, store, settings, now=NOW)

    due = "Amount due: $100.00\nDue date: September 25, 2026"
    mail("first", due, 5, "Invoice for packaging")
    mail("again", f"A reminder that this is still unpaid.\n{due}", 1, "Reminder: invoice for packaging")
    assert bills.board(store, settings, TODAY)["totals"] == ["$100.00"]
    assert bills.leaving(store, settings, "again", TODAY) == 0
    services.mark_done(store, "again", True)
    found = bills.board(store, settings, TODAY)
    (row,) = [bill for group in found["groups"] for bill in group["bills"]]
    assert found["totals"] == ["$100.00"] and row["id"] == "first" and bills.CHECK_PAID in row["note"]
    # Marking the bill itself done takes it off.
    services.mark_done(store, "first", True)
    assert bills.board(store, settings, TODAY)["totals"] == []


@pytest.mark.parametrize(
    "whole, paid, left, total",
    [
        ("€1.000,00", "€400,00", "€600,00", "€600.00"),
        ("€3.400,00", "€1.400,00", "€2.000,00", "€2,000.00"),
        ("€3 400,00", "€1 400,00", "€2 000,00", "€2,000.00"),
    ],
)
def test_a_part_payment_written_the_european_way_is_counted_once(store, settings, whole, paid, left, total):
    _bill(store, settings, "E-100", f"Amount due: {whole}\nDue date: September 25, 2026", days=5)
    _bill(store, settings, "E-100", f"We received your payment of {paid}.\nAmount due: {left}\nDue date: September 25, 2026", days=1)
    assert bills.board(store, settings, TODAY)["totals"] == [total]


def test_a_bill_asked_for_today_with_no_day_of_its_own_is_overdue_on_every_page(store, settings):
    paper = b"INVOICE\nHarbor Packaging\nInvoice number: P-9\nAmount due: $500.00"
    raw = RawMessage(
        id="late", subject="Past due invoice", sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(days=3),
        body_text="The attached invoice is past due. Please pay today.", body_preview="", has_attachments=True,
        attachments=[RawAttachment(id="f", filename="invoice.txt", content_type="text/plain", size_bytes=len(paper), content=paper)], internet_message_id="<late@x>",
    )
    email = process_message(raw, store, settings, now=NOW)
    (task,) = [action for action in email.actions if action.source == "invoice"]
    found, groups = _groups(store, settings)
    assert groups["overdue"] == ["P-9"] and found["totals"] == ["$500.00"]
    (row,) = [bill for group in found["groups"] for bill in group["bills"]]
    assert row["due"] == task.due_date == (NOW - timedelta(days=3)).date().isoformat() and row["due_note"] == "They ask for it by then"


@pytest.mark.parametrize("words, total", [
    ("Here is 4419 for the November visits. We received your $500.00 retainer, leaving $2,650.00 payable by 12/08/2026.", "$5,800.00"),
    ("Account 4419, November: $3,150.00 less $500.00 paid in advance. Balance due $2,650.00 by 12/08/2026.", "$5,800.00"),
    ("We received your payment of $500.00 on invoice 4419.\nInvoice 4419\nBalance due: $2,650.00\nDue date: January 5, 2027", "$2,650.00"),
])
def test_another_months_bill_less_an_advance_is_no_rest_of_the_first(store, settings, words, total):
    from test_pay_word import _mail, _page

    vendor = ("Snow Contract Co", "ar@snowcontract.example")
    _mail(store, settings, "first", "Invoice 4419", "Invoice 4419\nTotal due: $3,150.00\nDue date: December 28, 2026", sender=vendor, days=6)
    _mail(store, settings, "second", "Invoice 4419", words, sender=vendor, days=1)
    assert _page(store, settings)[0]["totals"] == [total]


# Marked done lately ------------------------------------------------------------------------------------


def _lately(store, settings, today=TODAY):
    return bills.lately(store, settings, today)


def _done_on(store, email_id, day):
    store.set_done(email_id, True)
    with store.connect() as conn:
        conn.execute("UPDATE emails SET done_at = ? WHERE id = ?", (f"{day.isoformat()}T15:00:00+00:00", email_id))


def test_a_bill_marked_done_is_found_and_put_back_from_bills_to_pay(store, settings):
    """Once the message with Undo had gone, only the end of Tasks, Done had it."""
    emails = {number: _bill(store, settings, number, f"Amount due: ${n}0.00") for n, number in enumerate(("L-1001", "L-1002", "L-1003"), 1)}
    assert _lately(store, settings)["bills"] == []
    _done_on(store, emails["L-1001"].id, TODAY - timedelta(days=3))
    _done_on(store, emails["L-1002"].id, TODAY - timedelta(days=1))
    _done_on(store, emails["L-1003"].id, TODAY - timedelta(days=bills.LATELY_DAYS + 2))  # too long ago
    found = _lately(store, settings)
    assert [bill["invoice"] for bill in found["bills"]] == ["L-1002", "L-1001"]
    assert found["said"].startswith(f"What you marked done since {bills.day_label(TODAY - timedelta(days=bills.LATELY_DAYS), TODAY)}.")

    _mark(store, settings, found["bills"][0], "")
    assert list(_to_pay(store, settings)) == ["L-1002"] and [bill["invoice"] for bill in _lately(store, settings)["bills"]] == ["L-1001"]


def test_held_mail_and_what_is_no_bill_are_not_among_the_bills_marked_done(store, settings):
    held, bill, other = (_bill(store, settings, number, "Amount due: $10.00") for number in ("L-2001", "L-2002", "L-2003"))
    for email in (held, bill, other):
        _done_on(store, email.id, TODAY)
    assert len(_lately(store, settings)["bills"]) == 3
    with store.connect() as conn:
        conn.execute("UPDATE emails SET flags = '[\"fraud_risk\"]' WHERE id = ?", (held.id,))
    store.mark_bill(other.id, bills.of_email(store, settings, other, TODAY)[0].key, "not_bill", tasks=[])
    assert [row["invoice"] for row in _lately(store, settings)["bills"]] == ["L-2002"]


def test_the_bills_marked_done_stay_a_short_list_that_says_how_far_back_it_goes(store, settings, monkeypatch):
    monkeypatch.setattr(bills, "MOST_LATELY", 2)
    for n in range(1, 4):
        _done_on(store, _bill(store, settings, f"L-300{n}", "Amount due: $10.00").id, TODAY - timedelta(days=n))
    found = _lately(store, settings)
    assert [bill["invoice"] for bill in found["bills"]] == ["L-3001", "L-3002"]
    assert found["said"].startswith(f"The last 2 you marked done, back to {bills.day_label(TODAY - timedelta(days=2), TODAY)}.")


def _paper(name, text):
    content = make_pdf([text.split("\n")])
    return RawAttachment(id=name, filename=name, content_type="application/pdf", size_bytes=len(content), content=content)


def _twice(store, settings, number="C-1001", file="C-1001.pdf"):
    """One bill sent twice: the same file, three days apart."""
    text = f"Harbor Packaging\nINVOICE\nInvoice number: {number}\nInvoice date: September 1, 2026\nAmount due: $500.00\nDue date: October 5, 2026"
    return [_bill(store, settings, number, "Invoice attached.", days=days, files=[_paper(file, text)]) for days in (5, 2)]


def test_a_bill_that_came_twice_is_marked_done_once_and_put_back_whole(store, settings):
    """Each copy had its row, and one put back stayed out of the total for the other, still done."""
    first, again = _twice(store, settings)
    for email in (first, again):
        _mark(store, settings, next(bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"] if bill["id"] == email.id), "done")
    (row,) = _lately(store, settings)["bills"]
    assert row["came"] == 2 and row["note"] == "Came 2 times: one bill, put back together"

    said = services.put_bill_back(store, settings, row["id"], row["key"], TODAY)
    assert [one["id"] for one in said["with"]] == [({first.id, again.id} - {row["id"]}).pop()]
    assert bills.board(store, settings, TODAY)["totals"] == ["$500.00"] and _lately(store, settings)["bills"] == []

    # The Undo of the last Done puts back that one alone.
    for email in (first, again):
        store.set_done(email.id, True)
    services.mark_bill(store, settings, again.id, "", "", TODAY)
    assert store.is_done(first.id) and not store.is_done(again.id)


def test_put_back_on_either_page_brings_the_copies(store, settings, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda *_a, **_k: TODAY)
    client = TestClient(create_app(settings, store))
    client.headers.update(PAGE)
    first, again = _twice(store, settings)

    def put_back():
        for email in (first, again):
            store.set_done(email.id, True)
        return client.get("/api/bills").json()["lately"]["bills"][0]

    row = put_back()
    said = client.post("/api/bills/mark", json={"id": row["id"], "bill": row["key"], "mark": "", "copies": True}).json()
    assert len(said["with"]) == 1 and client.get("/api/bills").json()["totals"] == ["$500.00"]
    row = put_back()
    form = re.search(rf'<form method="post" action="/bills/{re.escape(row["id"])}/mark">.*?</form>', client.get("/bills").text, re.S)[0]
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', form))
    client.post(f"/bills/{row['id']}/mark", data={**fields, "mark": ""})
    assert client.get("/api/bills").json()["totals"] == ["$500.00"]


def test_a_reminder_marked_done_is_not_listed_while_its_bill_is_to_pay(store, settings):
    """R-77 was in the total and under "Marked done lately, none is in the totals" at once."""
    text = "Harbor Packaging\nINVOICE\nInvoice number: R-77\nInvoice date: September 1, 2026\nAmount due: $500.00\nDue date: October 5, 2026"
    bill = _bill(store, settings, "R-77", "Invoice attached.", days=9, files=[_paper("R-77.pdf", text)])
    reminder = _bill(store, settings, "R-77", "This is a reminder that it is still unpaid.\nAmount due: $500.00", subject="Reminder: invoice R-77 is unpaid")
    store.set_done(reminder.id, True)
    assert bills.board(store, settings, TODAY)["totals"] == ["$500.00"] and _lately(store, settings)["bills"] == []
    # The bill done as well: one row, and put back it is to pay.
    store.set_done(bill.id, True)
    (row,) = _lately(store, settings)["bills"]
    services.put_bill_back(store, settings, row["id"], row["key"], TODAY)
    assert bills.board(store, settings, TODAY)["totals"] == ["$500.00"] and _lately(store, settings)["bills"] == []


def test_a_bill_done_before_another_copy_came_stays_among_those_marked_done(store, settings):
    first, again = _twice(store, settings)
    _done_on(store, first.id, TODAY - timedelta(days=4))  # before the second came
    assert bills.board(store, settings, TODAY)["totals"] == ["$500.00"]
    assert [bill["id"] for bill in _lately(store, settings)["bills"]] == [first.id]


def test_another_months_bill_under_one_account_number_stays_to_pay(store, settings):
    """Both count while they are to pay; marking August done took September out of the total."""
    for days, month, due in ((40, "August", "September 25"), (5, "September", "October 5")):
        text = f"Harbor Packaging\nINVOICE\nInvoice number: ACCT-5521\nInvoice date: {month} 1, 2026\nAmount due: $500.00\nDue date: {due}, 2026"
        _bill(store, settings, "ACCT-5521", "Invoice attached.", days=days, files=[_paper(f"{month}.pdf", text)])
    assert bills.board(store, settings, TODAY)["totals"] == ["$1,000.00"]
    store.set_done("b-ACCT-5521-40-1", True)
    assert bills.board(store, settings, TODAY)["totals"] == ["$500.00"]
    store.set_done("b-ACCT-5521-5-1", True)
    assert len(_lately(store, settings)["bills"]) == 2
    said = services.put_bill_back(store, settings, "b-ACCT-5521-5-1", "", TODAY)
    assert said["with"] == [] and bills.board(store, settings, TODAY)["totals"] == ["$500.00"]


@pytest.mark.browser
def test_a_bill_marked_done_by_mistake_is_put_back_after_a_reload_in_both_views(site, page):
    page.goto(f"{site}/app/bills")
    page.wait_for_selector(".item")
    rows = page.locator(".item").count()
    page.locator(".item:has-text('Harbor Packaging')").hover()
    page.locator(".item:has-text('Harbor Packaging') .item-done").click()
    page.wait_for_selector(".bills-overview .done-lately", state="attached")
    page.reload()
    page.wait_for_selector(".bills-overview .done-lately")
    assert page.locator(".item").count() == rows - 1 and not page.locator(".bills-overview .done-lately li").first.is_visible()
    page.click(".bills-overview .done-lately summary")
    page.click(".bills-overview .done-lately li:has-text('Harbor Packaging') button:has-text('Put back')")
    page.wait_for_selector(".item:has-text('Harbor Packaging')")
    assert page.locator(".item").count() == rows and page.locator(".done-lately").count() == 0

    page.goto(f"{site}/bills")
    with page.expect_navigation():
        page.click("tr:has-text('Harbor Packaging') button:text-is('Done')")
    page.goto(f"{site}/bills")
    page.click("#bills-lately summary")
    with page.expect_navigation():
        page.click("#bills-lately tr:has-text('Harbor Packaging') button:has-text('Put back')")
    assert page.locator("#bills-lately").count() == 0 and page.locator("tr:has-text('Harbor Packaging')").count() == 1


@pytest.mark.browser
def test_a_bill_that_came_twice_goes_back_to_pay_and_off_again_as_one(site, page, loaded, settings):
    text = "Harbor Packaging\nINVOICE\nInvoice number: C-1001\nInvoice date: September 1, 2026\nAmount due: $500.00\nDue date: October 5, 2026"
    ids = {_bill(loaded, settings, "C-1001", "Invoice attached.", days=days, files=[_paper("C-1001.pdf", text)]).id for days in (5, 2)}
    for one in ids:
        loaded.set_done(one, True)
    page.goto(f"{site}/app/bills")
    lately = page.locator(".bills-overview .done-lately")
    lately.locator("summary").click()
    row = lately.locator("li", has_text="C-1001")
    row.wait_for()
    assert row.count() == 1 and "came 2 times" in row.inner_text()
    row.get_by_role("button", name="Put back").click()
    page.locator(".toast", has_text="C-1001 from Harbor Packaging is back on Bills to pay.").wait_for()
    assert not ids & loaded.done_ids()
    page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.wait_for_timeout(700)
    assert ids <= loaded.done_ids()
