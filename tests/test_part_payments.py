"""A bill that is only words and is payable in parts is one bill, and one task, for each part, with its own sum and day."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from controller_inbox import bills, part_payments, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 14)
ORDER = (
    "Hi Dana,\n\nOrder OK-774 for Plot 3 is confirmed, total £9,000. Payment is in two parts: 50% deposit (£4,500) by this Friday "
    "so we can start manufacture, and the balance of £4,500 on 8 January before delivery.\n\nThanks\nSam"
)


def mail(store, settings, body, subject="Order OK-774 confirmed"):
    raw = RawMessage(
        id="one", subject=subject, sender_name="Oak Joinery", sender_email="accounts@oak.example", received_at=NOW, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id="<one@x>", threading={},
    )
    return process_message(raw, store, settings, now=NOW)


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
