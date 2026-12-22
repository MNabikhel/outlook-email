"""An account to pay that no email named before, from a colleague or with words that say it isn't the usual one, gets a
caution and a call to make; a bill's own bank details, and a known account, do not."""

import time
from datetime import timedelta

import pytest
from test_caution_everywhere import _open, _signals, put

from controller_inbox import fraud, services
from test_fraud import NOW

OWN = "ridgelinebuild.example"
KEYSTONE = "ar@keystoneconcrete.example"
FOOT = "Remit by ACH to: First National Bank, Routing 071000013, Account 88204417"


def _colleague(store, settings, body, email_id="c1", subject="Payment"):
    return put(store, settings, email_id, subject=subject, sender=f"lena.ortiz@{OWN}", name="Lena Ortiz", body=body)


@pytest.fixture
def office(store, settings):
    """A trusted company, and a vendor who has written before and never gave an account."""
    fraud.set_domain_trust(store, settings, OWN, now=NOW)
    for n in range(3):
        put(store, settings, f"k{n}", subject=f"Invoice 77{n}", sender=KEYSTONE, name="Keystone Concrete", body=f"Invoice 77{n} is attached, $2,30{n}.00.", when=NOW - timedelta(minutes=60 * 24 * (9 - n)))
    return store, settings


@pytest.mark.parametrize("body", [
    "Pay the Harlan bill to their new account today, 55512345",
    "Please change the direct deposit for me to this account, routing 121000358 account 440198223.",
    "The account we have for Harlan is wrong. The right one is 6620019383, routing 064000017. Get the check run out to that one please.",
    "I closed my old checking account so my deposit will bounce. Put it in this one: 8830021994 routing 084201278",
    "New bank for me: Ally 124003116, 1103384421. Can you make sure Friday's pay goes there?",
    "can u switch my dd to 5567720019 / 021214891 before friday thx",
    "Pay Baltic Trade $9,900 today please. Their bank is Chase, account 7739920011, routing 021000021.",
    "Send Keystone's $4,650 to 339001772 at Truist, not the usual place.",
    "Tom said this is fine, please key it in.\n\n---------- Forwarded message ---------\nFrom: Harlan <billing@harlan.example>\nSubject: Bank letter\n\n"
    "Please be advised that our receivables account has moved to Pathward NA, routing 073972181, account 77340091.",
])
def test_a_colleague_asking_to_pay_an_unseen_account_is_called_first(office, body):
    email = _colleague(*office, body)
    assert fraud.doubted(email) and "bank_change_caution" in email.flags, _signals(office[0], email.id)
    assert "phone" in _open(email)[0], _open(email)


@pytest.mark.parametrize("body", [
    "Please disregard the account on the last invoice and use this one: ABA 114000093, account 3340098812.",
    "The bank rejected your transfer. Could you resend it to our secondary account 339001772 at Truist, routing 061000104?",
    "We paid your invoice twice by mistake. Please refund $6,300.00 to the following account, not the card we used: routing 067014822, account 5550192837.",
    "Any payments will bounce. Please wire to our owner's personal account 2093348811 routing 322271627.",
    "The routing on 503 has a typo. It should be 124303120 and the account 6671200987.",
])
def test_a_vendor_giving_another_account_in_any_words_is_called_first(office, body):
    email = put(*office, "v1", subject="Re: 772", sender=KEYSTONE, name="Keystone Concrete", body=body)
    assert "payment_caution" in email.flags or "fraud_risk" in email.flags, _signals(office[0], email.id)


@pytest.mark.parametrize("body", [
    "Please pay the water bill, account 88210044, by Friday.",
    "Please move the crane rental to account 51203000 and close the old account.",
    "Please code the crane rental to the new account 5120-300 from now on.",
    "Call the seller's agent at 5554120098 about the deposit, please.",
    "The wire to Keystone went out at 10:15, confirmation 88213004. Same account as always.",
    "How do I change my direct deposit? Is there a form?",
])
def test_a_colleagues_ordinary_numbers_and_questions_stay_quiet(office, body):
    assert "payment_caution" not in _colleague(*office, body).flags, _signals(office[0], "c1")


@pytest.mark.parametrize("body", [
    f"Invoice 9 for $2,200.00. We have moved to a bigger shop at 40 Dock St. {FOOT}",
    f"Invoice 9 for $2,200.00. Please pay by ACH instead of a card. {FOOT}",
    f"Sorry, wrong amount on invoice 9. The right one is attached, $310.00. {FOOT}",
    f"This letter confirms that our bank details have not changed. {FOOT}. If anyone tells you otherwise, call us.",
])
def test_a_new_vendors_own_bank_details_stay_quiet(office, body):
    email = put(*office, "n1", subject="Invoice 9", sender="ar@summitdoors.example", name="Summit Doors", body=body)
    assert "payment_caution" not in email.flags, _signals(office[0], "n1")


def test_a_known_account_and_one_you_cleared_are_no_news(office):
    store, settings = office
    put(store, settings, "h1", subject="Invoice HS-1", sender="billing@harlan.example", name="Harlan", body=f"Invoice HS-1, $4,100.00. {FOOT}", when=NOW - timedelta(minutes=600))
    assert "payment_caution" not in _colleague(store, settings, "Please pay Harlan by ACH: routing 071000013, account 88204417.").flags
    ask = "Please wire Baltic $900: routing 021000021, account 7739920011."
    first = put(store, settings, "b1", subject="Baltic", sender=f"tom@{OWN}", name="Tom", body=ask, when=NOW - timedelta(minutes=30))
    assert "payment_caution" in first.flags
    services.fraud_verdict(store, settings, "b1", "safe", now=NOW)
    assert "payment_caution" not in put(store, settings, "b2", subject="Baltic again", sender=f"tom@{OWN}", name="Tom", body=ask).flags


def test_a_vendors_first_account_in_a_file_is_called_first_and_a_new_vendors_is_not(office):
    """The changed PDF: nothing is said of it in the email."""
    store, settings = office
    file = [("773.txt", f"INVOICE 773\nTotal due $2,303.00\nDue October 9, 2026\n{FOOT}")]
    known = put(store, settings, "f1", subject="Invoice 773", sender=KEYSTONE, name="Keystone Concrete", body="Invoice 773 is attached.", files=file)
    assert fraud.doubted(known), _signals(store, "f1")
    for n in range(4):  # one who wrote before, of other things
        put(store, settings, f"q{n}", subject="Site visit", sender="jo@dalepaving.example", name="Jo Dale", body="See you on site on Monday.", when=NOW - timedelta(days=9 - n))
    file = [("P-1.txt", "Dale Paving\nINVOICE P-1\nTotal due $900.00\nRouting 043000096\nAccount 7781200341")]
    assert "payment_caution" not in put(store, settings, "q9", subject="Invoice P-1", sender="jo@dalepaving.example", name="Jo Dale", body="Our first invoice is attached.", files=file).flags


def test_a_first_account_from_a_vendor_judged_again_later_stays_as_it_was(office):
    """What came after an email says nothing about what was known when it came."""
    store, settings = office
    put(store, settings, "s0", subject="Invoice 1", sender="ar@summitdoors.example", name="Summit Doors", body=f"Invoice 1, $200.00. {FOOT}", when=NOW - timedelta(minutes=6000))
    for n in range(1, 5):
        put(store, settings, f"s{n}", subject=f"Invoice {n + 1}", sender="ar@summitdoors.example", name="Summit Doors", body=f"Invoice {n + 1}, $200.00.", when=NOW - timedelta(minutes=6000 - n))
    check = fraud.assess_email(store, fraud.trust_context(store, settings), store.get_email("s0"))
    assert check.level == "none"


def test_a_long_email_of_numbers_is_read_quickly(office):
    body = "Please switch these to the new account:\n" + "\n".join(f"pay to {n} routing 071000013" for n in range(10_000_000, 10_006_000))
    email = _colleague(*office, body)
    ctx = fraud.trust_context(*office)
    began = time.perf_counter()
    assert fraud.assess_email(office[0], ctx, email).level == "caution"
    assert time.perf_counter() - began < 5
