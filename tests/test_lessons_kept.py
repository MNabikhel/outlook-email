"""What you teach from one email never changes a right reading of the sender's other mail."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import learn, web
from controller_inbox.folder_mail import ingest_folder
from helpers import PAGE
from msgfactory import write_msg
from pdffactory import Text, build_pdf

SENDER = "billing@harborplumbing.com"


def _pdf(heading: str, *lines: tuple[str, str]) -> bytes:
    items = [Text(54, 740, "Harbor Plumbing LLC", size=16, bold=True), Text(54, 715, heading)]
    for row, (label, value) in enumerate(lines):
        items += [Text(54, 690 - 18 * row, label), Text(200, 690 - 18 * row, value)]
    return build_pdf([items])


def _bill(number: str, *money: tuple[str, str]) -> bytes:
    return _pdf("INVOICE", ("Invoice Number:", number), ("Due Date:", "12/31/2026"), *money)


GROSS = _bill("HP-101", ("Total:", "$1,200.00"))
DEPOSIT = _bill("HP-102", ("Total:", "$5,000.00"), ("Deposit received:", "-$2,000.00"), ("Amount due:", "$3,000.00"))


@pytest.fixture
def send(store, settings):
    settings.trusted_domains = "harborplumbing.com"
    settings.ensure_data_dir()
    count = iter(range(1000))

    def one(subject: str, pdf: bytes):
        n = next(count)
        write_msg(
            settings.inbox_incoming / f"m{n}.msg", subject, "Please see attached.", sender_name="Harbor Billing", sender_email=SENDER,
            attachments=[(f"file{n}.pdf", pdf, "application/pdf")], message_id=f"<m{n}@harborplumbing.com>",
        )
        ingest_folder(store, settings)
        return next(e for e in store.list_emails(limit=200) if e.subject == subject)

    return one


def _show(store, settings, email, field: str, text: str) -> None:
    client = TestClient(web.create_app(settings, store))
    page = f"/api/mail/{email.id}/files/1/pages/1"
    found = client.get(f"{page}/regions", headers=PAGE).json()["regions"]
    region = max((r for r in found if r["text"] == text), key=lambda r: r["y"])
    box = {"x": region["x"] - 0.004, "y": region["y"] - 0.004, "w": region["w"] + 0.008, "h": region["h"] + 0.008}
    reply = client.post(f"{page}/fixes", headers=PAGE, json={"kind": "field", "field": field, "box": box})
    assert reply.status_code == 200, reply.text


# A taught total ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "lines",
    [
        (("Total:", "$5,000.00"), ("Deposit received:", "-$2,000.00"), ("Amount due:", "$3,000.00")),
        (("Total:", "$5,000.00"), ("Deposit received:", "-$2,000.00"), ("Balance due:", "$3,000.00")),
        (("Total:", "$5,000.00"), ("Less deposit:", "-$2,000.00")),
    ],
)
def test_a_taught_total_leaves_what_another_bill_says_is_due(store, settings, send, lines):
    first = send("Invoice HP-101", GROSS)
    older = send("Invoice HP-102", _bill("HP-102", *lines))
    assert store.get_email(older.id).extracted.primary_amount == 3000.0
    _show(store, settings, first, "total", "$1,200.00")
    newer = send("Invoice HP-103", _bill("HP-103", *lines))
    for bill in (older, newer):
        stored = store.get_email(bill.id)
        assert stored.extracted.primary_amount == 3000.0
        assert any("$3,000.00" in task.title for task in stored.actions)


def test_a_total_shown_in_place_of_the_amount_due_is_read_that_way_again(store, settings, send):
    """The person was shown both figures and chose the total: that is what they asked for."""
    both = (("Total:", "$5,000.00"), ("Amount due:", "$90.00"))
    first = send("Invoice HP-101", _bill("HP-101", *both))
    _show(store, settings, first, "total", "$5,000.00")
    newer = send("Invoice HP-102", _bill("HP-102", ("Total:", "$700.00"), ("Amount due:", "$90.00")))
    assert store.get_email(newer.id).extracted.primary_amount == 700.0


# A due day and a number --------------------------------------------------------------------------------------


def test_a_due_day_taught_under_a_bare_date_leaves_another_bills_due_date(store, settings, send):
    first = send("Invoice HP-101", _pdf("INVOICE", ("Invoice Number:", "HP-101"), ("Date:", "12/31/2026"), ("Total:", "$640.00")))
    dated = (("Date:", "12/02/2026"), ("Due Date:", "01/15/2027"), ("Total:", "$90.00"))
    older = send("Invoice HP-102", _pdf("INVOICE", ("Invoice Number:", "HP-102"), *dated))
    _show(store, settings, first, "due_date", "12/31/2026")
    newer = send("Invoice HP-103", _pdf("INVOICE", ("Invoice Number:", "HP-103"), *dated))
    for bill in (older, newer):
        assert store.get_email(bill.id).extracted.primary_due == "2027-01-15"
    like_it = send("Invoice HP-104", _pdf("INVOICE", ("Invoice Number:", "HP-104"), ("Date:", "01/20/2027"), ("Total:", "$70.00")))
    assert store.get_email(like_it.id).extracted.primary_due == "2027-01-20"


def test_a_number_taught_under_ref_leaves_another_bills_invoice_number(store, settings, send):
    first = send("Your bill A", _pdf("INVOICE", ("Ref:", "HP-201"), ("Total:", "$640.00")))
    both = (("Ref:", "ACCT-55"), ("Invoice Number:", "HP-301"), ("Date:", "12/03/2026"), ("Terms:", "Net 30"), ("Balance due:", "$410.00"))
    older = send("Your bill B", _pdf("INVOICE", *both))
    assert store.get_email(older.id).extracted.primary_invoice == "HP-301"
    _show(store, settings, first, "invoice_number", "HP-201")
    newer = send("Your bill C", _pdf("INVOICE", *both))
    for bill in (older, newer):
        stored = store.get_email(bill.id)
        assert stored.extracted.primary_invoice == "HP-301"
        assert any("HP-301" in task.title for task in stored.actions)
    like_it = send("Your bill D", _pdf("INVOICE", ("Ref:", "HP-202"), ("Total:", "$70.00")))
    assert store.get_email(like_it.id).extracted.primary_invoice == "HP-202"


# A category correction -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["contract", "purchase_order", "vendor_statement", "tax_document", "remittance_advice"])
def test_a_correction_of_mail_with_no_bill_never_takes_an_invoices_task(store, settings, send, category):
    first = send("Documents from Harbor Plumbing 1001", _pdf("WORK AGREEMENT RIDER", ("Scope:", "site 4")))
    learn.record_correction(store, settings, email_id=first.id, corrected_category=category, reason="that is what it is")
    bill = send("Documents from Harbor Plumbing 1002", _bill("HP-102", ("Total Due:", "$5,000.00")))
    assert bill.category.value == "ap_invoice" and bill.folder == "important"
    assert any("HP-102" in task.title for task in bill.actions)
    like_it = send("Documents from Harbor Plumbing 1003", _pdf("WORK AGREEMENT RIDER", ("Scope:", "site 5")))
    assert like_it.category.value == category


def test_a_correction_of_a_bill_still_holds_for_the_next_one(store, settings, send):
    first = send("Documents from Harbor Plumbing 1001", _bill("HP-101", ("Total Due:", "$1,200.00")))
    learn.record_correction(store, settings, email_id=first.id, corrected_category="purchase_order", reason="it is our order")
    again = send("Documents from Harbor Plumbing 1002", _bill("HP-102", ("Total Due:", "$5,000.00")))
    assert again.category.value == "purchase_order"
