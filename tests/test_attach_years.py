"""A day printed with no year on a dated bill, or on one said to be past due; and text no store can hold."""

from datetime import date

import pytest

from controller_inbox.extract import extract_fields, extract_text_from_bytes
from controller_inbox.folder_mail import _decode_with

TODAY = date(2026, 12, 23)


@pytest.mark.parametrize("text, today, day", [
    ("Invoice date: August 16, 2026\nAmount due: $2,400.00\nDue date: September 15", TODAY, "2026-09-15"),
    ("Invoice date: 08/16/2026\nAmount due: $2,400.00\nDue date: 9/15", date(2027, 1, 2), "2026-09-15"),
    ("Invoice INV-4411 for $2,400.00 is past due. Due date: September 15.", TODAY, "2026-09-15"),
    ("Invoice date: December 20, 2026\nAmount due: $50.00\nDue date: January 5", TODAY, "2027-01-05"),
    ("Invoice date: September 15, 2026\nAmount due: $50.00\nDue date: September 15", TODAY, "2026-09-15"),
    # An earlier bill is the late one: this one's day is two weeks off, not a year gone.
    ("Amount due: $2,400.00\nDue date: January 5\nYour earlier invoice 881 is overdue.", TODAY, "2027-01-05"),
    ("PAST DUE\nAmount due: $90.00\nDue date: March 3", TODAY, "2026-03-03"),
])
def test_the_year_follows_the_bill(text, today, day):
    assert extract_fields(text, as_of=today).due_dates == [day]


@pytest.mark.parametrize("text", [
    "Amount due: $2,400.00\nDue date: September 15",
    "Contract date: August 16, 2026\nAmount due: $2,400.00\nDue date: September 15",
    "Order date: August 16, 2026\nAmount due: $2,400.00\nDue date: September 15",
    "Service date: 08/16/2026\nAmount due: $2,400.00\nDue date: September 15",
    "Amount due: $2,400.00\nDue date: September 15\nAccounts past due are charged 1.5% a month.",
    "Amount due: $2,400.00\nDue date: September 15\nIf your payment is past due, service stops.",
    "Amount due: $2,400.00\nDue date: September 15\nPlease confirm nothing is overdue.",
    "Amount due: $2,400.00\nDue date: September 15\nNo invoice is overdue.",
    "Amount due: $2,400.00\nDue date: September 15\nPlease check whether this is past due.",
])
def test_other_words_leave_the_next_such_day(text):
    assert extract_fields(text, as_of=TODAY).due_dates == ["2027-09-15"]


@pytest.mark.parametrize("charset", ["utf-7", "unicode_escape"])
def test_a_lone_surrogate_in_a_body_is_replaced(charset):
    data = {"utf-7": b"Total +2AA- due", "unicode_escape": b"Total \\ud800 due"}[charset]
    text = _decode_with(data, charset)
    text.encode("utf-8")
    assert text.startswith("Total") and text.endswith("due")


def test_a_lone_surrogate_in_a_file_is_replaced():
    text = extract_text_from_bytes("note.html", "text/html", b"<p>Total &#xD800; due</p>")
    text.encode("utf-8")
    text = extract_text_from_bytes("note.json", "application/json", b'{"a": "Total \\ud800 due"}')
    text.encode("utf-8")


def test_a_lone_surrogate_from_a_font_map_is_replaced(monkeypatch):
    from controller_inbox import extract

    monkeypatch.setattr(extract, "extract_document", lambda *args: "Total \ud800 due")
    extract_text_from_bytes("a.pdf", "application/pdf", b"%PDF").encode("utf-8")
