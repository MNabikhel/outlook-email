"""What Ask CloseDesk says when the question is about CloseDesk itself, and when the model fails: the right help, one
true reason in plain words, and no advice that doesn't apply."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from controller_inbox import assistant, local_llm, model_fit, vision, web, web_api
from controller_inbox.assistant import answer_stream
from controller_inbox.local_llm import failure_note
from test_lm_studio_models import CHAT, CODER, OVIS, LMStudio, _serve

PAGE = {"X-CloseDesk": "1"}


def _text(events) -> str:
    return "".join(event["text"] for event in events if event["type"] == "delta")


def test_every_suggestion_button_gets_the_answer_it_is_for(client):
    """The classic chat's Setup help asked "How do I set this up?", which was looked up in the mail: "I couldn't find
    emails about that"."""
    page = (web.PACKAGE_DIR / "templates" / "_chat.html").read_text(encoding="utf-8")
    buttons = {label: question for question, label in re.findall(r'data-ask="([^"]+)">([^<]+)<', page)}
    answers = {
        "Summarize this email": "The email on screen [1]",
        "What's urgent today?": "Your focus list:",
        "Needs a reply": "[1]",
        "Approvals": "[1]",
        "Setup help": "Quick help:",
    }
    assert set(buttons) == set(answers)
    for label, question in buttons.items():
        email_id = "demo-question" if label == "Summarize this email" else None
        reply = client.post("/chat", headers=PAGE, json={"message": question, "email_id": email_id}).text
        said = _text(json.loads(line) for line in reply.splitlines())
        assert answers[label] in said and "couldn't find" not in said, (label, said)


def test_the_help_names_the_page_both_views_have(settings, loaded):
    assert "Setup" not in assistant.HELP_TEXT and "Settings" in assistant.HELP_TEXT


def test_the_help_says_of_the_model_what_settings_says():
    """CloseDesk opens LM Studio, starts its server and loads the model: nobody is sent to do it by hand."""
    assert "Developer tab" not in assistant.HELP_TEXT and "load a small" not in assistant.HELP_TEXT
    assert "Settings → Local model" in assistant.HELP_TEXT


@pytest.mark.parametrize(
    "question",
    [
        "how do I connect Outlook?",
        "How do I connect CloseDesk to Outlook?",
        "can CloseDesk sync with my Outlook?",
        "how do I back up closedesk",
        "how do I update closedesk",
    ],
)
def test_connecting_backing_up_and_updating_get_the_help(client, question):
    """"I couldn't find emails about that", a help that named none of them, or a list of unrelated emails."""
    reply = client.post("/chat", headers=PAGE, json={"message": question}).text
    said = _text(json.loads(line) for line in reply.splitlines())
    assert said.startswith("Quick help:")
    assert "Connect to Outlook" in said and "Back up now" in said and "**Update:**" in said


def test_a_question_that_only_mentions_outlook_still_searches_the_mail(client):
    reply = client.post("/chat", headers=PAGE, json={"message": "did Maya connect the invoice to Outlook?"}).text
    assert "Quick help:" not in _text(json.loads(line) for line in reply.splitlines())


@pytest.mark.parametrize("question", ["What about the Zanzibar lighthouse?", "Hello"])
def test_a_model_that_failed_isnt_told_to_be_started(settings, question):
    """After a timeout the lookup's answer said to start the model, with the server running."""
    assert "the line at the top of this chat says how it stands" in assistant.offline_answer(question, [], about_today=False, focus=[])
    failed = assistant.offline_answer(question, [], about_today=False, focus=[], model_failed=True)
    assert "LM Studio" not in failed and "local model" not in failed.lower() and "invoice number" in failed


def test_a_connection_that_breaks_is_said_in_plain_words():
    """"([Errno 111] Connection refused)" and "(peer closed connection without sending complete message body)"."""
    refused = failure_note(httpx.ConnectError("[Errno 111] Connection refused"))
    assert refused == "LM Studio isn't answering. Start it in Settings → Local model, then ask again."
    for broken in (
        httpx.RemoteProtocolError("peer closed connection without sending complete message body (incomplete chunked read)"),
        httpx.ReadError("[Errno 104] Connection reset by peer"),
    ):
        assert failure_note(broken) == "LM Studio stopped answering. See how it stands in Settings → Local model, then ask again."


def test_the_estimate_lasts_as_long_as_its_words_say(store, monkeypatch):
    """"about 5 seconds" turned into "Taking longer than usual…" after 0.2 s, or, measured as 0.0, never."""
    call = {"tokens": 900, "model": CHAT, "reading": "Reading 3 emails"}
    for measured, seconds in ((0.02, 5.0), (0.2, 5.0), (31.26, 31.3)):
        monkeypatch.setattr(model_fit, "estimate", lambda *_args, took=measured, **_kw: took)
        line = assistant._reading_progress(store, dict(call))
        assert line["seconds"] == seconds and line["about"], line
    monkeypatch.setattr(model_fit, "estimate", lambda *_args, **_kw: None)
    assert assistant._reading_progress(store, dict(call))["seconds"] is None


def test_a_question_asked_while_settings_loads_a_model_is_answered_by_it(settings, loaded, monkeypatch):
    """It was refused, though the model just chosen was ready: "couldn't load … was loaded in LM Studio meanwhile"."""
    settings.llm = None
    server = LMStudio(loaded=[CODER])
    _serve(monkeypatch, server)
    assert local_llm.check_model(settings).model == CODER
    server.loaded = []  # Settings has it unloaded, to make room for the other
    local_llm._status_cache.clear()
    events = answer_stream(loaded, settings, "anything from Maya?")
    said = []
    for event in events:
        said.append(event)
        if event["type"] == "progress" and event["text"].startswith(f"Loading {CODER}"):
            server.loaded = [CHAT]
            server.contexts[CHAT] = 16384
    assert _text(said).startswith("It is $12,480."), _text(said)
    assert set(server.asked) == {CHAT} and server.loaded == [CHAT]
    assert f"{CHAT} was loaded in LM Studio meanwhile, so it answers" in [event["text"] for event in said if event["type"] == "step"]
    assert not [event for event in said if event["type"] == "mode" and event.get("note")]


def test_a_context_is_written_with_the_article_it_is_read_with():
    assert [local_llm.token_context(size) for size in (4096, 8192, 11000, 16384, 18432, 32768, 80000)] == [
        "a 4,096-token context", "an 8,192-token context", "an 11,000-token context", "a 16,384-token context",
        "an 18,432-token context", "a 32,768-token context", "an 80,000-token context",
    ]


def test_a_name_with_a_quote_in_it_is_kept_without_the_browsers_code(client, loaded):
    """Added to a chat, ``the "final" list.csv`` was named ``the %22final%22 list.csv``."""
    chat_id = client.post("/chats", headers=PAGE).json()["id"]
    boundary = "closedesk"
    body = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="the %22final%22 list.csv"\r\n'
        f"Content-Type: text/csv\r\n\r\nname,amount\r\nMaya,12\r\n--{boundary}--\r\n"
    ).encode()
    headers = {**PAGE, "Content-Type": f"multipart/form-data; boundary={boundary}"}
    added = client.post(f"/chats/{chat_id}/files", headers=headers, content=body).json()
    assert [file["name"] for file in added["files"]] == ["the _final_ list.csv"] and not added["problems"]


def test_settings_name_the_models_that_can_see_when_none_reads_pages(settings, loaded, client, monkeypatch):
    """"No model in LM Studio can look at pictures", above a list naming one."""
    big = "google/gemma-3-27b"
    status = local_llm.ModelStatus("auto", True, vision_models=[big])
    for module in (web, web_api, vision):
        monkeypatch.setattr(module, "check_model", lambda *_args, **_kw: status)
    said = client.get("/api/settings", headers=PAGE).json()["vision"]
    assert not said["sees"] and said["choices"] == [big]
    assert f"{big} can look at pictures" in said["unused"] and "Choose it below" in said["unused"]
    page = client.get("/settings").text
    assert said["unused"] in page and "No model in LM Studio can look at pictures" not in page
    status.vision_models = []
    assert client.get("/api/settings", headers=PAGE).json()["vision"]["unused"] == ""
    assert "No model in LM Studio can look at pictures" in client.get("/settings").text
    # A document reader LM Studio couldn't load lately: why.
    status.vision_models = [OVIS]
    monkeypatch.setattr(vision, "reader_load_problem", lambda _model: "LM Studio couldn't load it.")
    assert client.get("/api/settings", headers=PAGE).json()["vision"]["unused"].startswith("LM Studio couldn't load it, so")


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        (httpx.ConnectError("[Errno 111] Connection refused"), "LM Studio isn't answering. Start it in Settings → Local model, then press Write it again."),
        (httpx.ReadTimeout("timed out"), "Press Write it again in a minute"),
    ],
)
def test_a_reply_the_model_didnt_write_says_why_in_plain_words(settings, loaded, monkeypatch, failure, said):
    """The note under the starter template was "The local model didn't answer ([Errno 111] Connection refused)"."""

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(assistant, "llm_active", lambda settings: True)
    monkeypatch.setattr(assistant, "complete_text", fail)
    note = assistant.draft_reply(settings, loaded.get_email("demo-question"))["note"]
    assert note.startswith("This is a starter template.") and said in note
    assert "Errno" not in note and "sk again" not in note
