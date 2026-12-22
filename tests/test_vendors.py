"""Who is one vendor (vendors.py): one place mail comes from, never a name anyone can type."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, invoices, vendors
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 9, 22)  # a Tuesday
NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)


def mail(store, settings, number, amount="1,200.00", *, sender="ar@summitelectric.com", name="Summit Electric LLC", days=1, subject="", body="", top="",
         due="10/05/2026", to=(), reply_to="", paper=""):
    files = [RawAttachment(id=f"a-{number}-{days}", filename="invoice.txt", content_type="text/plain", size_bytes=len(paper), content=paper.encode())] if paper else []
    raw = RawMessage(
        id=f"v-{number}-{sender}-{days}", subject=subject or f"Invoice {number}", sender_name=name, sender_email=sender,
        received_at=NOW - timedelta(days=days), body_text=body or f"{top}Invoice number: {number}\nTotal due: ${amount}\nDue date: {due}", body_preview="", has_attachments=bool(paper), attachments=files,
        internet_message_id=f"<{number}-{days}-{sender}>", threading={"to": list(to)} if to else {}, reply_to=reply_to,
    )
    return process_message(raw, store, settings, now=NOW)


@pytest.fixture
def ours(settings):
    return settings.model_copy(update={"mailbox": "me@ourfirm.example"})


def rows(store, settings):
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]


def keys(store, settings):
    return {bill["invoice"]: bill["vendor_key"] for bill in rows(store, settings)}


def test_a_lookalike_signing_the_vendors_name_is_never_the_vendor(store, ours):
    mail(store, ours, "SE-2201", days=3)
    mail(store, ours, "SE-2240", "4,900.00", sender="ar@summitelectrlc.com", name="Summit Electric")
    assert keys(store, ours) == {"SE-2201": "summitelectric.com", "SE-2240": "summitelectrlc.com"}
    assert sorted(bills.totals(one) for one in bills.by_vendor(rows(store, ours))) == [["$1,200.00"], ["$4,900.00"]]


def test_two_names_at_one_address_are_one_vendor(store, ours):
    mail(store, ours, "SE-2201")
    mail(store, ours, "SE-2202", name="Summit Electrical", sender="jo@summitelectric.com")
    assert len(bills.by_vendor(rows(store, ours))) == 1


def test_a_billing_service_sends_for_each_vendor_apart(store, ours):
    mail(store, ours, "OW-1001", sender="quickbooks@notification.intuit.com", name="Oak Works LLC")
    mail(store, ours, "PC-1002", sender="quickbooks@notification.intuit.com", name="Pine Crest")
    mail(store, ours, "XX-1003", sender="quickbooks@notification.intuit.com", name="Intuit E-Commerce Service")
    mail(store, ours, "YY-1004", sender="quickbooks@notification.intuit.com", name="Intuit E-Commerce Service", days=2)
    found = keys(store, ours)
    assert found["OW-1001"] == "intuit.com~oakworks" and found["PC-1002"] == "intuit.com~pinecrest"
    assert found["XX-1003"] == found["YY-1004"] == "", "the service's own name says nobody"
    assert len(bills.by_vendor(rows(store, ours))) == 4


def test_a_service_answered_elsewhere_is_another_vendor(store, ours):
    mail(store, ours, "OW-1001", sender="quickbooks@notification.intuit.com", name="Oak Works LLC", reply_to="ar@oakworks.example")
    mail(store, ours, "OW-1002", sender="quickbooks@notification.intuit.com", name="Oak Works LLC", reply_to="oakworks@gmail.com")
    assert keys(store, ours) == {"OW-1001": "intuit.com~oakworks~oakworks.example", "OW-1002": "intuit.com~oakworks~oakworks@gmail.com"}


def test_at_a_free_mail_service_the_whole_address_is_the_vendor(store, ours):
    mail(store, ours, "PT-1001", sender="Pat.Tiling@gmail.com", name="Pat")
    mail(store, ours, "ST-1002", sender="sam@gmail.com", name="Pat")
    assert keys(store, ours) == {"PT-1001": "pat.tiling@gmail.com", "ST-1002": "sam@gmail.com"}


def test_one_that_a_colleague_forwards_is_its_senders(store, ours):
    paper = "INVOICE\nInvoice number: {}\nTotal due: $1,200.00\nDue date: 10/05/2026"
    quoted = "Please pay.\n\n---- Forwarded ----\nFrom: Summit Electric LLC <ar@summitelectric.com>\nSubject: Invoice\n\n"
    mail(store, ours, "SE-2201", sender="dana@ourfirm.example", name="Dana Reyes", body=quoted, paper=paper.format("SE-2201"))
    mail(store, ours, "SE-2240", sender="ar@evil.example", name="Dana Reyes", body=quoted, paper=paper.format("SE-2240"))
    assert keys(store, ours) == {"SE-2201": "summitelectric.com", "SE-2240": "evil.example"}, "only a colleague is believed on whose it was"


def test_a_colleague_whose_answers_go_elsewhere_is_not_believed(store, ours):
    quoted = "Please pay.\n\nFrom: Summit Electric LLC <ar@summitelectric.com>\nSubject: Invoice\n\n"
    paper = "INVOICE\nInvoice number: SE-2201\nTotal due: $1,200.00\nDue date: 10/05/2026"
    mail(store, ours, "SE-2201", sender="dana@ourfirm.example", name="Dana Reyes", body=quoted, paper=paper, reply_to="dana@evil.example")
    assert set(keys(store, ours).values()) <= {""}


def test_quickbooks_is_one_service_at_both_its_addresses():
    assert vendors.of_address("x@quickbooks.com", "Oak Works") == vendors.of_address("x@notification.intuit.com", "Oak Works LLC") != ""


def test_a_paper_with_no_sender_joins_nobody(store, ours):
    mail(store, ours, "SE-2201")
    paper = "INVOICE\nInvoice number: {}\nTotal due: $1,200.00\nDue date: 10/05/2026\n"
    mail(store, ours, "SE-2240", sender="scanner@ourfirm.example", name="Scanner", body="See attached.", paper=paper.format("SE-2240") + "Remit to: Summit Electric LLC\n")
    mail(store, ours, "SE-2250", sender="scanner@ourfirm.example", name="Scanner", days=2, body="See attached.", paper=paper.format("SE-2250"))
    assert keys(store, ours) == {"SE-2201": "summitelectric.com", "SE-2240": "paper~summitelectric", "SE-2250": ""}


def test_a_subdomain_is_its_companys_once_the_company_has_written(store, ours):
    mail(store, ours, "SE-2201", sender="ar@mail.summitelectric.com")
    assert keys(store, ours) == {"SE-2201": "mail.summitelectric.com"}
    mail(store, ours, "SE-2202")
    assert set(keys(store, ours).values()) == {"summitelectric.com"}


def test_a_shared_ending_joins_nobody(store, ours):
    mail(store, ours, "AA-1001", sender="ar@acme.co.uk", name="Acme")
    mail(store, ours, "BB-1002", sender="ar@birch.co.uk", name="Birch")
    mail(store, ours, "CC-1003", sender="x@co.uk", name="X")
    mail(store, ours, "DD-1004", sender="ar@acme.onmicrosoft.com", name="Acme")
    mail(store, ours, "EE-1005", sender="x@onmicrosoft.com", name="X")
    assert len(set(keys(store, ours).values())) == 5


def test_a_domain_is_one_however_it_is_spelled():
    assert vendors.of_address("ar@xn--mller-kva.de") == vendors.of_address("ar@MÜLLER.de")
    assert vendors.of_address("ar@summіtelectric.com") != vendors.of_address("ar@summitelectric.com"), "a Cyrillic letter in it"


def test_names_in_other_letters_are_not_all_one():
    assert vendors.plain("株式会社山田") != vendors.plain("大阪電気") and vendors.plain("株式会社山田")
    assert vendors.plain("Summit Electric, LLC") == vendors.plain("SUMMIT ELECTRIC")


def test_two_people_quoted_at_a_free_mail_service_are_two_places():
    body = "From: Pat <pat@gmail.com>\nhi\nFrom: Sam <sam@gmail.com>\nhi"
    assert invoices.forwarded_from(body, set()) == ("", "")


def test_two_vendors_of_one_service_quoted_are_nobodys():
    body = "From: Oak Works <quickbooks@notification.intuit.com>\nhi\nFrom: Pine Crest <quickbooks@notification.intuit.com>\nhi"
    assert invoices.forwarded_from(body, set()) == ("", "")


def test_every_bill_is_with_one_vendor_or_none(store, ours):
    """The pages of all vendors, and the bills with none, add up to Bills to pay."""
    mail(store, ours, "SE-2201")
    mail(store, ours, "SE-2201", sender="ar@summitelectrlc.com", days=3)
    mail(store, ours, "PC-1002", "300.10", sender="quickbooks@notification.intuit.com", name="Pine Crest")
    mail(store, ours, "SE-2250", "50.00", sender="scanner@ourfirm.example", name="Scanner", body="See attached.", paper="INVOICE\nInvoice number: SE-2250\nTotal due: $50.00\nDue date: 10/05/2026")
    found = bills.board(store, ours, TODAY)
    owed = [bill for group in found["groups"] for bill in group["bills"] if bills.is_owed(bill)]
    assert sorted(bill["id"] for one in bills.by_vendor(owed) for bill in one) == sorted(bill["id"] for bill in owed)
    assert bills.totals([bill for one in bills.by_vendor(owed) for bill in one]) == found["totals"]


def test_the_chat_never_adds_a_lookalikes_bill_to_the_vendors(store, ours):
    from controller_inbox import bills_asked

    mail(store, ours, "SE-2201", days=3)
    mail(store, ours, "SE-2240", "4,900.00", sender="ar@summitelectrlc.com")
    owed = bills_asked.who_is_owed(store, ours, "who do we owe the most?", TODAY)
    said = bills_asked.owed_answer("", owed, {})
    assert "**Summit Electric LLC (summitelectrlc.com)** · $4,900.00 · 1 bill" in said
    assert "**Summit Electric LLC (summitelectric.com)** · $1,200.00 · 1 bill" in said
    assert "$6,100.00 ·" not in said
