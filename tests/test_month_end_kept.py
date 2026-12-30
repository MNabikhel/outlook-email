"""What a mark leaves as it was is kept for the Month-end page and Today (month_end.py, today.py): counted, not timed. And
the page is, after each thing one can do, the page that would be worked out from nothing."""

from __future__ import annotations

import threading
from datetime import date

import pytest

from controller_inbox import bills, discounts, invoices, memo, month_asks, month_end, services, statements, today, vendor_page
from test_month_end import NOV, TODAY, bill, box, filled, page  # noqa: F401

BRIGHT = ("Brightline Cleaning", "ar@brightlinecleaning.example")


@pytest.fixture
def ready(filled, box, settings, monkeypatch):  # noqa: F811
    bill(box, "BC", "2026-12-03", "$700.00", number="BC-9100", more="Service period: November 1, 2026 to November 30, 2026")
    for day in ("2026-11-24", "2026-11-26"):
        box(f"statement-{day}", day, f"Statement of account {day}", "Attached is your statement.", BRIGHT,
            pdf=("statement.pdf", [BRIGHT[0], "STATEMENT OF ACCOUNT", f"Statement date: {day}", "Invoice    Date        Amount",
                                   "BC-9001    11/02/2026  $75.00", "BC-2610    10/15/2026  $1,240.00", "Total due  $1,315.00"]))
    for module in (month_end, statements):
        monkeypatch.setattr(module, "board_day", lambda *_a, **_k: TODAY)
    memo.clear_all()
    return filled


@pytest.fixture
def work(monkeypatch):
    done, mine = {"mail": 0, "checks": 0}, threading.get_ident()  # a job an earlier test left behind may read its own mail meanwhile

    def count(module, name, what):
        real = getattr(module, name)

        def counted(*args, **kwargs):
            done[what] += threading.get_ident() == mine
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, counted)

    count(month_end, "_from_mail", "mail")
    count(month_end, "_disagrees", "checks")
    return done


def from_nothing(store, settings):
    memo.clear_all()
    return page(store, settings)


def test_a_done_mark_reads_no_bill_and_checks_no_statement_again(ready, settings, work):
    first = page(ready, settings)
    assert work == {"mail": 1, "checks": 2}
    assert [group["key"] for group in first["open"]].count("statements") == 1
    ready.set_done("lt-2026-11-08", True)
    kept = page(ready, settings)
    assert work == {"mail": 1, "checks": 2} and kept["to_pay"] == first["to_pay"] - 1  # what is open is this page's own
    assert kept == from_nothing(ready, settings)


def test_what_you_say_of_a_bill_or_a_statement_counts_at_once(ready, settings, work):
    before = page(ready, settings)
    assert [row["email_id"] for row in before["late"]] == ["bc-2026-12-03"]
    services.mark_bill(ready, settings, "bc-2026-12-03", "", "not_bill", TODAY)
    now = page(ready, settings)
    assert work["mail"] == 2 and not now["late"]
    assert now == from_nothing(ready, settings)
    checks = work["checks"]
    statements.have(ready, settings, ready.get_email("statement-2026-11-24"), "BC-9001", True, TODAY)
    was, now = now, page(ready, settings)
    assert work["checks"] > checks and now["open"] != was["open"]
    assert now == from_nothing(ready, settings)


def test_new_mail_is_on_the_page(ready, settings, work, box):  # noqa: F811
    page(ready, settings)
    bill(box, "GR", "2026-12-04", "$90.00", more="Service period: November 1, 2026 to November 30, 2026")
    now = page(ready, settings)
    assert work["mail"] == 2 and {row["email_id"] for row in now["late"]} == {"bc-2026-12-03", "gr-2026-12-04"}


def test_a_page_worked_out_while_a_mark_was_made_isnt_kept(ready, settings, monkeypatch):
    """The mark is taken back later: the page from in between would be found under the marks from before it."""
    real = month_end._from_mail

    def meanwhile(*args):
        monkeypatch.setattr(month_end, "_from_mail", real)
        services.mark_bill(ready, settings, "bc-2026-12-03", "", "not_bill", TODAY)
        return real(*args)

    monkeypatch.setattr(month_end, "_from_mail", meanwhile)
    page(ready, settings)
    services.mark_bill(ready, settings, "bc-2026-12-03", "", "", TODAY)
    assert [row["email_id"] for row in page(ready, settings)["late"]] == ["bc-2026-12-03"]


def test_today_asks_a_bills_words_for_a_discount_once(ready, settings, box, monkeypatch):  # noqa: F811
    asked = []
    real = discounts.could_offer
    monkeypatch.setattr(discounts, "could_offer", lambda text, received: asked.append(text) or real(text, received))
    bill(box, "GR", "2026-12-04", "$90.00", more="Save on your next order.")
    first = today.discounts_soon(ready, settings, TODAY)
    n = len(asked)
    assert n
    assert today.discounts_soon(ready, settings, TODAY) == first and len(asked) == n
    ready.set_done("lt-2026-11-08", True)
    today.discounts_soon(ready, settings, date(2026, 12, 8))
    assert len(asked) == n
    bill(box, "GR", "2026-12-05", "$95.00", number="GR-2", more="2% discount if paid within 5 days.")
    assert today.discounts_soon(ready, settings, TODAY)["rows"] and len(asked) > n


def test_a_vendors_page_checks_its_statement_again_only_when_that_can_differ(ready, settings, monkeypatch):
    checked = []
    real = statements.check
    monkeypatch.setattr(vendor_page.statements, "check", lambda *args, **kwargs: checked.append(1) or real(*args, **kwargs))
    key = vendor_page.index(ready, settings).key_of["statement-2026-11-26"]
    first = vendor_page.page(ready, settings, key, TODAY)["statement"]
    n = len(checked)
    ready.set_done("lt-2026-11-08", True)
    ready.set_done("bc-2026-10-15", True)  # the one on the statement
    assert vendor_page.page(ready, settings, key, TODAY)["statement"] == first and len(checked) == n
    memo.clear_all()
    assert vendor_page.page(ready, settings, key, TODAY)["statement"] == first
    n = len(checked)
    statements.have(ready, settings, ready.get_email("statement-2026-11-26"), "BC-9001", True, TODAY)
    assert vendor_page.page(ready, settings, key, TODAY)["statement"] != first and len(checked) > n


@pytest.mark.parametrize("shown", ["bills", "month_end"])
def test_a_time_zone_chosen_while_a_page_is_worked_out_is_for_the_next_one(ready, settings, monkeypatch, shown):
    """Half of the page was worked out in one zone and half in the other, and kept as the first one's: choosing that zone
    again gave the days of the other."""
    show = {
        "bills": lambda: bills.board(ready, settings, TODAY),
        "month_end": lambda: page(ready, settings),
    }[shown]
    real, switched = invoices.of_email, []

    def meanwhile(*args, **kwargs):
        if not switched:
            switched.append(True)
            settings.timezone = "Pacific/Pago_Pago"
        return real(*args, **kwargs)

    settings.timezone = "Pacific/Kiritimati"
    monkeypatch.setattr(invoices, "of_email", meanwhile)
    show()
    assert switched
    settings.timezone = "Pacific/Kiritimati"
    kept = show()
    memo.clear_all()
    assert kept == show()


def test_what_is_written_of_a_bill_counts_at_once_on_the_page_and_in_an_answer(ready, settings, box):  # noqa: F811
    """A bill cancelled, replaced by one with an ending on its number or by another number, only said to be delayed, and
    marked done: after each, what was kept says what working it all out again says, the chat's answers too."""
    delta = ("Delta Freight", "ar@deltafreight.example")

    def told():
        asked = [month_asks.answer(ready, settings, question, TODAY).text for question in ("what did delta freight bill us in november?", "has granite rentals billed us for november?", "what's missing for november?")]
        return page(ready, settings), asked

    def mark(name, said):
        return lambda: services.mark_bill(ready, settings, name, "", said, TODAY)

    for month in ("08", "09", "10"):
        bill(box, "GR", f"2026-{month}-10", "$145.00")
    bill(box, "BC", "2026-11-10", "$310.00", number="DF-7100", sender=delta, name="df")
    bill(box, "BC", "2026-11-12", "$420.00", number="DF-7200", sender=delta, name="df-old")
    seen = []
    for step, change in enumerate([
        lambda: None,
        lambda: box("void", "2026-11-20", "Invoice DF-7100", "Invoice DF-7100 has been cancelled.", delta),
        lambda: bill(box, "BC", "2026-11-22", "$400.00", number="DF-7200-A", sender=delta, name="df-new", more="Corrected invoice"),
        lambda: bill(box, "BC", "2026-11-23", "$300.00", number="DF-7300", sender=delta, name="df-other", more="This corrected invoice replaces invoice DF-7100."),
        lambda: box("delay", "2026-11-24", "Your November invoice is delayed", "Our billing system is down and your November invoice will be sent on December 3.", ("Granite Rentals", "ar@graniterentals.example")),
        mark("df-new", "done"), mark("df-new", ""), mark("df-new", "not_bill"), mark("df-new", ""), mark("df", "done"),
    ]):
        told()
        change()
        kept = told()
        memo.clear_all()
        assert kept == told(), step
        seen.append(kept)
    assert [one["to_pay_said"] for one, _asked in seen[:2]] == [0, 1]
    assert "replaced by a later one" in seen[2][1][0] and "replaced by a later one" not in seen[1][1][0]
    assert "says it replaces this one" in seen[3][1][0]
    # The bill that is only said to be delayed is no longer missing for certain, and no bill either.
    assert [row["vendor"] for row in seen[3][0]["expected"]] == ["Granite Rentals"] == [row["vendor"] for row in seen[4][0]["unsure"]] and not seen[4][0]["expected"]
    assert seen[3][1][1].startswith("No. ") and "may be the invoice" in seen[4][1][1] and "None for certain." in seen[4][1][2], seen[4][1]
    assert all(repr(one) != repr(before) for before, one in zip(seen, seen[1:]))
