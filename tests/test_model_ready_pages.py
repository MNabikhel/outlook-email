"""Settings on the local model getting ready by itself (model_ready.py): what both views are given and how the two
choices are saved. On a made-up computer (stand_in_lm_studio.py): no real LM Studio is looked at or started."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from stand_in_lm_studio import GB, SMALL, Computer, finish

from controller_inbox import model_roles, web

PAGE = {"X-CloseDesk": "1"}


@pytest.fixture
def app(settings, store, monkeypatch):
    settings.llm, settings.llm_base_url = None, "http://127.0.0.1:1234/v1"
    settings.ensure_data_dir()
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 16 * GB)
    pc = Computer(monkeypatch)
    app = web.create_app(settings, store)
    app.state.pc, app.state.model_ready._sleep, app.state.model_ready._clock = pc, pc.wait, pc.clock
    return app


@pytest.fixture
def client(app):
    return TestClient(app)


def _model_part(client) -> str:
    page = client.get("/settings").text
    return page[page.index('class="panel llm-card"') :]


def test_the_button_opens_it_and_the_model_is_then_ready(app, client):
    closed = client.get("/api/setup/model", headers=PAGE).json()
    assert closed["state"] == "closed" and closed["action"] == {"id": "start", "label": "Start LM Studio"}
    client.post("/api/setup/model", json={"do": closed["action"]["id"]}, headers=PAGE)
    assert finish(app.state.model_ready)["state"] == "ready" and app.state.pc.log == ["opened", "server"]
    assert client.get("/api/settings?recheck=1", headers=PAGE).json()["model"]["active"]
    refused = client.post("/api/setup/model", json={"do": "format the disk"}, headers=PAGE)
    assert refused.status_code == 400 and refused.json()["detail"] == "CloseDesk doesn't know that step."


def test_the_choices_are_saved_from_the_workspace(client):
    assert client.get("/api/settings", headers=PAGE).json()["lm_studio"] == {"shown": True, "auto": True, "window": True}
    assert client.post("/api/settings/lm-studio", json={"window": False}, headers=PAGE).status_code == 200
    assert client.get("/api/settings", headers=PAGE).json()["lm_studio"] == {"shown": True, "auto": True, "window": False}
    for wrong in ({}, {"auto": "no"}):
        assert client.post("/api/settings/lm-studio", json=wrong, headers=PAGE).status_code == 400


def test_the_classic_form_saves_them_and_says_so_there(app, client):
    was = {"auto_was": "1", "window_was": "1"}
    page = client.post("/settings/lm-studio", data={**was, "auto": "1"}).text
    form = page[page.index('id="lm-studio"') :]
    form = form[: form.index("</form>")]
    assert "It counts from the next time LM Studio is started." in form and form.count("checked") == 1
    assert (app.state.model_ready.auto, app.state.model_ready.window) == (True, False)


def test_a_classic_page_left_open_doesnt_undo_a_change_made_since(app, client):
    app.state.model_ready.choose(auto=False)
    client.post("/settings/lm-studio", data={"auto_was": "1", "window_was": "1", "auto": "1"})
    assert (app.state.model_ready.auto, app.state.model_ready.window) == (False, False)


def test_the_classic_page_no_longer_sends_anyone_to_the_developer_tab(client):
    part = _model_part(client)
    assert "Developer tab" not in part and "Start server" not in part
    assert "No local model is running." in part and "all work without one" in part
    assert part.count("Open LM Studio when CloseDesk opens") == part.count("Show LM Studio's window") == 1
    assert "It was started hidden." in part


def test_the_page_waits_for_no_look_at_lm_studio(app, client, monkeypatch):
    """The look can take three seconds on Windows: the page asks for it once it is drawn."""
    monkeypatch.setattr(app.state.model_ready, "view", lambda **_: pytest.fail("the page looked before it was drawn"))
    assert client.get("/settings").status_code == client.get("/api/settings", headers=PAGE).status_code == 200


@pytest.mark.parametrize("off", [True, False], ids=["turned off", "on another computer"])
def test_nothing_to_choose_when_lm_studio_isnt_closedesks_to_open(settings, client, off):
    if off:
        settings.llm = False
    else:
        settings.llm_base_url = "http://10.1.2.3:1234/v1"
    part = _model_part(client)
    assert "Open LM Studio when CloseDesk opens" not in part and ('id="model-live"' not in part) == off
    assert client.get("/api/settings", headers=PAGE).json()["lm_studio"]["shown"] is False


def test_a_model_that_answers_is_said_once(app, client):
    app.state.model_ready.start()
    finish(app.state.model_ready)
    part = _model_part(client)
    assert f"Local model ready: {SMALL}" in part
    box = part[part.index('id="model-live"') :]
    assert box[: box.index(">")].endswith("hidden")


def test_not_now_in_the_set_up_is_a_no_to_a_download_that_waits(app, client):
    from controller_inbox import model_choice

    keeper, offered = app.state.model_ready, model_choice.SUGGESTED[0]
    for step, answer, kept in (("calendar", "later", True), ("model", "yes", True), ("model", "later", False)):
        keeper._keep_download({"id": offered.id, "name": offered.name, "gb": offered.gb})
        assert client.post("/api/setup", json={"step": step, "answer": answer}, headers=PAGE).status_code == 200
        assert bool(keeper._kept_download()) == kept
