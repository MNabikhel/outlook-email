"""Microsoft 365's sign-in runs out: a run in the background never waits for one, and both views say it is needed."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

import httpx
import pytest
import requests

from controller_inbox import cli, graph, overnight, services

PAGE = {"X-CloseDesk": "1"}
NOW = datetime(2026, 10, 20, 15, tzinfo=timezone.utc)


class Expired:
    """MSAL with a saved sign-in that has run out."""

    asked = 0

    def __init__(self, *args, **kwargs):
        pass

    def get_accounts(self):
        return [{"username": "maya@taz.com"}]

    def acquire_token_silent(self, scopes, account):
        return None

    def initiate_device_flow(self, scopes):
        Expired.asked += 1
        return {"user_code": "ABC", "message": "To sign in, use a web browser"}

    def acquire_token_by_device_flow(self, flow):
        return {"access_token": "token"}


@pytest.fixture
def expired(settings, monkeypatch):
    settings.azure_client_id = "configured"
    monkeypatch.setattr(graph.msal, "PublicClientApplication", Expired)
    monkeypatch.setattr(Expired, "asked", 0)


def test_a_run_never_waits_for_a_sign_in_and_says_one_is_needed(store, settings, expired):
    result = overnight.run_overnight(store, settings, sync_outlook=False, now=NOW)
    assert Expired.asked == 0
    assert result["graph_note"] == graph.SIGN_IN and "sign in again" in graph.SIGN_IN
    (shown,) = services.not_read(store, settings)
    assert shown["text"] == graph.SIGN_IN


def test_process_new_mail_reads_microsoft_365_too(store, settings, expired):
    class Job:
        stopping = False

        def start(self, run, **_kwargs):
            self.result = run(None)
            return True

    job = Job()
    services.start_processing(store, settings, job)
    assert job.result["graph_note"] == graph.SIGN_IN


def test_both_views_say_so_until_it_is_read_again(client, store, settings, expired, monkeypatch):
    overnight._sync_graph(store, settings, NOW)
    assert client.get("/api/state", headers=PAGE).json()["not_read"][0]["text"] == graph.SIGN_IN
    assert client.get("/api/settings", headers=PAGE).json()["graph_note"] == graph.SIGN_IN
    for page in ("/", "/settings"):
        assert "needs you to sign in again" in client.get(page).text, page

    class Mailbox:
        def list_messages(self, received_after=None):
            return []

    monkeypatch.setattr(cli, "_graph_mailbox", lambda _settings: Mailbox())
    overnight._sync_graph(store, settings, NOW)
    assert client.get("/api/state", headers=PAGE).json()["not_read"] == [] and "sign in again" not in client.get("/").text


def test_the_sign_in_command_asks_for_one(settings, expired, monkeypatch, capsys):
    client = cli._graph_mailbox(settings, interactive=True).client
    assert client.acquire_token() == "token" and Expired.asked == 1
    assert "To sign in" in capsys.readouterr().out


# Signing in from Settings: nobody using CloseDesk sees a terminal ------------------------------------------------


class Asked(Expired):
    """Microsoft gives a code, and answers once it was typed there."""

    typed = threading.Event()
    answer = {"access_token": "token", "id_token_claims": {"preferred_username": "maya@taz.com"}}

    def initiate_device_flow(self, scopes):
        return {"user_code": "ABCD-1234", "verification_uri": "https://microsoft.com/devicelogin", "message": "To sign in ...", "expires_at": 9e12}

    def acquire_token_by_device_flow(self, flow):
        assert self.typed.wait(20)
        return self.answer


@pytest.fixture
def asked(settings, monkeypatch):
    settings.azure_client_id = "configured"
    monkeypatch.setattr(graph.msal, "PublicClientApplication", Asked)
    monkeypatch.setattr(Asked, "typed", threading.Event())
    yield Asked
    Asked.typed.set()


def ended(client) -> dict:
    until = time.monotonic() + 20
    while (now := client.get("/api/settings/graph-sign-in", headers=PAGE).json())["state"] == "waiting":
        assert time.monotonic() < until
        time.sleep(0.02)
    return now


def test_settings_signs_in_with_a_code_and_says_when_it_is_done(client, store, settings, asked):
    store.set_state(overnight.GRAPH_NOTE_KEY, graph.SIGN_IN)
    assert "Sign in to Microsoft 365" in graph.SIGN_IN and "python" not in graph.SIGN_IN
    assert "Sign in to Microsoft 365</button>" in client.get("/settings").text
    assert client.post("/api/settings/graph-sign-in", headers=PAGE).status_code == 200
    shown = client.get("/api/settings", headers=PAGE).json()["graph_sign_in"]
    assert (shown["state"], shown["code"], shown["url"]) == ("waiting", "ABCD-1234", "https://microsoft.com/devicelogin")
    page = client.get("/settings").text
    assert "ABCD-1234" in page and 'href="https://microsoft.com/devicelogin"' in page
    asked.typed.set()
    now = ended(client)
    assert now["state"] == "done" and "as maya@taz.com" in now["said"] and not now["code"]
    assert services.not_read(store, settings) == []
    assert "as maya@taz.com" in client.get("/settings").text


def test_the_classic_button_asks_for_a_code_too(client, asked):
    page = client.post("/settings/graph-sign-in", headers={"origin": "http://testserver"})
    assert "ABCD-1234" in page.text


@pytest.mark.parametrize("error, said", [("expired_token", "wasn't finished in time"), ("access_denied", "ask your IT team")])
def test_a_sign_in_that_isnt_finished_changes_nothing_and_says_so(client, store, asked, monkeypatch, error, said):
    store.set_state(overnight.GRAPH_NOTE_KEY, graph.SIGN_IN)
    monkeypatch.setattr(asked, "answer", {"error": error, "error_description": "AADSTS70020: ..."})
    client.post("/api/settings/graph-sign-in", headers=PAGE)
    asked.typed.set()
    now = ended(client)
    assert now["state"] == "failed" and said in now["said"] and "AADSTS" not in now["said"]
    assert store.get_state(overnight.GRAPH_NOTE_KEY) == graph.SIGN_IN


def test_without_microsoft_set_up_or_with_its_own_secret_there_is_no_button(client, settings):
    assert "Sign in to Microsoft 365</button>" not in client.get("/settings").text
    settings.azure_client_id, settings.azure_client_secret = "configured", "secret"
    assert "Sign in to Microsoft 365</button>" not in client.get("/settings").text


@pytest.mark.parametrize(
    "wrong, said",
    [
        (httpx.ConnectError("[Errno 11001] getaddrinfo failed"), graph.NOT_REACHED),
        (requests.ConnectionError("HTTPSConnectionPool(host='login.microsoftonline.com')"), graph.NOT_REACHED),
        (graph.GraphError('Graph 401: {"error":{"code":"InvalidAuthenticationToken"}}', 401), graph.SIGN_IN),
        (graph.GraphError('Graph 403: {"error":{"code":"ErrorAccessDenied"}}', 403), graph.NOT_ALLOWED),
        (graph.GraphError("Graph 503: <html>", 503), graph.NOT_NOW),
        (KeyError("value"), graph.NOT_READ),
    ],
)
def test_why_microsoft_365_wasnt_read_is_said_in_plain_words(store, settings, monkeypatch, wrong, said):
    settings.azure_client_id = "configured"
    monkeypatch.setattr(cli, "_graph_mailbox", lambda _settings: (_ for _ in ()).throw(wrong))
    assert overnight._sync_graph(store, settings, NOW) == (0, said)
