"""An email that names two invoices, one of them paid in a run: saved again with its files, asked about in the chat, and
beside the old bills marked done together."""

from __future__ import annotations

import time

import pytest

from controller_inbox import assistant, bills, services
from test_pay_run import TODAY, _all, _make, _pay, _to_pay, _view, bill, held  # noqa: F401
from test_pay_run_joined import TWO, _web
from test_plain_bills import drop, eml


def _paper(number, amount, due):
    return f"INVOICE\nLou Supply\nInvoice number: {number}\nAmount due: {amount}\nDue date: {due}"


def _two(store, settings, files=()):
    [email] = drop(store, settings, eml("Two open invoices", TWO, files=files))
    return email


FILES = [("a.pdf", _paper("3301", "$4,480.00", "09/30/2026")), ("b.pdf", _paper("3309", "$2,275.00", "10/15/2026"))]


def say(store, settings, question):
    return "".join(event.get("text", "") for event in assistant.answer_stream(store, settings, question, today=TODAY.isoformat()) if event["type"] == "delta")


@pytest.mark.parametrize("how", ["run", "by hand"])
def test_a_bill_marked_done_stays_done_when_its_email_is_saved_again_with_the_files(store, settings, how):
    _two(store, settings)
    if how == "run":
        n = _make(store, settings, "3301")
        _pay(store, settings, n)
    else:
        one = _all(store, settings)["3301"]
        services.mark_bill(store, settings, one["id"], one["bill"], "done", TODAY)
    email = _two(store, settings, FILES)
    assert len(email.attachments) == 2
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$2,275.00"] and [one["invoice"] for one in found["off"]] == ["3301"]
    assert [(task.title[:27], task.status) for task in store.get_email(email.id).actions if task.source == "invoice" and task.status == "open"] == [("Code and enter invoice 3309", "open")]
    if how == "run":
        assert _view(store, settings, n)["totals"] == ["$4,480.00"]
        from controller_inbox import pay_run

        assert pay_run.undo_paid(store, settings, TODAY, n) == {"back": 1, "left": 0}
        assert _to_pay(store, settings) == {"3301", "3309"} and _view(store, settings, n)["totals"] == ["$4,480.00"]


def test_a_hold_and_an_open_run_follow_the_bill_to_its_file(store, settings):
    _two(store, settings)
    rows = _all(store, settings)
    services.mark_paying(store, settings, rows["3301"]["id"], rows["3301"]["bill"], "hold", TODAY, reason="short shipped")
    n = _make(store, settings, "3309")
    _two(store, settings, FILES)
    groups = {one["invoice"]: group["key"] for group in bills.board(store, settings, TODAY)["groups"] for one in group["bills"]}
    assert groups["3301"] == "hold" and groups["3309"] != "hold"
    assert _view(store, settings, n)["totals"] == ["$2,275.00"]


# The old bills marked done together, on the classic page -----------------------------------------------------------


@pytest.mark.parametrize("how", ["run", "by hand"])
def test_undo_of_the_old_bills_leaves_one_that_was_marked_done_again_since(store, settings, bill, monkeypatch, how):  # noqa: F811
    web = _web(store, settings, monkeypatch)
    nine, _eight = bill("OLD-9", "$70.00", days=200, due="03/01/2026"), bill("OLD-8", "$30.00", days=201, due="03/01/2026")
    web.post("/bills/old/done", data={})
    assert "Undo (2 marked done)" in web.get("/bills").text
    web.post(f"/bills/{nine.id}/mark", data={"bill": "email", "mark": ""})
    time.sleep(1.1)  # an email's own mark is kept to the second
    if how == "run":
        n = _make(store, settings, "OLD-9")
        _pay(store, settings, n)
    else:
        services.mark_bill(store, settings, nine.id, "email", "done", TODAY)
    assert "Undo (1 marked done)" in web.get("/bills").text
    web.post("/bills/old/done", data={"undo": "1"})
    assert set(_all(store, settings)) == {"OLD-8"} and store.is_done(nine.id)
    if how == "run":
        assert "Put back since" not in " ".join(_view(store, settings, n)["bills"][0]["checks"])


# Asked about in the chat ---------------------------------------------------------------------------------------


def test_the_chat_says_what_a_payment_run_has(store, settings, bill, held):  # noqa: F811
    bill("HP-1")
    bill("HP-3", "$6.00", name="Oak Co", sender="ar@oak.example")
    assert "No payment run has been made yet" in say(store, settings, "Show me the payment runs")
    n = _make(store, settings, "HP-3")
    for asked in ("Which bills are in payment run 1?", "What's in payment run 1?", "What is the total of payment run 1?", "Is payment run 1 paid?", "Did we pay payment run 1?"):
        said = say(store, settings, asked)
        assert "HP-3" in said and "$6.00 in 1 bill" in said and "not paid yet" in said, asked
        assert "HP-1" not in said and "Mallory" not in said and "fraud" not in said, asked
    assert say(store, settings, "Is HP-3 in a payment run?").startswith("HP-3 is in payment run 1, not paid yet.")
    assert say(store, settings, "Is HP-1 in payment run 1?").startswith("HP-1 isn't in payment run 1.")
    assert "Payment run 1" in say(store, settings, "Show me the payment runs")
    assert "Make a payment run" in say(store, settings, "How do I make a payment run?")
    assert say(store, settings, "What is in payment run 7?").startswith("There is no payment run 7.")
    _pay(store, settings, n)
    assert "marked paid Sep 22, 2026" in say(store, settings, "Is payment run 1 paid?")


def test_a_bill_of_a_run_held_since_is_counted_and_not_named(store, settings, bill):  # noqa: F811
    bad = bill("ZZ-9", "$9,000.00", name="Zed Supply", sender="ar@zed.example")
    n = _make(store, settings, "ZZ-9")
    _pay(store, settings, n)
    store.change_email(bad.id, lambda one: one.flags.append("fraud_risk"))
    said = say(store, settings, "What is in payment run 1?")
    assert "Zed" not in said and "ZZ-9" not in said and "check this payment by phone" in said


@pytest.mark.parametrize("asked", ["Did Harbor confirm payment run 12 on Friday?", "pay run for Friday", "what can go in the payment run", "the October 9 payment run", "payment run 10/9"])
def test_a_payment_run_somebody_writes_of_is_looked_up_as_before(store, settings, bill, asked):  # noqa: F811
    bill("HP-1")
    _make(store, settings, "HP-1")
    assert "Payment run 1" not in say(store, settings, asked)


@pytest.mark.parametrize("files", [(), FILES])
def test_an_invoice_asked_for_by_number_has_its_own_sum_and_day_and_says_it_is_done(store, settings, files):
    _two(store, settings, files)
    assert "Invoice 3301 · $4,480.00 · due Sep 30, 2026." in say(store, settings, "How much is invoice 3301?")
    _pay(store, settings, _make(store, settings, "3301"))
    for asked in ("How much is invoice 3301?", "When is invoice 3301 due?", "Do we still owe invoice 3301?", "Is invoice 3301 marked done?"):
        assert "Invoice 3301 · $4,480.00 · due Sep 30, 2026 · marked done: no longer on Bills to pay. The whole email: 1 of 2 invoices to pay" in say(store, settings, asked), asked
    said = say(store, settings, "How much is invoice 3309?")
    assert "Invoice 3309 · $2,275.00 · due Oct 15, 2026. The whole email" in said and "marked done" not in said
    both = say(store, settings, "When are 3301 and 3309 due?")
    assert "due Sep 30, 2026 · marked done" in both and "Invoice 3309 · $2,275.00 · due Oct 15, 2026" in both
