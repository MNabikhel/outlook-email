"""Honest mail that looks odd: the words shown say what the email says, and a bank's own warning holds nothing."""

from __future__ import annotations

from controller_inbox.fraud import TrustContext, assess
from test_fraud import _mail


def _check(body, *, sender="info@stranger.example", history=0):
    return assess(TrustContext(), subject="Notice", body=body, sender_name="Info", sender_email=sender, history=history, domain_history=history)


def test_a_bank_s_fraud_tips_about_a_vendor_s_details_hold_nothing():
    body = ("Protect your business. Fraudsters often send emails saying a vendor's bank details have changed. "
            "Always call the vendor on a number you already have.")
    assert _check(body, sender="alerts@hometownbank.example").level != "high"


def test_a_vendor_s_own_change_is_still_held():
    assert _check("Our letter said a new system is coming. Our bank details have changed: pay account 7781120043, routing 211370545.").level == "high"


def test_being_paid_another_way_is_not_said_to_be_changed_bank_details(store, settings):
    email = _mail(store, settings, "w1", subject="Paying you", sender="ap@brightcustomer.example",
                  body="Hello, we would like to pay your invoices by ACH instead of check. Please send us your bank details form.")
    assert "paid_another_way" in email.flags
    said = " ".join(f"{task.title} {task.detail}" for task in email.actions) + " " + email.summary
    assert "another way" in said and "details on this email changed" not in said.lower() and "may have changed" not in said


def test_a_courier_s_customs_fee_is_said_in_whole_words():
    check = _check("Customs duty of $14.80 is due before delivery. Pay here: http://parcel-fees.example/pay")
    assert not any(item.evidence.startswith("a fee for a ") for item in check.signals)


def test_a_charge_still_to_come_is_not_said_to_have_gone_through(store, settings):
    email = _mail(store, settings, "w2", subject="Renewal", sender="billing@softco.example",
                  body="Your plan renews and $59.00 will be charged on October 5. If you did not authorise this, call us on 1-877-555-0144.")
    assert "call_this_number" in email.flags and "will be charged" in email.summary and "went through" not in email.summary.replace("has gone through", "")
