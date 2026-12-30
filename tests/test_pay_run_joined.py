"""Payment runs beside what else marks bills done, puts them back, or reads several of them from one email: "Keep it to
pay", "Marked done lately", the rest of a bill, two invoices in one email's words, and money counted in thousandths."""

from __future__ import annotations

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, outlook_sync, pay_run, services
from controller_inbox.web import create_app
from helpers import PAGE
from test_pay_run import TODAY, _all, _make, _pay, _to_pay, _view, bill  # noqa: F401

TWO = "Invoice 3301 ($4,480.00) is due 9/30 and invoice 3309 ($2,275.00) is due 10/15."


def _web(store, settings, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_, **_named: TODAY)
    return TestClient(create_app(settings, store), headers=PAGE)


def test_dinars_keep_their_thousandths_on_the_page_and_in_the_spreadsheet(store, settings, bill, monkeypatch):  # noqa: F811
    bill("KW-1", "KWD 1,250.125", days=1)
    bill("KW-2", "KWD 0.380", days=2)
    bill("IQ-1", "IQD 250,000", days=3)
    row = _all(store, settings)["KW-1"]
    assert (row["amount"], row["amount_label"], row["places"]) == (1250.125, "KWD 1,250.125", 3)
    assert _all(store, settings)["IQ-1"]["no_cents"]
    n = _make(store, settings, "KW-1", "KW-2", "IQ-1")
    assert _view(store, settings, n)["totals"] == ["IQD 250,000", "KWD 1,250.505"]
    web = _web(store, settings, monkeypatch)
    printed = web.get(f"/pay-run/{n}").text
    assert "KWD 1,250.125" in printed and "IQD 250,000 + KWD 1,250.505 in 3 bills" in printed
    rows = {one["invoice"]: one for one in csv.DictReader(io.StringIO(web.get(f"/pay-run/{n}/list.csv").text.lstrip("\ufeff")))}
    assert {name: one["amount"] for name, one in rows.items()} == {"KW-1": "1250.125", "KW-2": "0.380", "IQ-1": "250000.00"}


@pytest.mark.parametrize("words", ["OK to pay KWD 1250.500", "1.250,500 TND is right", "It is 1,250.500 KWD", "LYD 12500 in all"])
def test_a_sum_in_thousandths_in_an_emails_words_stays(words):
    assert pay_run.no_bank(words) == words


@pytest.mark.parametrize("words, secret", [("account no 12345.678 KWD", "12345"), ("pay to acct KWD 123,456.789", "456"), ("KWD 12345678.123", "12345678"), ("KWD 123456.789 0123", "123456")])
def test_an_account_number_written_as_dinars_is_left_out(words, secret):
    assert secret not in pay_run.no_bank(words)


def test_two_invoices_in_one_emails_words_are_chosen_paid_and_put_back_each_by_itself(store, settings, bill):  # noqa: F811
    email = bill("", "", due="", body=TWO, subject="Two open invoices")
    assert {"3301", "3309"} <= set(_all(store, settings))
    first, second = _make(store, settings, "3301"), _make(store, settings, "3309")
    assert _view(store, settings, first)["totals"] == ["$4,480.00"]
    _pay(store, settings, first)
    assert _to_pay(store, settings) == {"3309"} and not store.is_done(email.id)
    _pay(store, settings, second)
    assert store.is_done(email.id)
    pay_run.undo_paid(store, settings, TODAY, first)
    assert _to_pay(store, settings) == {"3301"}
    assert _view(store, settings, second)["bills"][0]["checks"] == []
    pay_run.undo_paid(store, settings, TODAY, second)
    assert _to_pay(store, settings) == {"3301", "3309"}


def test_a_bill_kept_to_pay_counts_in_its_run_again(store, settings, bill, monkeypatch):  # noqa: F811
    email = bill("HP-1")
    n = _make(store, settings, "HP-1")
    web = _web(store, settings, monkeypatch)
    assert web.post(f"/api/mail/{email.id}/done", json={"done": True}).json()["keep"]
    assert _view(store, settings, n)["count"] == 0
    assert web.post(f"/api/mail/{email.id}/keep-to-pay").status_code == 200
    assert _view(store, settings, n)["totals"] == ["$100.00"]


@pytest.mark.parametrize("how", ["keep", "lately"])
def test_one_a_run_marked_paid_and_put_back_elsewhere_says_so_and_undo_leaves_it(store, settings, bill, how):  # noqa: F811
    email = bill("HP-1")
    bill("HP-2", days=2)
    n = _make(store, settings, "HP-1", "HP-2")
    _pay(store, settings, n)
    done = {one["invoice"]: one for one in bills.lately(store, settings, services.board_day(store, settings))["bills"]}
    assert set(done) == {"HP-1", "HP-2"}
    if how == "keep":
        services.keep_to_pay(store, email.id)
    else:
        services.mark_bill(store, settings, done["HP-1"]["id"], done["HP-1"]["key"], "", TODAY)
    checks = {row["invoice"]: row["checks"] for row in _view(store, settings, n)["bills"]}
    assert checks == {"HP-1": ["Put back since: it is on Bills to pay again"], "HP-2": []}
    assert "marked paid in payment run 1" in " ".join(_all(store, settings)["HP-1"]["checks"])
    assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1, "left": 1}
    assert _to_pay(store, settings) == {"HP-1", "HP-2"}


def test_the_rest_of_a_bill_in_an_open_run_says_so_with_no_number_too(store, settings, bill):  # noqa: F811
    """The run's page, with the whole bill on it, may be on somebody's desk to be approved."""
    bill("HP-1", "$1,000.00", days=9)
    n = _make(store, settings, "HP-1")
    bill("", "", due="", days=1, subject="Your account", body="Hi,\n\nThank you for your payment of $400.00. The remaining balance is $600.00. Please pay by October 5.\n\nThanks,\nPat")
    [out] = _view(store, settings, n)["out"]
    assert "Part paid" in out["why"]
    row = next(one for one in _all(store, settings).values() if one["amount"] == 600)
    assert row["look"] and any(check.startswith("This invoice is in payment run 1 too") for check in row["checks"])


def test_keeping_a_bill_to_pay_waits_until_a_run_is_marked(store, bill):  # noqa: F811
    import threading

    email = bill("HP-1")
    services.mark_done(store, email.id, True)
    with services.BILLS_LOCK:
        other = threading.Thread(target=services.keep_to_pay, args=(store, email.id))
        other.start()
        other.join(0.4)
        assert other.is_alive() and store.is_done(email.id)
    other.join(10)
    assert not store.is_done(email.id)


def _reading_since(store, email):
    """A reading of Outlook, the newest first, that this email came with, and whose checks aren't finished."""
    store.set_state(outlook_sync.READING_KEY, json.dumps({"began": email.created_at, "unsorted": True, "total": 40}))


def test_a_bill_not_checked_for_fraud_yet_cant_be_chosen_and_says_why(store, settings, bill, monkeypatch):  # noqa: F811
    old = bill("OLD-1", "$20.00")
    with store.connect() as conn:
        conn.execute("UPDATE emails SET created_at = '2026-01-05T12:00:00+00:00' WHERE id = ?", (old.id,))
    new = bill("NEW-1", "$30.00")
    _reading_since(store, new)
    rows = _all(store, settings)
    assert rows["OLD-1"]["cant"] == "" and rows["NEW-1"]["cant"] == pay_run.UNCHECKED and "payment fraud" in pay_run.UNCHECKED
    answer = _web(store, settings, monkeypatch).post("/api/pay-runs", json={"bills": [rows["NEW-1"]]})
    assert answer.status_code == 400 and "Not checked for payment fraud yet" in answer.json()["detail"]
    store.set_state(outlook_sync.READING_KEY, "")
    assert _all(store, settings)["NEW-1"]["cant"] == "" and _make(store, settings, "OLD-1", "NEW-1")


def test_an_open_run_waits_for_the_checks_and_loses_no_bill(store, settings, bill, monkeypatch):  # noqa: F811
    first, _second = bill("A-1", "$20.00"), bill("A-2", "$30.00")
    n = _make(store, settings, "A-1", "A-2")
    _reading_since(store, first)
    found = _view(store, settings, n)
    assert not found["bills"] and {row["why"] for row in found["out"]} == {pay_run.UNCHECKED}
    web = _web(store, settings, monkeypatch)
    assert "Not checked for payment fraud yet" in web.get(f"/pay-run/{n}").text
    with pytest.raises(services.Invalid, match="still reading your mail"):
        _pay(store, settings, n)
    assert _view(store, settings, n)["state"] == "open"
    store.set_state(outlook_sync.READING_KEY, "")
    assert _view(store, settings, n)["totals"] == ["$50.00"] and _pay(store, settings, n) == {"marked": 2, "left": 0}


def test_a_held_bill_is_said_to_be_held_while_the_rest_is_checked(store, settings, bill):  # noqa: F811
    email = bill("A-1", "$20.00")
    n = _make(store, settings, "A-1")
    _reading_since(store, email)
    store.change_email(email.id, lambda one: one.flags.append("fraud_risk"))
    assert [row["why"] for row in _view(store, settings, n)["out"]] == [pay_run.HELD]
