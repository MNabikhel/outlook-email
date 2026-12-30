"""Payment runs (pay_run.py): choosing bills, the page for whoever approves, marking them done together, and all that can
change about a bill in between. All mail here is invented."""

from __future__ import annotations

import csv
import io
import threading
import time
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, pay_run, services
from controller_inbox.demo import make_pdf
from controller_inbox.extract import extract_fields
from controller_inbox.mail_identity import find_existing
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE, fine_clock

TODAY = date(2026, 9, 22)  # a Tuesday
NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)


@pytest.fixture
def bill(store, settings):
    def add(number, amount="$100.00", *, due="09/25/2026", body="", days=1, name="Harbor Packaging", sender="ap@harbor.example", subject="", files=()):
        lines = [f"Invoice number: {number}" if number else "", f"Amount due: {amount}" if amount else "", f"Due date: {due}" if due else "", body]
        return process_message(RawMessage(
            id=f"m-{number}-{days}-{sender}", subject=subject or f"Invoice {number}", sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=days),
            body_text="\n".join(line for line in lines if line), body_preview="", has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{number}-{days}-{sender}>",
        ), store, settings, now=NOW)

    return add


@pytest.fixture
def held(bill, store):
    email = bill("BAD-1", "$9,000.00", name="Mallory Supply", sender="pay@mallory-supply.example", body="Our bank details changed. New account number 12345678, routing 021000021.")
    if "fraud_risk" not in email.flags:
        store.change_email(email.id, lambda one: one.flags.append("fraud_risk"))
    return store.get_email(email.id)


def colleague(store, settings, words, *, subject="Re: Invoice HP-1", files=(), name="Dana"):
    """An email from someone at the user's own company."""
    return process_message(RawMessage(
        id=f"from-{name}", subject=subject, sender_name=name, sender_email=f"{name.lower()}@buildco.example", received_at=NOW, body_text=words, body_preview="",
        has_attachments=bool(files), attachments=list(files), internet_message_id=f"<from-{name}>", threading={"to": ["you@buildco.example"]}), store, settings, now=NOW)


def _all(store, settings):
    return {row["invoice"] or row["vendor"]: row for group in pay_run.choices(store, settings, TODAY)["groups"] for row in group["bills"]}


def _make(store, settings, *names, n=None):
    here = _all(store, settings) if n is None else {row["invoice"] or row["vendor"]: row for group in pay_run.choices(store, settings, TODAY, n)["groups"] for row in group["bills"]}
    return pay_run.save(store, settings, TODAY, [here[name] for name in names], n)


def _view(store, settings, n):
    return pay_run.view(store, settings, TODAY, n)


def _pay(store, settings, n):
    return pay_run.mark_paid(store, settings, TODAY, n, _view(store, settings, n)["seen"])


def _to_pay(store, settings):
    return {one["invoice"] for group in bills.board(store, settings, TODAY)["groups"] for one in group["bills"] if one["counted"]}


def _numbers(rows):
    return [row["invoice"] for row in rows]


def test_a_run_from_choosing_to_paid_and_back(store, settings, bill):
    bill("HP-1", "$100.10")
    bill("HP-2", "$200.20")
    bill("HP-3", "$5.00")
    n = _make(store, settings, "HP-1", "HP-2")
    found = _view(store, settings, n)
    assert found["totals"] == ["$300.30"] and _numbers(found["bills"]) == ["HP-1", "HP-2"] and not found["out"]
    assert _pay(store, settings, n) == {"marked": 2, "left": 0}
    assert _to_pay(store, settings) == {"HP-3"}
    paid = _view(store, settings, n)
    assert paid["state"] == "paid" and paid["totals"] == ["$300.30"] and paid["paid_on"] == "Sep 22, 2026"
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 2, "left": 0}
    assert _to_pay(store, settings) == {"HP-1", "HP-2", "HP-3"} and _view(store, settings, n)["state"] == "open"


def test_currencies_are_never_added_together(store, settings, bill):
    bill("A-1", "$100.00")
    bill("B-1", "€50.00")
    bill("B-2", "€25.50")
    found = _view(store, settings, _make(store, settings, "A-1", "B-1", "B-2"))
    assert sorted(found["totals"]) == ["$100.00", "€75.50"]


def test_held_mail_is_not_offered_and_is_refused(store, settings, bill, held):
    bill("HP-1")
    found = pay_run.choices(store, settings, TODAY)
    assert found["held"] == 1 and held.id not in {row["id"] for group in found["groups"] for row in group["bills"]}
    for which in ("", "email", "body"):
        with pytest.raises(services.Invalid) as refused:
            pay_run.save(store, settings, TODAY, [_all(store, settings)["HP-1"], {"id": held.id, "bill": which, "amount_label": "$9,000.00"}])
        assert refused.value.notice == "bill-held"
    assert store.pay_runs() == []


def test_a_bill_held_after_it_was_chosen_is_not_paid_with_the_rest(store, settings, bill):
    bill("HP-1", "$100.00")
    bad = bill("ZZ-9", "$9,000.00", name="Zed Supply", sender="ar@zed.example")
    n = _make(store, settings, "HP-1", "ZZ-9")
    before = _view(store, settings, n)["seen"]
    store.change_email(bad.id, lambda one: one.flags.append("fraud_risk"))
    found = _view(store, settings, n)
    assert found["totals"] == ["$100.00"] and found["out"][0]["why"].startswith("Now held as possible payment fraud")
    assert found["out"][0]["amount"] is None
    with pytest.raises(services.Invalid, match="changed since the page was opened"):
        pay_run.mark_paid(store, settings, TODAY, n, before)
    assert _pay(store, settings, n) == {"marked": 1, "left": 1}
    assert not store.is_done(bad.id)
    assert "9,000" not in pay_run.as_csv(_view(store, settings, n)) and "9000" not in pay_run.as_csv(_view(store, settings, n))


def test_a_bill_paid_elsewhere_is_out_of_the_sum_and_stays_done_on_undo(store, settings, bill):
    bill("HP-1", "$100.00")
    other = bill("HP-2", "$50.00")
    n = _make(store, settings, "HP-1", "HP-2")
    services.mark_bill(store, settings, other.id, "", "done", TODAY)
    found = _view(store, settings, n)
    assert found["totals"] == ["$100.00"] and "Already marked done" in found["out"][0]["why"]
    _pay(store, settings, n)
    pay_run.undo_paid(store, settings, TODAY, n)
    assert store.is_done(other.id) and _to_pay(store, settings) == {"HP-1"}


def test_undo_leaves_a_bill_that_was_marked_again_since(store, settings, bill):
    one = bill("HP-1")
    bill("HP-2")
    n = _make(store, settings, "HP-1", "HP-2")
    _pay(store, settings, n)
    services.mark_bill(store, settings, one.id, "", "", TODAY)
    assert "Put back since" in _view(store, settings, n)["bills"][0]["checks"][0]
    services.mark_bill(store, settings, one.id, "", "done", TODAY)
    with store.connect() as conn:  # a second later, as a person would
        conn.execute("UPDATE emails SET done_at = '2027-01-01T00:00:00+00:00' WHERE id = ?", (one.id,))
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1, "left": 1}
    assert store.is_done(one.id)


@pytest.mark.parametrize("state, why", [("hold", "hold"), ("not_bill", "not a bill")])
def test_a_bill_put_on_hold_or_taken_off_is_out_of_the_sum(store, settings, bill, state, why):
    one = bill("HP-1", "$100.00")
    bill("HP-2", "$50.00")
    n = _make(store, settings, "HP-1", "HP-2")
    if state == "hold":
        key = _all(store, settings)["HP-1"]["bill"]
        services.mark_paying(store, settings, one.id, key, "hold", TODAY)
    else:
        services.mark_bill(store, settings, one.id, "", "not_bill", TODAY)
    found = _view(store, settings, n)
    assert found["totals"] == ["$50.00"] and why in found["out"][0]["why"].lower()
    _pay(store, settings, n)
    assert not store.is_done(one.id)


def test_a_corrected_bill_takes_the_first_out_of_the_run(store, settings, bill):
    bill("HP-1", "$100.00", days=3)
    n = _make(store, settings, "HP-1")
    bill("HP-1", "$80.00", days=1, body="This is a corrected invoice and replaces the earlier one.", subject="Corrected invoice HP-1")
    found = _view(store, settings, n)
    assert found["bills"] == [] and "eplaced" in found["out"][0]["why"]
    with pytest.raises(services.Invalid, match="nothing was marked"):
        _pay(store, settings, n)


def test_an_amount_read_otherwise_since_is_asked_about_again(store, settings, bill):
    one = bill("HP-1", "$100.00")
    n = _make(store, settings, "HP-1")

    def reread(email):
        email.body_text = email.body_text.replace("$100.00", "$900.00")
        email.extracted = extract_fields(email.body_text, as_of=TODAY)

    store.change_email(one.id, reread)
    found = _view(store, settings, n)
    assert found["totals"] == [] and "$900.00 now" in found["out"][0]["why"] and "$100.00 then" in found["out"][0]["why"]
    _make(store, settings, "HP-1", n=n)
    assert _view(store, settings, n)["totals"] == ["$900.00"]


def test_the_page_must_show_the_amount_the_bill_has(store, settings, bill):
    bill("HP-1", "$100.00")
    row = {**_all(store, settings)["HP-1"], "amount_label": "$10.00"}
    with pytest.raises(services.Invalid, match="not what the page showed"):
        pay_run.save(store, settings, TODAY, [row])


def test_a_bill_is_in_one_open_run_only(store, settings, bill):
    bill("HP-1")
    bill("HP-2")
    chosen = _all(store, settings)
    first = _make(store, settings, "HP-1")
    assert _all(store, settings)["HP-1"]["cant"] == f"In payment run {first}, not paid yet"
    with pytest.raises(services.Invalid, match="another payment run"):
        pay_run.save(store, settings, TODAY, [chosen["HP-1"], chosen["HP-2"]])
    pay_run.set_aside(store, first)
    second = _make(store, settings, "HP-1", "HP-2")
    with pytest.raises(services.Invalid, match="another payment run"):
        pay_run.set_aside(store, first, undo=True)
    assert _view(store, settings, second)["count"] == 2


def test_the_same_bill_named_twice_counts_once(store, settings, bill):
    bill("HP-1", "$100.00")
    row = _all(store, settings)["HP-1"]
    assert _view(store, settings, pay_run.save(store, settings, TODAY, [row, dict(row)]))["totals"] == ["$100.00"]


def test_a_copy_cannot_be_chosen(store, settings, bill):
    bill("HP-1", "$100.00", days=2)
    bill("HP-1", "$100.00", days=1)
    rows = [row for group in pay_run.choices(store, settings, TODAY)["groups"] for row in group["bills"]]
    assert sorted(bool(row["cant"]) for row in rows) == [False, True]
    with pytest.raises(services.Invalid, match="copy"):
        pay_run.save(store, settings, TODAY, rows)


def test_a_bill_with_no_amount_is_in_no_sum_and_says_so(store, settings, bill):
    bill("HP-1", "$100.00")
    bill("HP-2", "", files=(RawAttachment(id="f", filename="HP-2.pdf", content_type="application/pdf", size_bytes=1, content=make_pdf([["INVOICE", "Invoice number: HP-2", "See the schedule for the sum"]])),))
    here = _all(store, settings)
    assert here["HP-2"]["amount"] is None and here["HP-2"]["look"], "never ticked with the rest"
    found = _view(store, settings, _make(store, settings, "HP-1", "HP-2"))
    assert found["totals"] == ["$100.00"] and found["no_amount"] == 1
    assert [row["in_total"] for row in csv.DictReader(io.StringIO(pay_run.as_csv(found)))] == ["yes", "no"]


def test_the_same_invoice_again_after_it_was_paid_says_so(store, settings, bill):
    one = bill("HP-1", "$100.00", days=3)
    n = _make(store, settings, "HP-1")
    _pay(store, settings, n)
    store.delete_emails([one.id])  # deleted in Outlook: only the run remembers
    bill("HP-1", "$100.00", days=0)
    row = _all(store, settings)["HP-1"]
    assert any(f"marked paid in payment run {n}" in check for check in row["checks"]) and row["look"]
    assert _view(store, settings, n)["totals"] == ["$100.00"], "a past run stays as it was"


def test_a_run_marked_paid_is_not_marked_twice(store, settings, bill):
    bill("HP-1")
    n = _make(store, settings, "HP-1")
    seen = _view(store, settings, n)["seen"]
    pay_run.mark_paid(store, settings, TODAY, n, seen)
    with pytest.raises(services.Invalid, match="marked paid already"):
        pay_run.mark_paid(store, settings, TODAY, n, seen)
    with pytest.raises(services.Invalid, match="isn't open"):
        pay_run.choices(store, settings, TODAY, n)


@pytest.mark.parametrize("words", [
    "Pay to account number 12345678 at First Bank", "IBAN GB82 WEST 1234 5698 7654 32", "routing 021000021", "SWIFT code DEUTDEFF500", "account ending in 4417",
    "New bank account 1234 5678 9012", "account ****4417", "sort code 12-34-56 acct 87654321", "BSB 062000 account 11223344",
])
def test_no_bank_details_are_left_in_any_words(words):
    said = pay_run.no_bank(f"Invoice HP-20431: {words}", ("HP-20431",))
    assert "HP-20431" in said
    for secret in ("12345678", "4417", "021000021", "DEUTDEFF", "9012", "87654321", "11223344", "7654 32", "062000"):
        assert secret not in said


@pytest.mark.parametrize("words", ["Invoice 2026091100234 for September", "PO 241-4, job 1180", "Rent, Dec 2026", "Up to $12,000.00 off (2%) if paid by Fri Sep 25"])
def test_ordinary_words_stay_as_they_are(words):
    assert pay_run.no_bank(words, ("2026091100234",)) == words


def test_the_printed_page_and_the_spreadsheet(store, settings, bill):
    bill("HP-1", "$1,100.00", name="=cmd|' /C calc'!A0", subject="=HYPERLINK(\"http://x.example\") bank account 12345678 for HP-1", body="Bank: First, account number 12345678, routing 021000021")
    client = TestClient(create_app(settings, store), headers=PAGE)
    rows = [row for group in client.get("/api/pay-runs").json()["groups"] for row in group["bills"]]
    made = client.post("/api/pay-runs", json={"bills": rows})
    assert made.status_code == 200, made.text
    n = made.json()["n"]
    page = client.get(f"/pay-run/{n}")
    assert page.status_code == 200 and "$1,100.00" in page.text and "Approved by" in page.text and pay_run.USE_FILE.split(",")[0] in page.text and "pays nothing" in page.text
    got = client.get(f"/pay-run/{n}/list.csv")
    assert got.content.startswith(b"\xef\xbb\xbf")
    for text in (page.text, got.text, client.get(f"/api/pay-runs/{n}").text):
        assert "12345678" not in text and "021000021" not in text and "5678" not in text
    for row in csv.reader(io.StringIO(got.text.lstrip("\ufeff"))):
        assert not any(cell[:1] in "=+-@" for cell in row if cell)
    assert client.get("/pay-run/99").status_code == 404 and client.get("/api/pay-runs/99").status_code == 404


def test_bills_to_pay_says_which_run_a_bill_is_in(store, settings, bill):
    one = bill("HP-1")
    n = _make(store, settings, "HP-1")
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert [key.split("#")[0] for key, run in client.get("/api/bills").json()["in_runs"].items() if run == n] == [one.id]


def test_a_database_from_before_gets_the_tables_and_keeps_its_mail(store, settings, bill):
    bill("HP-1")
    with store.connect() as conn:
        conn.execute("DROP TABLE pay_runs")
        conn.execute("DROP TABLE pay_run_bills")
    from controller_inbox.store import Store

    again = Store(settings.db_path)
    assert again.pay_runs() == [] and _to_pay(again, settings) == {"HP-1"}


def _pdf(name, *lines):
    return RawAttachment(id=name, filename=name, content_type="application/pdf", size_bytes=1, content=make_pdf([list(lines)]))


def _two(bill, first="a.pdf"):
    return bill("", "", due="", subject="Two invoices", files=[
        _pdf(first, "INVOICE", "Harbor Packaging", "Invoice number: MA-1", "Amount due: $100.10", "Due date: 09/25/2026"),
        _pdf("b.pdf", "INVOICE", "Harbor Packaging", "Invoice number: MB-2", "Amount due: $200.20", "Due date: 09/25/2026")])


@pytest.mark.parametrize("subject, name, first, secret", [
    ("HP-1: IBAN DE89370400440532013000 PLEASE USE", "", "", "DE89370400440532013000"),
    ("HP-1, pay to First Bank 12345678, thanks", "", "", "12345678"),
    ("HP-1", "Harbor (bank 12345678, sort 12.34.56)", "", "12345678"),
    ("HP-1", "Harbor sort code 12.34.56", "", "12.34.56"),
    ("HP-1 SWIFT code is DEUTDEFF500", "", "", "DEUTDEFF500"),
    ("HP-1 pay to account x4417", "", "", "4417"),
    ("", "", "MA-1_acct_12345678.pdf", "12345678"),
])
def test_bank_details_reach_no_page_and_no_file(store, settings, bill, subject, name, first, secret):
    if first:
        _two(bill, first)
        n = _make(store, settings, "MA-1")
    else:
        bill("HP-1", subject=subject, name=name or "Harbor Packaging")
        n = _make(store, settings, "HP-1")
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert [url for url in (f"/pay-run/{n}", f"/pay-run/{n}/list.csv", f"/api/pay-runs/{n}", "/api/pay-runs") if secret in client.get(url).text] == []


@pytest.mark.parametrize("words, secret", [
    ("pay to GB82WEST12345698765432 REF HP1", "98765432"), ("de89370400440532013000", "37040044"), ("bank_details_12345678.pdf", "12345678"),
    ("routing_021000021_acct_12345678.pdf", "021000021"), ("Bank: First, 021000021, 7", "021000021"), ("account ...4417", "4417"), ("card 4111-1111-1111-1111, now", "1111"),
    ("4111.1111.1111.1111", "1111"), ("acc no.12345678", "12345678"), ("Kontonummer 1234567", "1234567"), ("S/C 12-34-56", "34-56"), ("sort code: 12\u201334\u201356", "56"),
    ("bank: DEUTDEFF500", "DEUTDEFF"), ("account 1234.5678.9012", "9012"), ("account 1234/5678", "5678"), ("acct12345678", "12345678"), ("sort code 12/10/26", "12/10"),
    ("SWIFT DEUTDEFF", "DEUT"), ("BIC NWBKGBKL", "NWBK"), ("SWIFT (DEUTDEFF)", "DEUT"), ("SWIFT - DEUTDEFF", "DEUT"), ("bank NWBKGBKL", "NWBK"), ("ABA 021000021 account PO 12345678", "12345678"),
    ("account order 12345678", "12345678"), ("account AB-123456", "123456"), ("account INV-12345678", "12345678"), ("routing lot 021000021", "021000021"), ("wire 12345678 First", "12345678"),
    ("transfer to 12345678", "12345678"), ("Kto 12345678 BLZ 37040044", "12345678"), ("Kto 12345678 BLZ 37040044", "37040044"), ("sort code 12:34:56 acct 12:34:56:78", ":"),
    ("visa ending in 4417", "4417"), ("IFSC HDFC0001234", "0001234"), ("acct: $12345678", "12345678"), ("021-000-021", "021"), ("amex 3782.822463.10005", "10005"), ("deposit to 12345678", "12345678"),
    ("remit 12345678", "12345678"), ("giro 12345678", "12345678"), ("acnt 12345678", "12345678"), ("a.c. 12345678", "12345678"),
    ("account 1234\u200b5678", "5678"), ("swift: deutdeff", "deutdeff"), ("GB82 WEST 1234 5698 7654 32", "5698"), ("account \uff11\uff12\uff13\uff14\uff15\uff16", "\uff13"),
])
def test_bank_details_in_odd_spacing_are_left_out_too(words, secret):
    assert secret not in pay_run.no_bank(words)


@pytest.mark.parametrize("words", [
    "Invoice HP-1 dated 2026-09-21", "Invoice HP-1 for service 09-01-2026 to 09-15-2026", "Wire Rope 2000 Inc", "Invoice HP-1 on your account, September 2026",
    "Invoices HP-1 and 1004", "Bank Street project, 2026", "Statement of account 09/21/2026: $12,850.00", "Riverbank Supplies 4400",
    "Invoice INV-2043 for account services", "INVOICE FOR BUILDING SUPPLIES, BANK STREET",
    "SWIFT TRUCKING INC", "2% off by 09/21/26, wire to follow",
    "SWIFT ELECTRIC SUPPLIES", "Account statement Sep 21 2026", "Account summary 09/2026", "Bank fee 2025-26", "bank 1500 EUR", "\u20ac1.250,00 bank", "Accounts dept, 4500 Main St", "Bank Building 4500 LLC",
    "card stock 1500 sheets", "Bank holiday, call at 10:30",
])
def test_ordinary_dates_numbers_and_names_stay(words):
    assert pay_run.no_bank(words) == words


def test_undo_waits_until_the_marking_is_done(store, settings, bill, monkeypatch):
    for i in range(3):
        bill(f"HP-{i}")
    n = _make(store, settings, "HP-0", "HP-1", "HP-2")
    seen, real, undoing = _view(store, settings, n)["seen"], pay_run.mark_bill, []

    def mark(*args):
        if not undoing:
            undoing.append(threading.Thread(target=pay_run.undo_paid, args=(store, settings, TODAY, n)))
            undoing[0].start()
            undoing[0].join(0.3)
        return real(*args)

    monkeypatch.setattr(pay_run, "mark_bill", mark)
    assert pay_run.mark_paid(store, settings, TODAY, n, seen)["marked"] == 3
    undoing[0].join()
    assert _view(store, settings, n)["state"] == "open" and _to_pay(store, settings) == {"HP-0", "HP-1", "HP-2"}


def test_a_save_in_another_window_never_leaves_a_bill_done_and_unlisted(store, settings, bill):
    names = [f"HP-{i}" for i in range(6)]
    for name in names:
        bill(name)
    n = _make(store, settings, *names[:5])
    rows, seen, go = _all(store, settings), _view(store, settings, n)["seen"], threading.Barrier(2)
    ways = [lambda: pay_run.mark_paid(store, settings, TODAY, n, seen), lambda: pay_run.save(store, settings, TODAY, [rows["HP-5"]], n)]
    rows["HP-5"]["cant"] = ""

    def run(way):
        go.wait()
        try:
            way()
        except services.Invalid:
            pass

    both = [threading.Thread(target=run, args=(way,)) for way in ways]
    [one.start() for one in both]
    [one.join() for one in both]
    found = _view(store, settings, n)
    done = set(names) - _to_pay(store, settings)
    assert done == (set(_numbers(found["bills"])) if found["state"] == "paid" else set())


@pytest.mark.parametrize("what", ["fraud", "received", "cancelled"])
def test_a_new_warning_is_seen_before_anything_is_marked(store, settings, bill, what):
    bill("HP-1", days=3)
    n = _make(store, settings, "HP-1")
    before = _view(store, settings, n)["seen"]
    if what == "fraud":
        bill("HP-1", days=0, sender="ap@harb0r-pay.example", body="Our bank details changed. New account number 12345678, routing 021000021.")
    elif what == "received":
        bill("", "", due="", days=0, subject="Payment received", body="Thank you for your payment of $100.00 for invoice HP-1. We received it today.")
    else:
        bill("", "", due="", days=0, subject="Invoice HP-1 cancelled", body="Please disregard invoice HP-1, it is cancelled.")
    with pytest.raises(services.Invalid, match="changed since"):
        pay_run.mark_paid(store, settings, TODAY, n, before)


def test_two_runs_with_bills_of_one_email_are_undone_in_any_order(store, settings, bill):
    _two(bill)
    first, second = _make(store, settings, "MA-1"), _make(store, settings, "MB-2")
    _pay(store, settings, first)
    _pay(store, settings, second)
    assert pay_run.undo_paid(store, settings, TODAY, first) == {"back": 1, "left": 0}
    assert pay_run.undo_paid(store, settings, TODAY, second) == {"back": 1, "left": 0}
    assert _to_pay(store, settings) == {"MA-1", "MB-2"}


def test_an_id_that_is_no_text_is_refused(store, settings, bill):
    client = TestClient(create_app(settings, store), headers=PAGE)
    assert client.post("/api/pay-runs", content=b'{"bills": [{"id": "\\ud800", "bill": ""}]}').status_code == 400


def test_a_run_changed_in_another_window_is_not_saved_over(store, settings, bill):
    for name in ("HP-1", "HP-2", "HP-3"):
        bill(name)
    n = _make(store, settings, "HP-1", "HP-2")
    opened = pay_run.choices(store, settings, TODAY, n)["made_of"]
    rows = _all(store, settings)
    pay_run.save(store, settings, TODAY, [rows["HP-1"], rows["HP-2"], rows["HP-3"]], n, opened)
    with pytest.raises(services.Invalid, match="changed in another window"):
        pay_run.save(store, settings, TODAY, [rows["HP-2"]], n, opened)
    assert set(_numbers(_view(store, settings, n)["bills"])) == {"HP-1", "HP-2", "HP-3"}


def test_changing_a_run_names_the_bills_that_cannot_stay(store, settings, bill):
    bill("HP-1")
    gone = bill("HP-2")
    n = _make(store, settings, "HP-1", "HP-2")
    services.mark_bill(store, settings, gone.id, "", "done", TODAY)
    assert [one["name"] for one in pay_run.choices(store, settings, TODAY, n)["gone"]] == ["Harbor Packaging HP-2"]


def test_a_bill_marked_in_another_window_meanwhile_is_not_the_runs(store, settings, bill, monkeypatch):
    """Marked done elsewhere after the run was looked at and before its turn: the run says so, and undoing leaves it."""
    bill("HP-1")
    other = bill("HP-2")
    n = _make(store, settings, "HP-1", "HP-2")
    seen, real, first = _view(store, settings, n)["seen"], pay_run.mark_bill, []

    def mark(store_, settings_, email_id, *rest):
        if not first:
            first.append(email_id)
            real(store_, settings_, other.id if email_id != other.id else next(e for e in ids if e != other.id), "", "done", TODAY)
        return real(store_, settings_, email_id, *rest)

    ids = [row["id"] for row in _view(store, settings, n)["bills"]]
    monkeypatch.setattr(pay_run, "mark_bill", mark)
    assert pay_run.mark_paid(store, settings, TODAY, n, seen) == {"marked": 1, "left": 1}
    assert "Already marked done" in _view(store, settings, n)["out"][0]["why"]
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1, "left": 0} and len(_to_pay(store, settings)) == 1


def test_whatever_says_check_is_never_ticked_by_a_day(store, settings, bill, monkeypatch):
    """A scan read two ways says so on its row: "due by" leaves it to the person."""
    bill("HP-1")
    bill("HP-2")
    real = bills.board

    def board(*args, **named):
        found = real(*args, **named)
        for group in found["groups"]:
            for one in group["bills"]:
                if one["invoice"] == "HP-2":
                    one["check"] = "This scan was read two ways: check the total"
        return found

    monkeypatch.setattr(bills, "board", board)
    rows = _all(store, settings)
    assert not rows["HP-1"]["look"] and rows["HP-2"]["look"]
    assert all(bool(row["look"]) >= bool(row["checks"]) for row in rows.values())


def test_a_bill_with_no_number_paid_in_a_run_and_put_back_says_so(store, settings, bill):
    email = bill("", "$900.00", subject="Two trees down and hauled")
    row = next(iter(_all(store, settings).values()))
    n = pay_run.save(store, settings, TODAY, [row])
    _pay(store, settings, n)
    services.mark_bill(store, settings, email.id, "", "", TODAY)
    again = next(iter(_all(store, settings).values()))
    assert again["look"] and any(f"payment run {n}" in check for check in again["checks"])


def test_what_tells_two_copies_apart_has_no_bank_details(store, settings, bill):
    bill("HP-1", subject="HP-1, pay to First Bank 12345678")
    bill("HP-1", days=2)
    page = TestClient(create_app(settings, store), headers=PAGE).get("/api/pay-runs").text
    assert "which" in page and "12345678" not in page


def test_changing_a_run_says_which_bill_is_held_and_not_its_amount(store, settings, bill):
    email = bill("ZZ-9", "$9,000.00")
    bill("HP-1")
    n = _make(store, settings, "HP-1", "ZZ-9")
    store.change_email(email.id, lambda one: one.flags.append("fraud_risk"))
    (gone,) = pay_run.choices(store, settings, TODAY, n)["gone"]
    assert "ZZ-9" in gone["name"] and "held as possible payment fraud: don't pay it" in gone["name"] and "9,000" not in gone["name"]


@pytest.mark.parametrize("paid", [False, True])
def test_a_held_bill_deleted_in_outlook_is_still_a_warning(store, settings, bill, paid):
    email = bill("ZZ-9", "$9,000.00")
    n = _make(store, settings, "ZZ-9")
    if paid:
        _pay(store, settings, n)
    store.change_email(email.id, lambda one: one.flags.append("fraud_risk"))
    store.delete_emails([email.id])
    found = _view(store, settings, n)
    if paid:
        assert "check this payment by phone" in found["bills"][0]["checks"][0]
    else:
        assert found["out"][0]["why"] == pay_run.HELD and "9,000" not in str(found["out"])


def test_another_message_does_not_take_a_deleted_ones_place_in_a_run(store, settings, bill):
    email = bill("HP-1")
    n = _make(store, settings, "HP-1")
    store.delete_emails([email.id])
    raw = RawMessage(
        id=email.id, subject="Your order", sender_name="Harbor Packaging", sender_email="pay@elsewhere.example", received_at=NOW,
        body_text="Invoice number: HP-1\nAmount due: $100.00\nDue date: 09/25/2026", body_preview="", has_attachments=False,
        internet_message_id=email.internet_message_id)
    assert find_existing(store, raw) is None  # as the drop folder and the Outlook sync file mail
    process_message(raw, store, settings, now=NOW)
    found = _view(store, settings, n)
    assert found["count"] == 0 and found["out"][0]["why"] == pay_run.GONE


class _Closed(BaseException):
    """CloseDesk was closed at this moment."""


def test_an_undo_cut_short_can_be_finished(store, settings, bill, monkeypatch):
    names = [f"HP-{i}" for i in range(4)]
    for name in names:
        bill(name)
    n = _make(store, settings, *names)
    _pay(store, settings, n)
    real, done = pay_run.mark_bill, []

    def mark(*args):
        if len(done) == 2:
            raise _Closed
        done.append(1)
        return real(*args)

    monkeypatch.setattr(pay_run, "mark_bill", mark)
    with pytest.raises(_Closed):
        pay_run.undo_paid(store, settings, TODAY, n)
    monkeypatch.setattr(pay_run, "mark_bill", real)
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 2, "left": 0}
    assert _view(store, settings, n)["state"] == "open" and _to_pay(store, settings) == set(names)


@pytest.mark.parametrize("marked", [True, False])
def test_marking_cut_short_knows_what_it_marked(store, settings, bill, monkeypatch, marked):
    names = ["HP-1", "HP-2", "HP-3"]
    for name in names:
        bill(name)
    n = _make(store, settings, *names)
    real, done = pay_run.mark_bill, []

    def mark(*args):
        if len(done) == 1:
            if marked:
                real(*args)
            raise _Closed
        done.append(1)
        return real(*args)

    monkeypatch.setattr(pay_run, "mark_bill", mark)
    with pytest.raises(_Closed):
        _pay(store, settings, n)
    monkeypatch.setattr(pay_run, "mark_bill", real)
    found = _view(store, settings, n)
    assert found["count"] == 1 + marked == 3 - len(_to_pay(store, settings)) and found["state"] == "paid"
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1 + marked, "left": 0}
    assert _to_pay(store, settings) == set(names)


def test_a_very_long_subject_is_cut_and_read_at_once(store, settings, bill):
    bill("HP-1", subject="Invoice HP-1 bank " + "." * 30_000)
    started = time.perf_counter()
    row = _all(store, settings)["HP-1"]
    for words in ("bank " + "." * 30_000, "bank " + "*" * 30_000, "bank " + "1 " * 15_000, "x" * 30_000 + " account"):
        pay_run.no_bank(words)
    assert len(row["subject"]) < 450 and time.perf_counter() - started < 3


def test_a_hold_keeps_the_bills_own_number(store, settings, bill):
    email = bill("20431")
    services.mark_paying(store, settings, email.id, "", "hold", TODAY, reason="bank asked about invoice total 20431")
    assert "total 20431" in _all(store, settings)["20431"]["cant"]


@pytest.mark.parametrize("what", ["not_bill", "hold"])
def test_what_another_window_says_waits_for_the_run(store, settings, bill, monkeypatch, what):
    """Said while the run is being marked: it comes after, about a bill that is done by then, and isn't lost."""
    bill("HP-1")
    other = bill("HP-2")
    n = _make(store, settings, "HP-1", "HP-2")
    seen, real, saying = _view(store, settings, n)["seen"], pay_run.mark_bill, []

    def say():
        if what == "hold":
            services.mark_paying(store, settings, other.id, "", "hold", TODAY)
        else:
            services.mark_bill(store, settings, other.id, "", "not_bill", TODAY)

    def mark(*args):
        if not saying:
            saying.append(threading.Thread(target=say))
            saying[0].start()
            saying[0].join(0.3)
            assert saying[0].is_alive()
        return real(*args)

    monkeypatch.setattr(pay_run, "mark_bill", mark)
    assert pay_run.mark_paid(store, settings, TODAY, n, seen)["marked"] == 2
    saying[0].join(10)
    assert not saying[0].is_alive()
    if what == "not_bill":
        assert [mark["mark"] for mark in store.bill_marks([other.id])[other.id].values()] == ["not_bill"]


def test_two_bills_of_one_email_marked_at_once_finish_the_email(store, settings, bill):
    for _ in range(4):
        _two(bill)
        (email,) = [one for one in store.list_emails() if one.subject == "Two invoices"]
        keys = [row["bill"] for row in _all(store, settings).values()]
        go = threading.Barrier(2)

        def run(key, go=go, email=email):
            go.wait()
            services.mark_bill(store, settings, email.id, key, "done", TODAY)

        both = [threading.Thread(target=run, args=(key,)) for key in keys]
        [one.start() for one in both]
        [one.join() for one in both]
        assert store.is_done(email.id)
        store.delete_emails([email.id])
        store.set_state(f"dealt:{email.id}", "")


def test_a_bills_words_are_not_held_against_every_other_bills_number():
    """The page that makes a run took ten seconds with 3,200 bills: each line of each bill was compared with all of them."""
    now = fine_clock()

    def took(bills):
        others = tuple(f"AB{one % 50}-{20_000 + one}" for one in range(bills))
        pay_run.no_bank("Approved 1", (), others)  # what is worked out once for all of them
        spent = []
        for _ in range(5):
            began = now()
            for _ in range(100):
                pay_run.no_bank("Monthly service for November", ("AB1-20001",), others)
            spent.append(now() - began)
        return min(spent)

    few, many = took(100), took(12_000)
    assert many < 4 * max(few, 0.001), f"{many:.3f}s with 12,000 bills, {few:.3f}s with 100"


@pytest.mark.parametrize("number", ["HP-20431", "20431", "RE-2026-09-0044", "INV 55120 66", "\u0661\u0662\u0663\u0664\u0665", "K\u0661200", "AB12-CD345678"])
def test_another_bills_number_is_known_in_a_bills_words(number):
    others = ("HP-1", "XX-99887", number)
    for said in (number, number.lower(), number.upper()):
        assert pay_run.no_bank(f"OK to pay {said}, not account 998877665", (), others) == f"OK to pay {said}, not account [{pay_run.LEFT_OUT}]"
    assert number not in pay_run.no_bank(f"see 77{number}4412", (), others)
