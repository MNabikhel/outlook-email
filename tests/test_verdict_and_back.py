"""An email you call fraud, and then not, is as it was before."""

from __future__ import annotations

from controller_inbox import bills, fraud
from controller_inbox.models import ActionStatus
from test_payment_questions import HARBOR, TODAY, drop, invoice  # noqa: F401


def there_and_back(store, settings, email_id):
    for verdict in ("fraud", "safe"):
        fraud.record_fraud_verdict(store, settings, email_id, verdict=verdict, scope="email")
    return store.get_email(email_id)


def tasks(email) -> list[tuple[str, str]]:
    return [(task.title, task.status.value) for task in email.actions]


def test_a_bill_marked_done_is_not_asked_for_again(store, settings, drop):  # noqa: F811
    bill = drop("Invoice 55120", "Attached.", sender=HARBOR, day=5, files=invoice("55120", "$2,310.00", "Due Date: 12/25/2026"))
    store.set_done(bill.id, True)
    was = tasks(store.get_email(bill.id))
    now = there_and_back(store, settings, bill.id)
    assert store.is_done(bill.id) and tasks(now) == was and all(task.status != ActionStatus.OPEN for task in now.actions)
    store.set_done(bill.id, False)
    assert [status for _title, status in tasks(store.get_email(bill.id))] == ["open"], "taking Done back opens it, as ever"


def test_a_scam_that_names_a_bill_makes_it_no_duplicate(store, settings, drop):  # noqa: F811
    bill = drop("Invoice 55120", "Attached.", sender=HARBOR, day=5, files=invoice("55120", "$2,310.00", "Due Date: 12/25/2026"))
    scam = drop("Updated remittance details - 55120", "Our bank details have changed. Please pay invoice 55120 to our new account: routing 021000021, account 5566778899, starting today.",
                sender="Harbor Equipment <ar@harborequipment-pay.example>", day=6)
    assert "fraud_risk" in scam.flags
    was = tasks(store.get_email(bill.id))
    now = there_and_back(store, settings, bill.id)
    assert tasks(now) == was and "duplicate_invoice" not in now.flags
    assert [row["note"] for group in bills.board(store, settings, TODAY)["groups"] for row in group["bills"]] == [""]
