"""Short ways of saying that money is owed (plain_bills.py), and what looks like one and is none."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import plain_bills
from test_plain_bills import drop, eml, rows

SENT = date(2026, 10, 12)


def owed(body, subject="Hi"):
    bill = plain_bills.in_mail(subject, body, colleague=False, as_of=SENT)
    return bill.amount if bill else None


@pytest.mark.parametrize("body, amount", [
    ("Gutters cleaned Tuesday - $225. Venmo @gutterguys or drop a check in the mail.", 225),
    ("Snow plowed both lots last night - $350. Zelle to 555-0142.", 350),
    ("Replaced the two ballasts (hall and office) - $180. Please mail a check.", 180),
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
    "We sent $1,200.00 to your account for invoice 3300 today.",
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
