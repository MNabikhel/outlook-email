"""Microsoft 365's sign-in runs out: a run in the background never waits for one, and both views say it is needed."""

from __future__ import annotations

import base64
import json
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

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


# Whose mail is read, and for how long the page says what became of a sign-in ------------------------------------


class MicrosoftWeb:
    """Microsoft's answers to MSAL itself: whoever ``person`` is signs in at once, and a kept sign-in has run out."""

    person = "maya"

    def get(self, url, **_kwargs):
        base = "https://login.microsoftonline.com/common/oauth2/v2.0"
        return self.reply({
            "tenant_discovery_endpoint": base, "metadata": [], "issuer": "https://login.microsoftonline.com/common/v2.0",
            "authorization_endpoint": f"{base}/authorize", "token_endpoint": f"{base}/token",
            "device_authorization_endpoint": f"{base}/devicecode",
        })

    def post(self, url, data=None, **_kwargs):
        if url.endswith("/devicecode"):
            return self.reply({"user_code": "ABCD", "device_code": "d", "verification_uri": graph.SIGN_IN_PAGE, "message": "", "expires_in": 900, "interval": 1})
        if (data or {}).get("grant_type") == "refresh_token":
            return self.reply({"error": "invalid_grant"}, 400)
        now, part = int(time.time()), lambda said: base64.urlsafe_b64encode(json.dumps(said).encode()).decode().rstrip("=")
        claims = {"iss": "https://login.microsoftonline.com/t/v2.0", "aud": "configured", "sub": self.person, "oid": self.person, "tid": "t",
                  "exp": now + 3600, "iat": now, "nbf": now, "preferred_username": f"{self.person}@taz.com"}
        return self.reply({
            "access_token": f"for {self.person}", "refresh_token": f"later {self.person}", "expires_in": self.lasts, "token_type": "Bearer",
            "scope": "Mail.Read User.Read openid profile offline_access",
            "id_token": f"{part({'alg': 'none'})}.{part(claims)}.x", "client_info": part({"uid": self.person, "utid": "t"}),
        })

    lasts = 3600

    @staticmethod
    def reply(said, status=200):
        return SimpleNamespace(status_code=status, text=json.dumps(said), headers={}, raise_for_status=lambda: None)


@pytest.fixture
def microsoft(settings, monkeypatch):
    web, real = MicrosoftWeb(), graph.msal.PublicClientApplication
    settings.azure_client_id = "configured"
    monkeypatch.setattr(graph.msal, "PublicClientApplication", lambda *a, **k: real(*a, http_client=web, **k))
    return web


def test_the_mail_read_is_of_whoever_signed_in_last(settings, microsoft):
    """Two people's sign-ins kept on this computer: signing in again as the second read the first one's mail still, or
    said to sign in again for good."""
    def signs_in(person, *, terminal=False, lasts=3600):
        microsoft.person, microsoft.lasts = person, lasts
        client = cli._graph_mailbox(settings, interactive=terminal).client
        return client.acquire_token(device_code_printer=lambda _said: None) if terminal else client.finish_sign_in(client.begin_sign_in())

    reads = lambda: cli._graph_mailbox(settings).client.acquire_token()  # noqa: E731
    assert signs_in("maya") == ("maya@taz.com", "") and reads() == "for maya"
    assert signs_in("sam") == ("sam@taz.com", "") and reads() == "for sam"
    # Both kept from before (an older CloseDesk kept them all), and the second one signs in again.
    both = cli._graph_mailbox(settings).client
    microsoft.person = "maya"
    both.app.acquire_token_by_device_flow(both.begin_sign_in())
    both._persist_cache()
    assert len(cli._graph_mailbox(settings).client.app.get_accounts()) == 2
    second = cli._graph_mailbox(settings).client.app.get_accounts()[1]["username"].split("@")[0]
    assert signs_in(second) == (f"{second}@taz.com", "") and reads() == f"for {second}"
    # The terminal's sign-in too: the one kept has run out, and someone else signs in.
    signs_in("maya", lasts=1)
    signs_in("sam", terminal=True)
    assert reads() == "for sam"


def test_a_moment_offline_while_the_code_is_typed_doesnt_lose_the_sign_in(client, asked, monkeypatch):
    calls = []

    def answers(_self, flow):
        calls.append(flow)
        if len(calls) == 1:
            raise requests.ConnectionError("the network went away")
        return asked.answer

    monkeypatch.setattr(asked, "acquire_token_by_device_flow", answers)
    monkeypatch.setattr(graph.time, "sleep", lambda _s: None)
    client.post("/api/settings/graph-sign-in", headers=PAGE)
    assert ended(client)["state"] == "done" and len(calls) == 2


def test_what_became_of_a_sign_in_isnt_said_once_it_is_no_longer_so(client, store, asked):
    asked.typed.set()
    client.post("/api/settings/graph-sign-in", headers=PAGE)
    assert ended(client)["state"] == "done"
    store.set_state(overnight.GRAPH_NOTE_KEY, graph.SIGN_IN)  # it ran out, weeks later
    page = client.get("/settings").text
    assert "needs you to sign in again" in page and "signed in to Microsoft 365" not in page
    assert client.get("/api/settings", headers=PAGE).json()["graph_sign_in"]["said"] == ""
    store.set_state(overnight.GRAPH_NOTE_KEY, "")
    client.post("/api/settings/graph-sign-in", headers=PAGE)
    assert ended(client)["said"]
    store.set_state("last_sync_at", NOW.isoformat())  # the mail that came in was read
    assert "Click Process new mail to read" not in client.get("/settings").text


@pytest.mark.parametrize("wrong", [requests.ConnectionError("getaddrinfo failed"), graph.GraphError("Could not start device login: {}")])
def test_a_sign_in_that_couldnt_start_isnt_said_to_be_tried_again_by_itself(client, asked, monkeypatch, wrong):
    monkeypatch.setattr(asked, "initiate_device_flow", lambda *_a, **_k: (_ for _ in ()).throw(wrong))
    reply = client.post("/api/settings/graph-sign-in", headers=PAGE)
    assert reply.status_code == 502 and "tries again" not in reply.json()["detail"] and "nothing changed" in reply.json()["detail"]


def test_a_set_up_of_its_own_isnt_told_to_click_a_button_it_doesnt_have(settings, monkeypatch):
    settings.azure_client_id, settings.azure_client_secret = "configured", "secret"
    monkeypatch.setattr(graph.msal, "ConfidentialClientApplication", lambda *_a, **_k: SimpleNamespace(acquire_token_for_client=lambda scopes: {"access_token": "t"}))
    monkeypatch.setattr(httpx.Client, "get", lambda *_a, **_k: SimpleNamespace(status_code=401, text="no"))
    with pytest.raises(graph.GraphError) as wrong:
        cli._graph_mailbox(settings).client.get("/users/x/messages")
    assert graph.said(wrong.value) == graph.NOT_ALLOWED
