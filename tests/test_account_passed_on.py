"""An account to pay, passed on by somebody else ("the new account for Olsen Freight is …"), with no routing number and
no request to pay in the same email: a call before anyone uses it, and no hold. Beside each, mail about other accounts."""

from __future__ import annotations

import pytest

from controller_inbox.fraud import TrustContext, assess

US = "larchmontglass.example"


def _check(body, *, sender=f"niran@{US}", subject="Vendor", history=20):
    return assess(TrustContext(ours=frozenset({US})), subject=subject, body=body, sender_name="Niran Oyelaran",
                  sender_email=sender, history=history, domain_history=200)


PASSED_ON = [
    "Pilar,\n\nThe new account for Olsen Freight is 4417 8820 19 at Fernside Bank.\n\nNiran",
    "Hi Pilar, FYI Brightwell's account number is now 99120447731, Cobalt Credit Union.\n\nThanks,\nDee",
    "Use this one for Hallow Supply: acct ending 5521, Larkfield Bank.",
    "Northgate gave me their new acct on the phone: 30044918, sort code 40-11-22.",
    "Heads up from the call: Tamsin Timber's account is now 7781120045, Orrin Savings Bank.",
]


@pytest.mark.parametrize("body", PASSED_ON)
def test_an_account_passed_on_is_cautioned_not_held(body):
    check = _check(body)
    assert check.level == "caution"
    assert {"payment_caution", "bank_change_caution"} <= set(check.flags)


OTHER_ACCOUNTS = [
    "The new GL account for freight is 6150, please use it from January.",
    "Your new customer account number with Verity Water is 44871200; quote it when you ring the bank holiday line.",
    "New ledger account 1200440 is set up for the bank charges.",
    "I set up the new software account, licence number 88213440. The bank feed works now.",
    "Can you reconcile the account at Fernside Bank? Account ending 5521, November statement attached.",
    "Please find the new statement for account 4417882019 from Fernside Bank.",
    "We opened a ticket with the bank about your account. Reference 99120447731.",
    "The bank balance on the account is 12,447,731.00 now.",
]


@pytest.mark.parametrize("body", OTHER_ACCOUNTS)
def test_other_accounts_stay_quiet(body):
    assert "account_passed_on" not in {item.key for item in _check(body).signals}


HOUSEKEEPING = [
    "The payments should go to the right GL code before we close.",
    "All payments need to go to Dee for approval before release.",
    "Payment goes to print on Friday.",
    "I put our new bank holiday dates on the calendar.",
    "The account you have for Orrin was closed out in the ledger, its balance was zero.",
    "The new account is in NetSuite now; map the bank feed for acct ending 4417.",
    "We opened a new account at Fernside Bank last week for the payroll float, ending 2218.",
]


@pytest.mark.parametrize("body", HOUSEKEEPING)
def test_housekeeping_talk_of_accounts_stays_quiet(body):
    assert _check(body).level == "none"


@pytest.mark.parametrize("body", [
    "Payments should now be sent to Ashcombe Federal, routing 107005047, account 2284019956.",
    "Pilar, the account on the invoice is out of date. Use the IBAN below for PO 4417.",
    "The account ending 2218 has been closed. Going forward use IBAN XK00 9876 5432 1098 7654.",
    "I've amended the total and put our new bank details on it, so overwrite what you have.",
])
def test_money_said_to_go_somewhere_new_is_cautioned(body):
    assert _check(body, sender="joel@vantor.example", history=0).level != "none"


@pytest.mark.parametrize("body", [
    "Payments should go to the same account as always.\n\nBank: Fernbrook Bank  Sort code 00-55-66  Account 51234098",
    "December salaries are paid early. If your bank account has changed, bring the form to HR in person.",
])
def test_an_account_said_to_be_the_same_or_the_readers_own_is_no_change(body):
    keys = {item.key for item in _check(body, sender="billing@northgate.example").signals}
    assert not keys & {"account_passed_on", "bank_change"}


@pytest.mark.parametrize("body", [
    "Our auditors have the usual account under review so please don't remit there for 4471.",
    "Kindly note our remittance particulars have been refreshed: 60-83-01, 20559317. Previous particulars are retired.",
    "Could you settle HK-2093 to the details on the attached copy rather than any you hold on file?",
    "Please send the deposit to our overseas collection partner this time, the IBAN is at the bottom.",
    "Dunmore has assigned its book debts to us. Payments must be made to Crestline only.",
    "Can my wages go somewhere else from this month? Had a falling out with the old bank.",
])
def test_other_ways_of_saying_pay_somewhere_else(body):
    assert _check(body, sender="ar@greyfold.example", history=19).level != "none"


@pytest.mark.parametrize("body", [
    "Please don't pay there until the delivery is checked in.",
    "We pay the subcontractor direct, not through our partner portal.",
    "Can my holiday pay be worked out before Friday?",
    "Use the new template instead of the one you have.",
])
def test_their_look_alikes_stay_quiet(body):
    assert "account_passed_on" not in {item.key for item in _check(body).signals}


@pytest.mark.parametrize("body", [
    "We overpaid you by $2,400 on the last run. Please return it to this account: 60-83-01 20559317.",
    "You paid us twice. Kindly refund the duplicate payment into the following account.",
    "Please pay the credit note balance out to our new account, details attached.",
    "Please send all future cheques to PO Box 118, Larkfield, instead.",
    "Our new remittance address is 4 Orrin Wharf. Please update your file.",
])
def test_refunds_and_cheques_sent_somewhere_else(body):
    assert _check(body, sender="ar@greyfold.example", history=19).level != "none"


@pytest.mark.parametrize("body", [
    "You overpaid invoice 5521, so we will refund $40.00 to your account.",
    "Credit note CN-12 for $80.00 attached. We have applied it to your next invoice.",
    "We received a duplicate payment and have returned it to the account it came from.",
    "Please send the cheques to the usual address before Friday.",
    "Our new delivery address is 4 Orrin Wharf.",
])
def test_ordinary_refunds_and_addresses_stay_quiet(body):
    assert "account_passed_on" not in {item.key for item in _check(body, sender="ar@greyfold.example", history=19).signals}


def test_a_personal_mailbox_giving_an_account_is_cautioned():
    body = "Hi it's Ben. Gary at Orrin says use Fernside Bank, 4417882019 for the run. Cheers"
    assert _check(body, sender="ben.office@gmail.com", history=0).level == "caution"
