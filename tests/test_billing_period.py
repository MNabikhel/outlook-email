"""What a bill's paper says it is for (``billing_period``): read only where it is named as such."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import billing_period
from controller_inbox.billing_period import UNCLEAR

CAME = date(2026, 12, 4)
NOV = date(2026, 11, 1)


@pytest.mark.parametrize(
    "text, first, last",
    [
        ("Service period: 11/01/2026 - 11/30/2026", (2026, 11, 1), (2026, 11, 30)),
        ("Billing Period | Nov 1, 2026 to Nov 30, 2026", (2026, 11, 1), (2026, 11, 30)),
        ("Services Nov 1–30", (2026, 11, 1), (2026, 11, 30)),
        ("Services rendered from November 3 through November 28, 2026", (2026, 11, 3), (2026, 11, 28)),
        ("Rental period 15/11/2026 - 14/12/2026", (2026, 11, 15), (2026, 12, 14)),
        ("Period to: 11/30/2026", None, (2026, 11, 30)),
        ("Work performed through 11/27/26", None, (2026, 11, 27)),
        ("Week ending 11/28/2026", (2026, 11, 22), (2026, 11, 28)),
        ("November rent", (2026, 11, 1), (2026, 11, 30)),
        ("Rent for November 2026", (2026, 11, 1), (2026, 11, 30)),
        ("For the month of November 2026", (2026, 11, 1), (2026, 11, 30)),
        ("Service period: 12/15 - 1/14", (2026, 12, 15), (2027, 1, 14)),
        ("Rent - November 2026", (2026, 11, 1), (2026, 11, 30)),
        ("Monthly service fee \u2013 November 2026", (2026, 11, 1), (2026, 11, 30)),
        ("Charges for November 2026", (2026, 11, 1), (2026, 11, 30)),
        ("Service period: 11/2026", (2026, 11, 1), (2026, 11, 30)),
        ("Billing month 11/2026", (2026, 11, 1), (2026, 11, 30)),
        ("Monthly rent - November 2026: $1,500.00", (2026, 11, 1), (2026, 11, 30)),
        ("Storage - November 2026    88.50", (2026, 11, 1), (2026, 11, 30)),
        ("Payment terms: Net 30\nCharges for November 2026 | USD 500.00", (2026, 11, 1), (2026, 11, 30)),
        ("Rent - October 2026\nService period 11/01/2026 - 11/30/2026", (2026, 11, 1), (2026, 11, 30)),
    ],
)
def test_the_time_a_bill_is_for_is_read_where_it_says_so(text, first, last):
    found = billing_period.read(f"Harbor Cleaning\nInvoice HC-4410\n{text}\nTotal due $900.00", CAME)
    assert found is not None and found is not UNCLEAR
    assert (found.first, found.last) == (date(*first) if first else None, date(*last))
    assert found.words


@pytest.mark.parametrize(
    "text",
    [
        "Due date: 11/30/2026", "Invoice date: November 30, 2026", "November newsletter", "Previous billing period: 10/01/2026 - 10/31/2026", "Payment received November 12",
        "Rent - November 30, 2026", "Service - November 2026 - January 2027", "Charges for November", "Service period: 11/2026 - 01/2027", "Previous billing period: 10/2026", "Card expires 11/2026",
        "Warranty period 11/01/2026 - 11/01/2027", "Net 30", "PO date 11/12/2026", "Thank you for your business in November", "", "Customer service 555-0134",
    ],
)
def test_what_names_another_day_says_nothing_about_the_time(text):
    assert billing_period.read(f"Harbor Cleaning\nInvoice HC-4410\n{text}\nTotal due $900.00", CAME) is None


@pytest.mark.parametrize(
    "text",
    [
        "Thank you for your payment of charges for November 2026.", "Payment received for charges for November 2026", "Past due charges for November 2026",
        "Balance forward\nCharges for November 2026: $500.00\nCurrent charges: $500.00", "Past due:\nRent - October 2026 $500.00\nRent - November 2026 $500.00\nThank you",
        "Unpaid from before\n\nRent - November 2026", "Thank you for your payment.\nCharges for November 2026",
        "Lease - January 2026 through December 2026", "Lease - December 2025 to November 2028", "Services - December 2026 through February 2027",
        "Rent - December 2026 and January 2027", "Lease - January 2026\nthrough December 2026", "No charges for November 2026",
        "Rent - October 2026 $500.00\nRent - November 2026 $500.00", "Late fee on rent - November 2026", "Rent - November 2026 late fee $25.00", "Credit: charges for November 2026",
    ],
)
def test_a_month_named_in_passing_is_not_the_bills_time(text):
    found = billing_period.read(f"Harbor Cleaning\nInvoice HC-4410\n{text}\nTotal due $900.00", CAME)
    assert found is None


def test_two_times_that_do_not_go_together_are_unclear_and_those_of_one_month_are_one():
    assert billing_period.read("Service period 10/01/2026 - 10/31/2026\nService period 11/01/2026 - 11/30/2026", CAME) is UNCLEAR
    weeks = billing_period.read("Week ending 11/14/2026  $400\nWeek ending 11/21/2026  $420", CAME)
    assert (weeks.first, weeks.last) == (date(2026, 11, 8), date(2026, 11, 21))


def test_december_and_january_take_the_right_year():
    assert billing_period.read("Service period: 12/01 - 12/31", date(2027, 1, 5)).last == date(2026, 12, 31)
    assert billing_period.read("December rent", date(2027, 1, 5)).first == date(2026, 12, 1)
    assert billing_period.read("January rent", date(2026, 12, 28)).first == date(2027, 1, 1)


def test_how_much_of_it_lies_in_a_month():
    part = billing_period.read("Service period 11/15/2026 - 12/14/2026", date(2026, 12, 16))
    assert part.in_month(NOV) == "part" and part.in_month(date(2026, 10, 1)) == ""
    assert billing_period.read("Period to 11/30/2026", CAME).in_month(NOV) == "all"


def test_the_day_of_the_work_and_its_words():
    assert billing_period.work_day("Delivered 11/29/2026", CAME) == (date(2026, 11, 29), "Delivered 11/29/2026")
    assert billing_period.work_day("Due 11/29/2026", CAME) is None


@pytest.mark.parametrize("said", ["Services rendered 12/29/2026", "Services rendered on 12/29/2026", "Work performed: 12/29/2026"])
def test_the_one_day_services_were_rendered_is_the_day_of_the_work(said):
    assert billing_period.work_day(said, date(2027, 1, 5)) == (date(2026, 12, 29), said)


@pytest.mark.parametrize("said", [
    "Services rendered 12/22 and 12/29", "Work performed 12/22/2026 - 12/29/2026", "Work to be performed 1/12/2027", "Services provided 1/12/2027", "Delivered 12/22/2026\nServices rendered 12/29/2026",
])
def test_two_days_or_one_to_come_are_no_day_of_the_work(said):
    assert billing_period.work_day(said, date(2027, 1, 5)) is None


@pytest.mark.parametrize("text", [
    "Past due:\nDescription Amount\nRent - October 2026 $500.00\nCurrent charges: $500.00",
    "Balance forward\nInvoice 4410\nItem Amount\nCharges for October 2026: $500.00",
])
def test_a_charge_under_an_earlier_balances_heading_is_not_the_bills_month(text):
    assert billing_period.read(text, date(2026, 11, 8)) is None


def test_a_charge_under_the_current_heading_is_the_bills_month():
    text = "Past due:\nRent - October 2026 $500.00\nCurrent charges:\nDescription Amount\nRent - November 2026 $500.00"
    assert billing_period.read(text, date(2026, 11, 8)).first == date(2026, 11, 1)
