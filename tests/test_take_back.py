"""What Undo puts back after a removal, and when it refuses (the pages' Undo is in test_take_back_browser.py)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from controller_inbox import chats, fraud, web
from helpers import PAGE
from test_teach_and_preview import _teach, client, mail  # noqa: F401


def _fixes(store, email_id):
    return store.page_fixes(store.get_email(email_id).attachments[0].id)


def test_a_taught_field_taken_back_is_put_back_with_what_it_taught(client, store, mail):  # noqa: F811
    email, other = mail["Your Keystone invoice"], mail["Another Keystone invoice"]
    reply = _teach(client, email, "total", "$2,118.40")
    base = f"/api/mail/{email.id}/files/1/pages/1/fixes"
    fixes, fields, learnt = _fixes(store, email.id), store.get_email(email.id).extracted.to_dict(), store.get_email(other.id).extracted.to_dict()
    undo = client.post(f"{base}/{reply['id']}/undo", headers=PAGE).json()["undo"]
    assert store.get_email(email.id).extracted.primary_amount is None
    back = client.post(f"{base}/restore", headers=PAGE, json={"undo": undo})
    assert back.status_code == 200 and back.json()["message"] == "Put back."
    assert _fixes(store, email.id) == fixes
    assert store.get_email(email.id).extracted.to_dict() == fields and store.get_email(other.id).extracted.to_dict() == learnt
    assert client.post(f"{base}/restore", headers=PAGE, json={"undo": undo}).status_code == 409, "once is enough"


def test_a_typed_fix_taken_back_is_put_back_unless_the_box_was_fixed_again(client, store, mail):  # noqa: F811
    email = mail["Your Keystone invoice"]
    base = f"/api/mail/{email.id}/files/1/pages/1"
    regions = client.get(f"{base}/regions", headers=PAGE).json()["regions"]
    index = next(n for n, region in enumerate(regions) if region["text"] == "KP-55120")
    fix = lambda words: client.post(f"{base}/fixes", headers=PAGE, json={"kind": "text", "region": index, "now": words}).json()["id"]  # noqa: E731
    first = fix("KP-55121")
    fixes = _fixes(store, email.id)
    undo = client.post(f"{base}/fixes/{first}/undo", headers=PAGE).json()["undo"]
    assert client.post(f"{base}/fixes/restore", headers=PAGE, json={"undo": undo}).status_code == 200
    assert _fixes(store, email.id) == fixes
    undo = client.post(f"{base}/fixes/{first}/undo", headers=PAGE).json()["undo"]
    fix("KP-55122")
    refused = client.post(f"{base}/fixes/restore", headers=PAGE, json={"undo": undo})
    assert refused.status_code == 409 and "fixed again" in refused.json()["detail"]
    assert [row["now"] for row in _fixes(store, email.id)] == ["KP-55122"]


def test_a_removed_file_is_not_put_back_over_a_newer_one_or_after_closing(store, settings):
    chat_id = "c1"
    store.create_chat(chat_id)
    chats.add_file(store, settings, chat_id, "a.txt", "text/plain", b"old words")
    undo = chats.remove_file(store, settings, chat_id, "a.txt")
    assert not (chats.files_dir(settings, chat_id) / "a.txt").exists()
    chats.add_file(store, settings, chat_id, "a.txt", "text/plain", b"new words")
    with pytest.raises(ValueError, match="added since"):
        chats.restore_file(store, settings, chat_id, undo)
    assert (chats.files_dir(settings, chat_id) / "a.txt").read_bytes() == b"new words"
    with pytest.raises(ValueError, match="can't be put back"):
        chats.restore_file(type(store)(store.path), settings, chat_id, undo)  # CloseDesk started again


def test_trusting_again_by_undo_is_asked_as_adding_is(settings, loaded):
    held = next(iter(loaded.held_ids()))
    domain = fraud.domain_of(loaded.get_email(held).sender_email.lower())
    loaded.set_trust("domain", domain, "safe", source="you", at="2026-11-02T09:00:00+00:00")
    app = TestClient(web.create_app(settings, loaded))
    gone = app.post("/fraud/domain/remove", data={"domain": domain, "release": "0"}, follow_redirects=False).headers["location"]
    token = gone.rsplit("take=", 1)[1]
    added = app.post("/fraud/domain", data={"domain": domain, "verdict": "safe", "release": "0"}, follow_redirects=False).headers["location"]
    again = app.post("/fraud/trust/restore", data={"token": token, "release": "0"}, follow_redirects=False).headers["location"]
    assert again == added, "refused with the same words"
    assert loaded.trust_entries() == [] and held in loaded.held_ids()


def test_notes_are_not_put_back_on_another_email_and_stay_unread_while_held(store, settings, loaded):
    held, plain = next(iter(loaded.held_ids())), "demo-approval"
    loaded.add_finding(held, "Pay account 000123.", at="2026-12-01T10:00:00+00:00")
    app = TestClient(web.create_app(settings, loaded), headers=PAGE)
    undo = app.post(f"/api/mail/{held}/findings/clear").json()["undo"]
    assert app.post(f"/api/mail/{plain}/findings/restore", json={"undo": undo}).status_code >= 400
    assert loaded.findings(plain) == []
    assert app.post(f"/api/mail/{held}/findings/restore", json={"undo": undo}).status_code == 200
    assert app.get(f"/api/mail/{held}").json()["findings"] == [], "held: the notes are kept, not shown"


def test_an_older_fix_put_back_leaves_the_newer_one_in_force(client, store, mail):  # noqa: F811
    email = mail["Your Keystone invoice"]
    _teach(client, email, "total", "$2,118.40")
    old = _fixes(store, email.id)[0]
    with store.transaction() as conn:  # a later fix of the same field, drawn round another box
        columns = [row[1] for row in conn.execute("PRAGMA table_info(page_fixes)") if row[1] != "id"]
        row = conn.execute(f"SELECT {', '.join(columns)} FROM page_fixes WHERE id = ?", (old["id"],)).fetchone()
        values = {**dict(row), "x": 0.5, "y": 0.5, "created_at": "2099-01-01T00:00:00+00:00", "anchor": json.dumps({**json.loads(row["anchor"]), "value": "1200.00"})}
        conn.execute(f"INSERT INTO page_fixes({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})", list(values.values()))
    base = f"/api/mail/{email.id}/files/1/pages/1/fixes"
    undo = client.post(f"{base}/{old['id']}/undo", headers=PAGE).json()["undo"]
    assert store.get_email(email.id).extracted.primary_amount == 1200.0
    assert client.post(f"{base}/restore", headers=PAGE, json={"undo": undo}).status_code == 200
    assert store.get_email(email.id).extracted.primary_amount == 1200.0


def test_a_removed_file_is_not_put_back_over_one_named_the_same_in_other_capitals(store, settings):
    store.create_chat("c2")
    chats.add_file(store, settings, "c2", "Budget.txt", "text/plain", b"old words")
    undo = chats.remove_file(store, settings, "c2", "Budget.txt")
    chats.add_file(store, settings, "c2", "budget.txt", "text/plain", b"new words")
    with pytest.raises(ValueError, match="added since"):
        chats.restore_file(store, settings, "c2", undo)
