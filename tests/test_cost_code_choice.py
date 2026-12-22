"""Which cost code an AP invoice is suggested, and that the list of them is never lost: another vendor's code isn't
taken for this one's, a tax or freight line isn't what was bought, a workbook that can't be read for a moment changes
nothing, a confirmed code stays, and a long list is checked in no time."""

from __future__ import annotations

import time

import openpyxl
import pytest
from fastapi.testclient import TestClient

from controller_inbox import cost_codes, services, web
from helpers import PAGE
from test_cost_codes import _invoice, _write_codes

CODES = [
    ("Janitorial services", "1100.6110.100"),
    ("Legal fees", "1100.6420.100"),
    ("Freight and delivery", "1100.6300.200"),
    ("Office supplies", "1100.6200.100"),
    ("Electricity utilities", "1100.6500.100"),
]
JANITORIAL, LEGAL, SUPPLIES = "1100.6110.100", "1100.6420.100", "1100.6200.100"
BOUGHT = [
    ("Office supplies - head office", "1100.6110.100"),
    ("Freight", "1100.6420.100"),
    ("Sales tax", "1100.6900.100"),
    ("Legal fees - corporate", "1100.7250.100"),
    ("Insurance", "1100.7700.100"),
]


def add(store, email_id, *, name="Billing", to="", **kwargs):
    email = _invoice(email_id, **kwargs)
    email.sender_name = name
    if to:
        email.threading = {"to": [to]}
    store.upsert_email(email)
    return email


def suggested(store, settings, email_id):
    cost_codes.refresh(store, settings, email_ids=[email_id], force=True)
    return [item["code"] for item in store.cost_coding(email_id)["codes"]]


# The code confirmed for a vendor is that vendor's -------------------------------------------------------------


@pytest.mark.parametrize("sender", ["quickbooks@notification.intuit.com", "invoices@bill.com"])
def test_another_vendor_billing_from_the_same_address_keeps_its_own_code(settings, store, sender):
    _write_codes(settings, CODES)
    add(store, "1001", name="Sparkle Cleaning LLC", sender=sender, body="Please find your invoice 1001. Janitorial services, September. Amount due: $450.00.")
    assert suggested(store, settings, "1001") == [JANITORIAL]
    cost_codes.revise(store, settings, "1001", ["1100.6500.100"])  # not the description's: only the history says it
    add(store, "5588", name="Hart & Boone Law", sender=sender, body="Please find your invoice 5588. Legal fees for the lease review. Amount due: $2,300.00.")
    assert suggested(store, settings, "5588") == [LEGAL]
    add(store, "77", name="Third Vendor", sender=sender, body="Please find your invoice 77 for September. Amount due: $90.00.")
    assert suggested(store, settings, "77") == [] and [item["code"] for item in store.cost_coding("77")["others"]] == ["1100.6500.100"]
    # The first vendor's next one, though the last code confirmed from the address is the law firm's.
    cost_codes.confirm(store, settings, "5588")
    add(store, "1002", name="Sparkle Cleaning, LLC via QuickBooks", sender=sender, body="Please find your invoice 1002. Janitorial services, October. Amount due: $450.00.")
    assert suggested(store, settings, "1002") == ["1100.6500.100"]


def test_a_colleague_or_a_scanner_passing_invoices_on_is_not_their_vendor(settings, store):
    _write_codes(settings, CODES)
    sparkle = "Sparkle Cleaning LLC\n12 Main Street, Springfield\nInvoice 1001\nJanitorial services\nTotal due $450.00"
    hart = "Hart & Boone LLP\n9 Court Street, Springfield\nInvoice 5588\nLegal fees\nTotal due $2,300.00"
    passed_on = dict(name="Maya Chen", sender="maya@taz.com", to="ap@taz.com")
    add(store, "s1", text=sparkle, **passed_on)
    cost_codes.refresh(store, settings)
    cost_codes.revise(store, settings, "s1", ["1100.6500.100"])
    add(store, "h1", text=hart, **passed_on)
    assert suggested(store, settings, "h1") == [LEGAL]
    add(store, "s2", text=sparkle.replace("1001", "1002"), **passed_on)
    assert suggested(store, settings, "s2") == ["1100.6500.100"]


def test_the_words_a_colleague_passes_an_invoice_on_with_are_no_vendor(settings, store):
    _write_codes(settings, CODES)
    forwarded = "FYI\n\nFrom: {0} <ar@{1}>\nSent: Monday, September 21, 2026 9:00 AM\nTo: Maya Chen\nSubject: Invoice\n\nYour invoice for September. Amount due $450.00."
    passed_on = dict(name="Maya Chen", sender="maya@taz.com", to="ap@taz.com")
    add(store, "s1", body=forwarded.format("Sparkle Cleaning", "sparkle.example"), **passed_on)
    cost_codes.refresh(store, settings)
    cost_codes.revise(store, settings, "s1", [JANITORIAL])
    add(store, "h1", body=forwarded.format("Hart Law", "hart.example"), **passed_on)
    assert suggested(store, settings, "h1") == []
    add(store, "s2", body=forwarded.format("Sparkle Cleaning", "sparkle.example"), **passed_on)
    assert suggested(store, settings, "s2") == [JANITORIAL]


def test_a_vendor_writing_under_two_names_is_still_that_vendor(settings, store):
    _write_codes(settings, CODES)
    add(store, "a", name="Staples Billing", sender="ar@staples.example", body="Your September invoice. Amount due $20.00.")
    cost_codes.refresh(store, settings)
    cost_codes.revise(store, settings, "a", [SUPPLIES])
    add(store, "b", name="Jane Roe", sender="ar@staples.example", body="Your October invoice. Amount due $20.00.")
    assert suggested(store, settings, "b") == [SUPPLIES]


# What was bought, not its tax or freight ----------------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "Office supplies order: copy paper, toner, pens\nSubtotal $210.00\nFreight $0.00\nSales tax $17.33\nTotal due $227.33",
    "We have shipped the office supplies you ordered.\nSubtotal $210.00\nFreight $0.00\nTotal due $210.00",
    "Item: Office supplies | Qty: 1 | Amount: $640.00\nItem: Freight | Qty: 1 | Amount: $12.00\nItem: Sales tax | Qty: not listed | Amount: $0.00\nItem: Amount due | Amount: $652.00",
    "A4 (Item): Office supplies | B4 (Qty): 1 | C4 (Amount): $640.00\nA5 (Item): Freight | B5 (Qty): 1 | C5 (Amount): $12.00\nA7 (Item): Amount due | C7 (Amount): $652.00",
    "Office supplies $210.00, freight $9.00, sales tax $17.33. Amount due $236.33.",
    "Office supplies, September\nFreight terms: Prepaid\nShip via: UPS Freight\nSales tax (8.25%): $17.33\nTotal due $227.33",
])
def test_a_tax_or_freight_line_does_not_win_over_what_was_bought(settings, store, text):
    _write_codes(settings, BOUGHT)
    add(store, "x", text=text)
    assert suggested(store, settings, "x") == ["1100.6110.100"]


def test_a_charge_alone_is_offered_not_suggested_unless_it_is_the_bill(settings, store):
    _write_codes(settings, BOUGHT)
    add(store, "lawn", text="Landscaping, September\nSales tax $17.33\nTotal due $227.33")
    assert suggested(store, settings, "lawn") == []
    assert [item["description"] for item in store.cost_coding("lawn")["others"]] == ["Sales tax"]
    add(store, "zero", text="Landscaping, September\nFreight $0.00\nTotal due $210.00")
    assert suggested(store, settings, "zero") == [] and store.cost_coding("zero")["others"] == []
    for n, text in enumerate(["Freight Kingston to Montego Bay $640.00\nAmount due $640.00", "Freight $640.00\nSales tax $20.00\nTotal $660.00"]):
        add(store, f"truck{n}", text=text)
        assert suggested(store, settings, f"truck{n}") == ["1100.6420.100"], text


def test_a_longer_description_half_said_beats_one_common_word(settings, store):
    _write_codes(settings, BOUGHT)
    add(store, "y", text="Office supplies, September. Goods in transit are covered by our insurance.\nTotal due $210.00")
    assert suggested(store, settings, "y") == ["1100.6110.100"]


# A workbook that can't be read for a moment ------------------------------------------------------------------


@pytest.fixture
def locked(monkeypatch):
    """locked(True): the workbook is open in Excel, which lets nobody else read it."""
    real = openpyxl.load_workbook
    state = {"on": False}

    def load(path, *args, **kwargs):
        if state["on"]:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(openpyxl, "load_workbook", load)
    return lambda on: state.update(on=on)


def test_a_workbook_open_in_excel_changes_nothing_and_works_again_once_closed(settings, store, locked):
    _write_codes(settings, CODES)
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    add(store, "1001", body="Janitorial services, September. Amount due: $450.00.")
    cost_codes.refresh(store, settings)
    cost_codes._cache.clear()
    locked(True)
    page = client.get("/api/coding").json()
    assert "Close it in Excel" in page["warnings"][0]
    assert [item["code"] for item in store.cost_coding("1001")["codes"]] == [JANITORIAL]
    client.post("/coding/check")
    assert store.cost_coding("1001")["status"] == "suggested"
    with pytest.raises(ValueError, match="couldn't be read"):
        cost_codes.revise(store, settings, "1001", [LEGAL])
    # One that comes in meanwhile is listed, and gets its code once the workbook can be read.
    add(store, "1002", body="Legal fees, September. Amount due: $450.00.", sender="ar@hart.example")
    cost_codes.refresh(store, settings, email_ids=["1002"])
    assert store.cost_coding("1002")["status"] == "unmatched"
    locked(False)
    assert client.get("/api/coding").json()["warnings"] == []
    assert [item["code"] for item in store.cost_coding("1002")["codes"]] == [LEGAL]
    cost_codes.revise(store, settings, "1001", [LEGAL])
    assert store.cost_coding("1001")["status"] == "confirmed"


# A confirmed code stays --------------------------------------------------------------------------------------


@pytest.mark.parametrize("becomes", ["an invoice still", "no invoice"])
def test_a_code_confirmed_during_a_check_is_kept(settings, store, monkeypatch, becomes):
    _write_codes(settings, CODES)
    for n in range(3):
        add(store, f"i{n}", body="Something else. Amount due: $450.00.", sender=f"b{n}@x{n}.example")
    cost_codes.refresh(store, settings)
    real = cost_codes.suggest

    def confirmed_meanwhile(store_, email, *args, **kwargs):
        if email.id == "i0" and store.cost_coding("i2")["status"] != "confirmed":
            cost_codes.revise(store, settings, "i2", [LEGAL])
        return real(store_, email, *args, **kwargs)

    monkeypatch.setattr(cost_codes, "suggest", confirmed_meanwhile)
    if becomes == "no invoice":
        was = cost_codes.is_ap_invoice
        monkeypatch.setattr(cost_codes, "is_ap_invoice", lambda email: email.id != "i2" and was(email))
    cost_codes.refresh(store, settings, email_ids=["i0", "i1", "i2"], force=True)
    kept = store.cost_coding("i2")
    assert kept["status"] == "confirmed" and kept["codes"][0]["code"] == LEGAL and kept["decided_at"]
    # The person can still change it.
    cost_codes.revise(store, settings, "i2", [SUPPLIES])
    assert store.cost_coding("i2")["codes"][0]["code"] == SUPPLIES


# A long list ---------------------------------------------------------------------------------------------------


def test_a_long_list_of_codes_is_checked_in_no_time(settings, store):
    rows = [(f"Project {i} works", f"{1000 + i % 40}.{6000 + i}.{100 + i % 9}") for i in range(800)]
    _write_codes(settings, rows, numbers=(("Rent", 1100.611),))
    book = cost_codes.load(settings)
    lines = "\n".join(f"Line {j} widget part 88{j} qty {j} price {j * 3.17:.2f} amount {j * 12.4:.2f} delivery notes" for j in range(80))
    text = f"{lines}\nAP: OO1O2O,6O2O. 1O2 and 1100.6110, not 1020.6020.999"
    email = _invoice("big", text=text)
    started = time.process_time()
    for _ in range(20):
        found = cost_codes.codes_on(email, book)
        missing = cost_codes.unlisted_codes(email, book)
        cost_codes.by_description(email, book)
    spent = time.process_time() - started
    assert [item["code"] for item in found] == ["1020.6020.102", "1100.611"] and missing == ["1020.6020.999"]
    assert spent < 4, "it was 0.8 s an invoice"


@pytest.mark.parametrize("piece", ["freight|", "freight ", "freight & ", "A1 (", "a: ", " ", "1,", "$", "tax on "])
def test_a_long_line_of_anything_is_read_in_no_time(piece):
    started = time.process_time()
    cost_codes._bought("tax" + (piece * 60_000)[:60_000] + "x")
    assert time.process_time() - started < 3


def test_the_coding_page_opens_with_the_new_codes(settings, store):
    _write_codes(settings, CODES)
    add(store, "1001", body="Janitorial services, September. Amount due: $450.00.")
    assert services.coding_rows(store, settings, "suggested")[2] == 1
    _write_codes(settings, [("Cleaning", "1.2222")])
    assert services.coding_rows(store, settings, "suggested")[2] == 0
