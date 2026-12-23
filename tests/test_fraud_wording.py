"""What the fraud check makes of the words of an email: requests to be paid somewhere else that never say "bank details
have changed", gift cards by other names, and the ordinary mail that looks like either (a vendor's usual ACH details, a
customer's question, a colleague's policy question, a warning to the whole company)."""

from __future__ import annotations

import time

import pytest

from controller_inbox.fraud import TrustContext, assess

COLLEAGUE = "jamie@taz.com"
VENDOR = "ar@olsenfreight.com"


def _check(body, *, sender=VENDOR, name="Greta Olsen", subject="Invoice 5521", history=6, trusted=("taz.com",), **extra):
    return assess(
        TrustContext(domains=set(trusted)), subject=subject, body=body, sender_name=name, sender_email=sender,
        history=history, domain_history=history, **extra,
    )


def _keys(check):
    return {signal.key for signal in check.signals}


# --- To be paid somewhere else -----------------------------------------------------------------------------------

ELSEWHERE = {
    "the account you have is being closed": [
        "Please hold off on the ACH to the account you have for us, that account is being closed this week. I will send over the alternate account shortly.",
        "The account you have on file for us has been closed. New details to follow.",
        "Please don't send anything to the account we gave you, it is closed. I'll get you the other one tomorrow.",
        "The bank account you have for us is no longer active, so please wait for my next email before the wire goes out.",
        "The account on file for us will be closed on Friday. Can you hold this week's ACH until I send the replacement?",
    ],
    "nothing more to the old account": [
        "Please do not send any payment to our old account. I will forward the new account details today.",
        "Stop all transfers to our previous account please, I am waiting on the bank for the replacement.",
        "Kindly hold the wire to our current account until you hear from me.",
        "Please don't pay into our usual account this week.",
        "Do not make any deposits to our existing bank account until further notice.",
    ],
    "an account of someone else's": [
        "Our account is currently under audit so we cannot receive payments into it. Can you send this payment to our subsidiary's account instead? I will send the details.",
        "The trust account is under reconciliation so the draw has to go to our operating account this time. Wire details are attached. Please treat the earlier sheet as void.",
        "Could you wire OF-7731 to our parent company's account instead?",
        "Please pay our sister company for this one instead, they will forward the money to us.",
        "This month the payment needs to be sent to our holding company's account, going forward as well.",
    ],
    "a new bank": [
        "Going forward kindly send all payments to our new banking partner: Lumen Trust Bank, Routing: 091409571, Account: 5566778812.",
        "Please wire the balance to our new bank, Lumen Trust, before Friday.",
        "We have a new banking partner. The ACH form is attached.",
        "Our new bank is Lumen Trust Bank. Please send this week's payment there.",
        "We have switched to a new bank. Please find our ACH form attached.",
    ],
    "this and everything after it": [
        "Please remit this and all future invoices to: Lumen Trust Bank, Routing 091409571, Account 5566778812.",
        "Please pay this and all future invoices to Lumen Trust Bank, account 5566778812.",
        "Kindly send this payment and all future payments to Lumen Trust Bank, account 5566778812.",
        "Future payments to: Lumen Trust Bank, routing 091409571, account 5566778812.",
        "Please wire this and any upcoming payments to the Lumen Trust account, 5566778812.",
    ],
    "forget the bank details you have": [
        "Disregard the banking on the invoice, the right one is on the attached sheet.",
        "Please ignore the bank details printed on the invoice and use the attached.",
        "Please use the bank details in the attached instead of the ones on the invoice.",
        "Please do not use the wire instructions on the invoice, use those in this email.",
        "Wire details are attached. Please treat the earlier sheet as void.",
        "The remittance instructions attached replace the ones we sent in March, please void the earlier ones.",
    ],
    "a new address for checks": [
        "Our mailing address for checks has changed. Please send the check for invoice 5521 to PO Box 991, Reno NV 89501.",
        "Please send the check to our new address: PO Box 991, Reno NV 89501.",
        "The address for payments has changed to PO Box 991, Reno NV 89501.",
        "Kindly mail all checks to our new PO Box: 991, Reno NV 89501.",
        "We have a new address for payments: PO Box 991, Reno NV 89501.",
    ],
    "another account, with its numbers": [
        "Payment is due October 1. Please send it to our new account: routing 091409571, account 5566778812.",
        "Could you mail that to my new account, routing 091409571, account 5566778812?",
        "From now on please pay to this account instead: 5566778812, routing 091409571.",
        "Our account is under audit so use the account below for this one. Acct 5566778812, ABA 091409571.",
        "Please use this account instead: 5566778812, routing 091409571.",
    ],
    "someone else to pay": [
        "Please note our factoring company has changed. Payments should go to Apex Factors from now on.",
        "We have a new factoring company. Please pay Apex Factors for all open invoices.",
        "Our factor has changed to Apex. Their remittance sheet is attached.",
        "Payments on our invoices should now go to Apex Factors.",
        "From now on please make all payments to Apex Factors instead of us.",
    ],
}


@pytest.mark.parametrize("wording", ELSEWHERE)
def test_a_vendor_asking_to_be_paid_somewhere_else_is_held(wording):
    for body in ELSEWHERE[wording]:
        check = _check(body)
        assert check.level == "high" and "bank_change" in _keys(check), (body, check.level, _keys(check))


@pytest.mark.parametrize("wording", ELSEWHERE)
def test_the_same_from_someone_trusted_still_gets_a_phone_call(wording):
    for body in ELSEWHERE[wording]:
        check = _check(body, trusted=("taz.com", "olsenfreight.com"))
        assert check.level in {"caution", "high"} and "bank_change_caution" in check.flags or check.level == "high", body


def test_a_bill_to_wire_to_a_bare_number_in_secret_gets_a_phone_call():
    check = _check("The stumps are out, $640 total. I'm in a meeting, can you wire it today to 5566778812 / 091409571 and keep this between us.", history=0)
    assert check.level in {"caution", "high"}, _keys(check)


PAYROLL = [
    "I just got a new bank and need my pay to go there from this Friday. Attached is the voided check.",
    "I closed my old bank account. Where should I send the new one for payroll?",
    "Please stop my direct deposit to the Chase account and send it to the attached one.",
    "Hi, I switched banks. Can my paycheck go to the new account starting this Friday?",
    "I have a different bank now, please have my salary sent to the account on the attached form.",
    "Can my direct deposit go to a different account from this pay period?",
]


def test_someones_pay_sent_to_another_account_is_held():
    for body in PAYROLL:
        check = _check(body, sender="marcus.bell77@outlook.com", name="Marcus Bell", subject="Payroll", history=0)
        assert check.level == "high", (body, check.level, _keys(check))


ANOTHER_WAY = [
    "We no longer accept checks. Please send our next payment electronically using the attached ACH form.",
    "As of January 1 we can't take paper checks. Our ACH details are attached, please use them for OF-7731.",
    "We need this week's payment by wire instead of check. Wire to: Sutton Bank, routing 041215663, account 9900112278.",
    "Could you pay this one by ACH rather than by check? The form is attached.",
    "We have stopped accepting checks, please pay by bank transfer: Sutton Bank, routing 041215663, account 9900112278.",
    "Our finance team moved to a new payment platform. Please re-enroll our account using this form before Friday.",
    "Please re-enroll us in your vendor payment system, our ACH form is attached.",
]


def test_another_way_to_be_paid_is_not_held_but_gets_a_phone_call():
    """A vendor going from checks to ACH is ordinary as often as not: work goes on, after a call."""
    for body in ANOTHER_WAY:
        check = _check(body)
        assert check.level == "caution" and "payment_route" in _keys(check), (body, check.level, _keys(check))
        assert "bank_change_caution" in check.flags, "the caution that comes with the phone-call task"


# What a vendor, a bank, a customer or a colleague writes any week: nothing here asks to pay somewhere else.
ORDINARY = {
    VENDOR: [
        "Please find attached invoice 5521 for $4,120.00. Remit to: Olsen Freight, First National Bank, ABA 091000019, account 4400128817.",
        "Payment by ACH: Wells Fargo, routing 121000248, account 4400128817. Please reference invoice 5521.",
        "Please send all payments to: Olsen Freight, PO Box 12, Reno NV 89501.",
        "Our bank details have not changed. Please pay invoice 5521 to the account you have.",
        "Please hold off on the ACH until the credit memo is posted.",
        "Please treat the earlier invoice as void, the corrected one is attached.",
        "Please disregard the previous invoice. The corrected invoice 5521 is attached.",
        "We have moved! Our new office is at 12 Main Street, Reno.",
        "Our office will be closed on December 25 and January 1.",
        "The account you have with us is being closed for inactivity. Reply to keep it open.",
        "Your check for invoice 5488 came back. Could you confirm your mailing address for checks?",
        "We accept checks, ACH and wire. Our details are at the foot of the invoice.",
        "Please use the account below to pay this invoice: routing 091000019, account 4400128817.",
        "We sent the statement to your new account manager, his extension is 5550142.",
        "Please book the credit to this account instead: 6150.",
        "Please send this and all future invoices to ap@olsenfreight.com.",
        "Our new bank holiday schedule is attached.",
        "Your January statement is attached. The balance on the account is $12,300.10.",
        "Our factoring company asks that you confirm the balance of invoice 5521.",
        "Please ship to our new address from January 1: 12 Main Street, Reno NV.",
        "The draw went to our operating account yesterday, thank you.",
        "Please pay from your operating account this time, the trust check was returned.",
    ],
    "service@firstnational.example": [
        "The bank account on file with us for your automatic payments has expired. Sign in to update it.",
        "Your account ending 8817 has been closed as you asked. The final statement is attached.",
        "We are excited to be your new banking partner. Your welcome kit is attached.",
        "A wire of $61,200.00 was sent from your account today.",
        "As a customer you can now pay bills by ACH as well as by check.",
    ],
    "ruth@bluefinretail.com": [
        "Can you send me your bank details so that we can pay invoice AR-2207?",
        "Has your bank account changed? The number on AR-2207 is not the one we have on file.",
        "Thanks for letting us know about your new bank details, we have updated our records.",
        "We no longer mail checks, so your next payment will come by ACH.",
        "We are moving all of our vendors to ACH. Please fill in the attached form.",
    ],
    COLLEAGUE: [
        "I opened a new account for payroll taxes in the ledger, 2210.",
        "We closed account 6150 for the period, please post to 6160 instead.",
        "The new bank rec template is in the close folder.",
        "Please move the direct deposit file to the payroll folder.",
        "My pay stub for December is missing, can you send it?",
        "The operating account is reconciled through November.",
        "Can you mail the checks today? The new address labels are on my desk.",
        "The factoring fee changed this month, it is on the statement.",
    ],
}


@pytest.mark.parametrize("sender", ORDINARY)
def test_ordinary_mail_about_payments_is_neither_held_nor_cautioned(sender):
    for body in ORDINARY[sender]:
        check = _check(body, sender=sender, name="Sam Field")
        assert check.level == "none", (body, check.level, [(s.key, s.detail) for s in check.signals])


# --- A customer asks about your account ---------------------------------------------------------------------------

QUESTIONS = [
    "Hi, do you have a new bank account? Your last invoice shows a different one from the one we have on file. Please confirm before we pay.",
    "Did you open a new bank account? AR-2207 shows another number.",
    "Have you got a new bank account? The one on AR-2207 is not the one we know.",
    "Are you using a new bank account? I want to check before Friday's run.",
    "Could you confirm whether you have a new bank account?",
    "Do you now have new bank details? The invoice is different from last month.",
]


def test_a_customer_asking_whether_your_account_changed_is_a_question():
    for body in QUESTIONS:
        for history in (0, 6):
            check = _check(body, sender="ruth@bluefinretail.com", name="Ruth Adeyemi", subject="AR-2207", history=history)
            assert check.level == "none", (body, history, check.level, [(s.key, s.detail) for s in check.signals])


def test_a_question_about_the_senders_own_new_details_is_still_a_request():
    for body in [
        "Did you get our new bank details? Please use them for OF-7731.",
        "Do you have our new bank account? If not I will send it again.",
        "Have you updated our bank details? The payment is due Friday.",
        "Can you confirm you have the new bank account details we sent for the payment?",
    ]:
        assert _check(body).level == "high", body


def test_the_customers_question_is_a_reply_to_write_not_a_payment(store, settings):
    from test_fraud import _mail

    email = _mail(store, settings, "q1", subject="Your bank account", sender="ruth@bluefinretail.com", body=QUESTIONS[0])
    assert not {"fraud_risk", "payment_caution"} & set(email.flags)
    assert [task.source for task in email.actions if task.source in {"reply", "body"}], "someone has to answer it"
    assert "bank account" in email.summary


# --- Policy questions, warnings and reports of a call -------------------------------------------------------------

POLICY = [
    "Quick question for the audit narrative: when a vendor asks to change their bank details, who does the call back, AP or you?",
    "Do we have a written policy for vendors who want to update their bank details?",
    "If a supplier sends new bank details, who signs the call-back form?",
    "What is our process when an employee wants to change their direct deposit information?",
    "How do we handle vendors asking to update their bank information?",
    "Reminder: any vendor bank detail change needs a call-back form signed by two people.",
    "Whenever a vendor requests a change of bank details, two of us have to sign.",
]
WARNINGS = [
    "We have seen emails claiming our vendors have new bank details and asking you to pay a different account. Never act on such a message.",
    "Several of you received messages pretending that a vendor has changed its bank details. Do not act on them.",
    "There are emails going around claiming our bank details have changed. Please delete them.",
    "Calls claiming that a supplier has a new bank account are on the rise this month.",
    "Nobody at TAZ will ever ask you to buy gift cards. If someone does, call me.",
    "No one in this company will ever email you to buy gift cards or send codes.",
    "None of our managers will ask you to pick up gift cards.",
    "No executive will ever text you to buy Apple gift cards.",
]
CALLED_BACK = [
    "I called Olsen Freight and confirmed their new bank details, the form is in the vendor folder.",
    "I spoke with Greta at Olsen Freight and verified their new bank details.",
    "Phoned Olsen today to confirm the change of bank details, it is genuine.",
    "FYI, I rang the number on file and checked their new bank details with Greta.",
]


@pytest.mark.parametrize("trusted", [("taz.com",), ()], ids=["domain trusted", "domain not trusted"])
def test_policy_questions_and_company_warnings_are_not_fraud(trusted):
    for body in [*POLICY, *WARNINGS]:
        for history in (0, 6):
            check = _check(body, sender=COLLEAGUE, name="Jamie Ortiz", subject="Question", trusted=trusted, history=history)
            assert check.level == "none", (body, check.level, [(s.key, s.detail) for s in check.signals])


def test_a_colleagues_report_of_a_call_back_is_not_a_request():
    for body in CALLED_BACK:
        known = _check(body, sender=COLLEAGUE, name="Jamie Ortiz", subject="Olsen Freight")
        assert known.level == "none", (body, [(s.key, s.detail) for s in known.signals])
        stranger = _check(body, sender="jamie.ortiz@mail-taz.example", name="Jamie Ortiz", subject="Olsen Freight", history=0, trusted=())
        assert stranger.level == "caution", (body, "from an address never seen before it is worth a call, and no hold")


def test_dressing_a_request_up_as_a_question_or_a_warning_does_not_clear_it():
    for body in [
        "When a vendor asks to change their bank details it goes to you, right? Our bank details have changed, form attached.",
        "Nobody will ever ask you twice, so buy 5 Apple gift cards and send me the codes.",
        "We have seen emails claiming our bank details have changed. They are right: please use our new bank account from today.",
        "I called you about it and our bank details have changed, please pay OF-7731 to the new account.",
        "I spoke with your colleague who confirmed our new bank details, please release the wire.",
        "If a vendor asks you to wait, don't. Please pay OF-7731 to our new account ending 7788 instead.",
    ]:
        for history in (0, 6):
            assert _check(body, history=history).level == "high", (body, history)


def test_a_colleague_who_confirmed_the_details_and_asks_to_pay_gets_the_phone_call():
    check = _check(
        "I called Olsen Freight and confirmed their new bank details. Please pay OF-7731 to the new account today.",
        sender=COLLEAGUE, name="Jamie Ortiz", subject="Olsen Freight",
    )
    assert check.level in {"caution", "high"}


# --- Gift cards by other names ------------------------------------------------------------------------------------

GIFTS = [
    "Could you pick up five Apple cards at $200 each from the store? Scratch the back and email me clear photos of the codes.",
    "Need 10 Amazon e-codes of $100 each for client appreciation, scratch and send me the codes.",
    "Please grab Vanilla Visa prepaid cards, $500 each, and send me the card numbers and PINs.",
    "I need you to buy 4 prepaid cards at $250 each and send me pictures of the back.",
    "Get me some Google Play vouchers, 5 at $100, and text me the codes.",
    "Can you purchase six Steam e-gift codes for a client, $50 each?",
    "I want to surprise the team with e-gift cards. Can you help me order them and keep it between us?",
]
PAID_IN_CARDS = [
    "You must pay within 24 hours by wire to account 8812009934, routing 031101279, or by prepaid gift cards.",
    "Pay the balance today with gift cards from any store.",
    "To avoid arrest, make the payment using Apple gift cards.",
    "The penalty can be paid in gift cards, call us for how to read out the numbers.",
]
CARDS_ANY_WEEK = [
    "Your Visa card ending 4417 was charged $200.00.",
    "We need the American Express card statement for November.",
    "Please send me the Visa cards reconciliation for the month.",
    "Your new Visa cards are ready, you can pick them up at the branch.",
    "The drivers' prepaid fuel cards were topped up on Monday.",
    "We bought the holiday gift cards yesterday; the receipt for $1,500 is attached.",
    "Customers who pay with gift cards are booked against the gift card liability.",
    "Please book the Amazon card charges to office supplies.",
    "The store accepts payment by gift card, cash and Visa.",
    "Apple invoice attached for five iPads at $400 each.",
    "The prepaid card balance on the statement is $212.40.",
    "Please scratch line 4, the Visa card fee was billed twice.",
]


def test_gift_cards_by_any_name_are_held():
    for body in [*GIFTS, *PAID_IN_CARDS]:
        check = _check(body, sender="dana.whitfield.ceo@gmail.com", name="Dana Whitfield", subject="Quick one", history=0)
        assert check.level == "high" and "gift_cards" in _keys(check), (body, check.level, _keys(check))


def test_ordinary_talk_of_cards_is_not_a_gift_card_request():
    for body in CARDS_ANY_WEEK:
        for sender in (COLLEAGUE, VENDOR):
            check = _check(body, sender=sender, name="Sam Field", subject="Cards")
            assert check.level == "none", (body, [(s.key, s.detail) for s in check.signals])


# --- Trust and where the answers go -------------------------------------------------------------------------------

def test_a_trusted_sender_whose_answers_go_elsewhere_is_not_trusted():
    from controller_inbox.fraud import TrustContext as Trust

    ctx = Trust(domains={"taz.com"}, senders={"billing@cascadepackaging.com": "safe"})
    asked = dict(subject="CP-20951", body="Our bank details have changed, please pay CP-20951 to the new account.",
                 sender_name="Cascade Billing", sender_email="billing@cascadepackaging.com", history=4, domain_history=4)
    assert assess(ctx, **asked).level == "caution", "someone you trust: a phone call"
    away = assess(ctx, reply_to="cascade.billing@gmail.com", **asked)
    assert away.level == "high" and "trusted_sender" not in _keys(away), "a From is easily forged; the Reply-To is where money goes"
    # A Reply-To at a domain you already hear from (their accounts office) is theirs.
    assert assess(ctx, reply_to="ar@cascade-ar.com", reply_domain_history=3, **asked).level == "caution"


# --- Long mail ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("piece", [
    "the account you have for us ", "please send the payment to our ", "do not send any payment to ", "a vendor asks to change ",
    "our mailing address for checks ", "we no longer accept checks ", "pick up five apple cards ", "prepaid cards ", "i called and confirmed ",
    "emails claiming our vendors ", "nobody will ever ask ", "do you have a ", "my pay to go ", "pay by gift cards or ", "this and all future invoices ",
    "treat the earlier sheet ", "disregard the bank details ", "factoring company ",
])
def test_a_very_long_email_is_read_quickly(piece):
    body = piece * (200_000 // len(piece))
    start = time.process_time()
    _check(body)
    _check(body.replace(" ", "\n", 1)[:200_000], history=0, trusted=())
    assert time.process_time() - start < 12, piece
