"""An email with a very long text: it is read in good time, and the fraud check still reads all of it."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox import actions, classify
from controller_inbox.config import Settings
from controller_inbox.fraud import attachments_locked, reassess_email
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store

NOW = datetime(2026, 3, 12, 15, 0, tzinfo=timezone.utc)
CHANGE = (
    "Please note our bank details have changed. Send all future payments to our new account 12345678 at First "
    "Example Bank, routing 021000021. Please update your records today."
)
LINE = "2026-03-02,INV-10442,Acme Supply,1204.50,6100,Office supplies\n"


def ledger(size: int) -> str:
    return (LINE * (size // len(LINE) + 1))[:size]


def read(tmp_path, body: str):
    settings = Settings(data_dir=tmp_path)
    store = Store(tmp_path / "inbox.db")
    raw = RawMessage(
        id="m1", subject="Ledger", sender_name="Pat Lee", sender_email="pat@acme-supply.example",
        received_at=NOW - timedelta(hours=2), body_text=body, body_preview=body[:240], has_attachments=False,
    )
    return settings, store, process_message(raw, store, settings, now=NOW)


def test_a_short_text_is_read_as_it_is_and_a_long_one_from_its_top_and_end():
    short = ledger(classify.READ_LIMIT)
    assert classify.read_part(short) is short
    part = classify.read_part("first line\n" + ledger(900_000) + "\nlast line")
    assert len(part) <= classify.READ_LIMIT + 2
    assert part.startswith("first line\n") and part.endswith("\nlast line")


@pytest.fixture
def rules_read_less(monkeypatch):
    """The rules read 10,000 characters of a long text here instead of 200,000: most of the time went into those, and what
    these tests are about is what comes after them. The texts are as long as they were."""
    monkeypatch.setattr(classify, "READ_LIMIT", 10_000)
    monkeypatch.setattr(classify, "_READ_END", 2_500)


def test_what_the_reading_rules_go_through_stops_growing_with_the_text(tmp_path, monkeypatch, rules_read_less):
    seen: list[int] = []
    for module, name in ((classify, "own_words"), (actions, "own_words"), (actions, "written_on")):
        real = getattr(module, name)

        def counted(text, *args, _real=real, **kwargs):
            seen.append(len(text or ""))
            return _real(text, *args, **kwargs)

        monkeypatch.setattr(module, name, counted)

    def longest(size: int) -> int:
        seen.clear()
        read(tmp_path / str(size), ledger(size))
        return max(seen)

    assert longest(600_000) <= classify.READ_LIMIT + 100
    assert longest(300_000) <= classify.READ_LIMIT + 100


@pytest.mark.parametrize("where", ["end", "middle"])
def test_a_payment_change_anywhere_in_a_long_text_is_held(tmp_path, where, rules_read_less):
    filler = ledger(300_000)
    body = f"{filler}\n\n{CHANGE}\n" if where == "end" else f"{filler}\n\n{CHANGE}\n\n{filler}"
    _settings, _store, record = read(tmp_path, body)
    assert "fraud_risk" in record.flags and attachments_locked(record)


def test_a_check_run_again_on_the_kept_start_of_a_very_long_email_keeps_the_hold(tmp_path, rules_read_less):
    settings, store, record = read(tmp_path, f"{ledger(450_000)}\n\n{CHANGE}\n")
    assert attachments_locked(record)
    assert CHANGE not in record.body_text  # only the start is kept
    reassess_email(store, settings, store.get_email("m1"), now=NOW)
    again = store.get_email("m1")
    assert attachments_locked(again) and "fraud_risk" in again.flags


def test_an_email_whose_middle_was_not_read_says_so(tmp_path, rules_read_less):
    words = "The middle of this very long email was not read"
    _, _, long = read(tmp_path / "long", ledger(classify.READ_LIMIT + 1000))
    assert any(reason.startswith(words) for reason in long.importance_reasons)
    _, _, short = read(tmp_path / "short", ledger(5000))
    assert not any(reason.startswith(words) for reason in short.importance_reasons)
