"""The first screens: going from the sample mailbox to your own mail is said, not only seen."""

from __future__ import annotations

from controller_inbox.cli import load_sample
from controller_inbox.overnight import run_overnight

MAIL = (
    "From: Dana Fox <dana@northpier.example>\nTo: me@firm.example\nSubject: Can you approve the June accrual?\n"
    "Date: Mon, 21 Sep 2026 10:00:00 +0000\nMessage-ID: <a1@northpier.example>\n\nPlease approve the June accrual by September 24.\n"
)


def _drop(settings, name="dana.eml", text=MAIL):
    settings.ensure_data_dir()
    (settings.inbox_incoming / name).write_text(text)


def test_the_run_that_takes_the_sample_away_says_so_once(store, settings):
    load_sample(store, settings)
    _drop(settings)

    first = run_overnight(store, settings)
    again = run_overnight(store, settings)

    assert first["sample_note"] == "The sample mailbox was removed, so only your own mail is here now."
    assert again["sample_note"] == ""


def test_nothing_is_said_of_the_sample_when_it_stays_or_never_was(store, settings):
    _drop(settings)
    assert run_overnight(store, settings)["sample_note"] == ""  # own mail from the start
    store.clear_mail()
    load_sample(store, settings)
    _drop(settings, "bad.msg", "not a message")
    result = run_overnight(store, settings)  # a file that can't be read leaves the sample where it is
    assert result["sample_note"] == "" and store.only_sample()
