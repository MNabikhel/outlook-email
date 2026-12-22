"""A verdict on a sender or a whole domain with a lot of mail: held at once when it is fraud, checked again beside the
pages, and finished by the next run when CloseDesk was closed before it was done."""

import threading
import time

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fraud, overnight
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app

PAGE = {"X-CloseDesk": "1"}


@pytest.fixture
def few(monkeypatch):
    """Three emails are much mail here."""
    monkeypatch.setattr(fraud, "RECHECK_NOW", 2)
    monkeypatch.setattr(fraud, "_KEEP_EVERY", 1)


@pytest.fixture
def vendor(store, settings, as_of_now):
    ids = []
    for n in range(6):
        raw = RawMessage(
            id=f"v{n}", subject=f"Invoice INV-70{n}", sender_name="Dana", sender_email="dana@vendor.example",
            received_at=as_of_now, body_text=f"Please pay invoice INV-70{n} for $1,2{n}0.00 by September 30, 2026.",
            body_preview="", has_attachments=False, outlook_importance="normal", is_read=False, conversation_id=f"c{n}",
            internet_message_id=f"<v{n}@vendor.example>", attachments=[],
        )
        ids.append(process_message(raw, store, settings, now=as_of_now).id)
    return ids


def held(store) -> list[str]:
    return [email_id for email_id in ("v0", "v1", "v2", "v3", "v4", "v5") if fraud.attachments_locked(store.get_email(email_id))]


def stop_after(monkeypatch, n):
    """CloseDesk is closed once ``n`` more emails were checked again."""
    real, seen = fraud.reassess_email, []

    def reassess(store, settings, email, **kwargs):
        if len(seen) == n:
            raise KeyboardInterrupt
        seen.append(email.id)
        return real(store, settings, email, **kwargs)

    monkeypatch.setattr(fraud, "reassess_email", reassess)
    return seen, lambda: monkeypatch.setattr(fraud, "reassess_email", real)


def test_a_reported_domain_is_held_whole_though_closedesk_closes_halfway(store, settings, vendor, few, monkeypatch, as_of_now):
    seen, open_again = stop_after(monkeypatch, 3)
    with pytest.raises(KeyboardInterrupt):
        fraud.record_fraud_verdict(store, settings, "v0", verdict="fraud", scope="domain", now=as_of_now)
    assert held(store) == vendor, "none opens or reaches the model, checked again or not"
    assert fraud.rechecks_waiting(store)
    open_again()
    overnight.checked_again(store, settings, as_of_now)
    assert not fraud.rechecks_waiting(store) and held(store) == vendor
    for email_id in vendor:
        email = store.get_email(email_id)
        assert store.fraud_check(email_id)["level"] == "high" and "reported_sender" in email.flags
        assert not [task for task in email.actions if task.title.startswith("Enter")], "filed as held, tasks and all"


def test_the_next_run_goes_on_where_it_stopped(store, settings, vendor, few, monkeypatch, as_of_now):
    _, open_again = stop_after(monkeypatch, 4)  # the email itself, then v0 to v2
    with pytest.raises(KeyboardInterrupt):
        fraud.record_fraud_verdict(store, settings, "v0", verdict="safe", scope="domain", now=as_of_now)
    open_again()
    seen, _ = stop_after(monkeypatch, 99)
    monkeypatch.setattr(fraud, "recheck_passed_on", lambda *args, **kwargs: None)
    overnight.run_overnight(store, settings, sync_graph=False, now=as_of_now)
    assert "v5" in seen and "v0" not in seen and not fraud.rechecks_waiting(store)


def test_a_second_thought_lets_go_of_what_was_held_at_once(store, settings, vendor, few, monkeypatch, as_of_now):
    fraud.record_fraud_verdict(store, settings, "v0", verdict="fraud", scope="domain", now=as_of_now, wait=False)
    assert held(store) == vendor
    fraud.set_domain_trust(store, settings, "vendor.example", remove=True, now=as_of_now, wait=False)
    fraud.finish_rechecks(store, settings, now=as_of_now)
    assert held(store) == ["v0"], "the one email reported itself stays so"
    assert not fraud.rechecks_waiting(store)


def test_an_email_that_cant_be_checked_stays_held_and_the_others_are_done(store, settings, vendor, monkeypatch, as_of_now):
    real = fraud.reassess_email

    def reassess(store, settings, email, **kwargs):
        if email.id == "v3":
            raise ValueError("odd")
        return real(store, settings, email, **kwargs)

    monkeypatch.setattr(fraud, "reassess_email", reassess)
    fraud.record_fraud_verdict(store, settings, "v0", verdict="fraud", scope="domain", now=as_of_now)
    assert held(store) == vendor and not fraud.rechecks_waiting(store)
    assert store.fraud_check("v5")["level"] == "high"


@pytest.mark.parametrize("busy", [False, True], ids=["idle", "while a run is going"])
def test_the_click_answers_and_the_pages_go_on_meanwhile(store, settings, vendor, few, monkeypatch, busy):
    go, real = threading.Event(), fraud._recheck_one

    def slow(*args, **kwargs):
        assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(fraud, "_recheck_one", slow)
    app = create_app(settings, store)
    if busy:
        assert app.state.job.start(lambda progress: go.wait(20) and {})
    with TestClient(app) as client:
        reply = client.post("/api/mail/v0/fraud", json={"choice": "fraud:domain"}, headers=PAGE).json()
        assert "carry on meanwhile" in reply["message"]
        assert held(store) == vendor
        assert client.get("/api/state", headers=PAGE).status_code == 200
        if not busy:
            assert client.get("/process/status").json()["stage"] in ("starting", "rechecking")
        go.set()
        for _ in range(200):
            if not fraud.rechecks_waiting(store) and app.state.job.snapshot()["state"] != "running":
                break
            time.sleep(0.05)
        assert not fraud.rechecks_waiting(store)
        assert store.fraud_check("v5")["level"] == "high"
        if not busy:
            assert "checked for fraud again" in client.get("/").text


def test_a_few_emails_are_checked_before_the_click_answers(store, settings, vendor):
    with TestClient(create_app(settings, store)) as client:
        sent = client.post("/fraud/domain", data={"domain": "vendor.example", "verdict": "fraud"}, follow_redirects=False)
    assert sent.headers["location"] == "/fraud?notice=trust-reported"
    assert held(store) == vendor and not fraud.rechecks_waiting(store)
