"""A bill that is only words and is payable in parts is one bill, and one task, for each part, with its own sum and day."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, part_payments, services, vendor_page
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 14)
ORDER = (
    "Hi Dana,\n\nOrder OK-774 for Plot 3 is confirmed, total £9,000. Payment is in two parts: 50% deposit (£4,500) by this Friday "
    "so we can start manufacture, and the balance of £4,500 on 8 January before delivery.\n\nThanks\nSam"
)


def mail(store, settings, body, subject="Order OK-774 confirmed", id="one", when=NOW):
    raw = RawMessage(
        id=id, subject=subject, sender_name="Oak Joinery", sender_email="accounts@oak.example", received_at=when, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{id}@x>", threading={},
    )
    return process_message(raw, store, settings, now=when)


def test_each_part_is_a_task_and_a_bill_with_its_own_sum_and_day(store, settings):
    email = mail(store, settings, ORDER)
    assert [(task.title, task.due_date) for task in email.actions] == [
        ("Code and enter the deposit from Oak Joinery: Order OK-774 confirmed (£4,500.00)", "2026-12-18"),
        ("Code and enter the balance from Oak Joinery: Order OK-774 confirmed (£4,500.00)", "2027-01-08"),
    ]
    page = bills.board(store, settings, TODAY)
    rows = [row for group in page["groups"] for row in group["bills"]]
    assert sorted((row["amount"], row["due"], row["counted"]) for row in rows) == [(4500.0, "2026-12-18", True), (4500.0, "2027-01-08", True)]


def test_one_part_marked_done_leaves_the_other_to_pay(store, settings):
    mail(store, settings, ORDER)
    services.mark_bill(store, settings, "one", "email#part1", "done", TODAY)
    rows = [row for group in bills.board(store, settings, TODAY)["groups"] for row in group["bills"]]
    assert [(row["key"], row["amount"], row["counted"]) for row in rows] == [("email#part2", 4500.0, True)]
    assert not store.is_done("one")


@pytest.mark.parametrize("said, parts", [
    (ORDER, [("deposit", 4500.0, "2026-12-18"), ("balance", 4500.0, "2027-01-08")]),
    ("Your order is confirmed at £2,000. 50% is due now (by 18 December) and 50% on delivery.",
     [("first payment", 1000.0, "2026-12-18"), ("second payment", 1000.0, "")]),
    ("Please pay in two instalments:\n- First instalment £600 due 21 December\n- Second instalment £400 due 29 January",
     [("first instalment", 600.0, "2026-12-21"), ("second instalment", 400.0, "2027-01-29")]),
    ("A deposit of £300 is due by 16 December, with the remaining £700 payable on completion.",
     [("deposit", 300.0, "2026-12-16"), ("balance", 700.0, "")]),
])
def test_the_parts_are_read(said, parts):
    assert part_payments.read(said, TODAY) == parts


@pytest.mark.parametrize("said", [
    "Thank you, we have received your deposit of £4,500. The balance of £4,500 is due 8 January.",
    "Receipt: deposit £300 paid on 10 December. Balance £700 due on completion.",
    "Your instalment plan: first instalment £600 paid 1 December, second instalment £400 due 29 January.",
    "The balance on your account is £4,500. A deposit of £100 is due 18 December.",
    "Statement: deposit £300 due 16 December, balance £700 due 8 January.",
    "Our quote is £9,000: 50% deposit (£4,500) on acceptance and the balance of £4,500 before delivery.",
    "Order confirmed, total £9,000: deposit £4,500 by Friday and the balance of £4,000 on 8 January.",
    "Order confirmed: a 50% deposit by Friday and the balance before delivery.",
    "Order confirmed, total £9,000. Deposit £4,500 by Friday, balance £4,500 on 8 January. Carriage is £80 extra.",
    "Please pay the deposit of £4,500 by Friday.",
    "Instalment plan: the first instalment of £600 was taken on 1 December and the second instalment of £400 will be taken on 29 January.",
    "Deposit of £300 now settled; balance £700 due 8 January.",
    "You can pay a deposit of £300 now and the £700 balance later, or £950 in full.",
])
def test_look_alikes_are_left_as_they_are(said):
    assert part_payments.read(said, TODAY) == []


def rows(store, settings):
    return [row for group in bills.board(store, settings, TODAY)["groups"] for row in group["bills"]]


def owed(store, settings):
    return bills.board(store, settings, TODAY)["totals"]


NUMBERED = "Invoice INV-100 for £9,000: deposit of £4,500 by 18 December and the balance of £4,500 before delivery."
BOTH_DAYS = "Please pay the deposit of £4,500 by 18 December and the balance of £4,500 by 8 January."


@pytest.mark.parametrize("said", [NUMBERED, NUMBERED.replace("£4,500 by", "£2,700 by").replace("£4,500 before", "£6,300 before")])
def test_two_parts_with_one_invoice_number_are_both_owed(store, settings, said):
    mail(store, settings, said, subject="Invoice INV-100")
    assert [(row["counted"], row["note"]) for row in rows(store, settings)] == [(True, ""), (True, "")]
    assert owed(store, settings) == ["£9,000.00"]


@pytest.mark.parametrize("said", [NUMBERED, "Invoice to follow: deposit of £4,500 due now and the balance of £4,500 on completion."])
def test_done_on_one_part_and_undone(store, settings, said):
    mail(store, settings, said, subject="Invoice for works")
    services.mark_bill(store, settings, "one", "email#part1", "done", TODAY)
    assert [(row["key"], row["counted"]) for row in rows(store, settings)] == [("email#part2", True)]
    assert owed(store, settings) == ["£4,500.00"]
    services.mark_bill(store, settings, "one", "email#part2", "done", TODAY)
    assert store.is_done("one") and not rows(store, settings)
    services.mark_bill(store, settings, "one", "email#part2", "", TODAY)
    assert [(row["key"], row["counted"]) for row in rows(store, settings)] == [("email#part2", True)]


@pytest.mark.parametrize("said", [NUMBERED, BOTH_DAYS])
def test_the_same_bill_sent_again_counts_each_part_once(store, settings, said):
    mail(store, settings, said, subject="Invoice for works")
    mail(store, settings, said, subject="Invoice for works", id="two", when=NOW + timedelta(days=1))
    assert owed(store, settings) == ["£9,000.00"]
    services.mark_bill(store, settings, "one", "email#part1", "done", TODAY)
    assert owed(store, settings) == ["£4,500.00"]
    text = bills.as_csv(bills.board(store, settings, TODAY))
    assert sum(row["in_total"] == "yes" for row in csv.DictReader(io.StringIO(text))) == 1
    (key,) = {row["vendor_key"] for row in rows(store, settings)}
    assert vendor_page.page(store, settings, key, TODAY)["owed"]["line"].startswith("£4,500.00 to pay in 1 bill")


def test_a_sentence_that_only_asks_for_the_parts_is_no_task_of_its_own(store, settings):
    email = mail(store, settings, BOTH_DAYS)
    assert [task.bill for task in email.actions] == ["email#part1", "email#part2"]


@pytest.mark.parametrize("said", [
    # A third sum that happens to be what the first two come to: it was taken for their total and dropped.
    "First instalment £100 due 18 December. Second instalment £100 due 18 January. Third instalment £200 due 18 February.",
    "Deposit £100 due 18 December, and the balance of £100 on completion. Then £200 retention due 18 June.",
    "Deposit £100 due 18 December and the balance of £100 on completion. A further £200 is payable on 18 June.",
    "Deposit £100 due 18 December and the balance of £100 on completion. Then £200 on 18 June for the extras.",
    "Please pay the deposit of £4,500 by 18 December and the balance of €4,500 by 8 January.",
    "Order total $9,000. Please pay the deposit of $4,500 by 18 December and the balance of £4,500 by 8 January.",
])
def test_more_than_two_parts_or_two_currencies_are_not_split(said):
    assert part_payments.read(said, TODAY) == []


@pytest.mark.parametrize("said", [
    "You paid the deposit, the balance of £4,500 is due Friday.",
    "You've paid the deposit; the balance of £4,500 is due Friday.",
    "The deposit is paid, the balance of £4,500 is due Friday.",
])
def test_the_balance_after_a_paid_deposit_is_listed_once(store, settings, said):
    mail(store, settings, said)
    assert [(row["amount"], row["due"], row["counted"]) for row in rows(store, settings)] == [(4500.0, "2026-12-18", True)]


def test_words_in_passing_do_not_stop_a_split():
    said = "Further to our call on 2 December with a third party, your £9,000 order is confirmed. Deposit £4,500 by 18 December and the balance of £4,500 on 8 January."
    assert [sum_ for _name, sum_, _day in part_payments.read(said, TODAY)] == [4500.0, 4500.0]


@pytest.mark.parametrize("said, amounts", [
    ("Please pay £1,000 now and £1,000 on completion.", [1000.0, 1000.0]),
    ("Please pay £500 now and £1,500 on completion.", [500.0, 1500.0]),
    ("Please pay £300 deposit by 18 December and £700 on completion.", [300.0, 700.0]),
])
def test_two_parts_named_only_by_when_are_both_owed(store, settings, said, amounts):
    mail(store, settings, said, subject="Works at Plot 3")
    assert [row["amount"] for row in rows(store, settings)] == amounts


@pytest.mark.parametrize("said, whole, note", [
    ("Please pay £1,000 now and £1,000 on completion. Total £3,000.", 3000.0, "parts that aren't clear"),
    ("Order total £9,000. Please pay the deposit of £4,500 by 18 December and the balance of £4,000 by 8 January.", 9000.0, "parts that aren't clear"),
    ("Order total £9,000. Please pay the deposit of £4,500 by 18 December and the balance of £4,500 by 8 January. Carriage of £80 is also due.", 9000.0, "parts that aren't clear"),
    ("First instalment £100 due 18 December. Second instalment £100 due 18 January. Third instalment £200 due 18 February.", 400.0, "3 parts, more after the first day"),
    ("Payment is in three instalments: £3,000 by 18 December, £3,000 by 18 January and £3,000 by 18 February.", 9000.0, "3 parts, more after the first day"),
    ("Please pay the first instalment of £100 by 18 December, the second instalment of £100 by 18 January and the third instalment of £200 by 18 February.", 400.0, "3 parts"),
])
def test_parts_that_cant_be_told_apart_are_one_bill_for_the_whole_that_says_so(store, settings, said, whole, note):
    email = mail(store, settings, said, subject="Works at Plot 3")
    (row,) = rows(store, settings)
    assert (row["amount"], row["currency"], row["counted"]) == (whole, "GBP", True)
    assert note in row["note"]
    (task,) = email.actions
    assert f"- in parts, check (£{whole:,.2f})" in task.title and note in task.detail
    if "18 December" in said:
        assert row["due"] == task.due_date == "2026-12-18"


@pytest.mark.parametrize("said", [
    "Invoice for the second of three instalments: £900 now due. Contract total £9,000.",
    "The second instalment of £900 is due Friday. Total £9,000 payable in three instalments.",
    "Total £9,000, payable in three stages. Amount due: £900.",
    "Please pay £900 now, before installation. Our call-out fee is now £80.",
    "The kit comes in a box of 3 parts. Please pay £200.",
    "Total £900. Less deposit £300. Balance due £600 by 18 December.",
    "Our quote is £9,000. Payment is in three instalments of £3,000 if you go ahead.",
    "Receipt: three payments of £100 paid. Nothing is due.",
])
def test_words_that_ask_for_no_whole_sum_get_none(said):
    assert part_payments.whole(said, TODAY) is None


def test_a_paid_deposit_is_not_asked_for_again():
    assert part_payments.read("Your deposit of £300 has cleared. The balance of £600 is now due.", TODAY) == []
    assert part_payments.read("Total £900. Less deposit £300. Balance due £600.", TODAY) == []


def test_the_first_of_three_payments_alone_is_not_called_the_whole(store, settings):
    mail(store, settings, "The season is $2,700 in three payments. The first payment of $900 is due 18 December.", subject="Snow plan")
    (row,) = rows(store, settings)
    assert (row["amount"], row["due"]) == (900.0, "2026-12-18") and "there is more than is shown here" in row["note"]


def test_goods_being_collected_are_not_money_collected():
    said = "Your order comes to £1,200. 50% deposit (£600) due by 18 December, and the balance of £600 on 8 January before the units are collected."
    assert [(sum_, due) for _name, sum_, due in part_payments.read(said, TODAY)] == [(600.0, "2026-12-18"), (600.0, "2027-01-08")]
    for taken in ("We have collected your deposit of £600; the balance of £600 is due on 8 January.",
                  "A deposit of £600 and a balance of £600 will be collected by direct debit."):
        assert part_payments.read(taken, TODAY) == [], taken


def test_the_part_due_now_is_not_put_off_to_the_day_of_the_balance(store, settings):
    said = "Please pay in two instalments. A $4,500.00 payment is due now, balance $4,500.00 on January 29."
    assert part_payments.read(said, TODAY) == [("first payment", 4500.0, ""), ("balance", 4500.0, "2027-01-29")]
    email = mail(store, settings, said)
    assert sorted(task.due_date or "" for task in email.actions) == ["", "2027-01-29"], [(task.title, task.due_date) for task in email.actions]


def test_a_part_due_now_is_the_first_day_of_a_bill_kept_whole():
    said = "Payable in two instalments of $4,500.00. The first is due now, the next on January 29."
    assert part_payments.whole(said, TODAY)[1] == TODAY.isoformat()


@pytest.mark.parametrize("said", [
    "Payable in two instalments of $4,500.00 on January 8 and January 29. Nothing is due now.",
    "Payable in two instalments of $4,500.00 on January 8 and January 29. No payment is due now.",
    "Pay in two instalments of $600 on January 8 and January 29. Payments are now due by check only.",
    "Pay in two instalments of $600 on January 8 and January 29. You can pay online now.",
])
def test_words_that_ask_for_no_part_today_leave_the_first_day_alone(said):
    assert part_payments.whole(said, TODAY)[1] == "2027-01-08"


def test_a_part_due_immediately_is_the_first_day_too():
    said = "Payable in two instalments of $4,500.00. The first is due immediately, the next on January 29."
    assert part_payments.whole(said, TODAY)[1] == TODAY.isoformat()


@pytest.mark.parametrize("said", [
    "Your $500 deposit is in, balance of $1,500 due February 5.",
    "We got your first payment of $900, balance $900 to follow on 1 March.",
    "Please pay the first instalment of $900, balance forward $300.",
])
def test_a_part_that_came_in_is_not_asked_for_again_beside_the_balance(said):
    assert part_payments.read(said, TODAY) == []
