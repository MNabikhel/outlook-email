"""One everyday question typed many ways is read as one; anything that asks something else stays as typed."""

from __future__ import annotations

import re

import pytest

from controller_inbox import wordings

VENDORS = ["Acme Freight", "Northwind Lumber", "Metro Waste"]
PEOPLE = ["Maya Chen", "Mike Dorsey"]


@pytest.mark.parametrize(("typed", "read"), [
    ("how much do we owe acme rn", "what do we owe Acme Freight?"),
    ("northwnd lumber balance??", "what do we owe Northwind Lumber?"),
    ("total we owe everybody?", "what do we owe?"),
    ("wats due tmrw", "what is due tomorrow?"),
    ("anythign due today", "what is due today?"),
    ("need next wks due list", "what is due next week?"),
    ("show me late bills", "which bills are overdue?"),
    ("bills due this wk?", "which bills are due this week?"),
    ("acme past due??", "which Acme Freight bills are overdue?"),
    ("whos bill aint in yet this mo", "who hasn't sent a bill this month?"),
    ("acme inv in yet?", "did Acme Freight send their invoice?"),
    ("month end payables??", "which bills are due at month end?"),
    ("acme invoice come thru?", "did Acme Freight send their invoice?"),
    ("wich disc r expiring", "which discounts end soon?"),
    ("list holds pls w reasons", "what is on hold and why?"),
    ("whatd mike say", "whatd mike say"),
    ("what did maya say", "what did Maya say?"),
    ("catch me up on ystrdays mail", "what came in yesterday?"),
])
def test_read_as_one(typed, read):
    assert wordings.plain(typed, VENDORS, PEOPLE) == read


@pytest.mark.parametrize("typed", [
    "what did we owe acme last month", "who do we owe the most", "how much does acme owe us", "does acme owe anything",
    "did acme get our invoice", "did we send acme an invoice", "who have we not sent an invoice to", "did i pay anything today",
    "did we get paid this week", "what is due before friday", "bills due this week over $5,000", "what is not on hold",
    "hold the payment", "take SS-9 off hold", "what came in from acme today", "what discounts did we miss", "what discount is on the quote",
    "say thanks to mike", "what did maya say about northwind", "ok to pay anything today?", "what is held", "what do we owe zenith",
    "did acme send a credit memo", "total owed to northwinde lumbar", "is it on hold?", "and overdue?", "which of the bills are overdue?", "which invoices are missing?",
    "pay this week", "send me the acme bills", "what is still outstanding?", "total overdue", "what is due by the end of the month?", "what invoices did acme send", "acme bank balance",
])
def test_left_as_typed(typed):
    assert wordings.plain(typed, VENDORS, PEOPLE) == typed


@pytest.mark.parametrize("typed", ["did northwind send the december invoice?", "who hasn't sent a december invoice?", "northwind dec invoice here yet?"])
def test_a_month_that_is_named_is_not_dropped(typed):
    """Asked in January, "the December invoice" was read as this month's."""
    read = wordings.plain(typed, VENDORS, PEOPLE)
    assert re.search(r"\bdec", read, re.I), read


@pytest.mark.parametrize("typed", [
    # Owed to us, or ours going out.
    "whats owed to us in total", "whats overdue to us", "whats due to us today", "discounts we give ending soon", "discounts from us ending soon",
    "who is waiting on a bill from us", "did we bill acme", "have we billed acme this month", "did we invoice metro waste yet",
    "who did we not bill this month", "who havent we invoiced this month",
    # Another time than the one named.
    "whats due before next week", "due before this week", "whats due before today", "whats due next month end", "whats due month end next month",
    "due end of next wk", "due at the end of this week",
])
def test_close_to_one_but_not_it_is_left_as_typed(typed):
    assert wordings.plain(typed, VENDORS, PEOPLE) == typed
