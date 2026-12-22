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
    start = time.perf_counter()
    invoices.said_apart(piece * (200_000 // len(piece)), date(2026, 9, 22))
    assert time.perf_counter() - start < 3


def test_one_of_them_done_leaves_the_other(store, us):
    [email] = drop(store, us, eml("Two open invoices", "Invoice 3301 ($4,480.00) is due 9/30 and invoice 3309 ($2,275.00) is due 10/15."))
    first = rows(store, us)[0]
    assert TestClient(create_app(us), base_url="http://127.0.0.1", headers={"X-CloseDesk": "1"}).post("/api/bills/mark", json={"id": email.id, "bill": first["key"], "mark": "done"}).status_code == 200
    assert [bill["amount"] for bill in rows(store, us)] == [2275.0]
    assert [task.title for task in store.get_email(email.id).actions if task.status == "open"] == ["Code and enter invoice 3309 ($2,275.00)"]
