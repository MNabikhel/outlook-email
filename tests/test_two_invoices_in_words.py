"""Two invoices named in an email's own words are two bills, each with its own sum and day; never one with the other's."""

from __future__ import annotations

import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

from controller_inbox import invoices, teach
from controller_inbox.web import create_app
from test_plain_bills import US, drop, eml, rows


@pytest.fixture
def us(settings):
    settings.mailbox = US
    return settings


@pytest.mark.parametrize(
    "body",
    [
        "Invoice 3301 ($4,480.00) is due 9/30 and invoice 3309 ($2,275.00) is due 10/15.",
        "Invoices 3301 ($4,480.00) and 3309 ($2,275.00) are due September 30 and October 15.",
        "Hi Pat,\n\nInvoice 3301: $4,480.00, due 9/30\nInvoice 3309: $2,275.00, due 10/15\n\nLou",
        "Invoice 3301 is for $4,480.00 and is due September 30. Invoice 3309 is for $2,275.00 and is due October 15.",
        "We have not been paid for invoice 3301 ($4,480.00, due 9/30) and invoice 3309 ($2,275.00, due 10/15).",
    ],
)
def test_two_invoices_in_the_words_are_two_bills_each_with_its_own_sum_and_day(store, us, body):
    [email] = drop(store, us, eml("Two open invoices", body))
    made = [task.title for task in email.actions if task.source == "invoice"]
    assert len(made) == 2 and "3301 ($4,480.00)" in made[0] and "3309 ($2,275.00)" in made[1]
    assert sorted((bill["amount"], bill["due"]) for bill in rows(store, us)) == [(2275.0, "2026-10-15"), (4480.0, "2026-09-30")]
    # Read again from what is kept, as after an update: the same two.
    teach.bill_read_again(store, us, email)
    assert sorted((bill["amount"], bill["due"]) for bill in rows(store, us)) == [(2275.0, "2026-10-15"), (4480.0, "2026-09-30")]


@pytest.mark.parametrize(
    "body",
    [
        "Invoice 3309 for $2,275.00 replaces invoice 3301 for $4,480.00. Due 10/15.",
        "Invoices 3301 and 3309 total $6,755.00 and are due 10/15.",
        "Invoice 3301 for $4,480.00 less $200.00 and invoice 3309 for $2,275.00 are due 10/15.",
        "You paid $500.00 on invoice 3301 ($4,480.00) and invoice 3309 ($2,275.00).",
        "Invoice 3301 is due 9/30 and invoice 3309 ($2,275.00) is due 10/15.",
        "Invoice 3301 ($4,480.00) is due 9/30.",
    ],
)
def test_words_that_dont_give_each_its_own_sum_are_not_told_apart(body):
    assert invoices.said_apart(body, date(2026, 9, 22)) == []


@pytest.mark.parametrize("piece", ["Invoice 3301 $4 ", "$1 invoice ", "invoice 1 and 2 ($3) ", "1", "Invoice 3301 $4\n"])
def test_long_text_takes_no_time(piece):
    start = time.process_time()
    invoices.said_apart(piece * (200_000 // len(piece)), date(2026, 9, 22))
    assert time.process_time() - start < 3


def test_one_of_them_done_leaves_the_other(store, us):
    [email] = drop(store, us, eml("Two open invoices", "Invoice 3301 ($4,480.00) is due 9/30 and invoice 3309 ($2,275.00) is due 10/15."))
    first = rows(store, us)[0]
    assert TestClient(create_app(us), base_url="http://127.0.0.1", headers={"X-CloseDesk": "1"}).post("/api/bills/mark", json={"id": email.id, "bill": first["key"], "mark": "done"}).status_code == 200
    assert [bill["amount"] for bill in rows(store, us)] == [2275.0]
    assert [task.title for task in store.get_email(email.id).actions if task.status == "open"] == ["Code and enter invoice 3309 ($2,275.00)"]


@pytest.mark.parametrize(
    "body",
    [
        "We got your check for invoice 3301 ($4,480.00). Invoice 3309 ($2,275.00) is due 10/15.",
        "Invoice 3301 ($4,480.00) cleared last week, and invoice 3309 ($2,275.00) is due 10/15.",
        "Invoice 3301 ($4,480.00) is on hold, please don't pay it. Invoice 3309 ($2,275.00) is due 10/15.",
        "Invoice 3301 for $4,480.00 has been taken care of. Invoice 3309 for $2,275.00 is due 10/15.",
        "Invoice 3309 for $2,275.00 is due 10/15. It covers the work left over from invoice 3301 for $4,480.00.",
        "Thanks for sending invoice 3301 ($4,480.00) through so quickly. Invoice 3309 ($2,275.00) is due 10/15.",
        "Invoice 3301 ($4,480.00) and invoice 3309 ($2,275.00) were sent to Owen last week.",
        "Invoice 3309 for $2,275.00 is due 9/30. Once that's in, invoice 3301 for $4,480.00 will follow in November.",
    ],
)
def test_one_that_is_settled_or_only_named_is_not_billed_again(store, us, body):
    drop(store, us, eml("Invoice 3309", body))
    assert 4480.0 not in [bill["amount"] for bill in rows(store, us)]


@pytest.mark.parametrize(
    "body, days",
    [
        ("Invoice 3301 dated 9/1 for $4,480.00 due 9/30 and invoice 3309 dated 9/15 for $2,275.00 due 10/15.", ["2026-09-30", "2026-10-15"]),
        ("Invoice 3301 ($4,480.00) is due upon receipt and invoice 3309 ($2,275.00) is net 30.", ["2026-09-22", "2026-10-22"]),
        ("Invoice 3301 for crane rental ($4,480.00) and invoice 3309 for stone ($2,275.00) are due 10/1.", ["2026-10-01", "2026-10-01"]),
        ("Invoice 3301 ($4,480.00) is due 9/30 and invoice 3309 ($2,275.00) is due 10/15, total $6,755.00.", ["2026-09-30", "2026-10-15"]),
        ("You owe us for invoice 3301 ($4,480.00) and invoice 3309 ($2,275.00).", ["", ""]),
    ],
)
def test_the_day_of_each_is_its_due_day_not_its_date(body, days):
    assert invoices.said_apart(body, date(2026, 9, 22)) == [("3301", 4480.0, days[0]), ("3309", 2275.0, days[1])]


def test_one_with_no_day_is_not_given_the_others(store, us):
    [email] = drop(store, us, eml("Two invoices", "Invoice 3301 ($4,480.00) is due 9/30. Invoice 3309 ($2,275.00) is attached too."))
    assert [task.due_date for task in email.actions if task.source == "invoice"] == ["2026-09-30", None]
    assert sorted(str(bill["due"] or "") for bill in rows(store, us)) == ["", "2026-09-30"]


@pytest.mark.parametrize("words, days", [
    ("Invoice 3301 ($4,480.00) is due 9/30 and 3309 ($2,275.00) is due 10/15.", ["2026-09-30", "2026-10-15"]),
    ("Invoice 3301 ($4,480.00) is due 9/30 and 3309 ($2,275.00) is due 12/15.", ["2026-09-30", "2026-12-15"]),
    ("Invoice 3301 ($4,480.00) and 3309 ($2,275.00) are due September 28 and October 12.", ["2026-09-28", "2026-10-12"]),
    ("Invoice 3301 ($4,480.00) was due 7/30 and 3309 ($2,275.00) is due 10/15.", ["2026-07-30", "2026-10-15"]),
    ("Invoice 3301 ($4,480.00) and 3309 ($2,275.00) were due December 28.", ["2025-12-28", "2025-12-28"]),
])
def test_a_day_more_than_a_month_ahead_is_not_last_years(words, days):
    """The second bill stood on Bills to pay as nearly a year late."""
    assert [day for _number, _sum, day in invoices.said_apart(words, date(2026, 9, 1))] == days


ONE, OTHER = "Invoice 3301 ($4,480.00)", "invoice 3309 ($2,275.00)"


@pytest.mark.parametrize("came, words, days", [
    ("2027-01-05", "Invoice 3301 for $4,480.00, due 9/15, is overdue and invoice 3309 for $2,275.00, due 1/20, is open.", ["2026-09-15", "2027-01-20"]),
    ("2027-01-05", f"{ONE}, due 9/15, is still unpaid and {OTHER}, due 10/15, is still unpaid.", ["2026-09-15", "2026-10-15"]),
    ("2027-01-05", f"{ONE} was originally due 9/15 and {OTHER} is due 1/20.", ["2026-09-15", "2027-01-20"]),
    ("2027-01-08", f"Reminder: {ONE} due 9/30 is past due and {OTHER} due 10/30 is past due.", ["2026-09-30", "2026-10-30"]),
    ("2027-01-05", f"{ONE} is past due. It was due 9/15. {OTHER} is due 1/20.", ["2026-09-15", "2027-01-20"]),
    ("2027-01-05", f"{ONE} is overdue. Payment was expected by 8/15. {OTHER} is due 1/20.", ["2026-08-15", "2027-01-20"]),
    ("2027-01-20", f"{ONE} is overdue, due 5/15, and {OTHER} is overdue, due 6/15.", ["2026-05-15", "2026-06-15"]),
    ("2027-01-05", f"{ONE} is due 9/15. {OTHER} is due 10/15. Both are overdue.", ["2026-09-15", "2026-10-15"]),
    ("2027-01-05", f"PAST DUE:\n{ONE}, due 9/15\n{OTHER}, due 1/20", ["2026-09-15", "2027-01-20"]),
    ("2027-01-05", f"{ONE} is due 1/20 and your overdue {OTHER} is due 9/15.", ["2027-01-20", "2026-09-15"]),
    ("2026-09-02", f"{ONE} was overdue on 8/15 and {OTHER} is due 10/15.", ["2026-08-15", "2026-10-15"]),
    ("2026-09-05", f"{ONE} is due 11/20 and {OTHER} is due 12/20. The deposit was due earlier.", ["2026-11-20", "2026-12-20"]),
    ("2026-09-02", f"{ONE} is due 10/15 and will be past due after that. {OTHER} is due 11/15.", ["2026-10-15", "2026-11-15"]),
    ("2026-09-02", f"{ONE}, due 10/15, is still open and {OTHER} is due 11/15. Overdue fees apply.", ["2026-10-15", "2026-11-15"]),
    ("2027-01-05", f"{ONE} due 9/30 and {OTHER} due 10/31 are both past due.", ["2026-09-30", "2026-10-31"]),
    ("2026-12-10", f"{ONE} due 4/30 and {OTHER} due 5/31 are now overdue.", ["2026-04-30", "2026-05-31"]),
    ("2027-01-05", f"{ONE} due 9/30 and {OTHER} due 10/31 remain unpaid.", ["2026-09-30", "2026-10-31"]),
    ("2027-01-05", f"{ONE} due 9/30 and {OTHER} due October 31st are outstanding.", ["2026-09-30", "2026-10-31"]),
    ("2027-01-05", f"{ONE} is late, due 9/15; {OTHER} is due 1/20.", ["2026-09-15", "2027-01-20"]),
    ("2027-01-05", f"{ONE} due 9/15 and {OTHER} due 11/15. Please pay.", ["2026-09-15", "2026-11-15"]),
    ("2027-01-05", f"Overdue\n{ONE}, due 9/15\n{OTHER}, due 10/15", ["2026-09-15", "2026-10-15"]),
    ("2026-09-02", f"{ONE} is due 10/15 and {OTHER}, due 11/15, was due to a rate change.", ["2026-10-15", "2026-11-15"]),
    ("2026-09-02", f"{ONE} is due 10/15 and {OTHER} is due 11/15, neither is overdue.", ["2026-10-15", "2026-11-15"]),
    ("2026-09-02", f"{ONE} is due 10/15 and {OTHER} is due 11/15, none is overdue.", ["2026-10-15", "2026-11-15"]),
    ("2027-01-05", f"{ONE} is due 9/30 and {OTHER} is due 10/31, both are outstanding.", ["2026-09-30", "2026-10-31"]),
])
def test_a_bill_said_to_be_late_was_due_last_year_and_no_other(came, words, days):
    assert [day for _number, _sum, day in invoices.said_apart(words, date.fromisoformat(came))] == days
