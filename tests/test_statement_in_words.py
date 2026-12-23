"""A statement of account in words only, from someone whose invoices are on the list, is not added on top of them."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import bills, on_hold
from test_mail_kinds import drop  # noqa: F401

ACME = "Acme Supply <ar@acmesupply.example>"
OTHER = "Birch Power <billing@birchpower.example>"
TODAY = date(2026, 12, 18)
BALANCE = "Previous balance $2,500.00\nNew charges $10,500.00\nBalance due: $13,000.00."

INVOICES = [("Invoice AC-101", "Attached is invoice AC-101 for $2,500.00, due 12/22/2026."), ("Invoice AC-102", "Attached is invoice AC-102 for $8,000.00, due 12/28/2026.")]
STATEMENTS = [("Statement of account - November 2026", BALANCE), ("Your statement", "Your statement is attached. Balance due: $13,000.00.")]


def page(store, settings):
    found = bills.board(store, settings, TODAY)
    return [bill for group in found["groups"] for bill in group["bills"]], found["totals"]


@pytest.mark.parametrize("statement", STATEMENTS)
@pytest.mark.parametrize("first", [False, True])
def test_a_statement_in_words_is_shown_but_not_added_up(drop, store, settings, statement, first):  # noqa: F811
    mails = [statement, *INVOICES] if first else [*INVOICES, statement]
    ids = {subject: drop(subject, body, sender=ACME).id for subject, body in mails}
    listed, totals = page(store, settings)
    assert totals == ["$10,500.00"]
    theirs = next(bill for bill in listed if bill["id"] == ids[statement[0]])
    assert not theirs["counted"] and theirs["note"].startswith(bills.IS_STATEMENT) and theirs["discount"] is None
    on_hold.refresh(store, settings, TODAY)
    titles = [task.title for task in on_hold.titled(store, store.get_email(ids[statement[0]]).actions) if task.source == "invoice"]
    assert titles and all(title.startswith("Check statement") for title in titles), titles


def test_a_statement_that_is_the_only_paper_stays_in_the_total(drop, store, settings):  # noqa: F811
    drop(*STATEMENTS[0], sender=ACME)
    drop(*INVOICES[0], sender=OTHER)
    assert page(store, settings)[1] == ["$15,500.00"]


def test_months_of_statements_without_invoice_numbers_are_all_added_up(drop, store, settings):  # noqa: F811
    drop("Your statement is ready", "Your statement is ready. Amount due: $90.00, due 12/22/2026.", sender=OTHER)
    drop("Your statement is ready", "Your statement is ready. Amount due: $95.00, due 12/29/2026.", sender=OTHER)
    assert page(store, settings)[1] == ["$185.00"]


def test_an_invoice_in_words_that_mentions_a_statement_is_a_bill(drop, store, settings):  # noqa: F811
    drop(*INVOICES[0], sender=ACME)
    drop("Invoice AC-103", "Invoice AC-103 for $100.00, due 12/30/2026. It will be on your statement of account.", sender=ACME)
    assert page(store, settings)[1] == ["$2,600.00"]
