"""An email that is reported, or held, while its answer is being written: nothing more of it goes to the model. And a
held email's file added to a chat by hand is not read to it either."""

from __future__ import annotations

import pytest

from controller_inbox import assistant, chats
from controller_inbox.fraud import attachments_locked, record_fraud_verdict
from controller_inbox.local_llm import ToolReply
from test_fraud import NOW, _mail

BODY = "Hello, the November loads are on the attached invoice. Code word QUOKKABODY. Regards, Billing"
PAPER = b"Cascade Packaging\nINVOICE CP-20931\nTotal amount due: $41,882.19\nQUOKKAFILE account ref 7781120043"


def _put(store, settings):
    email = _mail(store, settings, "h1", subject="Invoice CP-20931", sender="billing@cascadepackaging.example", body=BODY,
                  attachments=[("CP-20931.txt", PAPER)])
    assert not attachments_locked(email)
    return email


def test_reported_while_the_model_reads_with_tools(store, settings, monkeypatch):
    _put(store, settings)
    sent = []

    def tools(_settings, messages, *_a, **_k):
        sent.append("\n".join(str(message.get("content")) for message in messages))
        if len(sent) == 1:
            record_fraud_verdict(store, settings, "h1", verdict="fraud")
            return ToolReply(content="", calls=[{"id": "1", "name": "read_file", "arguments": {"email": 1, "file": "CP-20931.txt"}}], finish="tool_calls")
        return ToolReply(content="The invoice asks for $41,882.19.", calls=[], finish="stop")

    monkeypatch.setattr(assistant, "llm_active", lambda _s: True)
    monkeypatch.setattr(assistant, "needs_more_context", lambda _s: False)
    monkeypatch.setattr(assistant, "complete_text", lambda *_a, **_k: "SQL: NONE")
    monkeypatch.setattr(assistant, "_one_pass", lambda _q: False)
    monkeypatch.setattr(assistant, "chat_with_tools", tools)
    monkeypatch.setattr(assistant, "stream_text", lambda *_a, **_k: iter(["Checked."]))
    events = list(assistant.answer_stream(store, settings, "What does the attached invoice ask for?", email_id="h1", today=NOW.date().isoformat(), focus=[]))
    assert len(sent) == 1, "no request after it was reported"
    said = "".join(event.get("text", "") for event in events if event["type"] in ("delta", "revise"))
    assert assistant.HELD_MEANWHILE in said and "41,882" not in said
    assert events[-1]["type"] == "done"


def test_a_held_email_s_file_is_not_read_to_the_model_from_the_chat(store, settings):
    _put(store, settings)
    chat = "c1"
    store.create_chat(chat)
    chats.add_file(store, settings, chat, "early.txt", "text/plain", PAPER)
    record_fraud_verdict(store, settings, "h1", verdict="fraud")
    assert chats.chat_mail(store, chat) is None and chats.file_cards(store, chat) == []
    for name in ("CP-20931.txt", "renamed.txt"):
        with pytest.raises(ValueError, match="held as possible payment fraud"):
            chats.add_file(store, settings, chat, name, "text/plain", PAPER)
    chats.add_file(store, settings, chat, "other.txt", "text/plain", b"A list of the loads delivered in November, by date and dock.")
    assert [att.filename for att in chats.chat_mail(store, chat).attachments] == ["other.txt"]
