"""The model swapped or its server gone while a run is under way."""

from __future__ import annotations

import httpx
from test_lm_studio_models import CHAT, CODER, LMStudio, _serve

from controller_inbox import agent, file_summaries, local_llm
from controller_inbox.local_llm import LocalReader, check_model, failure_note


def _reader(settings, server) -> LocalReader:
    return LocalReader(settings, client=httpx.Client(transport=httpx.MockTransport(server)))


def _packet() -> dict:
    return {"subject": "Invoice 12", "from": "a@example.com", "body": "Please pay $10 by Friday.", "attachments": []}


def test_a_model_swapped_part_way_through_a_reading_is_the_one_asked_next(settings, monkeypatch):
    settings.llm = None
    server = LMStudio(loaded=[CHAT])
    _serve(monkeypatch, server)
    reader = _reader(settings, server)
    reader.read(_packet())
    assert set(server.asked) == {CHAT}
    server.loaded = [CODER]  # the user ejected one and loaded another: asking the old one would load it beside this
    server.asked.clear()
    reader.read(_packet())
    assert set(server.asked) == {CODER} and reader.model == CODER


def test_a_model_only_unloaded_is_still_the_one_asked(settings, monkeypatch):
    settings.llm = None
    server = LMStudio(loaded=[CHAT])
    _serve(monkeypatch, server)
    reader = _reader(settings, server)
    reader.read(_packet())
    server.loaded = []
    server.asked.clear()
    reader.read(_packet())
    assert set(server.asked) == {CHAT}


def _other_server(monkeypatch, ids):
    """A server without LM Studio's own routes, with llama.cpp's /props."""

    def server(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": key} for key in ids]})
        if request.url.path == "/props":
            return httpx.Response(200, json={"default_generation_settings": {"n_ctx": 8192}})
        return httpx.Response(404)

    _serve(monkeypatch, server)


def test_another_server_that_stops_is_not_called_lm_studio(settings, monkeypatch):
    settings.llm = None
    _other_server(monkeypatch, ["madeup-chat"])
    assert check_model(settings).server == "llama.cpp"
    request = httpx.Request("POST", "http://127.0.0.1/v1/chat/completions")
    for exc in (httpx.ConnectError("refused", request=request), httpx.RemoteProtocolError("closed", request=request),
                httpx.ReadTimeout("slow", request=request), httpx.HTTPError("")):
        said = failure_note(exc, settings)
        assert "LM Studio" not in said and "llama.cpp" in said, said
        assert "LM Studio" not in local_llm._server_gone(exc, settings)


def test_a_search_model_without_embed_in_its_name_is_not_given_the_mail(settings, monkeypatch):
    settings.llm = None
    _other_server(monkeypatch, ["all-minilm:latest", "bge-m3:latest", "madeup-chat:8b"])
    assert check_model(settings).model == "madeup-chat:8b"


def test_a_model_swapped_before_the_summaries_is_the_one_they_are_kept_under(store, settings, mail, monkeypatch):
    settings.llm = None
    email = mail["Q4 budget draft"]
    for att in email.attachments:
        att.extracted_text = "The team reviewed onboarding and payment runs. " * 60
    store.upsert_email(email)
    server = LMStudio(loaded=[CODER])  # the run began with CHAT, since unloaded for this one
    _serve(monkeypatch, server)
    assert file_summaries.summarize_files(store, settings, limit=10, model=CHAT) == 0
    assert server.asked and set(server.asked) == {CODER}
    waiting = store.files_to_summarize(min_chars=agent.SUMMARY_MIN_CHARS, limit=10, model=CODER)
    assert not waiting, "each is kept as this model's answer, not asked of it again every run"


def test_the_page_reader_left_alone_in_memory_does_not_take_over_the_mail(settings, monkeypatch):
    settings.llm = None
    settings.vision_model = CODER  # stands for a general model chosen in Setup to read scans
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    server = LMStudio(loaded=[CHAT])
    _serve(monkeypatch, server)
    reader = _reader(settings, server)
    reader.read(_packet())
    server.loaded = [CODER]  # loading it for a scan pushed the chat model out of memory
    server.asked.clear()
    reader.read(_packet())
    assert set(server.asked) == {CHAT} and reader.model == CHAT
    assert local_llm.remembered_model(settings) == CHAT
    local_llm._status_cache.clear()
    assert check_model(settings).model == CHAT  # nor does the next run begin with the page reader


def test_the_page_reader_picked_to_answer_is_followed(settings, monkeypatch):
    settings.llm = None
    settings.vision_model = CODER
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    server = LMStudio(loaded=[CHAT])
    _serve(monkeypatch, server)
    reader = _reader(settings, server)
    reader.read(_packet())
    assert local_llm.use_chat_model(settings, CODER) == ""
    server.asked.clear()
    reader.read(_packet())
    assert set(server.asked) == {CODER}
