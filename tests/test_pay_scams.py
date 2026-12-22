"""Common scams that change no bank details get the "Check before paying" caution, and a phone call for a task; ordinary
mail that names the same things does not."""

import time

import pytest
from test_caution_everywhere import _open, _signals, put

from controller_inbox import assistant, fraud, pay_scams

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
