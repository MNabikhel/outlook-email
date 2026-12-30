"""Short ways of saying that money is owed (plain_bills.py), and what looks like one and is none."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import plain_bills, who_owes
from test_plain_bills import drop, eml, rows

SENT = date(2026, 10, 12)


def owed(body, subject="Hi"):
    bill = plain_bills.in_mail(subject, body, colleague=False, as_of=SENT)
    return bill.amount if bill else None


@pytest.mark.parametrize("body, amount", [
    ("Gutters cleaned Tuesday - $225. Venmo @gutterguys or drop a check in the mail.", 225),
    ("Snow plowed both lots last night - $350. Zelle to 555-0142.", 350),
    ("Replaced the two ballasts (hall and office) - $180. Please mail a check.", 180),
    ("Pumped the tank at Bay R 2 $425. Please pay.", 425),
    ("Rekeyed Unit R 12 $425. Please pay.", 425),
    ("Snow push, Lot R 1 250.00\nPlease mail a check.", 250),
    ("Cleared the drain behind RM 101 $425. Please pay.", 425),
])
def test_a_dash_before_the_sum_is_not_a_minus(body, amount):
    assert owed(body) == amount


@pytest.mark.parametrize("body", [
    "Adjustment - $45.00. Please send the signed form back.",
    "Payment received, thank you - $500.00. Check or cash is fine next time.",
    "- $225 was taken off. Check or cash is fine.",
])
def test_a_minus_is_still_no_bill(body):
    assert owed(body) is None


@pytest.mark.parametrize("body, amount", [
    ("Policy CP-44812 will be cancelled on October 24 unless we receive $2,040.00.", 2040),
    ("Your service will be suspended on October 18 unless payment of $245.10 is received.", 245.10),
    ("We will file a lien on October 31 unless we are paid the $7,400.00 owed for the September work.", 7400),
    ("Your coverage ends October 30 unless we receive your payment of $118.00.", 118),
])
def test_what_happens_unless_it_is_paid_is_a_bill(body, amount):
    assert owed(body) == amount


@pytest.mark.parametrize("body", [
    "Your plan renews at $99.00 unless we receive your cancellation by October 20.",
    "The $300.00 booking is released unless we receive your signed form.",
    "Your card on file will be charged $45.00 unless we receive payment another way.",
])
def test_unless_something_else_arrives_is_no_bill(body):
    assert owed(body) is None


@pytest.mark.parametrize("body, day", [
    ("Policy CP-44812 will be cancelled on October 24 unless we receive $2,040.00.", "2026-10-24"),
    ("Your service will be suspended on October 18 unless payment of $245.10 is received.", "2026-10-18"),
    ("Unless we receive payment of $500.00 by Oct 30, service stops.", "2026-10-30"),
    ("Payment is due November 1. Service stops on November 10 unless we receive $40.00.", "2026-11-01"),
])
def test_the_day_it_stops_is_the_day_to_pay(body, day):
    assert plain_bills.day_to_pay(body, as_of=SENT) == day


@pytest.mark.parametrize("body", [
    "We've sent payment of $5,000.00 for your invoice 2001 by ACH.",
    "Payment for your invoice 2005 in the amount of $640.00 has been sent.",
    "I have just released a check for $780.00 on your invoice 118.",
])
def test_a_customer_saying_they_paid_you_brings_no_bill(store, settings, body):
    mail = eml("Payment for your invoice", body, sender="Acme AP <ap@acmecorp.example>")
    drop(store, settings, mail)
    assert rows(store, settings) == []


@pytest.mark.parametrize("body", [
    "We have not received payment for your invoice 2001 ($5,000.00). Please send it today.",
    "Invoice 2001 for $5,000.00 is attached. We sent it last week; please pay by Friday.",
    "We sent you invoice 2001 for $5,000.00. Payment is due October 30.",
    "We sent a statement for your invoice 2001, $5,000.00, past due. Please remit.",
    "We have made the ACH for your invoice 2001 automatic. $5,000.00 is due and will be debited on October 30.",
])
def test_a_vendor_asking_to_be_paid_is_still_a_bill(store, settings, body):
    drop(store, settings, eml("Invoice 2001", body, sender="Lou Varga <lou@vargatrades.example>"))
    assert [bill["amount"] for bill in rows(store, settings)] == [5000]


@pytest.mark.parametrize("body, amount", [
    ("Your total comes to $5,310.00. Half was paid as deposit, so $2,655.00 is left. Please pay within 10 days.", 2655),
    ("Total $800, less $300 deposit, leaves $500. Please send it when you can.", 500),
    ("November rent is $2,000.00. Due the 1st.", 2000),
    ("Your share of the shortfall is $2,314.77, payable with December rent on December 1.", 2314.77),
    ("Your share of the true-up is $412.50. Please include it with your November 1 payment.", 412.50),
    ("The delivery is COD. Please have a check for $610.00 ready Thursday.", 610),
])
def test_more_ways_of_asking_for_the_money(body, amount):
    assert owed(body) == amount


@pytest.mark.parametrize("body", [
    "The $800 job was paid as agreed. Please send it when you can: the signed form.",
    "We will have your check for $610.00 ready Thursday.",
    "We will include it with your November payment: $412.50 back to you.",
    "Due the first week of May: our baby. Registry items from $25.",
])
def test_more_ways_of_saying_it_that_ask_for_nothing(body):
    assert owed(body) is None


def passed_on(note):
    body = f"{note}\n\n---------- Forwarded message ---------\nFrom: Hill Fencing <office@hillfencing.example>\nSubject: Invoice 5510\n\nInvoice 5510: $900.00 due October 24."
    return eml("FW: Invoice 5510", body, sender="Tom Reed <tom@quarrybend.example>")


@pytest.mark.parametrize("note", [
    "Already paid this yesterday, just FYI.", "Already paid.", "Paid this one yesterday.", "Paid - for your records.",
    "Sent the check for this yesterday.", "I took care of this one already, paid by card.\nTom",
])
def test_a_colleague_passing_on_what_they_paid_brings_no_bill(store, settings, note):
    drop(store, settings, passed_on(note))
    assert rows(store, settings) == []


@pytest.mark.parametrize("note", [
    "Please pay this.", "Has this been paid?", "Already paid the deposit, please pay the rest.", "Already paid half.",
    "Already paid the last one. This is September's.", "Paid this one yesterday?", "Sent the check for this yesterday, it bounced.",
    "Already paid this one. Can you pay the other?",
])
def test_a_colleague_saying_anything_more_keeps_the_bill(store, settings, note):
    drop(store, settings, passed_on(note))
    assert [bill["amount"] for bill in rows(store, settings)] == [900]


@pytest.mark.parametrize("body, amount", [
    ("Pat,\n\nMonthly bookkeeping and payroll returns $600.00. Payment due October 1.\n\nLou", 600),
    ("Hi Pat,\n\n2025 return preparation fee: $450.00. Payment is due September 30.\n\nLou", 450),
    ("Gutters cleaned and downspouts adjusted, $225. Venmo or drop a check.", 225),
    ("Pallet returns handled, $75. Please remit.", 75),
    ("Claim adjusting services $1,200. Please remit within 30 days.", 1200),
    ("Your adjusted balance due is $500.00. Please pay by October 30.", 500),
    ("We applied the new primer to the deck, $340. Please mail a check.", 340),
])
def test_everyday_trade_words_before_a_sum_take_nothing_off(store, settings, body, amount):
    assert owed(body) == amount
    drop(store, settings, eml("Hi", body))
    assert [bill["amount"] for bill in rows(store, settings)] == [amount]


@pytest.mark.parametrize("note", [
    "Paid by card. Declined.", "Paid. Bounced.", "Sent the check for this yesterday. Stopped.", "Already paid. Void.", "Paid. Short.",
    "Already paid. Not.", "Paid. Reimburse.", "Already paid. Duplicate.", "Paid.\nThanks\nTom\nOne thing\nAnd another\nAnd one more\nIt bounced.",
])
def test_a_note_saying_more_in_one_word_keeps_the_bill(store, settings, note):
    drop(store, settings, passed_on(note))
    assert [bill["amount"] for bill in rows(store, settings)] == [900]


@pytest.mark.parametrize("note", [
    "Already paid.\n\nThanks,\nTom", "Paid this one yesterday. Thanks Tom", "Paid.\n\n- Tom Reed", "Paid. Just FYI.\n\nBest regards,\nTom",
])
def test_the_writers_own_name_under_it_says_nothing_more(store, settings, note):
    drop(store, settings, passed_on(note))
    assert rows(store, settings) == []


@pytest.mark.parametrize("body", [
    "Pat,\n\nWe've sent payment for your invoice from the county, $212.00, on your behalf. Please reimburse us by September 30.\n\nLou",
    "We made a payment of $212.00 for your invoice from the county. Please pay us back by October 20.",
])
def test_paying_your_bill_for_you_and_asking_it_back_is_a_bill(store, settings, body):
    drop(store, settings, eml("County fee", body))
    assert [bill["amount"] for bill in rows(store, settings)] == [212]


@pytest.mark.parametrize("body", [
    "We raised $500! Venmo @pta to join.",
    "Everyone chipped in - $20. Venmo me at 555-0142.",
    "Your check for $900 will be mailed on Friday unless we receive payment instructions to use ACH.",
    "Please have a check ready: we will be handing you $300 cash for the sale.",
    "Unless we receive $300.00 in signed change orders by Friday, we will stop.",
])
def test_news_that_names_a_sum_is_no_bill(body):
    assert owed(body) is None


@pytest.mark.parametrize("body, amount", [
    ("Mowed the back lot - $60. Venmo me at 555-0142.", 60),
    ("Service stops October 30 unless we receive $300.00 in certified funds.", 300),
    ("Delivery is Thursday. Please have a check ready at delivery, $610.00 total.", 610),
])
def test_asking_close_to_the_news_is_still_a_bill(body, amount):
    assert owed(body) == amount


@pytest.mark.parametrize("label", ["Adjustment", "Allowance", "Write-off", "Less"])
def test_a_deduction_named_right_on_its_sum_is_not_added(label):
    assert owed(f"Lawn mowed $500. {label} - $50. Please pay.") == 500


def test_returns_and_a_dash_name_the_work():
    assert owed("Monthly returns - $200. Please remit.") == 200


@pytest.mark.parametrize("body, amount", [
    ("Lawn mowed $500. Coupon - $50. Please pay.", 500),
    ("Lawn mowed $500. Adjustments - $50. Please pay.", 500),
    ("Lawn mowed $500. Early bird - $50. Please pay.", 500),
    ("Install $1,200.\nRetainage - $120.\nPlease remit.", 1200),
    ("Total hours $640. Holdback - $64. Please pay.", 640),
    ("Painting $900 less retainer - $400. Please pay.", 900),
    ("Painting done, $900. Materials you supplied - $150. Please pay.", 900),
    ("Window washing $140. Last visit's overcharge - $20. Please pay.", 140),
    ("Cleanup $800. Neighbor's share - $400. Please mail a check.", 800),
])
def test_a_dash_after_an_earlier_sum_takes_it_off(store, settings, body, amount):
    drop(store, settings, eml("Hi", body))
    assert [bill["amount"] for bill in rows(store, settings)] == [amount]


@pytest.mark.parametrize("body, amount, due", [
    ("We've wired $2,000.00 to your account as an advance. Please repay it by October 30.", 2000, "2026-10-30"),
    ("We have made payment for your invoice 77 ($400.00) to the county for you. Please settle with us by October 30.", 400, "2026-10-30"),
    ("We have sent payment for your invoice 77 to the county, $400. Kindly refund us by October 30.", 400, "2026-10-30"),
    ("We made a payment on your invoice 9 to the permit office. Total you owe us: $212, due October 30.", 212, "2026-10-30"),
])
def test_being_asked_to_repay_is_a_bill(store, settings, body, amount, due):
    drop(store, settings, eml("Advance", body))
    assert [(bill["amount"], bill["due"]) for bill in rows(store, settings)] == [(amount, due)]


@pytest.mark.parametrize("body", [
    "Mowed the lot, $400. Please pay. We will be back on October 25 unless we get rain.",
    "$900, please mail a check. We start the gate on October 22 unless we get bad weather.",
    "Your premium of $200.00 is due. Your plan renews on October 30 unless we receive your cancellation.",
    "Please pay $75 for the permit. The crew arrives on October 26 unless we get a call from you.",
    "Please remit $320. Our office closes on October 26 unless we receive word from the county.",
    "Please remit $320. We cannot start on October 26 unless we receive the check from the county.",
])
def test_unless_something_else_happens_is_no_day_to_pay(body):
    assert plain_bills.day_to_pay(body, as_of=SENT) is None


@pytest.mark.parametrize("body", [
    "We installed 40 panels last year and saved clients $2,000.\n\nVenmo @solarco",
    "We painted the lobby in 2019 for $4,000. My new number for Venmo @lou.",
    "You saved $30 this month!\nVenmo: @deals",
    "Thanks everyone, we collected $500. Venmo @pta.",
    "Unless we receive the $2,000 grant, we will not hire this year.",
    "Unless we receive the check from the insurer for $4,000, we can't start your roof.",
    "Please send it when you can: the signed W-9. Fee was $50 last year.",
    "I still need the W-9 for the $500 job. Please send it when you can.",
])
def test_a_handle_a_grant_or_a_form_asks_for_no_money(body):
    assert owed(body) is None


@pytest.mark.parametrize("body, amount", [
    ("Gutters cleaned, $225, Venmo @gutterguys", 225),
    ("Snow plowed both lots last night - $350. Zelle to 555-0142.", 350),
    ("Leaves cleared, $90. Please use Venmo @raker.", 90),
    ("Sprinklers fixed, $140 left. Please send it when you can.", 140),
])
def test_a_handle_beside_the_sum_or_an_ask_still_asks(body, amount):
    assert owed(body) == amount


@pytest.mark.parametrize("body", [
    "We have scheduled the ACH for your invoice 2001. $5,000.00 will be drafted on October 30.",
    "We've made the payment for your invoice 2001 automatic: $640.00 will be debited on October 30.",
])
def test_a_vendor_drawing_its_own_payment_owes_you_nothing(body):
    assert not who_owes.owed_to_you("Invoice 2001", body)


@pytest.mark.parametrize("body, amount", [
    ("We wired payment for your invoice 12. Here's ours: Invoice 90, $5,400.00, due 10/15.", 5400),
    ("We mailed a check for your invoice 12 on Friday.\n\nInvoice 90\nHauling, September: $5,400.00\nDue October 15", 5400),
    ("I sent the check for your invoice 12 yesterday. The hauling we did for you comes to $275.00, due October 5.", 275),
    ("I mailed payment for your invoice 12. My fee for the training is $330.00; a check by October 9 works.", 330),
    ("Thank you. We sent payment for your invoice 7. Attached is our invoice 55 for $900.00 due October 9.", 900),
])
def test_a_bill_beside_news_of_a_payment_is_still_a_bill(store, settings, body, amount):
    drop(store, settings, eml("Our invoice", body))
    assert [bill["amount"] for bill in rows(store, settings)] == [amount]


@pytest.mark.parametrize("body", [
    "This week: Latte - $4. Pay at the counter.",
    "Your loyalty coupon - $10. Please send it to a friend!",
    "Lunch is on us - $12 value. Please send it to a friend.",
    "The $35 key fee was waived. Please include this with your rent records.",
    "The pool party is Saturday. Please include it with your rent reminder calendar. It costs $5 at the door.",
])
def test_an_offer_or_a_notice_is_no_bill(body):
    assert owed(body) is None
