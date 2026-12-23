"""What is learnt from a "Not fraud" or a removed correction, in the cases found in review."""

# ruff: noqa: F811  (fixtures are imported)

from __future__ import annotations

from controller_inbox import learn
from controller_inbox.fraud import record_fraud_verdict
from test_lessons_spread import NOW, correct, mail  # noqa: F401,F811  (fixtures)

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


def test_removing_a_payment_change_lesson_takes_its_note_off_other_mail(mail, correct, store, settings):
    dana = "dana@acme.com"
    mail("t", "Some note", dana, "Hello, nothing much here.")
    row = correct("t", "payment_instruction_change")
    asked = mail("q", "Please approve PO 5", dana, "Please approve PO 5 for $4,000.00 today.")
    assert learn.HELD_BEFORE in asked.importance_reasons
    learn.forget(store, settings, row["id"])
    after = store.get_email("q")
    assert learn.HELD_BEFORE not in after.importance_reasons
    assert [item.title for item in after.actions] == [item.title for item in asked.actions]


def _taught_and_passed_over(mail, correct):
    dana = "dana@acme.com"
    mail("t", "Some note", dana, "Hello, nothing much here.")
    row = correct("t", "payment_instruction_change")
    asked = mail("q", "Please approve PO 5", dana, "Please approve PO 5 for $4,000.00 today.")
    assert learn.HELD_BEFORE in asked.importance_reasons
    return row


def test_not_fraud_on_the_taught_email_takes_its_note_off_other_mail(mail, correct, store, settings):
    _taught_and_passed_over(mail, correct)
    record_fraud_verdict(store, settings, "t", verdict="safe", scope="email")
    assert learn.HELD_BEFORE not in store.get_email("q").importance_reasons


def test_correcting_the_taught_email_again_takes_its_note_off_other_mail(mail, correct, store, settings):
    _taught_and_passed_over(mail, correct)
    correct("t", "internal_fyi")
    assert learn.HELD_BEFORE not in store.get_email("q").importance_reasons


def test_the_note_stays_while_another_lesson_teaches_the_same(mail, correct, store, settings):
    row = _taught_and_passed_over(mail, correct)
    mail("t2", "Another note", "dana@acme.com", "Hello again.")
    correct("t2", "payment_instruction_change")
    learn.forget(store, settings, row["id"])
    assert learn.HELD_BEFORE in store.get_email("q").importance_reasons


def test_the_warning_does_not_call_an_account_the_latest_when_one_you_cleared_came_after(mail, store, settings):
    _history_and_a_cleared_change(mail, store, settings)
    mail("x", "Invoice H-9", VENDOR, "Invoice attached.", files=bill("H-9", "8888000011"))
    said = str(store.fraud_check("x").dict() if hasattr(store.fraud_check("x"), "dict") else store.fraud_check("x"))
    assert "The last 3 from this sender gave" not in said and "2233" in said
