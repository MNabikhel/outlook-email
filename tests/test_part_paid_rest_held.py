"""A colleague's hold, or OK, that names a bill counts for every copy of it: the first, a corrected one, the balance left."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app

NOW = datetime.now(timezone.utc)
DUE = (NOW + timedelta(days=7)).strftime("%B %d, %Y")
CORRECTED = ("This is a corrected invoice.\n", "Corrected invoice ")
BALANCE = ("We received your payment of $320.00. The balance is below.\n", "Invoice ")


class Desk:
    def __init__(self, store, settings):
        self.store, self.settings, self.n = store, settings.model_copy(update={"mailbox": "dana@ridgeline.example"}), 0

    def mail(self, name, address, subject, body, ago):
        self.n += 1
        process_message(RawMessage(
            id=f"m{self.n}", subject=subject, sender_name=name, sender_email=address, received_at=NOW - timedelta(days=ago), body_text=body, body_preview="", has_attachments=False,
            attachments=[], internet_message_id=f"<m{self.n}@x>", threading={"to": ["dana@ridgeline.example"]}), self.store, self.settings, now=NOW)

    def bill(self, vendor, number, amount, ago, copy=("", "Invoice ")):
        self.mail(vendor, f"ar@{vendor.lower().replace(' ', '')}.example", copy[1] + number, f"{copy[0]}Invoice number: {number}\nAmount due: ${amount:,.2f}\nDue date: {DUE}", ago)

    def says(self, words, ago):
        self.mail("Marcus Webb", "marcus@ridgeline.example", "Payment", words, ago)

    def counted(self):
        text = TestClient(create_app(self.settings, self.store)).get("/bills.csv").text.lstrip("\ufeff")
        return [(row["invoice"], float(row["amount"].replace(",", ""))) for row in csv.DictReader(io.StringIO(text)) if row["in_total"] == "yes"]


@pytest.fixture
def desk(store, settings):
    return Desk(store, settings)


@pytest.mark.parametrize("copy, amount", [(CORRECTED, 1525.0), (BALANCE, 1050.0), (BALANCE, 300.0)])
@pytest.mark.parametrize("said_first", [True, False])
def test_pay_part_and_hold_the_rest_holds_the_next_copy_too(desk, copy, amount, said_first):
    desk.bill("Keystone Drywall", "KD-1057", 1530, 10)
    if said_first:
        desk.says("On KD-1057 pay $480.00 only and hold the rest.", 8)
    desk.bill("Keystone Drywall", "KD-1057", amount, 5, copy)
    if not said_first:
        desk.says("On KD-1057 pay $480.00 only and hold the rest.", 3)
    assert desk.counted() == []


def test_another_vendors_bill_of_the_same_sum_changes_nothing(desk):
    desk.bill("Beacon Security", "BS-1069", 5110, 10)
    desk.bill("Nordic Tile", "NT-2001", 2550, 9)
    desk.says("On BS-1069 pay $2,550.00 only and hold the rest.", 5)
    assert desk.counted() == [("NT-2001", 2550.0)]


@pytest.mark.parametrize("copy, amount", [(CORRECTED, 4050.0), (BALANCE, 3740.0)])
def test_the_ok_of_who_held_it_counts_for_the_copy_to_pay(desk, copy, amount):
    desk.bill("Tundra Cooling", "TC-1049", 4060, 12)
    desk.says("Please hold payment on TC-1049 until they fix the delivery.", 10)
    desk.bill("Tundra Cooling", "TC-1049", amount, 5, copy)
    assert desk.counted() == []
    desk.says("OK to pay TC-1049.", 2)
    assert desk.counted() == [("TC-1049", amount)]


@pytest.mark.parametrize("copy, amount", [(CORRECTED, 4050.0), (BALANCE, 3740.0)])
def test_a_hold_that_is_over_does_not_come_back_with_a_new_copy(desk, copy, amount):
    desk.bill("Tundra Cooling", "TC-1049", 4060, 12)
    desk.says("Please hold payment on TC-1049 until they fix the delivery.", 10)
    desk.says("OK to pay TC-1049.", 8)
    desk.bill("Tundra Cooling", "TC-1049", amount, 3, copy)
    assert desk.counted() == [("TC-1049", amount)]


def test_a_hold_said_after_the_ok_stands(desk):
    desk.bill("Tundra Cooling", "TC-1049", 4060, 12)
    desk.says("Please hold payment on TC-1049.", 10)
    desk.says("OK to pay TC-1049.", 8)
    desk.says("Please hold payment on TC-1049 again, there is more damage.", 6)
    desk.bill("Tundra Cooling", "TC-1049", 4050, 3, CORRECTED)
    assert desk.counted() == []


def test_somebody_elses_ok_does_not_end_the_hold(desk):
    desk.bill("Tundra Cooling", "TC-1049", 4060, 12)
    desk.says("Please hold payment on TC-1049 until they fix the delivery.", 10)
    desk.mail("Lena Ortiz", "lena@ridgeline.example", "Payment run", "OK to pay TC-1049.", 8)
    desk.bill("Tundra Cooling", "TC-1049", 4050, 3, CORRECTED)
    assert desk.counted() == []


def test_a_hold_and_an_ok_reach_a_bill_corrected_twice(desk):
    for n, (ending, amount) in enumerate((("-R", 1100), ("-R-R", 1200))):
        desk.bill("Tri County Concrete", f"TCC-20418{ending}", amount, 12 - n, CORRECTED)
    desk.says("Please hold payment on TCC-20418-R-R.", 5)
    assert ("TCC-20418-R-R", 1200.0) not in desk.counted()
    desk.says("OK to pay TCC-20418-R-R.", 3)
    assert ("TCC-20418-R-R", 1200.0) in desk.counted()


@pytest.mark.parametrize("words", ["Hold 4471-A-the amount is off.", "4471-A-please hold", "Do not pay 4471-A-it is wrong", "Please hold #4471-A--disputed"])
def test_a_word_typed_on_to_the_number_does_not_lose_the_hold(desk, words):
    desk.bill("Tri County Concrete", "4471-A", 4250, 12)
    desk.says(words, 5)
    assert ("4471-A", 4250.0) not in desk.counted()


def test_a_month_end_tick_changes_what_open_pages_watch(store):
    before = store.marker()
    store.set_month_mark("2026-09", "invoice", "m1", "1", ticked_at="2026-10-01T09:00:00+00:00", note="", said={})
    ticked = store.marker()
    store.set_month_mark("2026-09", "invoice", "m1", "1", ticked_at="", note="", said={})
    assert ticked != before and store.marker() == before
