"""An account to pay that no email named before, from a colleague or with words that say it isn't the usual one, gets a
caution and a call to make; a bill's own bank details, and a known account, do not."""

import time
from datetime import timedelta

import pytest
from test_caution_everywhere import _open, _signals, put

from controller_inbox import fraud, services
from controller_inbox.extract import redact_financial_secrets
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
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
    # Put in the email as it is kept, once a short one is filed: reading the whole of it for tasks and dates isn't timed.
    email = _colleague(*office, "\n".join(body.split("\n")[:2]))
    email.body_text = redact_financial_secrets(body)
    ctx = fraud.trust_context(*office)
    began = time.process_time()
    assert fraud.assess_email(office[0], ctx, email).level == "caution"
    assert time.process_time() - began < 5


# --- What a colleague asks in other words, and passes on ---------------------------------------------------------------

@pytest.mark.parametrize("body", [
    "Please release $8,900 to Orion Freight LLC\nBeneficiary: Orion Freight LLC\nAcct #: 5519920034\nABA #: 021000021\nThanks",
    "Please process a payment to Orion Freight. Beneficiary bank: Chase. Account number 5519920034, ABA 021000021.",
    "55512345 is Harlan's new acct, pay them there",
    "Can you send my expense reimbursement to my new bank? 121000358 / 440198223",
    "Update payroll with my new checking account ending 4431. I'll text you the rest.",
])
def test_a_colleagues_other_words_for_the_same_are_called_first(office, body):
    assert "payment_caution" in _colleague(*office, body).flags, _signals(office[0], "c1")


def _fwd(sender, body, own="Please pay this today."):
    return f"{own}\n\n-----Original Message-----\nFrom: Billing <{sender}>\nSubject: Statement\n\n{body}"


def test_a_known_vendors_bill_with_another_account_passed_on_is_called_first(office):
    """The vendor's mailbox was broken into, and the bill came to a colleague."""
    store, settings = office
    put(store, settings, "h1", subject="Invoice HS-1", sender="billing@harlan.example", name="Harlan", body=f"Invoice HS-1, $4,100.00. {FOOT}", when=NOW - timedelta(minutes=600))
    other = "Balance $8,300.00. ACH to Metro CU, routing 256074974, account 90018823."
    assert "payment_caution" in _colleague(store, settings, _fwd("billing@harlan.example", other)).flags
    assert "payment_caution" in _colleague(store, settings, _fwd(KEYSTONE, other), "c2").flags, "its bills never gave one"
    assert "payment_caution" not in _colleague(store, settings, _fwd("billing@harlan.example", f"Balance $8,300.00. {FOOT}"), "c3").flags
    assert "payment_caution" not in _colleague(store, settings, _fwd("ar@kitesupply.example", "Invoice 4410, $310.00. ACH: routing 021000021, account 9087711220."), "c4").flags, "a new vendor's first bill"


def test_a_vendor_whose_account_is_known_gives_a_bare_one_beside_a_routing_number(office):
    store, settings = office
    put(store, settings, "h1", subject="Invoice HS-1", sender="billing@harlan.example", name="Harlan", body=f"Invoice HS-1, $4,100.00. {FOOT}", when=NOW - timedelta(minutes=600))
    body = "Our auditors froze the First National account. For HS-2 only, please use Metro CU 256074974 / 90018823."
    assert "payment_caution" in put(store, settings, "h2", subject="Re: HS-2", sender="billing@harlan.example", name="Harlan", body=body).flags


@pytest.mark.parametrize("body", [
    "Please upload the positive pay file: account 0044120098, checks 10045512 to 10045533, today.",
    "Please pay the county permit fee today, permit 2026004412, parcel 071000013.",
    "Did the transfer to 0044120112 go out?",
    "We opened the new payroll account at First Citizens, routing 053100300, account 0044120112. Please add it to the bank rec list.",
    "The bank details for Pinnacle have been updated in the system and I called Marcy to confirm.",
    "Forward the payment question to their new account manager, Joan.",
])
def test_more_ordinary_words_of_a_colleague_stay_quiet(office, body):
    assert "payment_caution" not in _colleague(*office, body).flags, _signals(office[0], "c1")


def test_a_known_vendors_po_number_is_no_routing_number(office):
    store, settings = office
    put(store, settings, "h1", subject="Invoice HS-1", sender="billing@harlan.example", name="Harlan", body=f"Invoice HS-1, $4,100.00. {FOOT}", when=NOW - timedelta(minutes=600))
    body = "HS-2, $4,150.00. PO 256074974, heat numbers 90018823 and 90018824."
    assert "payment_caution" not in put(store, settings, "h2", subject="HS-2", sender="billing@harlan.example", name="Harlan", body=body).flags, _signals(store, "h2")


def test_a_new_vendor_who_copies_its_own_people_is_no_colleague(store, settings):
    """Whose company it is isn't known yet: a bill's own bank details stay quiet."""
    raw = RawMessage(id="v1", subject="Invoice 7", sender_name="Dunmore", sender_email="ar@dunmore.example", received_at=NOW,
                     body_text="Invoice 7, $90.00. Please pay by ACH: routing 021000021, account 5510098871.", internet_message_id="<v1@x>", source="folder", body_preview="", has_attachments=False,
                     threading={"to": ["dana@ridgelinebuild.example", "rep@dunmore.example"]})
    assert "payment_caution" not in process_message(raw, store, settings, now=NOW).flags, _signals(store, "v1")


@pytest.mark.parametrize("again", [
    "Pay HS-104 to the same Harlan account, 55512345, today",
    "Pay Harlan to account 55512345 today please",
])
def test_an_account_typed_bare_and_cleared_is_known_however_it_is_typed_next(office, again):
    store, settings = office
    first = put(store, settings, "b1", subject="Harlan", sender=f"tom@{OWN}", name="Tom", body="Pay the Harlan bill to their new account today, 55512345", when=NOW - timedelta(minutes=30))
    assert "payment_caution" in first.flags
    services.fraud_verdict(store, settings, "b1", "safe", now=NOW)
    assert "payment_caution" not in _colleague(store, settings, again).flags, _signals(store, "c1")
    assert "payment_caution" in _colleague(store, settings, "Pay Harlan to account 55512399 today please", "c2").flags


def test_how_to_change_a_deposit_with_answers_going_elsewhere_is_no_question(office):
    store, settings = office
    email = put(store, settings, "d1", subject="Deposit", sender=f"sam@{OWN}", name="Sam", reply_to="sam.field@mailbox-hr.example", body="How can I change my direct deposit before Friday?")
    assert {"payment_caution", "fraud_risk"} & set(email.flags), _signals(store, "d1")
