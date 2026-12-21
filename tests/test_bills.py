"""Bills to pay (bills.py): the invoices not marked done, by when they are due, with what each week adds up to; and the
currency an amount is printed in, which its totals and every page say."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, fraud, services
from controller_inbox.extract import currencies_in, extract_fields
from controller_inbox.models import DocumentType, ExtractedFields, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.teach import with_taught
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
        "overdue": ["A-101"], "this_week": ["A-102", "A-103"], "next_week": ["A-104"], "after": ["A-105"], "undated": ["A-106"], "old": ["A-107"],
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
        "T-101": ("2026-10-01", "Net 30 from Sep 1"), "T-102": ("2026-10-05", "Net 15 from Sep 20"), "T-103": ("2026-09-22", "Due on receipt"),
        "T-104": ("", ""), "T-105": ("", ""),
    }


def test_another_copy_is_counted_once_and_a_different_amount_or_a_paid_one_is_pointed_out(store, settings):
    first = _bill(store, settings, "D-100", "Amount due: $100.00\nDue date: September 25, 2026", days=5)
    _bill(store, settings, "D-100", "Amount due: $100.00\nDue date: September 25, 2026", days=1, subject="Second notice: invoice D-100")
    _bill(store, settings, "D-200", "Amount due: $50.00\nDue date: September 25, 2026", days=3)
    _bill(store, settings, "D-200", "Amount due: $55.00\nDue date: September 25, 2026", days=2, subject="Corrected invoice D-200")
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$205.00"] and found["uncounted"] == 1
    notes = {(b["invoice"], b["subject"]): (b["counted"], b["note"]) for g in found["groups"] for b in g["bills"]}
    assert notes[("D-100", "Invoice D-100")] == (True, "")
    assert notes[("D-100", "Second notice: invoice D-100")] == (False, "Another copy, counted once")
    assert notes[("D-200", "Corrected invoice D-200")] == (True, "Same invoice number as another bill, with a different amount")
    # The first is paid and marked done: the reminder is what is left, and says so.
    store.set_done(first.id, True)
    left = [b for g in bills.board(store, settings, TODAY)["groups"] for b in g["bills"] if b["invoice"] == "D-100"]
    assert [(b["counted"], "marked an email with this invoice number done" in b["note"]) for b in left] == [(True, True)]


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

    from controller_inbox import web
    from controller_inbox.web import create_app

    monkeypatch.setattr(web, "local_today", lambda *_args, **_kw: TODAY)
    old = [_bill(store, settings, f"O-{n}00", f"Amount due: $1{n}.00\nDue date: July {n}, 2026", days=80) for n in (1, 2)]
    _bill(store, settings, "N-101", "Amount due: $5.00\nDue date: September 25, 2026")
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert client.get("/api/bills").json()["old"] == 2
    said = client.post("/api/bills/old/done", json={}).json()
    assert sorted(said["ids"]) == sorted(email.id for email in old) and client.get("/api/bills").json()["old"] == 0
    client.post("/api/bills/old/done", json={"undo": said["ids"]})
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
