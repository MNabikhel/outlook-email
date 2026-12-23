"""Reopening the task of one part of a bill that was marked done puts that part back to pay, and only that one. A copy
is judged by when its own bill was marked done."""

from __future__ import annotations

import time
from datetime import datetime, timezone

from controller_inbox import bills, services
from test_part_payments import ORDER, TODAY, mail


def rows(store, settings):
    return [row for group in bills.board(store, settings, TODAY)["groups"] for row in group["bills"]]


def keys(store, settings):
    return sorted(row["key"] for row in rows(store, settings) if row["counted"])


def pay_both(store, settings):
    email = mail(store, settings, ORDER)
    services.mark_bill(store, settings, "one", "email#part1", "done", TODAY)
    services.mark_bill(store, settings, "one", "email#part2", "done", TODAY)
    return [task.id for task in email.actions]


def test_reopening_the_deposit_brings_back_the_deposit_alone(store, settings):
    deposit, balance = pay_both(store, settings)
    services.set_task_status(store, settings, deposit, "open", TODAY)
    assert keys(store, settings) == ["email#part1"]
    services.set_task_status(store, settings, deposit, "done", TODAY, undo=True)
    assert keys(store, settings) == [] and store.is_done("one")


def test_reopening_the_balance_brings_back_the_balance_alone(store, settings):
    _, balance = pay_both(store, settings)
    services.set_task_status(store, settings, balance, "open", TODAY)
    assert keys(store, settings) == ["email#part2"]


def test_with_one_part_done_reopening_its_task_brings_its_bill_back_and_undo_takes_it_off(store, settings):
    email = mail(store, settings, ORDER)
    deposit = email.actions[0].id
    services.mark_bill(store, settings, "one", "email#part1", "done", TODAY)
    services.set_task_status(store, settings, deposit, "open", TODAY)
    assert keys(store, settings) == ["email#part1", "email#part2"]
    services.set_task_status(store, settings, deposit, "done", TODAY, undo=True)
    assert keys(store, settings) == ["email#part2"]


TWO = "Hi Dana,\n\nPlease see our invoices: OAK-101 for £1,000.00 due 8 January and OAK-102 for £2,000.00 due 8 January.\n\nSam"


def test_a_chaser_of_a_bill_marked_done_is_not_a_copy_because_another_was_marked_later(store, settings):
    mail(store, settings, TWO, subject="Invoices OAK-101 and OAK-102")
    found = {row["invoice"]: row["key"] for row in rows(store, settings)}
    services.mark_bill(store, settings, "one", found["OAK-101"], "done", TODAY)
    time.sleep(1.1)  # the times are kept to the second
    mail(store, settings, "Hi Dana,\n\nInvoice OAK-101 for £1,000.00 is still unpaid. Please pay it.\n\nSam", subject="Reminder: invoice OAK-101", id="two", when=datetime.now(timezone.utc))
    before = [(row["invoice"], row["counted"], row["note"]) for row in rows(store, settings) if row["id"] == "two"]
    time.sleep(1.1)
    services.mark_bill(store, settings, "one", found["OAK-102"], "done", TODAY)
    assert [(row["invoice"], row["counted"], row["note"]) for row in rows(store, settings) if row["id"] == "two"] == before
