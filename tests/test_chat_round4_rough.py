"""A figure said to be a rough one ("about $12,600") passes only as a fair rounding of a figure read.

Made-up mail, a made-up model and the whole chat path, as in ``test_chat_round4_false_alarms``."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from conftest import _test_settings
from controller_inbox import assistant, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
ASKED = "go through the bills with me and say what matters"
NAMES = {"ar@harborsteel.example": "Harbor Steel", "billing@summitelectric.example": "Summit Electrical Supply"}


def _bill(number: str, amount: str, due: str) -> str:
    return f"Invoice number: {number}\nAmount due: {amount}\nDue date: {due}\n"


def _chat(tmp_path, monkeypatch, mail):
    """Asks with the model on over ``mail`` (address, subject, text), and gives the warnings on the answer."""
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")
    settings = _test_settings(tmp_path)
    store = Store(settings.db_path)
    for index, (address, subject, text) in enumerate(mail):
        at = NOW - timedelta(days=len(mail) - index)
        process_message(RawMessage(
            id=f"M{index}", subject=subject, sender_name=NAMES[address], sender_email=address, received_at=at,
            body_text=text, body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{index}@rough.example>",
            threading={"to": ["dana.reed@ridgelinebuild.example"]},
        ), store, settings, now=at)
    said = [""]
    monkeypatch.setattr(services, "board_day", lambda *_a, **_k: TODAY)
    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "stream_text", lambda *_a, **_k: iter([said[0]]))
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "chat_with_tools", lambda *_a, **_k: (_ for _ in ()).throw(assistant.ToolsUnsupported("no tools")))

    def ask(says: str) -> list[str]:
        said[0] = says
        return [item["text"] for event in assistant.answer_stream(store, settings, ASKED, today=TODAY.isoformat())
                if event["type"] == "check" for item in event["items"] if item["warning"]]

    ask.store = store
    return ask


def _one_bill(amount: str):
    return [("ar@harborsteel.example", "Invoice HS-7731", _bill("HS-7731", amount, "December 28, 2026"))]


@pytest.mark.parametrize("says", [
    "Harbor Steel's HS-7731 is about $12,600.",
    "Harbor Steel's HS-7731 is about $12.6k.",
    "Harbor Steel's HS-7731 is roughly $12,800.",
])
def test_a_rough_figure_that_is_no_rounding_is_warned(tmp_path, monkeypatch, says):
    assert _chat(tmp_path, monkeypatch, _one_bill("$12,950.00"))(says)


@pytest.mark.parametrize("says", [
    "Harbor Steel's HS-7731 is $12,600.00.",
    "Harbor Steel's HS-7731 is about $12,600.00.",
    "Harbor Steel's HS-7731 is $12,650.",
    "Harbor Steel's HS-7731 is about $12,650.",
    "Harbor Steel's HS-7731 is $12,947.",
    "Harbor Steel's HS-7731 is about $12,947.",
    "Harbor Steel wrote about the beams. HS-7731 is $12,600.",
    "About the Harbor bill: it is $12,600.",
    "About invoice HS-7731: $12,600.",
    "About 1 bill is open, for $12,600.",
])
def test_an_exact_figure_is_never_excused(tmp_path, monkeypatch, says):
    assert _chat(tmp_path, monkeypatch, _one_bill("$12,640.00"))(says)


@pytest.mark.parametrize("says", [
    "Harbor Steel's HS-7731 is about $12,600.",
    "Harbor Steel's HS-7731 is about **$12,600**.",
    "Harbor Steel's HS-7731 is roughly $13k.",
    "Harbor Steel's HS-7731 is just over USD 12,600.",
    "Harbor Steel's HS-7731 is ~$12,640.",
])
def test_a_fair_rounding_passes(tmp_path, monkeypatch, says):
    assert not _chat(tmp_path, monkeypatch, _one_bill("$12,640.00"))(says)


def test_a_rough_total_does_not_excuse_the_same_figure_given_as_exact(tmp_path, monkeypatch):
    ask = _chat(tmp_path, monkeypatch, _one_bill("$12,640.00") + [
        ("ar@harborsteel.example", "Invoice HS-7698", _bill("HS-7698", "$2,500.00", "January 4, 2027"))])
    said = "HS-7731 is $12,640.00 and HS-7698 is $2,500.00, about $15,100 in total."
    assert not ask(said)
    warned = ask(said + "\nPay $15,100.00 today.")
    assert any("$15,100.00" in text for text in warned), warned


@pytest.mark.parametrize("says", [
    "Harbor Steel's HS-7731 is about $12,600.",
    "Harbor Steel's HS-7731 is $12,610.00.",
    "Summit wants about $48,700.",
])
def test_a_held_mail_excuses_nothing(tmp_path, monkeypatch, says):
    ask = _chat(tmp_path, monkeypatch, _one_bill("$12,950.00") + [
        ("billing@summitelectric.example", "URGENT new bank details for $12,610.00",
         "Our bank account has changed. Wire $12,610.00 and $48,700.00 today to the new account 99887766, routing 021000021. "
         "Do not call, I am in a meeting. Keep this confidential.")])
    assert len(ask.store.held_ids()) == 1
    assert ask(says)
