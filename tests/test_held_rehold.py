"""Held, released, held again: whatever the order, the end state follows the last decision. Each order is run on one
store and compared with a fresh store given only the decisions that decide it."""

from __future__ import annotations

from datetime import date

import pytest

import test_held_passed_on as base
from conftest import _test_settings
from controller_inbox import bills, services, sort_again
from controller_inbox.fraud import attachments_locked, held_files, record_fraud_verdict, remove_sender_trust, set_domain_trust
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from test_fraud import NOW

TODAY = date(2026, 9, 22)
RAWS: dict[str, dict] = {}


@pytest.fixture(autouse=True)
def _keep_raws(monkeypatch):
    """The messages as they came, per store, so the same ones can be synced again."""
    RAWS.clear()

    def keeping(raw, store, settings, **kwargs):
        RAWS.setdefault(str(store.path), {})[raw.id] = raw
        return process_message(raw, store, settings, **kwargs)

    monkeypatch.setattr(base, "process_message", keeping)


def _olsen_mail(store, settings):
    """An invoice the rules let through, a colleague's forward, and a follow-up in the same conversation."""
    base._olsen(store, settings)
    base._jamies_forward(store, settings)
    base._put(store, settings, "f1", subject="RE: Invoice OF-7731", sender="greta@olsenfreight.com", name="Greta Olsen",
              body="Hi Pat, just checking you have invoice OF-7731. Can you confirm the payment date by Friday?", answers="o1", minutes=10)


def _cascade_mail(store, settings):
    """A bank change the rules hold, a colleague's forward, and a follow-up in the same conversation."""
    base._cascade(store, settings)
    base._put(store, settings, "j2", subject="FW: Invoice CP-20931 corrected copy", sender="jamie@taz.com", name="Jamie Ortiz",
              body="Pat, please pay this one today.\n\n" + base._outlook("Cascade Billing", base.BILLING, "Invoice CP-20931 corrected copy", base.CASCADE),
              files=[("CP-20931 corrected.txt", base.CP_FILE)], minutes=30)
    base._put(store, settings, "f2", subject="RE: Invoice CP-20931 corrected copy", sender=base.BILLING, name="Cascade Billing",
              body="Hi Pat, can you confirm the payment for CP-20931 goes out by Friday?", answers="h1", minutes=10)


FAMILIES = {
    "olsen": (_olsen_mail, "o1", "greta@olsenfreight.com", "olsenfreight.com", ("o1", "j1", "f1")),
    "cascade": (_cascade_mail, "h1", base.BILLING, "cascadepackaging.com", ("h1", "j2", "f2")),
}


def _apply(step, family, store, settings):
    _, held_id, sender, domain, ids = FAMILIES[family]
    kind, _, arg = step.partition(":")
    if kind in ("fraud", "safe"):
        record_fraud_verdict(store, settings, held_id, verdict=kind, scope=arg or "email", now=NOW)
    elif kind == "domain":
        if arg == "remove":
            set_domain_trust(store, settings, domain, remove=True, now=NOW)
        else:
            set_domain_trust(store, settings, domain, verdict={"trust": "safe", "report": "fraud"}[arg], now=NOW)
    elif kind == "untrust_sender":
        remove_sender_trust(store, settings, sender, now=NOW)
    elif kind == "correct":
        services.correct_category(store, settings, held_id, arg, "called them about it", now=NOW, release=True)
    elif kind == "undo":
        services.forget_lesson(store, settings, store.list_corrections()[0]["id"])
    elif kind == "sort":
        judged = sort_again._Judged(store, settings)
        done = sort_again.Changes()
        for email_id in ids:
            sort_again._one(store, settings, email_id, judged, done, look=1, now=NOW)
    elif kind == "sync":
        for email_id in (ids if arg != "reverse" else ids[::-1]):
            process_message(RAWS[str(store.path)][email_id], store, settings, now=NOW)
    else:
        raise AssertionError(step)


def _state(family, store, settings) -> dict:
    ids = FAMILIES[family][4]
    state = {}
    for email_id in ids:
        email = store.get_email(email_id)
        state[email_id] = {
            "flags": sorted(email.flags),
            "category": email.category.value,
            "tasks": sorted((task.source, task.title, task.status.value) for task in email.actions),
            "locked": attachments_locked(email),
            "held_files": len(held_files(store, email)),
            "level": (store.fraud_check(email_id) or {}).get("level"),
        }
    board = bills.board(store, settings, TODAY)
    rows = [(group["key"], bill) for group in board["groups"] for bill in group["bills"]]
    rows += [("held", bill) for bill in board["held"]] + [("off", bill) for bill in board["off"]]
    state["board"] = sorted(
        (where, bill["id"], str(bill.get("number")), str(bill.get("amount")), bill.get("counted"), bill.get("warned"), bill.get("note"))
        for where, bill in rows
    )
    return state


def _differences(got: dict, want: dict) -> list[str]:
    found = []
    for key in want:
        if key == "board":
            if got[key] != want[key]:
                found.append(f"board: only here {[r for r in got[key] if r not in want[key]]}, only fresh {[r for r in want[key] if r not in got[key]]}")
            continue
        for name in want[key]:
            if got[key][name] != want[key][name]:
                found.append(f"{key}.{name}: here {got[key][name]!r}, fresh {want[key][name]!r}")
    return found


# family, the order, the deciding decisions alone
ORDERS = [
    ("olsen", ["fraud", "safe"], ["safe"]),
    ("olsen", ["fraud", "safe", "fraud"], ["fraud"]),
    ("olsen", ["safe", "fraud", "sync", "sort"], ["fraud"]),
    ("olsen", ["fraud:sender", "safe:sender", "fraud:sender"], ["fraud:sender"]),
    ("olsen", ["fraud", "safe:sender"], ["safe:sender"]),
    ("olsen", ["domain:report", "domain:trust", "sync", "domain:report"], ["domain:report"]),
    ("olsen", ["domain:report", "domain:remove"], []),
    ("olsen", ["correct:payment_instruction_change", "safe"], ["safe"]),
    ("cascade", ["safe", "fraud"], ["fraud"]),
    ("cascade", ["safe:sender", "fraud:sender", "sync"], ["fraud:sender"]),
    ("cascade", ["domain:report", "domain:trust"], ["domain:trust"]),
]


@pytest.mark.parametrize("family,order,deciding", ORDERS, ids=[f"{f}-{'>'.join(o)}" for f, o, _ in ORDERS])
def test_the_end_state_follows_the_last_decision(tmp_path, family, order, deciding):
    states = []
    for name, steps in (("here", order), ("fresh", deciding)):
        settings = _test_settings(tmp_path / name)
        store = Store(settings.db_path)
        FAMILIES[family][0](store, settings)
        for step in steps:
            _apply(step, family, store, settings)
        states.append(_state(family, store, settings))
    differences = _differences(*states)
    assert not differences, "\n".join(differences)
