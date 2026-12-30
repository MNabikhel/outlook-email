"""Payment runs (pay_run.py): choosing bills, the page for whoever approves, marking them done together, and all that can
change about a bill in between. All mail here is invented."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, pay_run, services
from controller_inbox.demo import make_pdf
from controller_inbox.extract import extract_fields
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE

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
    bill("HP-2", "", files=(RawAttachment(id="f", filename="HP-2.pdf", content_type="application/pdf", size_bytes=1, content=make_pdf(["INVOICE", "Invoice number: HP-2", "See the schedule for the sum"])),))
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


@pytest.mark.parametrize("words", ["Invoice 2026091100234 for September", "PO 24118-44, job 1180", "Rent, Dec 2026", "Up to $12,000.00 off (2%) if paid by Fri Sep 25"])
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
