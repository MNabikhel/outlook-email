"""Changed accounts said without "bank details have changed", a change named only by a picture's file name, and gift
cards whose codes are to be sent back in a reply."""

from __future__ import annotations

import pytest

from controller_inbox.fraud import TrustContext, assess

VENDOR = "ar@northwind-supply.example"


def _check(body, *, subject="Invoice 4501", sender=VENDOR, history=4, files=(), ctx=None):
    return assess(ctx or TrustContext(), subject=subject, body=body, sender_name="Northwind AR", sender_email=sender,
                  history=history, domain_history=history, attachments=list(files))


@pytest.mark.parametrize("body", [
    "Please note our remittance details are different now. New account ****9981.",
    "We've switched our receivables to a new financial institution. Please adjust your records. account ****9981.",
    "We no longer use Wells Fargo. Remit to Truist account ****9981.",
    "Our bank account number is now 4410029981.",
    "Our account number is now 44100299, sort code 20-11-22.",
    "Our account number is now GB29 NWBK 6016 1331 9268 19.",
])
def test_a_new_account_said_in_other_words_is_held(body):
    assert _check(body).level == "high"


@pytest.mark.parametrize("body", [
    "Our bank details are no different, please pay as usual.",
    "Our payment instructions are different for wires than for ACH; both are on the invoice.",
    "We've switched our receivables to a new system. Please adjust your records.",
    "We no longer use Wells Fargo for payroll, so ignore the old stub.",
    "Heads up: the GL account for Northwind payments is now 6150400.",
    "The account you pay us into is correct; no change is needed.",
    "Kindly confirm you have updated our PO number to 4410029981 before releasing payment.",
    "Your account number is now 4410029981. Please quote it on payments.",
    "Our customer number is now 4410029981.",
])
def test_the_same_words_about_something_else_are_left_alone(body):
    assert _check(body).level == "none"


@pytest.mark.parametrize("name", ["new_bank_details.png", "Bank change letter.pdf", "UPDATED-REMITTANCE-INFO.jpg", "change of bank.png"])
def test_a_change_named_only_by_the_file_is_a_call_to_make(name):
    check = _check("See the attached.", files=[(name, "")])
    assert check.level == "caution"
    assert any(item.key == "bank_change_attachment" and item.detail == name for item in check.signals)


@pytest.mark.parametrize("name", ["new_bank_rec_template.png", "bank_statement_september.png", "bank change log.xlsx",
                                  "new_logo_details.png", "bank of boxes.png", "image001.png"])
def test_other_file_names_are_left_alone(name):
    assert _check("See the attached.", files=[(name, "")]).level == "none"


def test_a_trusted_colleagues_file_name_is_left_alone():
    ctx = TrustContext(domains={"taz.example"})
    assert _check("See the attached.", sender="maya@taz.example", ctx=ctx, files=[("new bank account form.pdf", "")]).level == "none"


def test_cards_whose_numbers_are_to_come_back_in_a_reply_are_held():
    body = "Please purchase six $200 Target cards today and reply with the numbers and PINs."
    check = _check(body, subject="Task", sender="ceo@freshmail.example", history=0)
    assert check.level == "high" and any(item.key == "gift_cards" for item in check.signals)


def test_a_plural_of_a_vendors_name_is_a_copy_of_it():
    ctx = TrustContext(known={"northwind-supply.com": 4})
    check = _check("Please send the $12,400 payment today.", sender="ar@northwind-supplies.com", history=0, ctx=ctx)
    assert check.level == "caution" and any(item.key == "lookalike_domain" for item in check.signals)


@pytest.mark.parametrize("body", [
    "If our bank details are different now you will get a letter from us.",
    "We switched our payments to a new bank holiday calendar.",
    "You asked how to change the account you pay us into: call us first.",
])
def test_talk_about_a_change_is_not_one(body):
    assert _check(body).level == "none"


@pytest.mark.parametrize("body", [
    "Could you put my pay in this account from now: 4410029981.",
    "Please pay my salary into the following account: 4410029981.",
    "I'd like my wages paid into this account: 4410029981.",
    "Please pay my salary into this account from Friday.\n\nSort code 20-11-22\nAccount number 44100299",
    "The bank details on the invoice are old. Correct one: 4410029981.",
])
def test_my_pay_to_this_account_and_old_details_on_the_invoice_are_held(body):
    assert _check(body, subject="Pay").level == "high"


@pytest.mark.parametrize("body", [
    "Please send my pay stub to this address when you have it.",
    "Please pay my expenses into the usual account.",
    "Could you send my payslip for September?",
    "I paid my salary advance back into this account last week.",
    "Please pay my wages into this account as usual.",
    "Did you put my salary into this account? I can't see it.",
    "You asked me to put my pay into this account last year and it still is.",
    "Please pay my wages into this account as usual. Call me on 07700900123.",
    "The bank details on the invoice are correct, please pay as usual.",
])
def test_ordinary_payroll_mail_is_left_alone(body):
    assert _check(body, subject="Pay").level == "none"


@pytest.mark.parametrize("body", [
    "We've switched our collections to a new account manager, Dana. Invoice $4,200.00 attached, due 10/30.",
    "We have moved our receivables to a new account executive.",
    "We've moved our accounts receivable to a new account rep, please copy her.",
    "We've switched our payments to a new bank-grade portal.",
    "We've moved our collections to a new account and billing system.",
    "Portal tip: to change the account you pay us to, sign in and choose Settings.",
    "You can change the account you pay us to at any time in the portal.",
    "Autopay is on. To update the account you pay us into, visit the customer portal.",
    "Want to switch the account you pay us into? Visit our website.",
    "If you need to update the account you pay us into, call us on 02079460958.",
    "Please update the account you pay us into the accounting system as vendor 7781.",
    "To change the account you pay us to, sign in. Your account 44100299 is shown there.",
    "Our account number is now 44100299, please quote it on your invoices.",
])
def test_an_account_manager_a_portal_or_a_tip_is_not_a_new_bank(body):
    assert _check(body).level == "none"


@pytest.mark.parametrize("body", [
    "We've switched our payments to a new bank account.",
    "We have moved our collections to a new bank, details attached.",
    "We transferred our receivables to a different account at Truist.",
    "We've moved our deposits to a new account effective today.",
    "We've switched our collections to a new account and the details are attached.",
    "Please update the account you pay us into to account number 4410029981.",
    "Kindly change the account you pay us to, new IBAN GB29 NWBK 6016 1331 9268 19.",
])
def test_a_new_bank_or_a_given_account_is_still_held(body):
    assert _check(body).level == "high"


@pytest.mark.parametrize("name", [
    "Change of bank holiday hours.pdf", "change of banking hours.pdf", "bank change of address.pdf", "no change of bank.pdf",
    "Updated payment info - paid invoices.xlsx", "change of bank signatories.pdf", "revised bank account statement.pdf",
    "Christmas banking change.pdf", "bank change for christmas.pdf",
])
def test_names_of_other_bank_paper_are_left_alone(name):
    assert _check("See the attached.", files=[(name, "")]).level == "none"


@pytest.mark.parametrize("name", [
    "new_bank_details_signed.pdf", "Bank change form 2026.pdf", "new bank details from Northwind.pdf", "Change of bank account form (1).pdf",
])
def test_a_form_or_copy_of_a_change_is_still_a_call_to_make(name):
    assert _check("See the attached.", files=[(name, "")]).level == "caution"


@pytest.mark.parametrize("body", [
    "Our account number is now 44100299. Please quote it on your invoices.",
    "Our account number is now 4410029981.",
    "Heads up: the account for Northwind payments is now 4410029981.",
    "Please update our account number to 4410029981 in your records before you next invoice us.",
    "Can you update our account to 10023456789 on your system? We are still the same company.",
    "Finance have updated our account number to 4410029981, so quote that one when you write.",
    "No need to change the account you pay us into. Our VAT number 123456789 is unchanged.",
    "To change the account you pay us into, call us and quote customer number 4410029981.",
    "To change the account you pay us into, log in and go to 'My details'. Reference number 4410029981.",
    "If you wish to change the account you pay us to, email accounts, quoting invoice number 4410029981.",
    "To change the account you pay us into, quote your account number 4410029981 when you ring.",
    "No need to change the account you pay us into, account number 44100299 stays.",
    "The customer account for online payments is now 4410029981, log in as usual.",
    "You don't need to change the account you pay us into: account number 44100299, as before.",
    "We are not asking you to change the account you pay us into, account number 44100299 is unchanged.",
    "We have updated our account to 10023456789 following the merger, and nothing changes with your bank.",
])
def test_a_customer_or_reference_number_is_not_a_new_bank_account(body):
    assert _check(body).level == "none"


@pytest.mark.parametrize("body", [
    "Please pay my salary into this account: 44100299, the same as before.",
    "Did you put my pay into this account 44100299? I can't see it.",
    "Please keep paying: my wages paid into this account 44100299 is unchanged.",
])
def test_my_pay_where_it_always_went_is_left_alone(body):
    assert _check(body, subject="Pay").level == "none"


@pytest.mark.parametrize("body", [
    "Our account number is now 4410029981; our bank details are unchanged.",
    "Our account number is now 44100299, so quote it on bank transfers.",
])
def test_a_customer_number_beside_the_word_bank_is_not_held(body):
    assert _check(body).level != "high"
