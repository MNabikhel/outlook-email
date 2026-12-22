"""Common scams that change no bank details get the "Check before paying" caution, and a phone call for a task; ordinary
mail that names the same things does not."""

import time
from datetime import timedelta

import pytest
from test_caution_everywhere import _open, _signals, put

from controller_inbox import assistant, fraud, pay_scams
from test_fraud import NOW

ZELLE = "As our ACH is being updated this week, please send the funds by Zelle to 555-0177 (S. Marlow)."
COINS = "You owe $7,912.44. Pay within 24 hours by prepaid debit card or Bitcoin to bc1qxy2kgdygjrsqtzq2n0yrf2493p83kkfjhx0wlh."
USDT = "Invoice MF-220 is due. Please pay the balance in USDT to 0x71C7656EC7ab88b098defB751B7401B5f6d8976F."
CARD = "To keep the order moving please email the card number, expiry and security code today."
PORTAL = "We have a new payment portal. Please use this link from now on: https://pay.harbor-billing.example/ridgeline"
SIGN = "A payment authorization is waiting. Sign in with your company email password to view the document."


@pytest.mark.parametrize(("body", "key"), [
    (ZELLE, "odd_payment"), (COINS, "odd_payment"), (USDT, "odd_payment"), (CARD, "card_details"), (PORTAL, "new_portal"), (SIGN, "mail_password"),
    ("Please Venmo the deposit to @smarlow so we can start.", "odd_payment"),
    ("Because of check fraud, please send the balance by Zelle.", "odd_payment"),
    ("Don't mail a check this time, send the $2,400 by Cash App.", "odd_payment"),
    ("Kindly settle invoice 4471 in bitcoin.", "odd_payment"),
    ("Please make the payment by Zelle this week.", "odd_payment"),
    ("We've locked your card. Confirm the card number, expiry and security code by replying to this email.", "card_details"),
    ("Can you send me the company card number, expiry and the code on the back?", "card_details"),
    ("Your mailbox password will expire in 4 hours. Keep the same password by signing in here: https://m365.example/login", "mail_password"),
    ("Verify your bank login within 24 hours to receive pending payments.", "bank_login"),
    ("To see your new pay statement, scan the QR code and sign in.", "scan_to_sign"),
    ("We donated $9,000 by accident instead of $900. Could you return the balance by wire today?", "sent_too_much"),
    ("Scan the QR code with your phone to review and sign the wire authorization.", "scan_to_sign"),
    ("We mistakenly sent you a check for $9,800. Please deposit it and wire the difference of $5,000 back to our agent.", "sent_too_much"),
])
def test_a_common_scam_has_the_caution_and_a_call_to_make(store, settings, body, key):
    email = put(store, settings, "s1", subject="Harbor account", sender="ar@harborsteel.example", name="Harbor Steel", body=body)
    assert key in _signals(store, email.id) and fraud.doubted(email), (_signals(store, email.id), email.flags)
    assert "call_first" in email.flags and not fraud.attachments_locked(email)
    assert _open(email)[0].startswith("Call the sender"), _open(email)
    assert "Approved" not in assistant.draft_reply(settings, email, store=store)["text"]


def test_not_the_bank_details_printed_there_but_these_is_a_bank_change(store, settings):
    email = put(store, settings, "s2", subject="SE-3301", sender="ar@summitelectrical.example", name="Summit Electrical",
                body="Kindly disregard the bank information printed on SE-3301, it is out of date. The correct one is below.\n\nPelican Trust 091000022 / 7100993355")
    assert "bank_change" in _signals(store, email.id) and fraud.attachments_locked(email)


GENUINE = [
    "Job done Friday. $875 total. You can Venmo or mail a check.",
    "Payment options: check, ACH, credit card or Zelle.",
    "Please pay by check, ACH or Zelle to billing@birchplumbing.example.",
    "We accept Visa, Mastercard and Bitcoin.",
    "I paid the artist $1,850 for the mural, half by Venmo from my personal phone.",
    "Can you book the $400 Zelle deposit to other income?",
    "Please do not pay the invoice by Zelle.",
    "We never ask you to email a card number or security code.",
    "Please call us with the card number and security code when you are ready to order.",
    "Your new vendor portal is live. Log in to see your remittances.",
    "Use the new account portal for all payments.",
    "Bank recs are in the portal. Will chase the rest.",
    "Scan the QR code to view and pay your bill, or mail a check.",
    "We overpaid your invoice 1180 by $400. Could you mail us a check for the difference?",
    "You asked to reset your online banking password. If this wasn't you, call us.",
    "Your bill is ready, $212.40 due October 5. Scan the QR code to view your invoice online.",
    "Your bank feed needs attention. Sign in to QuickBooks and update your bank login to keep it working.",
    "Sorry, we short-paid draw 4 by mistake. We'll send the remaining balance by wire tomorrow.",
    "We paid Harlan too much on HS-101. They'll wire the difference back this week.",
    "The overpayment on 9001 was returned to you by wire on Friday. Sorry for the error, it was paid by mistake.",
    "Your password will expire on September 27. To change it, sign in as usual and go to Settings.",
    "First Prairie Bank will never ask for your password by email.",
    "The prepaid card balance on the statement is $212.40.",
    "Please send the crypto gains report and the K-1s by Friday.",
    "The bank gives error 0x80070005 when I upload the payment file.",
    "Please make sure the amounts in Cash App match the balance.",
    "Please disregard this notice if payment on invoice 4471 has been sent.",
]


@pytest.mark.parametrize("body", GENUINE)
def test_ordinary_mail_that_names_the_same_things_has_none(store, settings, body):
    email = put(store, settings, "g1", subject="Birch Plumbing", sender="tom@birchplumbing.example", name="Tom Alvarez", body=body)
    assert not fraud.doubted(email) and not fraud.attachments_locked(email), _signals(store, email.id)


@pytest.mark.parametrize("piece", [
    "send the payment ", "pay by zelle ", "email the card ", "send card security code ", "new payment portal use this link ", "sign in email ", "\n \n", "0x", "bc1a ", "zelle. ", "view the page sign in ",
])
def test_a_very_long_email_is_read_quickly(piece):
    body = "zelle " + piece * (200_000 // len(piece))
    start = time.perf_counter()
    list(pay_scams.found_in(body))
    assert time.perf_counter() - start < 3, piece


OURS = "ridgelinebuild.example"


@pytest.mark.parametrize("body", [
    "Can you pay the $50 lunch with Venmo and expense it?",
    "The team lunch was $48.20. Can you pay it with Venmo and expense it?",
    "Could you send Sam $20 by Venmo for parking?",
    "Please pay for the coffee through Cash App, I will add it to my expense report.",
])
def test_a_colleagues_lunch_is_no_scam(store, settings, body):
    fraud.set_domain_trust(store, settings, OURS)
    email = put(store, settings, "l1", subject="Thursday", sender=f"tom.alvarez@{OURS}", name="Tom Alvarez", body=body)
    assert not fraud.doubted(email) and "caution_rule" not in {task.source for task in email.actions}, _signals(store, email.id)


@pytest.mark.parametrize(("sender", "body"), [
    (f"tom.alvarez@{OURS}", "Please pay the $7,912 balance by Zelle to 555-0177 and expense it."),
    (f"tom.alvarez@{OURS}", "Can you send $900 by Venmo for the client dinner?"),
    (f"tom.alvarez@{OURS}", "Can you send the money by Zelle? I will pay you back."),
    (f"tom.alvarez@{OURS}", "Please pay the lunch invoice in Bitcoin."),
    (f"tom.alvarez@{OURS}", "Please pay the lunch by Venmo. The total is $3,900."),
    (f"tom.alvarez@{OURS}", "Please send $2k by Zelle for the lunch."),
    (f"tom.alvarez@{OURS}", "Please pay 2000 by Zelle for the lunch."),
    (f"tom.alvarez@{OURS}", "Send $200 by Zelle to 555-0177 for the birthday. Keep this between us."),
    ("tom@stranger.example", "Can you pay the $50 lunch with Venmo and expense it?"),
])
def test_a_colleagues_larger_ask_or_a_strangers_still_has_the_caution(store, settings, sender, body):
    fraud.set_domain_trust(store, settings, OURS)
    email = put(store, settings, "l2", subject="Thursday", sender=sender, name="Tom Alvarez", body=body)
    assert "odd_payment" in _signals(store, email.id) and fraud.doubted(email)


@pytest.mark.parametrize("body", [
    "We are moving to a new payment portal. Going forward, please use the portal to submit invoices.",
    "We have a new vendor payment portal. From now on, use this link to upload your invoices and W-9: https://portal.client.example",
    "Our new payment portal is live. Going forward, to submit an invoice please use the portal.",
    "We have a new payment portal. Going forward use the portal for submitting invoices and checking payment status.",
    "We are switching to a new payment portal. Going forward please use the portal to submit invoices so that we can pay you faster.",
    "We are switching to a new payment portal. Going forward please use the portal to submit invoices. Payment terms remain net 30.\n\nThanks for your payment last week.",
])
def test_a_portal_to_send_invoices_to_is_no_scam(store, settings, body):
    email = put(store, settings, "p1", subject="New portal", sender="ap@client.example", name="Client AP", body=body)
    assert not fraud.doubted(email) and "caution_rule" not in {task.source for task in email.actions}, _signals(store, email.id)


@pytest.mark.parametrize("body", [
    "We are moving to a new payment portal. Going forward, please use the portal to pay invoices.",
    "We have a new payment portal. Going forward, please use the portal to submit invoices and payments.",
    "All payments now go to our new payment portal. From now on, use the portal to submit invoices.",
    "We have a new payment portal. Going forward use the portal to submit invoices. Please make your payments there too.",
    "We have a new payment portal. From now on use this link to submit payment for your invoices.",
    "We have a new payment portal. Going forward use the portal to submit invoices and confirm your bank details.",
    "We have a new payment portal. Going forward use the portal to submit invoices. All open amounts must be settled there by Friday.",
    "We have a new payment portal. Going forward use the portal to submit invoices so that we can pay you, and enter your bank details.",
])
def test_a_portal_to_pay_on_still_has_the_caution(store, settings, body):
    email = put(store, settings, "p2", subject="New portal", sender="ar@harbor-billing.example", name="Harbor", body=body)
    assert "new_portal" in _signals(store, email.id) and fraud.doubted(email)


@pytest.mark.parametrize(("sender", "body"), [
    ("billing@harborsteel.example.pay-desk.example", "Invoice HS-9 for $4,130.00 is overdue. Please pay the balance today."),
    ("harborsteel.billing@gmail.com", "Please find invoice HS-9, $2,350.00. Reply here for our ACH details."),
])
def test_a_known_companys_name_on_someone_elses_address_has_the_caution(store, settings, sender, body):
    for n in range(3):
        put(store, settings, f"h{n}", subject=f"Invoice HS-{n}", sender="billing@harborsteel.example", name="Harbor Steel", body=f"Invoice HS-{n}, $100.00.", when=NOW - timedelta(minutes=900 - n))
    assert fraud.doubted(put(store, settings, "x", subject="Invoice HS-9", sender=sender, name="Billing", body=body)), _signals(store, "x")


def test_a_known_companys_name_with_a_word_added_has_the_caution_when_it_writes_of_a_bill(store, settings):
    for n in range(3):
        put(store, settings, f"h{n}", subject=f"Invoice HS-{n}", sender="billing@harborsteel.example", name="Harbor Steel", body=f"Invoice HS-{n}, $100.00.", when=NOW - timedelta(minutes=900 - n))
    bill = put(store, settings, "x1", subject="HS-1", sender="ar@harborsteel-billing.example", name="Harbor AR", body="HS-1 is overdue, $4,140.00. Please reply for our ACH details.")
    assert fraud.doubted(bill), _signals(store, "x1")
    assert not fraud.doubted(put(store, settings, "x2", subject="Open day", sender="hello@harborsteel-museum.example", name="Museum", body="Our open day is on Saturday."))


def test_the_same_company_abroad_is_no_copy(store, settings):
    for n in range(3):
        put(store, settings, f"h{n}", subject=f"Invoice HS-{n}", sender="billing@harborsteel.com", name="Harbor Steel", body=f"Invoice HS-{n}, $100.00.", when=NOW - timedelta(minutes=900 - n))
    assert fraud._stands_before("harborsteel.com.pay-desk.net", "harborsteel.com") and not fraud._stands_before("harborsteel.com.au", "harborsteel.com")


@pytest.mark.parametrize("body", [
    "The wire instructions for tomorrow's closing have been revised. Use the attached instructions and ignore the earlier ones.",
    "Please post all future checks to our new lockbox: PO Box 88123, Reno NV 89510.",
    "New W-9 attached, our legal name and bank have changed. Please update your records before paying 774.",
    "Your business will be dissolved. Pay the $295.00 filing fee by gift card today.",
])
def test_revised_wire_instructions_a_new_lockbox_and_a_fee_in_gift_cards_are_held(store, settings, body):
    assert fraud.attachments_locked(put(store, settings, "r1", subject="Notice", sender="desk@firsttitle.example", name="Title desk", body=body)), _signals(store, "r1")


def test_a_deposit_that_must_be_wired_in_secret_has_the_caution(store, settings):
    body = "The deposit of $86,000 for the acquisition must be wired today. Do not mention it to colleagues. I'll send account details once you confirm."
    assert fraud.doubted(put(store, settings, "a1", subject="Acquisition", sender="m.lyle@lylelegal.example", name="Mark Lyle", body=body))
