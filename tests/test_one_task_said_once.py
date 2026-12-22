"""One request is one task, and a remittance's task names each invoice it pays."""

from __future__ import annotations

import pytest
from test_caution_everywhere import _open, put

from controller_inbox import fraud

REVIEW = "Review and approve expense report"


def _expenses(store, settings, body, subject="November expenses"):
    fraud.set_domain_trust(store, settings, "ridgelinebuild.example")
    return put(store, settings, "e1", subject=subject, sender="tom.alvarez@ridgelinebuild.example", name="Tom Alvarez", body=body)


@pytest.mark.parametrize("subject", ["November expenses", "Expense report"])
@pytest.mark.parametrize("body", [
    "Could you please approve my expense report for November, $412?",
    "Please approve my November expense report.",
    "Hi Dana,\n\nPlease approve Kim's expense report.\n\nTom",
    "Here is my expense report. Please approve it when you can.",
    "My expense report is ready. Can you sign off on my expense report for October and November?",
])
def test_an_expense_report_to_approve_is_one_task(store, settings, subject, body):
    email = _expenses(store, settings, body, subject)
    assert len(_open(email)) == 1, _open(email)


def test_the_same_ask_in_the_subject_is_the_same_task(store, settings):
    assert _open(_expenses(store, settings, "Could you please approve my expense report for November, $412?", "Please approve my expense report")) == [REVIEW]
    assert "$412" in store.get_email("e1").actions[0].detail


def test_approve_it_by_friday_is_its_day(store, settings):
    email = _expenses(store, settings, "My expense report is in the shared folder. Please approve it by September 25, 2026.", "Expense report")
    assert _open(email) == [REVIEW] and email.actions[0].due_date == "2026-09-25", email.actions


def test_the_day_it_is_asked_for_stays_with_it(store, settings):
    email = _expenses(store, settings, "Please approve my November expense report by September 25, 2026.")
    assert _open(email) == [REVIEW] and email.actions[0].due_date == "2026-09-25", email.actions


@pytest.mark.parametrize("body, more", [
    ("Could you approve my expense report for November and send me the coding for the hotel?", "send me the coding"),
    ("Please approve my expense report, send the receipts to Kim.", "Kim"),
    ("Here is my expense report. Please approve it and send me the card form.", "card form"),
    ("Please approve my expense report. Please also send me the new card form.", "card form"),
    ("Please approve Kim's expense report. Please approve Lee's expense report too.", "Lee"),
])
def test_what_else_is_asked_keeps_its_task(store, settings, body, more):
    tasks = _open(_expenses(store, settings, body))
    assert len(tasks) == 2 and more.lower() in tasks[1].lower(), tasks


def _remitted(store, settings, count):
    lines = "\n".join(f"Invoice INV-70{n:02d} $100.00" for n in range(1, count + 1))
    email = put(store, settings, "r1", subject="Remittance advice", sender="ap@client.example", name="Client AP", body=f"Remittance advice\nPayment date: 12/18/2026\n{lines}")
    return next(task.title for task in email.actions if task.source == "cash_app")


@pytest.mark.parametrize("count, said", [
    (1, "INV-7001"), (2, "INV-7001 and INV-7002"), (3, "INV-7001, INV-7002 and INV-7003"), (6, "INV-7001, INV-7002, INV-7003 and 3 more"),
])
def test_a_remittance_names_its_invoices(store, settings, count, said):
    assert _remitted(store, settings, count) == f"Apply cash from remittance {said}"
