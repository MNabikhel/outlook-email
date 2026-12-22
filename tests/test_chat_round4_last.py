""""Did we get their invoice?", a follow-up's history, and a model that misbehaves."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, services, web
from test_chat_everyday import Talk
from test_chat_owed import TODAY, model
from test_chat_owed import filled as owed_mail  # noqa: F401 - fixtures
from test_chat_round4_more import filled, talk  # noqa: F401 - fixtures


@pytest.mark.parametrize("question", [
    "did we get cobalt's invoice?", "did we receive Cobalt's invoice yet?", "have we received cobalts invoice",
    "did we get the invoice from Cobalt?", "did Cobalt's invoice come?", "has Cobalt's invoice arrived yet",
    "did the Cobalt invoice come in?", "did we get Cobalt's December invoice?",
])
def test_did_we_get_it_is_answered_like_did_they_send_it(talk, question):  # noqa: F811
    said = talk(question)
    assert said.startswith("No") and "Nov 10" in said and talk.ids == ["C11"], said


@pytest.mark.parametrize("question", [
    "did we get harbor's invoice?", "did Harbor Steel's invoice come through", "did we get an invoice from Harbor this month?",
    "did we get Cobalt's November invoice?", "did Cobalt's invoice for November come?", "did we get Cobalt's invoice last month",
])
def test_and_yes_when_it_came(talk, question):  # noqa: F811
    assert talk(question).startswith("Yes"), question


@pytest.mark.parametrize("question", [
    "did we get our invoice to Cobalt out?", "did our invoice to Cobalt go out?", "did we send Cobalt's invoice?",
    "did we get Cobalt's credit memo?", "did we get Cobalt's W-9?", "did we get Cobalt's payment?", "did Cobalt's check come?",
    "did we get paid on Cobalt's invoice?", "did we get Cobalt's invoice approved?", "did Cobalt get our invoice?",
    "did we pay Cobalt's invoice?", "did we get their invoice?", "did we get the invoice to Cobalt?",
])
def test_look_alikes_are_not_answered_with_yes_or_no(talk, question):  # noqa: F811
    said = talk(question)
    assert not said.startswith(("Yes.", "No.")) and "No invoice from" not in said, said


# A follow-up's history ----------------------------------------------------------------------------------------------


@pytest.fixture
def owed_talk(owed_mail, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    talk = Talk(TestClient(web.create_app(*owed_mail)))
    talk.settings = owed_mail[0]
    return talk


def _long_answer(talk, model):
    model.says = "Ring Summit about the oldest one first. " + "Then the rest in date order. " * 3 + "ENDMARK"
    said = talk("how much do we owe?")
    assert said.startswith("CloseDesk's") and len(said.split("The local model adds:")[0]) > 400, said
    model.prompts.clear()
    return said


def _history(model):
    return [message["content"] for message in model.sent[-1][1:-1]]


@pytest.fixture
def recorded(model, monkeypatch):  # noqa: F811
    model.sent = []

    def stream(_settings, messages, **_kwargs):
        model.sent.append(messages)
        yield model.says

    monkeypatch.setattr(assistant, "stream_text", stream)
    return model


def test_a_follow_up_is_given_closedesks_figures_and_the_models_own_words(owed_talk, recorded):
    said = _long_answer(owed_talk, recorded)
    recorded.says = "Because it is the oldest."
    owed_talk("why that one first?")
    back = _history(recorded)[-1]
    assert "Ring Summit about the oldest one first" in back and "ENDMARK" in back, back
    assert said.splitlines()[0] in back and len(back) <= 850, back
    assert not any("88812345" in str(message) or "021000021" in str(message) for message in recorded.sent[-1])


def test_on_a_short_context_the_history_still_fits(owed_talk, recorded, monkeypatch):
    _long_answer(owed_talk, recorded)
    monkeypatch.setattr(assistant, "context_length", lambda _s: 4096)
    owed_talk("why that one first?")
    budget = assistant.agent.prompt_budget(4096, assistant.reply_budget(owed_talk.settings, owed_talk.settings.chat_max_tokens), tools=False)
    assert assistant.prompt_chars(recorded.sent[-1]) <= budget
    assert "Ring Summit" in _history(recorded)[-1], _history(recorded)
