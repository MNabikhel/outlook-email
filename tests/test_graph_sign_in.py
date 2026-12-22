"""Microsoft 365's sign-in runs out: a run in the background never waits for one, and both views say it is needed."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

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
