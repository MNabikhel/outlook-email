""""Review and approve X" is one ask, and a request marked done under an older version stays done when the mail is sorted
again and its sentence is now read as several."""

from __future__ import annotations

from controller_inbox import fraud, mail_words, sort_again
from controller_inbox.models import ActionItem, ActionStatus
from test_sort_again import NOW, drop  # noqa: F401

LEA = "Lea Ortiz <lea@quarrybend.example>"


def test_review_and_approve_is_one_ask():
    for said in ("Can you review and approve the Q4 budget by Friday?", "Please check and approve the pay run.", "Please review and sign off the accruals."):
        assert len(mail_words.asks_apart(said)) == 1, said
    assert len(mail_words.asks_apart("Please book the accrual and send me the August WIP.")) == 2


def test_parts_of_a_done_request_stay_done(drop, store, settings):  # noqa: F811
    said = "Please book the accrual and send me the August WIP."
    email = drop("Two jobs", f"Hi Dana,\n\n{said}\n\nLea", sender=LEA)
    one = ActionItem(id="old-one", email_id=email.id, title="Please book the accrual and send me the August WIP", detail=said,
                     due_date=None, priority=email.actions[0].priority, source="body", status=ActionStatus.DONE)
    email.actions = [one]
    store.upsert_email(email)
    store.set_action_status("old-one", ActionStatus.DONE)
    fresh, _ = sort_again.read_again(store, settings, store.get_email(email.id), fraud.trust_context(store, settings), now=NOW)
    assert len(fresh.actions) >= 2 and all(item.status == ActionStatus.DONE for item in fresh.actions), [(i.title, i.status) for i in fresh.actions]


def test_a_new_ask_still_comes_in_open(drop, store, settings):  # noqa: F811
    email = drop("Two jobs", "Hi Dana,\n\nPlease void the check.\n\nPlease send me the August WIP.\n\nLea", sender=LEA)
    email.actions = [item for item in email.actions if "void" in item.title.lower()]
    store.upsert_email(email)
    store.set_action_status(email.actions[0].id, ActionStatus.DONE)
    fresh, _ = sort_again.read_again(store, settings, store.get_email(email.id), fraud.trust_context(store, settings), now=NOW)
    status = {item.title: item.status for item in fresh.actions}
    assert any("WIP" in title and value == ActionStatus.OPEN for title, value in status.items()), status
