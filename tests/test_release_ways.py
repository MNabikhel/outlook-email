"""Every way a held email can stop being held, one row each: unasked it is refused and the mail stays held, asked it
works. And every route that changes something is listed here, so a new one fails until someone says whether it can let
held mail go."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import cli, fraud, web
from test_same_bill import read
from test_vendor_page import HELD
from test_vendors import mail, ours  # noqa: F401 (a fixture)

PAGE = {"X-CloseDesk": "1"}
SENDER = "ar@summitelectric.com"
DOMAIN = "summitelectric.com"

# Routes that can let held mail go. Each has a row in WAYS.
CAN_RELEASE = {
    "/inbox/{email_id}/fraud",
    "/api/mail/{email_id}/fraud",
    "/inbox/{email_id}/correct",
    "/api/mail/{email_id}/category",
    "/lessons/{correction_id}/forget",
    "/api/lessons/{correction_id}/forget",
    "/fraud/domain",
    "/fraud/domain/remove",
    "/fraud/sender/remove",
    "/fraud/trust/restore",
}

# Routes that change something and can't: none of them gives a verdict, changes whom you trust or takes a lesson back.
# What they file again stays held (sort_again keeps every hold).
CANNOT_RELEASE = {
    # one email
    "/inbox/{email_id}/done", "/api/mail/{email_id}/done", "/api/mail/{email_id}/keep-to-pay", "/inbox/{email_id}/later", "/api/mail/{email_id}/later",
    "/inbox/{email_id}/copy", "/api/mail/{email_id}/copy", "/inbox/{email_id}/needs-me", "/api/mail/{email_id}/needs-me",
    "/inbox/{email_id}/index", "/inbox/{email_id}/findings/clear", "/api/mail/{email_id}/findings/clear",
    "/inbox/{email_id}/open", "/inbox/{email_id}/draft", "/inbox/{email_id}/coding/confirm",
    "/inbox/{email_id}/coding/revise", "/api/mail/{email_id}/coding", "/inbox/{email_id}/statement",
    "/api/mail/{email_id}/statement", "/inbox/{email_id}/files/{n}/vision", "/api/mail/{email_id}/files/{n}/vision",
    "/api/mail/{email_id}/files/{n}/pages/{p}/fixes", "/api/mail/{email_id}/files/{n}/pages/{p}/fixes/{fix_id}/undo",
    "/api/mail/{email_id}/related/look",
    # lists, tasks, bills, month end
    "/today/filed/done", "/api/today/filed/done", "/actions/{action_id}/complete", "/actions/{action_id}/reopen",
    "/api/tasks/{action_id}", "/bills/pay", "/api/bills/pay", "/bills/{email_id}/mark", "/api/bills/mark",
    "/bills/old/done", "/api/bills/old/done", "/month-end/mark", "/api/month-end/mark",
    # the first set-up: its answers, and an email put into the drop folder (read as any other there)
    "/api/setup", "/api/setup/mail", "/setup/close",
    # a payment run marks bills done or puts them back, and held mail can't be in one
    "/api/pay-runs", "/api/pay-runs/{n}/{act}",
    # reading and sorting mail again
    "/sort-again", "/api/sort-again", "/process", "/api/process", "/process/stop", "/api/process/stop", "/folder/ingest",
    "/api/outlook/sync", "/demo/reload", "/api/settings/sample", "/digest/rebuild", "/api/digest/rebuild",
    # chat
    "/chat", "/chat/stop", "/chat/wait", "/chat/step-back", "/chats", "/chats/{chat_id}/step-back-closed",
    "/chats/{chat_id}/delete", "/chats/{chat_id}/files", "/chats/{chat_id}/files/{n}/delete", "/chats/{chat_id}/files/restore",
    "/chat/waiting/stop", "/chat/waiting/told",  # "Don't wait", and an answer that was seen: change only what the chat keeps with its own answer
    # Undo of a removal that changes nothing about who is trusted
    "/inbox/{email_id}/findings/restore", "/api/mail/{email_id}/findings/restore", "/api/mail/{email_id}/files/{n}/pages/{p}/fixes/restore",
    # files, settings, set-up
    "/files-not-read/ok", "/api/files-not-read/ok", "/files-not-read/open", "/drop-folder/open", "/coding/check",
    "/api/coding/check", "/coding/open", "/api/backup", "/api/update", "/api/update/question",
    "/settings/timezone", "/api/settings/timezone", "/settings/vision", "/api/settings/vision",
    "/settings/table-finder", "/api/settings/table-finder", "/settings/chat-model", "/api/settings/chat-model",
    "/settings/chat-model/keep", "/api/settings/chat-model/keep", "/settings/model-wait", "/api/settings/model-wait",
    "/settings/index", "/api/settings/index", "/settings/context", "/api/settings/context", "/settings/step-back",
    "/api/settings/step-back", "/settings/update", "/settings/graph-sign-in", "/api/settings/graph-sign-in",
    "/settings/shortcut", "/api/settings/shortcut", "/settings/colors", "/api/settings/colors", "/settings/text-size",
    "/api/settings/text-size", "/settings/profile", "/api/settings/profile", "/api/settings/outlook",
    "/api/settings/outlook/connect", "/api/settings/outlook/disconnect", "/api/settings/outlook/calendar",
    "/api/settings/outlook/check", "/api/setup/outlook",
    # files dropped on the page: put in the drop folder, and read as that folder is
    "/api/mail/drop",
    # the local model getting ready (it reads the mail that waits as Process new mail does, held mail left out:
    # test_model_ready_faults.py)
    "/settings/lm-studio", "/api/settings/lm-studio", "/api/setup/model",
}


# Held for asking to change bank details and no more, which trusting the whole domain is enough to lift.
MILD = "Our bank details have changed. Please use the new account from now on."


def _held(store, settings, client, body=HELD) -> str:
    mail(store, settings, "SE-2299", subject="New bank details", body=body)
    (email,) = store.list_emails()
    assert fraud.attachments_locked(email)
    return email.id


def _held_mildly(store, settings, client) -> str:
    return _held(store, settings, client, MILD)


def _held_and_ordinary(store, settings, client) -> tuple[str, str]:
    """A held email, and an ordinary one from the same sender to answer from."""
    held = _held(store, settings, client)
    mail(store, settings, "SE-2300")
    other = next(e.id for e in store.list_emails() if e.id != held)
    assert not fraud.attachments_locked(store.get_email(other))
    return held, other


def _held_by_a_report(scope):
    def setup(store, settings, client) -> str:
        mail(store, settings, "SE-2300")
        (email,) = store.list_emails()
        fraud.record_fraud_verdict(store, settings, email.id, verdict="fraud", scope=scope)
        fraud.finish_rechecks(store, settings)
        assert fraud.attachments_locked(store.get_email(email.id))
        # Only the report holds it: the answer on the email itself is taken back, the report stays.
        stored = store.get_email(email.id)
        stored.flags = [flag for flag in stored.flags if flag != "fraud_confirmed"]
        store.upsert_email(stored)
        return email.id

    return setup


def _held_by_a_lesson(store, settings, client) -> tuple[str, str]:
    who = "Pat Lee <pat@lumen-supply.example>"
    body = "Hello,\nPlease see the note about how we are paid from now on, and the form.\n"
    first = read(store, settings, "a", sender=who, body=body)
    said = {"category": "payment_instruction_change", "reason": "This is how they ask for a change of bank"}
    assert client.post(f"/api/mail/{first}/category", json=said).status_code == 200
    second = read(store, settings, "b", sender=who, body=body, hours=4)
    assert fraud.attachments_locked(store.get_email(second))
    (lesson,) = store.list_corrections()
    return second, lesson["id"]


FORM = "form"


def _verdict(kind, scope, *, from_other=False):
    setup = _held_and_ordinary if from_other else _held

    def build(store, settings, client):
        made = setup(store, settings, client)
        held, answered = made if from_other else (made, made)
        address = f"/inbox/{answered}/fraud" if kind == FORM else f"/api/mail/{answered}/fraud"
        return held, kind, address, {"choice": f"safe:{scope}"}

    return build


def _category(kind):
    def build(store, settings, client):
        held = _held(store, settings, client)
        address = f"/inbox/{held}/correct" if kind == FORM else f"/api/mail/{held}/category"
        return held, kind, address, {"category": "vendor_statement", "reason": "It is their statement"}

    return build


def _lesson(kind):
    def build(store, settings, client):
        held, lesson = _held_by_a_lesson(store, settings, client)
        address = f"/lessons/{lesson}/forget" if kind == FORM else f"/api/lessons/{lesson}/forget"
        return held, kind, address, {}

    return build


def _list(setup, address, data):
    def build(store, settings, client):
        made = setup(store, settings, client)
        return made, FORM, address, data

    return build


def _removed(kind, value):
    """Trusted, its held mail not checked again since, then taken off the list: what Undo would put back."""

    def build(store, settings, client):
        held = _held_mildly(store, settings, client)
        store.set_trust(kind, value, "safe", source="you")
        gone = client.post(f"/fraud/{kind}/remove", data={kind: value}, follow_redirects=False).headers["location"]
        fraud.finish_rechecks(store, settings)
        assert fraud.attachments_locked(store.get_email(held)) and not store.trust_entries()
        return held, FORM, "/fraud/trust/restore", {"token": gone.rsplit("take=", 1)[1]}

    return build


# name: (route, build -> (the held email, how it is sent, address, what is sent without the yes))
WAYS = {
    **{f"{'classic' if kind == FORM else 'workspace'}: Not fraud, {scope}": (
        "/inbox/{email_id}/fraud" if kind == FORM else "/api/mail/{email_id}/fraud", _verdict(kind, scope))
       for kind in (FORM, "json") for scope in ("email", "sender", "domain")},
    **{f"{'classic' if kind == FORM else 'workspace'}: trust the {scope} from another email": (
        "/inbox/{email_id}/fraud" if kind == FORM else "/api/mail/{email_id}/fraud", _verdict(kind, scope, from_other=True))
       for kind in (FORM, "json") for scope in ("sender", "domain")},
    "classic: another category": ("/inbox/{email_id}/correct", _category(FORM)),
    "workspace: another category": ("/api/mail/{email_id}/category", _category("json")),
    "classic: remove a lesson": ("/lessons/{correction_id}/forget", _lesson(FORM)),
    "workspace: remove a lesson": ("/api/lessons/{correction_id}/forget", _lesson("json")),
    "fraud page: trust a domain": ("/fraud/domain", _list(_held_mildly, "/fraud/domain", {"domain": DOMAIN})),
    "fraud page: remove a reported domain": ("/fraud/domain/remove", _list(_held_by_a_report("domain"), "/fraud/domain/remove", {"domain": DOMAIN})),
    "fraud page: trust a reported domain": ("/fraud/domain", _list(_held_by_a_report("domain"), "/fraud/domain", {"domain": DOMAIN})),
    "fraud page: remove a reported sender": ("/fraud/sender/remove", _list(_held_by_a_report("sender"), "/fraud/sender/remove", {"sender": SENDER})),
    "fraud page: put a trusted domain back": ("/fraud/trust/restore", _removed("domain", DOMAIN)),
    "fraud page: put a trusted sender back": ("/fraud/trust/restore", _removed("sender", SENDER)),
}


def _send(client, kind, address, data):
    if kind == FORM:
        return client.post(address, data=data, follow_redirects=False)
    return client.post(address, json=data)


def _refused(kind, response) -> bool:
    if kind != FORM:
        return response.status_code == 400
    if response.status_code == 400:  # the category form answers a refusal with the reason
        return "held as possible payment fraud" in response.text
    where = response.headers.get("location", "")
    return "fraud-held-now" in where or "correct-held" in where


def _locked(store, email_id) -> bool:
    return fraud.attachments_locked(store.get_email(email_id))


@pytest.mark.parametrize("unasked", ["nothing said", "said it did not ask"])
@pytest.mark.parametrize("way", WAYS)
def test_unasked_it_is_refused_and_the_mail_stays_held(store, ours, way, unasked):  # noqa: F811
    client = TestClient(web.create_app(ours, store), headers=PAGE)
    held, kind, address, data = WAYS[way][1](store, ours, client)
    if unasked == "said it did not ask":
        data = {**data, "release": "0" if kind == FORM else False}
    trusted = store.trust_entries()
    response = _send(client, kind, address, data)
    assert _refused(kind, response), (response.status_code, response.headers.get("location"), response.text[:300])
    assert _locked(store, held) and store.trust_entries() == trusted


@pytest.mark.parametrize("way", WAYS)
def test_asked_it_lets_the_mail_go(store, ours, way):  # noqa: F811
    client = TestClient(web.create_app(ours, store), headers=PAGE)
    held, kind, address, data = WAYS[way][1](store, ours, client)
    response = _send(client, kind, address, {**data, "release": "1" if kind == FORM else True})
    assert response.status_code == (303 if kind == FORM else 200) and not _refused(kind, response)
    fraud.finish_rechecks(store, ours)
    assert not _locked(store, held)


@pytest.mark.parametrize("choice", ["fraud", "fraud:email", "fraud:sender", "fraud:domain"])
def test_saying_it_is_fraud_needs_no_question_and_keeps_it_held(store, ours, choice):  # noqa: F811
    client = TestClient(web.create_app(ours, store), headers=PAGE)
    held = _held(store, ours, client)
    assert client.post(f"/api/mail/{held}/fraud", json={"choice": choice}).status_code == 200
    assert _locked(store, held)


def test_every_route_that_changes_something_says_whether_it_can_release(store, settings):
    app = web.create_app(settings, store)

    def walk(routes):
        for route in routes:
            inner = getattr(route, "original_router", None)
            if inner is not None:  # a router included whole
                yield from walk(inner.routes)
            elif {"POST", "PUT", "PATCH", "DELETE"} & set(getattr(route, "methods", None) or ()):
                yield route.path

    found = set(walk(app.routes))
    assert not CAN_RELEASE & CANNOT_RELEASE
    assert found - CAN_RELEASE - CANNOT_RELEASE == set(), "say here whether these can let held mail go"
    assert CAN_RELEASE | CANNOT_RELEASE == found, "listed here and no longer there"
    assert CAN_RELEASE == {route for route, _build in WAYS.values()}, "a way that can release needs a row in WAYS"


# The ones about one email or its sorting, pressed on a held email with nothing said: it stays held.
PRESSED = [
    "/inbox/{}/done", "/inbox/{}/done?undo=1", "/api/mail/{}/done", "/inbox/{}/later", "/api/mail/{}/later",
    "/inbox/{}/copy", "/api/mail/{}/copy", "/inbox/{}/needs-me", "/api/mail/{}/needs-me", "/inbox/{}/index",
    "/inbox/{}/findings/clear", "/api/mail/{}/findings/clear", "/inbox/{}/findings/restore", "/api/mail/{}/findings/restore", "/inbox/{}/coding/confirm", "/inbox/{}/coding/revise",
    "/api/mail/{}/coding", "/inbox/{}/statement", "/api/mail/{}/statement", "/bills/{}/mark", "/api/mail/{}/related/look",
    "/sort-again", "/api/sort-again", "/digest/rebuild",
]


@pytest.mark.parametrize("address", PRESSED)
def test_nothing_else_lets_it_go(store, ours, address):  # noqa: F811
    client = TestClient(web.create_app(ours, store), headers=PAGE, raise_server_exceptions=False)
    held = _held(store, ours, client)
    for sent in ({"json": {"answer": "yes", "release": True}}, {"data": {"answer": "yes", "release": "1"}}):
        response = client.post(address.format(held), follow_redirects=False, **sent)
        assert response.status_code < 500
    assert _locked(store, held)


@pytest.mark.parametrize("report", [False, True])
def test_the_command_line_does_not_release_unasked(store, ours, monkeypatch, capsys, report):  # noqa: F811
    client = TestClient(web.create_app(ours, store))
    held = (_held_by_a_report("domain") if report else _held_mildly)(store, ours, client)
    monkeypatch.setattr(cli, "load_settings", lambda: ours)
    command = ["trust", DOMAIN, *(["--remove"] if report else [])]
    trusted = store.trust_entries()
    assert cli.main(command) == 2
    assert "--checked-by-phone" in capsys.readouterr().out
    assert _locked(store, held) and store.trust_entries() == trusted
    assert cli.main([*command, "--checked-by-phone"]) == 0
    assert not _locked(store, held)


def test_held_mail_is_found_however_much_there_is(store, ours, monkeypatch):  # noqa: F811
    """The question is asked for the oldest held email too, not only for the latest thousand."""
    from controller_inbox import services

    asked = []
    monkeypatch.setattr(store, "list_emails", lambda **kwargs: asked.append(kwargs) or [])
    services.held_from(store, "domain", DOMAIN)
    assert asked == [{"held": True, "limit": -1}]
