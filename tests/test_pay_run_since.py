"""Payment runs (pay_run.py): what happens around a run after its bills were chosen. Mail held as fraud that was passed
on or quoted, the same invoice in two runs, a run cut short, an Undo days later. All mail here is invented."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date, timedelta
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, folder_mail, pay_run, services, vendor_page
from controller_inbox.extract import extract_fields
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from helpers import PAGE
from test_pay_run import NOW, TODAY, _all, _make, _pay, _pdf, _to_pay, _view, bill, colleague  # noqa: F401  (bill: the fixture)

ZED = "Please pay this.\n\n-----Original Message-----\nFrom: Zed Supply <ar@zed.example>\nSent: Saturday, September 19, 2026 9:00 AM\nTo: Pat <pat@buildco.example>\nSubject: Invoice ZZ-9\n\nInvoice number: ZZ-9\nAmount due: $9,000.00\nDue date: 09/25/2026\n"


@pytest.fixture(autouse=True)
def _the_day(monkeypatch):
    """The pages are of the day the mail here is from, whatever the clock says."""
    monkeypatch.setattr(services, "board_day", lambda *_args, **_named: TODAY)


def _client(store, settings):
    return TestClient(create_app(settings, store), headers=PAGE)


def _hold(store, settings, email_id):
    said = _client(store, settings).post(f"/api/mail/{email_id}/fraud", json={"choice": "fraud"})
    assert said.status_code == 200, said.text


def _texts(store, settings, n):
    client = _client(store, settings)
    return {url: client.get(url).text for url in (f"/pay-run/{n}", f"/pay-run/{n}/list.csv", f"/api/pay-runs/{n}")}


@pytest.fixture
def passed_on(store, settings, bill):  # noqa: F811
    """An invoice, and the same passed on by a colleague, whose copy is the one to pay."""
    first = bill("ZZ-9", "$9,000.00", name="Zed Supply", sender="ar@zed.example", days=3)
    copy = colleague(store, settings, ZED, subject="FW: Invoice ZZ-9", name="Pat")
    bill("HP-1", "$100.00")
    services.mark_bill(store, settings, first.id, "", "not_bill", TODAY)
    n = pay_run.save(store, settings, TODAY, [row for row in _all(store, settings).values() if not row["cant"]])
    assert _view(store, settings, n)["totals"] == ["$9,100.00"] and copy.id in {row["id"] for row in _view(store, settings, n)["bills"]}
    return n, first.id, copy.id


def test_a_copy_passed_on_is_held_with_the_first(store, settings, passed_on):
    n, first, copy = passed_on
    _hold(store, settings, first)
    found = _view(store, settings, n)
    assert found["totals"] == ["$100.00"] and [row["why"] for row in found["out"]] == [pay_run.HELD]
    for url, text in _texts(store, settings, n).items():
        assert "possible payment fraud" in text and not [said for said in ("9000", "9,000", "Please pay this", "FW: Invoice") if said in text], url
    (gone,) = pay_run.choices(store, settings, TODAY, n)["gone"]
    assert "held as possible payment fraud" in gone["name"]


def test_a_paid_run_warns_when_what_was_passed_on_is_held_since_and_undo_takes_it_back(store, settings, passed_on):
    n, first, copy = passed_on
    _pay(store, settings, n)
    _hold(store, settings, first)
    row = next(row for row in _view(store, settings, n)["bills"] if row["id"] == copy)
    assert row["checks"] == ["Its email is held as possible payment fraud since: check this payment by phone"] and not row["ok"] and not row["subject"]
    assert _view(store, settings, n)["totals"] == ["$9,100.00"], "what was paid stays: it is needed to call it back"
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 2, "left": 0}
    assert not store.is_done(copy) and _view(store, settings, n)["totals"] == ["$100.00"]
    assert _view(store, settings, n)["out"][0]["why"] == pay_run.HELD and "9000" not in _texts(store, settings, n)[f"/pay-run/{n}/list.csv"]


def test_held_while_the_run_is_marked_says_so(store, settings, passed_on, monkeypatch):
    n, first, copy = passed_on
    seen, real, held = _view(store, settings, n)["seen"], pay_run.mark_bill, []

    def mark(*args):
        if not held:
            held.append(1)
            _hold(store, settings, first)
        return real(*args)

    monkeypatch.setattr(pay_run, "mark_bill", mark)
    assert pay_run.mark_paid(store, settings, TODAY, n, seen) == {"marked": 1, "left": 1}
    assert [row["why"] for row in _view(store, settings, n)["out"]] == [pay_run.HELD]


@pytest.mark.parametrize("state", ["paid", "done elsewhere", "on hold", "to pay"])
def test_words_of_an_email_held_since_are_on_no_page(store, settings, bill, state):  # noqa: F811
    one = bill("HP-1")
    bill("HP-2")
    said = colleague(store, settings, "Approved HP-1. New remittance is Mallory Holdings, ask for Dave.")
    n = _make(store, settings, "HP-1", "HP-2")
    assert "Mallory" in _texts(store, settings, n)[f"/pay-run/{n}"], "it is there until it is held"
    if state == "paid":
        _pay(store, settings, n)
    elif state == "done elsewhere":
        services.mark_bill(store, settings, one.id, "", "done", TODAY)
    elif state == "on hold":
        services.mark_paying(store, settings, one.id, "", "hold", TODAY, reason="x")
    _hold(store, settings, said.id)
    assert [url for url, text in _texts(store, settings, n).items() if "Mallory" in text or "Dave" in text] == []
    if state == "paid":
        assert any("written about it is in an email held as possible payment fraud" in check for row in _view(store, settings, n)["bills"] for check in row["checks"])


def test_words_of_a_hold_whose_email_is_held_since_leave_the_paid_run(store, settings, bill):  # noqa: F811
    bill("HP-1")
    bill("HP-2")
    n = _make(store, settings, "HP-1", "HP-2")
    said = colleague(store, settings, "Please hold HP-1, Mallory Holdings sends another remittance.")
    assert "Mallory" in _view(store, settings, n)["out"][0]["why"]
    _pay(store, settings, n)
    _hold(store, settings, said.id)
    assert [url for url, text in _texts(store, settings, n).items() if "Mallory" in text] == []


# --- The same invoice in two runs ---------------------------------------------------------------------------------


@pytest.mark.parametrize("what", ["corrected", "another number", "an earlier copy", "the rest of it"])
def test_the_same_invoice_in_another_open_run_says_so_and_is_not_ticked(store, settings, bill, what):  # noqa: F811
    bill("HP-1", "$100.00", days=3)
    first = _make(store, settings, "HP-1")
    if what == "corrected":
        bill("HP-1", "$80.00", days=1, subject="Corrected invoice HP-1", body="This is a corrected invoice and replaces the earlier one.")
    elif what == "another number":
        bill("HP-1-R", "$80.00", days=1, subject="Corrected invoice HP-1-R", body="This corrected invoice replaces invoice HP-1.")
    elif what == "an earlier copy":
        bill("HP-1", "$100.00", days=6, sender="x@other.example")
    else:
        bill("HP-1", "$60.00", days=1, subject="Invoice HP-1 balance", body="Payment received $40.00. Balance due: $60.00")
    (row,) = [row for group in pay_run.choices(store, settings, TODAY)["groups"] for row in group["bills"] if not row["cant"]]
    said = f"This invoice is in payment run {first} too"
    assert row["look"] and any(said in check for check in row["checks"])
    second = pay_run.save(store, settings, TODAY, [row])  # not forbidden
    assert said in _texts(store, settings, second)[f"/pay-run/{second}"]
    _pay(store, settings, second)
    assert said not in str(_view(store, settings, second)), "a paid run doesn't go on saying it"


def test_two_vendors_with_one_number_are_two_invoices(store, settings, bill):  # noqa: F811
    bill("1001", "$100.00")
    _make(store, settings, "1001")
    bill("1001", "$80.00", name="Zed Supply", sender="ar@zed.example")
    (row,) = [row for group in pay_run.choices(store, settings, TODAY)["groups"] for row in group["bills"] if not row["cant"]]
    assert not any("payment run" in check for check in row["checks"])


def test_a_bill_of_the_run_itself_is_not_said_to_be_in_another(store, settings, bill):  # noqa: F811
    bill("HP-1", "$100.00")
    n = _make(store, settings, "HP-1")
    assert _view(store, settings, n)["bills"][0]["checks"] == []


def _reread(store, email_id, was, now):
    def change(email):
        email.body_text = email.body_text.replace(was, now)
        email.extracted = extract_fields(email.body_text, as_of=TODAY)

    store.change_email(email_id, change)


def test_changing_a_run_names_a_bill_with_another_amount_and_does_not_tick_it(store, settings, bill):  # noqa: F811
    one = bill("HP-1", "$100.00")
    bill("HP-2", "$5.00")
    n = _make(store, settings, "HP-1", "HP-2")
    _reread(store, one.id, "$100.00", "$900.00")
    found = pay_run.choices(store, settings, TODAY, n)
    assert {row["invoice"]: row["chosen"] for group in found["groups"] for row in group["bills"]} == {"HP-1": False, "HP-2": True}
    assert [one["name"] for one in found["gone"]] == ["Harbor Packaging HP-1"]


# --- Cut short, and undone later ----------------------------------------------------------------------------------


def test_a_bill_marked_by_hand_after_a_run_was_cut_short_is_not_the_runs(store, settings, bill, monkeypatch):  # noqa: F811
    for name in ("HP-1", "HP-2", "HP-3"):
        bill(name, "$100.00")
    n = _make(store, settings, "HP-1", "HP-2", "HP-3")
    real = pay_run.mark_bill

    def mark(store_, settings_, email_id, *rest):
        if "HP-2" in email_id:
            raise sqlite3.OperationalError("disk I/O error")
        return real(store_, settings_, email_id, *rest)

    monkeypatch.setattr(pay_run, "mark_bill", mark)
    with pytest.raises(sqlite3.OperationalError):
        _pay(store, settings, n)
    monkeypatch.setattr(pay_run, "mark_bill", real)
    create_app(settings, store)  # opened again: what the run marked is settled then, before anybody marks more
    for row in _all(store, settings).values():
        services.mark_bill(store, settings, row["id"], row["bill"], "done", TODAY)
    assert _view(store, settings, n)["totals"] == ["$100.00"] and _to_pay(store, settings) == set()
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1, "left": 0}
    assert _to_pay(store, settings) == {"HP-1"}


def test_undo_finds_the_bill_when_its_file_came_later(store, settings):
    """First read without its file, and again with it: the bill goes by another key since."""

    def read(files):
        process_message(RawMessage(
            id="hp1", subject="Invoice HP-1", sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(days=1),
            body_text="Invoice number: HP-1\nAmount due: $100.00\nDue date: 09/25/2026", body_preview="", has_attachments=bool(files), attachments=files, internet_message_id="<hp1>"),
            store, settings, now=NOW)

    read([])
    n = _make(store, settings, "HP-1")
    _pay(store, settings, n)
    read([_pdf("HP-1.pdf", "INVOICE", "Harbor Packaging", "Invoice number: HP-1", "Amount due: $100.00", "Due date: 09/25/2026")])
    assert store.is_done("hp1") and [one.key for one in bills.of_email(store, settings, store.get_email("hp1"), TODAY)] != ["email"]
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1, "left": 0}
    assert _to_pay(store, settings) == {"HP-1"} and _view(store, settings, n)["out"][0]["why"] == pay_run.READ_AGAIN


@pytest.mark.parametrize("chosen", [22, 24])
def test_a_saving_that_ran_out_is_said(store, settings, bill, chosen):  # noqa: F811
    bill("DI-1", "$1,000.00", body="Pay by 09/24/2026 and take $20.00 off")
    row = next(row for group in pay_run.choices(store, settings, date(2026, 9, chosen))["groups"] for row in group["bills"])
    n = pay_run.save(store, settings, date(2026, 9, chosen), [row])
    before = pay_run.view(store, settings, date(2026, 9, 24), n)
    assert before["bills"][0]["saving"].startswith("$20.00 off") and before["bills"][0]["checks"] == []
    after = pay_run.view(store, settings, date(2026, 9, 25), n)
    assert after["bills"][0]["checks"] == ["The saving for paying by Sep 24, 2026 can't be had any more: $20.00 off"] and after["bills"][0]["saving"] == ""
    with pytest.raises(services.Invalid, match="changed since"):
        pay_run.mark_paid(store, settings, date(2026, 9, 25), n, before["seen"])


# --- What is ordinary is no check ---------------------------------------------------------------------------------


def test_terms_and_a_missing_ok_leave_a_bill_to_be_ticked_by_its_day(store, settings, bill):  # noqa: F811
    bill("HP-1", due="", body="Terms: Net 30", days=20)
    one = bill("HP-2")
    bill("HP-3")
    services.mark_paying(store, settings, one.id, "", "ok", TODAY, who="Pat", day=TODAY.isoformat())
    rows = _all(store, settings)
    assert {name: (row["look"], row["checks"]) for name, row in rows.items()} == dict.fromkeys(("HP-1", "HP-2", "HP-3"), (False, []))
    assert rows["HP-1"]["due"] and "Net 30" in rows["HP-1"]["due_note"] and rows["HP-3"]["no_ok"] == pay_run.NO_OK and not rows["HP-2"]["no_ok"]
    n = _make(store, settings, "HP-1", "HP-3")
    page, listed = _texts(store, settings, n)[f"/pay-run/{n}"], _texts(store, settings, n)[f"/pay-run/{n}/list.csv"]
    assert "Net 30" in page and pay_run.NO_OK in page and 'class="check"' not in page.split("<body>")[1]
    assert "Net 30" in listed and pay_run.NO_OK in listed
    _pay(store, settings, n)
    assert "Net 30" in _texts(store, settings, n)[f"/pay-run/{n}"], "a paid run keeps it"


def test_a_note_in_place_of_a_due_day_is_a_check():
    row = {"due": "", "due_note": "It lists several bills, the first due Sep 25"}
    assert pay_run._day_checks(row) == [row["due_note"]] and pay_run._day_checks({**row, "due": "2026-09-25"}) == []


# --- The pages ----------------------------------------------------------------------------------------------------


def test_every_page_that_lists_a_bill_says_which_run_it_is_in(store, settings, bill):  # noqa: F811
    one = bill("HP-1")
    bill("HP-2")
    n = _make(store, settings, "HP-1")
    client, said = _client(store, settings), "In payment run 1, not paid yet"
    key = _view(store, settings, n)["bills"][0]
    vendor = next(row["vendor_key"] for group in bills.board(store, settings, TODAY)["groups"] for row in group["bills"])
    assert client.get("/bills").text.count("In payment run 1") == 1
    assert client.get(f"/vendor/{vendor}").text.count(said) == 1 and client.get(f"/api/vendor/{vendor}").text.count(said) == 1
    assert said in client.get(f"/inbox/{one.id}").text and client.get(f"/api/mail/{one.id}").json()["paying"][0]["in_run"] == n
    assert key["id"] == one.id
    pay_run.set_aside(store, n)
    assert not [url for url in ("/bills", f"/vendor/{vendor}", f"/inbox/{one.id}") if "In payment run" in client.get(url).text]


def test_a_held_bill_is_said_to_be_in_no_run(store, settings, bill):  # noqa: F811
    one = bill("ZZ-9", "$9,000.00")
    _make(store, settings, "ZZ-9")
    _hold(store, settings, one.id)
    assert "In payment run" not in _client(store, settings).get("/bills").text


def test_a_run_with_nothing_left_to_pay_asks_for_no_signature(store, settings, bill):  # noqa: F811
    one = bill("HP-1")
    n = _make(store, settings, "HP-1")
    services.mark_bill(store, settings, one.id, "", "done", TODAY)
    page = _texts(store, settings, n)[f"/pay-run/{n}"]
    assert "Nothing in this run can be paid now" in page and "Already marked done" in page
    assert not [said for said in ("No amounts read", "Signature", pay_run.USE_FILE) if said in page]


def test_a_run_set_aside_says_so_large_and_asks_for_no_signature(store, settings, bill):  # noqa: F811
    bill("HP-1")
    n = _make(store, settings, "HP-1")
    pay_run.set_aside(store, n)
    page = _texts(store, settings, n)[f"/pay-run/{n}"]
    assert '<p class="file">Set aside: do not pay from this page.</p>' in page
    assert not [said for said in ("Signature", pay_run.USE_FILE) if said in page]


def test_the_signature_names_the_run_and_what_is_approved(store, settings, bill):  # noqa: F811
    bill("HP-1", "$100.10")
    n = _make(store, settings, "HP-1")
    signed = _texts(store, settings, n)[f"/pay-run/{n}"].split('class="approve"')[1]
    assert "Payment run 1: $100.10 in 1 bill" in signed and "Signature" in signed


# --- What names held mail, or passes it on --------------------------------------------------------------------------

MALLORY = {"name": "Mallory Supply", "sender": "pay@mallory-supply.example"}
CHANGED = "Our bank details changed. New account number 12345678, routing 021000021."


def _paper():
    return _pdf("BAD-1.pdf", "INVOICE", "Mallory Supply", "Invoice number: BAD-1", "Amount due: $9,000.00", "Due date: 09/25/2026")


def test_a_copy_of_held_mail_with_its_own_file_is_not_offered(store, settings, bill):  # noqa: F811
    bill("HP-1")
    first = bill("BAD-1", "$9,000.00", **MALLORY)
    quoted = ZED.replace("Zed Supply", MALLORY["name"]).replace("ar@zed.example", MALLORY["sender"]).replace("ZZ-9", "BAD-1").replace("September 19", "September 21")
    copy = colleague(store, settings, quoted, subject="Fwd: Invoice BAD-1", name="Pat", files=(_paper(),))
    _hold(store, settings, first.id)
    assert "carries_held_mail" in store.get_email(copy.id).flags
    rows = _all(store, settings)
    assert (rows["BAD-1"]["cant"], rows["BAD-1"]["look"], rows["HP-1"]["cant"]) == (pay_run.HELD, False, "")
    board = bills.board(store, settings, TODAY)
    assert board["totals"] == ["$100.00"], "Bills to pay doesn't add it up either"
    assert [row["note"] for group in board["groups"] for row in group["bills"] if row["invoice"] == "BAD-1"] == [bills.PASSES_HELD]
    with pytest.raises(services.Invalid, match="BAD-1 can't be in a run") as refused:
        pay_run.save(store, settings, TODAY, list(rows.values()))
    assert "held as possible payment fraud" in str(refused.value) and store.pay_runs() == []


@pytest.mark.parametrize("subject, words", [
    ("Re: Invoice BAD-1", "Amount due: $9,000.00\nDue date: 09/25/2026\nPlease pay today"),
    ("Corrected invoice BAD-1A", "Invoice number: BAD-1A\nAmount due: $9,000.00\nDue date: 09/25/2026\nThis corrected invoice replaces invoice BAD-1."),
    ("Corrected invoice CC-7", "Invoice number: CC-7\nAmount due: $9,000.00\nDue date: 09/25/2026\nThis corrected invoice replaces invoice BAD-1."),
    ("Invoice BAD-1A", "Invoice number: BAD-1A\nAmount due: $9,000.00\nDue date: 09/25/2026"),
])
def test_a_bill_about_a_held_invoice_says_so_and_is_ticked_by_hand_only(store, settings, bill, subject, words):  # noqa: F811
    first = bill("BAD-1", "$9,000.00", body=CHANGED, **MALLORY)
    assert "fraud_risk" in first.flags
    process_message(RawMessage(id="next", subject=subject, sender_name=MALLORY["name"], sender_email=MALLORY["sender"], received_at=NOW, body_text=words, body_preview="",
                               has_attachments=False, internet_message_id="<next>"), store, settings, now=NOW)
    (row,) = _all(store, settings).values()
    assert row["look"] and bills.WARNED in row["checks"] and not row["cant"]


def test_a_bill_that_names_no_held_invoice_has_no_warning(store, settings, bill):  # noqa: F811
    bill("BAD-1", "$9,000.00", body=CHANGED, **MALLORY)
    bill("BAD-10")
    bill("", subject="Rent for BAD-12", sender="rent@tower.example", name="Tower")
    assert [row["checks"] for row in _all(store, settings).values()] == [[], []]


@pytest.mark.parametrize("bank", [CHANGED, ""])
@pytest.mark.parametrize("read", [True, False])
def test_held_mail_attached_as_an_email_brings_no_bill(store, settings, bill, bank, read, tmp_path):  # noqa: F811
    """Read as the folder and Microsoft 365 readers do, and as the file it came in, as one attached too deep is kept."""
    bill("BAD-1", "$9,000.00", body=CHANGED, **MALLORY)
    inner = EmailMessage()
    inner["From"], inner["To"], inner["Subject"], inner["Date"] = "Mallory Supply <pay@mallory-supply.example>", "pat@buildco.example", "Invoice BAD-1", "Mon, 21 Sep 2026 09:00:00 +0000"
    inner.set_content(f"Invoice number: BAD-1\nAmount due: $9,000.00\nDue date: 09/25/2026\n{bank}")
    if read:
        outer = EmailMessage()
        outer["From"], outer["To"], outer["Subject"], outer["Date"] = "Pat <pat@buildco.example>", "you@buildco.example", "FW: Invoice BAD-1", "Tue, 22 Sep 2026 12:00:00 +0000"
        outer.set_content("See attached")
        outer.add_attachment(inner, filename="Invoice BAD-1.eml")
        (tmp_path / "fw.eml").write_bytes(bytes(outer))
        process_message(folder_mail._parse_message(tmp_path / "fw.eml"), store, settings, now=NOW)
    else:
        data = bytes(inner)
        colleague(store, settings, "See attached", subject="FW: Invoice BAD-1", name="Pat",
                  files=(RawAttachment(id="e", filename="Invoice BAD-1.eml", content_type="message/rfc822", size_bytes=len(data), content=data),))
    assert [name for name, row in _all(store, settings).items() if not row["cant"]] == []
    assert bills.board(store, settings, TODAY)["totals"] == []


# --- What is read on another day ------------------------------------------------------------------------------------


def test_a_saving_names_its_last_day_on_that_day_too(store, settings, bill):  # noqa: F811
    bill("E-1", "$1,000.00", body="Pay by 09/22/2026 and take $20.00 off")
    assert _all(store, settings)["E-1"]["saving"].endswith("if paid by Sep 22, 2026")
    n = _make(store, settings, "E-1")
    _pay(store, settings, n)
    # One marked paid before this was so kept the word.
    kept = store.pay_run(n)["bills"][0]
    store.set_run_marks(n, {(kept["email_id"], kept["bill"]): (kept["marked"], "", {**kept["said"], "saving": "$20.00 off if paid by today"})})
    found = pay_run.view(store, settings, date(2026, 11, 22), n)
    assert found["bills"][0]["saving"] == "$20.00 off if paid by Sep 22, 2026" and "by today" not in pay_run.as_csv(found)


def test_the_spreadsheet_says_whether_its_run_is_paid_or_set_aside(store, settings, bill):  # noqa: F811
    bill("HP-1")
    n = _make(store, settings, "HP-1")

    def row():
        (one,) = csv.DictReader(io.StringIO(pay_run.as_csv(_view(store, settings, n)).lstrip("\ufeff")))
        return one["run_state"], one["paid_on"], one["in_total"], one["check_first"]

    assert row() == ("Not paid yet", "", "yes", "")
    pay_run.set_aside(store, n)
    assert row() == ("Set aside", "", "no", pay_run.NOT_FROM_HERE)
    pay_run.set_aside(store, n, undo=True)
    _pay(store, settings, n)
    assert row() == ("Paid", "2026-09-22", "yes", "")


def test_a_bill_long_past_due_says_so_on_every_page(store, settings, bill):  # noqa: F811
    bill("OLD-1", "$300.00", due="06/24/2026", days=95)
    bill("HP-1", "$30.00")
    rows = _all(store, settings)
    assert rows["OLD-1"]["checks"] == [pay_run.LONG_AGO] and rows["OLD-1"]["look"] and not rows["OLD-1"]["cant"]
    n = _make(store, settings, "OLD-1", "HP-1")
    for url, text in _texts(store, settings, n).items():
        assert "Due more than 30 days ago: check it isn" in text, url
    key = next(row["vendor_key"] for group in bills.board(store, settings, TODAY)["groups"] for row in group["bills"])
    (old,) = vendor_page.page(store, settings, key, TODAY)["old"]
    assert old["state"] == "90 days late. In payment run 1, not paid yet"


def test_nothing_is_printed_below_the_signatures(store, settings, bill):  # noqa: F811
    bill("HP-1")
    page = _texts(store, settings, _make(store, settings, "HP-1"))["/pay-run/1"]
    assert page.index("CloseDesk pays nothing") < page.index('class="approve"') and "<p" not in page.split('class="sign"')[1]
