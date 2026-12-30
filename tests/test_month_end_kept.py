"""What a mark leaves as it was is kept for the Month-end page and Today (month_end.py, today.py): counted, not timed. And
the page is, after each thing one can do, the page that would be worked out from nothing."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import bills, discounts, invoices, memo, month_end, services, statements, today, vendor_page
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
    done = {"mail": 0, "checks": 0}

    def count(module, name, what):
        real = getattr(module, name)

        def counted(*args, **kwargs):
            done[what] += 1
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
