"""What is learnt from a "Not fraud" or a removed correction, in the cases found in review."""

# ruff: noqa: F811  (fixtures are imported)

from __future__ import annotations

from controller_inbox.fraud import record_fraud_verdict
from test_lessons_spread import NOW, mail  # noqa: F401,F811  (fixtures)

VENDOR = "billing@harbor.com"


def bill(number: str, account: str) -> list[tuple[str, bytes]]:
    text = f"INVOICE\nHarbor Plumbing LLC\nInvoice Number: {number}\nDue Date: 12/30/2026\nTotal Due: $4,400.00\nPlease remit to: Routing 021000021 Account {account}\n"
    return [(f"{number}.txt", text.encode())]


def _checked(store, email) -> list[str]:
    return [signal["key"] for signal in store.fraud_check(email.id)["signals"]]


def _history_and_a_cleared_change(mail, store, settings):
    for n in range(3):
        mail(f"h{n}", f"Invoice H-{n}", VENDOR, "Invoice attached.", files=bill(f"H-{n}", "1111222233"))
    mail("a", "Updated bank details", VENDOR, "Our bank details have changed. Please use account 9988776612 routing 021000021 from now on.")
    record_fraud_verdict(store, settings, "a", verdict="safe", scope="email", now=NOW)


def test_not_fraud_on_one_change_does_not_let_a_third_account_through(mail, store, settings):
    _history_and_a_cleared_change(mail, store, settings)
    other = mail("x", "Invoice H-9", VENDOR, "Invoice attached.", files=bill("H-9", "8888000011"))
    assert "account_changed" in _checked(store, other) and "payment_caution" in other.flags


def test_an_account_you_cleared_and_the_usual_one_stay_quiet(mail, store, settings):
    _history_and_a_cleared_change(mail, store, settings)
    for n, account in enumerate(["9988776612", "1111222233"]):
        email = mail(f"q{n}", f"Invoice Q-{n}", VENDOR, "Invoice attached.", files=bill(f"Q-{n}", account))
        assert "account_changed" not in _checked(store, email) and "payment_caution" not in email.flags
