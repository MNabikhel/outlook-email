"""An email held as possible payment fraud, after its task is ticked or you say it is fraud: a tick never makes it look
settled, and once you have said it is fraud no page asks you to verify it any more."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import services, web
from controller_inbox.fraud import attachments_locked
from helpers import PAGE
from test_fraud import NOW
from test_vendor_page import HELD
from test_vendors import mail

VERIFY = "verify by phone"


def _held(store, settings, days=1):
    email = mail(store, settings, "SE-9999", sender="mallory@summit-zz.example", subject="Bank change", body=HELD, days=days)
    assert attachments_locked(email)
    return email, TestClient(web.create_app(settings, store))


def _api(client, path):
    return client.get(path, headers=PAGE).json()


def _say_fraud(client, email):
    assert client.post(f"/api/mail/{email.id}/fraud", headers=PAGE, json={"choice": "fraud:email"}).status_code == 200


def test_a_ticked_call_leaves_an_old_held_email_listed_and_counted(store, settings):
    """From before the window of new mail, its task ticked: the digest said "nothing is held"."""
    email, client = _held(store, settings, days=40)
    did = client.post(f"/api/tasks/{email.actions[0].id}", headers=PAGE, json={"status": "done"}).json()
    assert did["held"] and not did["closed"]
    found = _api(client, "/api/focus")
    assert found["kpis"]["fraud_alerts"] == 1 == found["today"]["held_off"]
    assert client.post("/api/digest/rebuild", headers=PAGE).status_code == 200
    page = client.get("/digest").text
    assert "nothing is held" not in page and "What is held is on Fraud check" in page
    assert "1 email held as possible payment fraud" in _api(client, "/api/digest")["payload"]["headline"]
    [task] = _api(client, "/api/tasks?status=done")["items"]
    assert task["locked"]
    assert "Held: possible fraud" in client.get("/actions?status=done").text
    assert "Ticking off its phone call doesn&#39;t release it" in client.get(f"/inbox/{email.id}").text.replace("'", "&#39;")


def test_once_you_say_it_is_fraud_nothing_asks_you_to_verify_it(store, settings):
    email, client = _held(store, settings)
    assert client.post("/api/digest/rebuild", headers=PAGE).status_code == 200
    _say_fraud(client, email)
    found = _api(client, "/api/focus")
    [row] = found["focus"]  # still there until Done: "if something was paid already, call your bank"
    assert row["label"] == "Marked as fraud" and row["said_fraud"]
    assert found["kpis"]["fraud_alerts"] == 1
    [alert] = found["alerts"]  # not to be processed until Done, and no longer to be verified
    assert alert["marked_fraud"]
    for url in ("/", "/digest", f"/inbox/{email.id}", f"/preview/{email.id}"):
        page = client.get(url)
        if page.status_code == 200:
            said = page.text.lower()
            assert "until you verify" not in said and "verify by phone using" not in said, url
            assert "do not process — verify by phone</h2>" not in said, url
    assert "Marked as fraud" in client.get("/").text
    assert "Do not process — marked as fraud" in client.get("/digest").text
    assert "Do not pay: verify by phone" not in client.get("/bills").text
    [flagged] = _api(client, "/api/fraud")["flagged"]
    assert flagged["said_fraud"] and flagged["level"] == "high"
    assert "you said it is fraud" in client.get("/fraud").text


def test_an_older_saved_digest_says_the_same(store, settings):
    email, client = _held(store, settings)
    day = services.board_day(store, settings)
    services.write_digest(store, settings, day, NOW)
    services.fraud.record_fraud_verdict(store, settings, email.id, verdict="fraud")  # without writing the digest again
    payload = services.digest_view(store, day, day.isoformat())["payload"]
    [alert] = payload["critical_alerts"]
    assert alert["marked_fraud"] and alert["summary"].startswith("You marked this email as fraud")
    assert [row["label"] for row in payload["focus"]] == ["Marked as fraud"]


def test_marked_as_fraud_and_done_leaves_the_open_lists_and_stays_on_fraud_check(store, settings):
    email, client = _held(store, settings, days=40)
    _say_fraud(client, email)
    assert client.post(f"/api/mail/{email.id}/done", headers=PAGE, json={"done": True}).status_code == 200
    found = _api(client, "/api/focus")
    assert found["focus"] == [] and found["alerts"] == [] and _api(client, "/api/tasks")["items"] == []
    assert found["kpis"]["fraud_alerts"] == 1 == store.counts()["fraud_alerts"]
    assert attachments_locked(store.get_email(email.id))
    assert [item["id"] for item in _api(client, "/api/fraud")["flagged"]] == [email.id]


def test_nothing_asks_to_verify_an_email_you_marked_as_fraud(store, settings):
    """Locked files, the file page, Put away and the spreadsheets say it is marked, not that a call is to make."""
    from datetime import date

    from controller_inbox import bills, fraud, later
    from test_same_bill import read

    held = read(store, settings, "x", sender="Vendor <ar@vendor.example>",
                body="Our bank details have changed. Please send the payment to our new account 12345678, routing 021000021.\nInvoice number: V-1\nAmount due: $10.00\n")
    assert "verify" in fraud.why_original_locked(store, store.get_email(held)).lower()
    client = TestClient(web.create_app(settings, store), headers={"X-CloseDesk": "1"})
    assert client.post(f"/api/mail/{held}/fraud", json={"choice": "fraud"}).status_code == 200
    email = store.get_email(held)
    said = [fraud.why_original_locked(store, email), fraud.why_file_locked(store, email, type("F", (), {"id": "none"})())]
    with pytest.raises(services.Invalid) as refused:
        later.put_away(store, held, "2099-01-04", date(2026, 1, 1))
    said.append(str(refused.value))
    said += [line for line in bills.as_csv(bills.board(store, settings, date(2026, 9, 22))).splitlines() if line.count(",") > 5 and "Held" in line]
    for text in said:
        assert "marked" in text.lower() and "verify" not in text.lower(), text
    mail(store, settings, "F-9", body=HELD, paper="Invoice number: F-9\nTotal due: $5.00\n", sender="ar@other.example", name="Other Co")
    paper = next(one.id for one in store.list_emails() if one.sender_email == "ar@other.example")
    assert client.post(f"/api/mail/{paper}/fraud", json={"choice": "fraud"}).status_code == 200
    box = client.get(f"/inbox/{paper}/files/1").text.split('class="warn-box">')[1].split("</p>")[0]
    assert "marked this email as fraud" in box and "Verify" not in box
