"""The safety line of a vendor's page says what the fraud check knows of their accounts and of addresses that copy theirs."""

from __future__ import annotations

from controller_inbox import vendor_page
from test_fraud import NOW
from test_held_passed_on import _put
from test_vendor_accounts import NEW, _month

TODAY = NOW.date()
KEY = "lakesidesupply.example"


def _plain(number):
    """A bill that gives no account at all."""
    return [(f"LS-{number}.txt", f"Lakeside Supply\nINVOICE LS-{number}\nInvoice date: September 1, 2026\nTotal due: ${number}.00\nPlease pay by check.".encode())]


def _page(store, settings):
    return vendor_page.page(store, settings, KEY, TODAY)


def test_the_first_account_after_bills_that_gave_none_is_said(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n, files=_plain(100 + n))
    _month(store, settings, 0, NEW)
    bank = _page(store, settings)["bank"]
    assert bank["tone"] == "check" and bank["id"] == "m0"
    assert "no earlier email had" in bank["text"] and "7788" not in bank["text"] and NEW not in str(_page(store, settings))


def test_an_account_the_fraud_check_saw_change_is_said_as_it_said_it(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n)
    _month(store, settings, 0, NEW)
    bank = _page(store, settings)["bank"]
    assert bank["tone"] == "check" and bank["id"] == "m0" and "another account" in bank["text"]


def test_held_mail_from_an_address_made_of_their_name_and_a_word_is_on_their_page(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n)
    held = _put(store, settings, "bad", subject="Updated bank details", sender="ar@lakesidesupply-billing.example", name="Accounts Team",
                body="Our bank has changed. Please wire today's payment to our new account 8800127788, routing 021000021. Keep this confidential.")
    assert "fraud_risk" in held.flags
    page = _page(store, settings)
    assert page["alerts"] and page["alerts"][0]["tone"] == "stop" and page["alerts"][0]["mail"][0]["id"] == "bad"
    assert "saw no change" in page["bank"]["text"] and "Held mail" in page["bank"]["text"], "not said of mail that was never compared"
    assert "lakesidesupply-billing" not in str(page) and "Updated bank details" not in str(page) and "7788" not in str(page)
