"""A charge said to have gone through with a number to ring, a small fee to release a parcel, the company's own web
address said to be running out, and the company's address answered outside: each a caution, and honest mail like it quiet."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills
from controller_inbox.assistant import draft_reply
from controller_inbox.fraud import TrustContext, assess
from controller_inbox.web import create_app
from test_fraud import NOW, _mail

US = "larchmontglass.example"


def _check(body, *, sender="billing@stranger.example", subject="Notice", history=0, reply_to=""):
    return assess(TrustContext(ours=frozenset({US})), subject=subject, body=body, sender_name="Notices", sender_email=sender,
                  reply_to=reply_to, history=history, domain_history=history)


TRICKS = {
    "call_this_number": [
        "Your plan has auto-renewed and $389.99 will appear on your statement. If you did not authorise this, call our cancellation desk on +1 (888) 555-0142.",
        "Payment received: $512.00 for NetGuard Firewall. Didn't order? Speak to a billing agent: 1-877-555-0199.",
    ],
    "release_fee": [
        "Your consignment is awaiting import duty of $3.47 and will be destroyed within 3 days. Click to pay: http://globalpost-clearance.example/release",
        "An unpaid toll of $6.20 is on your vehicle. Pay within 12 hours to avoid penalties: http://tolls-settle.example/pay",
    ],
    "unordered_fee": [
        "Your web address larchmontglass.example is due to expire. Renewal fee: $274.00. Telephone our officer on 0800 555 0117.",
    ],
}


@pytest.mark.parametrize(("key", "body"), [(key, body) for key, bodies in TRICKS.items() for body in bodies])
def test_the_trick_is_cautioned_not_held(key, body):
    check = _check(body)
    assert check.level == "caution" and key in check.flags


@pytest.mark.parametrize("body", [body for bodies in TRICKS.values() for body in bodies])
def test_the_same_words_from_someone_you_hear_from_stay_quiet(body):
    assert _check(body, history=12).level == "none"


@pytest.mark.parametrize("body", [
    "Thanks for your order. $12.00 was charged to your card. Questions? Call 1-800-555-0100.",
    "Your parcel is out for delivery. Track it: http://carrier.example/track/1",
    "Invoice for delivery of glass: $1,240.00, due in 30 days. View it at http://haulier.example/i/9",
    "Email ap@larchmontglass.example about the renewal of the lease, $900.00 a month. http://landlord.example",
])
def test_honest_charges_and_parcels_stay_quiet(body):
    assert _check(body).level == "none"


def test_our_address_answered_outside_about_pay_is_cautioned():
    check = _check("Please re-enter your bank routing numbers for payroll by Friday.", sender=f"people@{US}",
                   reply_to="hr-desk@payroll-verify.example")
    assert check.level == "caution" and "own_reply_outside" in check.flags


@pytest.mark.parametrize(("body", "reply_to"), [
    ("Please fill in the holiday party survey by Friday.", "results@surveytool.example"),
    ("Your payroll ticket has been logged; reply to add notes.", "tickets@helpdesk.example"),
])
def test_our_address_answered_by_a_tool_stays_quiet(body, reply_to):
    assert "own_reply_outside" not in _check(body, sender=f"it@{US}", reply_to=reply_to).flags


@pytest.mark.parametrize(("key", "body"), [
    ("call_this_number", "The sum of 489.99 will show on your company statement. If this wasn't expected, our cancellations team is on 0808 157 0294."),
    ("release_fee", "We tried to deliver but it was underpaid. Settle the 1.45 shortfall through the button below or the parcel goes back."),
    ("sign_in_asked", "A protected document is waiting. View it by signing in with your Microsoft 365 account."),
])
def test_other_wordings_of_the_tricks(key, body):
    assert key in _check(body).flags


def test_store_vouchers_with_codes_to_send_are_gift_cards():
    body = "Could you pick up eight store vouchers, scratch the back and send me photos of the codes? Keep it between us."
    assert "gift_cards" in {item.key for item in _check(body, sender="gwen@gmail.com").signals}


@pytest.mark.parametrize(("sender", "reply_to", "body"), [
    ("billing@netguard.example", "", TRICKS["call_this_number"][0]),
    ("customs@gp.example", "", TRICKS["release_fee"][1]),
    (f"people@{US}", "hr-desk@payroll-verify.example", "Please re-enter your bank routing numbers for payroll by Friday."),
])
def test_nothing_asks_you_to_answer_or_do_what_the_trick_asks(store, settings, sender, reply_to, body):
    settings.mailbox = f"pilar@{US}"
    email = _mail(store, settings, "t1", subject="Notice", sender=sender, body=body, reply_to=reply_to)
    assert [task.source for task in email.actions] == ["caution_rule"]
    draft = draft_reply(settings, email, store=store)
    assert draft["mailto"] == "" and draft["text"].startswith("Don't reply")
    page = TestClient(create_app(settings, store)).get("/inbox/t1").text + TestClient(create_app(settings, store)).get("/inbox").text
    for chip in (">call this number<", ">release fee<", ">own reply outside<", ">Call first<"):
        assert chip not in page


def test_a_charge_to_ring_about_is_no_bill_to_add_up(store, settings):
    body = ("Invoice SW-881. Total due: $512.00. Payment received: your plan has been charged. If you did not authorise this, "
            "call our cancellation desk on +1 (888) 555-0142.")
    email = _mail(store, settings, "c9", subject="Invoice SW-881", sender="billing@secureware.example", body=body,
                  attachments=[("SW-881.txt", b"SecureWare\nINVOICE SW-881\nTotal due: $512.00")])
    assert "call_this_number" in email.flags
    found = bills.board(store, settings, NOW.date())
    rows = [bill for group in found["groups"] for bill in group["bills"]]
    assert rows and not any(bill["counted"] for bill in rows) and not found["totals"]
    assert "Don't pay" in rows[0]["note"]


@pytest.mark.parametrize(("sender", "reply_to", "body"), [
    ("customs@gp.example", "", "Import duty due: $3.47. Pay by 9/28/2026 or your parcel is destroyed: http://globalpost-clearance.example/release"),
    ("toll@tl.example", "", "An unpaid toll of $6.20 is on your vehicle. Pay by 9/24/2026 to avoid penalties: http://tolls-settle.example/pay"),
    ("officer@webreg.example", "", "Your web address larchmontglass.example is due to expire on 9/29/2026. Renewal fee: $274.00 due 9/29/2026. Telephone our officer on 0800 555 0117."),
    ("boss@gmail.com", "", "Are you at your desk? I need a quick favour today, I'm in a meeting and can't talk. Reply here by September 23."),
    (f"people@{US}", "hr@payroll-verify.example", "Please re-enter your bank routing numbers for payroll by September 24."),
    ("docs@files.example", "", "A protected document is waiting. Sign in with your Microsoft 365 account by 9/28/2026: http://files-share.example/login"),
])
def test_the_trick_s_own_deadline_is_no_day_of_yours_and_its_fee_is_not_added_up(store, settings, sender, reply_to, body):
    settings.mailbox = f"pilar@{US}"
    email = _mail(store, settings, "d1", subject="Notice", sender=sender, body=body, reply_to=reply_to)
    assert "call_first" in email.flags and email.due_day == ""
    found = bills.board(store, settings, NOW.date())
    rows = [bill for group in found["groups"] for bill in group["bills"]]
    assert not any(bill["counted"] or bill["due"] for bill in rows) and not found["totals"]


def test_a_real_bill_behind_a_sign_in_keeps_its_day(store, settings):
    email = _mail(store, settings, "d2", subject="Invoice PW-7", sender="billing@portalvendor.example",
                  body="Invoice PW-7. Total due: $900.00, due 9/30/2026. Sign in to view it: http://pay-host.example/login")
    assert email.due_day == "2026-09-30"
