"""Bills that must stay listed, and what a bill has to say for itself (made-up data)."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import bills, who_owes
from controller_inbox.extract import extract_fields
from test_bills import _listed, _note, _original

TODAY = date(2026, 12, 23)


@pytest.mark.parametrize(
    "body",
    [
        "HP-100 should be paid. I will confirm it is paid on Friday.",
        "I will confirm HP-100 is paid.",
        "I'll check that HP-100 has been paid.",
        "HP-100 is paid on Friday.",
        "FYI invoice HP-100 is paid Friday.",
        "HP-100 gets paid Friday.",
        "Once it's paid I will tell Ann. HP-100",
        "HP-100 will be paid tomorrow.",
        "HP-100 should have been paid.",
        "Please make sure HP-100 is paid.",
    ],
)
def test_a_colleagues_word_that_it_is_to_be_paid_keeps_the_bill(store, settings, body):
    settings.mailbox = "dana@ourco.example"
    _note(store, settings, body)
    _original(store, settings)
    assert not bills._says_paid(store, store.get_emails(["note"])["note"], ("ourco.example",))
    assert not who_owes.settled("RE: Invoice HP-100", body)


@pytest.mark.parametrize(
    "body",
    [
        "HP-100 was paid on Friday.",
        "Invoice HP-100 has been paid, I will send the remittance.",
        "I can confirm HP-100 is paid.",
        "HP-100 is paid.",
        "I checked and HP-100 has been paid.",
    ],
)
def test_a_colleagues_word_that_it_is_paid_still_counts(store, settings, body):
    settings.mailbox = "dana@ourco.example"
    _note(store, settings, body)
    _original(store, settings)
    assert bills._says_paid(store, store.get_emails(["note"])["note"], ("ourco.example",))
