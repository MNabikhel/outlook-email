"""Marking a later mail about a bill done: what it takes off the list besides itself (all mail made up)."""

from __future__ import annotations

import pytest
from test_pay_word import _bill, _file, _mail, _page

from controller_inbox import services

VENDOR = ("Harbor Supply", "ar@harborsupply.example")
WORDS = "Invoice number: HS-100\nAmount due: $500.00"


def _later_done(store, settings, body, *, files=(), subject="Invoice HS-100"):
    _mail(store, settings, "later", subject, body, sender=VENDOR, days=1, files=files)
    services.mark_done(store, "later", True)
    return _page(store, settings)[0]


def _original(store, settings, *, file=True, due="December 23, 2026"):
    _bill(store, settings, "HS-100", "500.00", sender=VENDOR, name="first", due=due, files=[_file("HS-100", "500.00")] if file else ())


@pytest.mark.parametrize(
    "body",
    [
        f"Following up on this one.\n{WORDS}",
        f"For your records, the figures again.\n{WORDS}\nDue date: December 23, 2026",
        f"This month's visit.\n{WORDS}\nDue date: January 23, 2027",
    ],
)
def test_a_later_mail_without_the_invoice_marked_done_leaves_the_bill(store, settings, body):
    _original(store, settings)
    found = _later_done(store, settings, body)
    rows = [bill for group in found["groups"] for bill in group["bills"]]
    assert [bill["id"] for bill in rows] == ["first"] and found["totals"] == ["$500.00"]
    assert "You marked an email with this invoice number done" in rows[0]["note"]


def test_a_later_charge_with_another_due_day_leaves_the_bill(store, settings):
    _original(store, settings, file=False)
    found = _later_done(store, settings, f"{WORDS}\nDue date: January 23, 2027")
    assert found["totals"] == ["$500.00"]


@pytest.mark.parametrize("original_file", [True, False])
def test_a_true_copy_marked_done_still_closes_the_bill(store, settings, original_file):
    _original(store, settings, file=original_file)
    files = [_file("HS-100", "500.00")] if original_file else ()
    body = "Here it is once more." if original_file else f"{WORDS}\nDue date: December 23, 2026"
    assert _later_done(store, settings, body, files=files)["totals"] == []


def test_the_invoice_file_sent_after_one_in_words_closes_it(store, settings):
    _original(store, settings, file=False, due="December 24, 2026")  # the day the file prints
    assert _later_done(store, settings, "The PDF, as asked.", files=[_file("HS-100", "500.00")])["totals"] == []


def test_marking_the_first_done_still_closes_the_later_mail(store, settings):
    _original(store, settings)
    _mail(store, settings, "later", "Invoice HS-100", f"Following up on this one.\n{WORDS}", sender=VENDOR, days=1)
    services.mark_done(store, "first", True)
    assert _page(store, settings)[0]["totals"] == []


@pytest.mark.parametrize("day, left", [("December 24, 2026", []), ("January 24, 2027", ["$500.00"])])
def test_another_file_under_the_number_closes_the_bill_only_with_the_same_due_day(store, settings, day, left):
    """A copy scanned again is that bill. One with another due day may be another charge."""
    _original(store, settings)
    again = _file("HS-100", "500.00")
    again.content = again.content.replace(b"December 24, 2026", day.encode()) + b"Sent again.\n"
    assert _later_done(store, settings, "Attached.", files=[again])["totals"] == left


@pytest.mark.parametrize("original_file", [True, False])
def test_another_amount_under_the_number_stays(store, settings, original_file):
    _original(store, settings, file=original_file)
    found = _later_done(store, settings, "A second visit.", files=[_file("HS-100", "75.00")])
    assert found["totals"] == ["$500.00"]
