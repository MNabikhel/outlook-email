"""What the server gives the chat for a model that takes long or goes silent: how long CloseDesk waits for it, in words,
and a word now and then from one that writes slowly."""

from __future__ import annotations

from test_chat_time import _ask, lm  # noqa: F401 - lm is the fixture

from controller_inbox import assistant, model_fit


def test_the_chat_is_told_how_long_closedesk_waits(settings, loaded, lm, monkeypatch):  # noqa: F811
    lm()
    monkeypatch.setattr(model_fit, "chat_wait", lambda *_a: model_fit.Wait("m", 120.0, True))
    reading = next(event for event in _ask(loaded, settings) if event["type"] == "progress")
    assert reading["state"] == "reading" and reading["waits"] == "2 minutes"


def test_a_slow_writer_isnt_taken_for_a_silent_one(monkeypatch):
    """Its first 120 characters are held back while they are checked: said to be writing meanwhile, more than once."""
    clock = iter(range(0, 1000, 3))
    monkeypatch.setattr(assistant.time, "monotonic", lambda: next(clock))
    pieces = list(assistant.without_echo(assistant._Recorded(iter(["The ", "total ", "is ", "$12,850.00", " now."]))))
    assert pieces.count(assistant._BEGUN) >= 2
    assert "".join(piece for piece in pieces if isinstance(piece, str)) == "The total is $12,850.00 now."
