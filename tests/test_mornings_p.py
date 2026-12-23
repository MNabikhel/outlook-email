"""Ways the last round's fixes said too much or hid too much."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import web
from test_chat_everyday import Talk
from test_mornings_m import RECEIPT, SHUTOFF, _delta_bill, _listed, _mail


@pytest.mark.parametrize("body", [
    "We received your payment of $337.09 on February 9, 2027 for account 5521-8830-3. Thank you.",
    "We received your payment of $100.00 toward your balance of $337.09 on account 5521-8830-3.",
    "We received a payment on account 5521-8830-3; a balance of $337.09 remains.",
    "We received your payment of $1,337.09 for account 5521-8830-3.",
])
def test_a_receipt_for_something_else_says_nothing_on_the_bill(store, settings, body):
    bill = _mail(store, settings, "shutoff", "notices@northlineelectric.com", "SHUTOFF NOTICE - 7 Cedar Court", SHUTOFF, days=7)
    _mail(store, settings, "receipt", "ebill@northlineelectric.com", "About your account", body, days=1)
    assert "received $" not in _listed(store, settings)[bill.id]["note"]


def test_last_months_payment_of_the_same_sum_is_not_this_months(store, settings):
    _mail(store, settings, "old", "notices@northlineelectric.com", "Your February bill", "Account 5521-8830-3. Amount due $337.09. Due February 10, 2027.", days=35)
    bill = _mail(store, settings, "shutoff", "notices@northlineelectric.com", "Your March bill", SHUTOFF, days=7)
    _mail(store, settings, "receipt", "ebill@northlineelectric.com", "Payment received - thank you", RECEIPT, days=1)
    assert "received $" not in _listed(store, settings)[bill.id]["note"]


@pytest.mark.parametrize("more", [
    "A late fee of $75.00 has been added to your account.",
    "Your account will be put on hold unless it is paid this week.",
])
def test_a_reminder_that_adds_something_is_looked_at(store, settings, more):
    _delta_bill(store, settings)
    body = f"Reminder: invoice DS-4471 for $8,412.37 is due 3/31/2027. {more}"
    assert _mail(store, settings, "reminder", "ar@deltasupply.com", "Payment reminder DS-4471", body).actions


@pytest.mark.parametrize("body", [
    "We have paid $5,000.00 to your account today for INV-1042 and INV-1043. No action is needed.",
    "We have paid $5,000.00 to your account today against bill 1042. No action is needed.",
    "We have paid $5,000.00 to your account today. #1042. No further action is required.",
])
def test_money_for_something_named_is_still_applied(store, settings, body):
    paid = _mail(store, settings, "paid", "ap@riversidefdn.org", "Payment sent", body)
    assert [task.source for task in paid.actions] == ["cash_app"], paid.flags


@pytest.mark.parametrize("body", [
    "Please don't cancel my request, we still need the ladder.",
    "Please do not withdraw my approval request.",
    "Did you cancel my request? Please approve it.",
    "We no longer need the old quote; this one still needs your approval.",
    "If you no longer need the second ladder we can drop it, but please approve.",
    "Please disregard my request for the ladder rack; the purchase of the new ladder still needs you.",
])
def test_a_request_that_is_not_taken_back_still_waits(store, settings, body):
    ask = _mail(store, settings, "c", "rita@acme.com", "Approval needed: new ladder", "Dana, please approve the purchase of a new ladder.", days=2)
    _mail(store, settings, "d", "rita@acme.com", "RE: Approval needed: new ladder", body, days=1)
    talk = Talk(TestClient(web.create_app(settings, store)))
    said = talk("what approvals are waiting on me?")
    assert ask.id in talk.ids, said
