"""Mail the rules file away that reads like mail needing someone is brought up, with one task to look at it. It only adds:
held mail isn't scored, and what the user taught comes first."""

from __future__ import annotations

import json
import re
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from controller_inbox import learn, worth_a_look
from controller_inbox.models import DocumentType, ExtractedFields
from test_mail_kinds import COLLEAGUE, drop, pdf, tasks  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent
PLAIN = ("Cooler", "The new cooler came in Tuesday and it is by the back door.")
NOW = datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)


@pytest.fixture
def sure(monkeypatch):
    """The scorer says yes to everything, and keeps what it was asked about."""
    asked = []
    monkeypatch.setattr(worth_a_look, "brings_up", lambda **email: asked.append(email) or True)
    return asked


def test_it_is_brought_up_with_one_task_and_says_why(drop, sure):  # noqa: F811
    email = drop(f"RE: {PLAIN[0]}", PLAIN[1], sender=COLLEAGUE)
    assert str(email.folder) == "important"
    assert tasks(email) == ["Look at: Cooler"]
    assert email.importance_reasons[0] == worth_a_look.REASON


def test_without_it_the_same_email_is_filed(drop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(worth_a_look, "brings_up", lambda **email: False)
    email = drop(*PLAIN, sender=COLLEAGUE)
    assert str(email.folder) != "important" and not tasks(email)


def test_mail_the_rules_bring_up_is_not_asked_about(drop, sure):  # noqa: F811
    email = drop("Cooler", "Can you please call the cooler people about the door?", sender=COLLEAGUE)
    assert str(email.folder) == "important" and not sure
    assert not any(title.startswith("Look at") for title in tasks(email))


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("RE: Compressor", "Thanks so much!"),
        ("Payroll", "Payroll for the week was processed this morning."),
        ("Receipt", "This invoice is paid in full. Thank you for your payment."),
        ("Approvals", "I can approve the Granite invoice for $6,215.00 myself."),
        ("Notes", "Here\u2019s what we covered on the call:\n- The lease\n- The count"),
    ],
)
def test_what_the_rules_know_is_settled_stays_filed(drop, sure, subject, body):  # noqa: F811
    email = drop(subject, body, sender=COLLEAGUE)
    assert str(email.folder) != "important" and not tasks(email)


@pytest.mark.parametrize(
    ("subject", "body", "sender"),
    [
        ("Your water bill", "Your bill is ready. Amount due $212.40, due October 9. Sign in to see it or pay.", "Harbor Water <service@harborwater.example>"),
        ("Your card on file", "We could not charge the card on file for your account. Update it by December 28 or service will stop.", "Tolls <no-reply@tollpass.example>"),
    ],
)
def test_mail_that_needs_you_without_asking_is_brought_up(drop, subject, body, sender):  # noqa: F811
    assert str(drop(subject, body, sender=sender).folder) == "important"


def test_held_mail_is_never_scored(drop, sure):  # noqa: F811
    email = drop("New bank details", "We have changed banks. Please update our ACH details to routing 021000021 account 4456677889 and send all future payments there.",
                 sender="Billing <billing@acme-billing.example>")
    assert "fraud_risk" in email.flags and worth_a_look.FLAG not in email.flags and not sure


def test_what_you_taught_comes_first(drop, store, settings, sure):  # noqa: F811
    first = drop("Yard notes 1", PLAIN[1], sender=COLLEAGUE)
    assert worth_a_look.FLAG in first.flags
    learn.record_correction(store, settings, email_id=first.id, corrected_category="internal_fyi", reason="just news", now=NOW)
    corrected = store.get_email(first.id)
    assert str(corrected.folder) == "informational" and not tasks(corrected) and worth_a_look.REASON not in corrected.importance_reasons
    later = drop("Yard notes 2", PLAIN[1], sender=COLLEAGUE)
    assert str(later.folder) == "informational" and not tasks(later)


def test_filed_again_it_is_the_same(drop, store, settings, sure):  # noqa: F811
    from controller_inbox import fraud, pipeline

    email = drop(*PLAIN, sender=COLLEAGUE)
    check = fraud.assess_email(store, fraud.trust_context(store, settings), email)
    again = pipeline.rescore_stored(store, settings, email, check, now=NOW)
    assert (again.folder, tasks(again), again.flags) == (email.folder, tasks(email), email.flags)


@pytest.mark.parametrize("note", [
    "You have received a scanned document from the device FRONT DESK. Pages: 1",
    "The attached document was scanned and sent to you using a Xerox WorkCentre.",
])
def test_a_scan_is_weighed_by_its_letter_not_by_the_copiers_note(drop, sure, note):  # noqa: F811
    drop("Scan from copier", note, sender="Copier <copier@harborpointgroup.com>", files=[("SKM_1.pdf", pdf("The site plan is on file."))])
    assert "site plan" in sure[0]["own"] and "scanned" not in sure[0]["own"]


def test_what_a_person_says_of_a_scan_is_still_weighed(drop, sure):  # noqa: F811
    said = "I got a scanned document from the county and it has our old address on it."
    drop("County letter", said, sender=COLLEAGUE, files=[("SKM_1.pdf", pdf("The site plan is on file."))])
    assert "old address" in sure[0]["own"]


def _signs(**changed) -> set[str]:
    email = dict(subject="Pour on Friday", own="", files=[], category=DocumentType.OTHER, fields=ExtractedFields(), sender="a@b.example",
                 colleague=False, quoted=False, readers=["dana.reed@c.example"])
    return worth_a_look.signs(**(email | changed))


def test_figures_days_and_your_name_count_as_one_word_each():
    assert _signs(own="Dana, $1,200.50 by Monday") == _signs(own="Reed, $88 by Thu")
    assert "b:you_" in _signs(own="Dana, it's here")


def test_a_very_long_email_is_scored_at_once():
    long = {"own": "please see 1/2/3 $4,,,,. a.b@c www.x I can " * 6000, "files": ["x@" * 100_000] * 9}
    began = time.perf_counter()
    assert 0 <= worth_a_look.score(_signs(**long)) <= 1
    worth_a_look.settled(subject="x", own=long["own"], files=long["files"], flags=[])
    assert time.perf_counter() - began < 0.5


def test_the_weights_ship_with_the_app_small_and_with_no_names_or_figures():
    data = worth_a_look.WEIGHTS.read_text(encoding="utf-8")
    learned = json.loads(data)
    assert len(data) < 300_000 and 0.35 <= learned["enough"] < 1
    assert not [sign for sign in learned["weights"] if re.search(r"\d|@|ridgeline|\bdana\b", sign)]
    packaged = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["setuptools"]["package-data"]["controller_inbox"]
    assert worth_a_look.WEIGHTS.name in packaged


def test_the_mail_it_learned_from_is_made_up():
    files = sorted((ROOT / "scripts" / "look_mail").glob("*.json"))
    assert files
    for path in files:
        for mail in json.loads(path.read_text(encoding="utf-8")):
            for host in re.findall(r"@([\w.-]+\.[a-z]+)", json.dumps(mail), re.IGNORECASE):
                assert host.lower().endswith((".example", "example.com", "example.org", "example.net")), (path.name, host)
