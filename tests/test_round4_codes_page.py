"""AP coding: what a button pressed on a page left open may still save."""

from __future__ import annotations

from fastapi.testclient import TestClient

from controller_inbox import cost_codes, web
from helpers import PAGE
from test_cost_codes import CODES, _invoice, _write_codes


def _set_up(settings, store, codes=CODES, text="AP stamp: 1100.6420 approved"):
    settings.ensure_data_dir()
    _write_codes(settings, codes)
    store.upsert_email(_invoice("j", text=text))
    cost_codes.refresh(store, settings)
    return TestClient(web.create_app(settings, store))


def _saved(store, email_id="j"):
    coding = store.cost_coding(email_id)
    return coding and (coding["status"], [item["code"] for item in coding["codes"]])


def _post(client, body, email_id="j"):
    return client.post(f"/api/mail/{email_id}/coding", json=body, headers=PAGE)


def test_an_old_confirm_button_doesnt_replace_a_split_confirmed_elsewhere(settings, store):
    client = _set_up(settings, store)
    split = ["1100.6110.100", "1200.6110.100"]
    assert _post(client, {"codes": split}).status_code == 200  # saved in one window
    refused = _post(client, {"shown": ["1100.6420"]})  # "Confirm code" in another, left open since before
    assert refused.status_code == 400 and "already confirmed" in refused.json()["detail"]
    assert _saved(store) == ("confirmed", split)
    old = client.post("/inbox/j/coding/confirm", data={"shown": ["1100.6420"], "next": "/inbox/j"}, headers={"accept": "text/html"}, follow_redirects=False)
    assert old.headers["location"] == "/inbox/j?notice=coding-already#coding"
    assert _saved(store) == ("confirmed", split)
    # A double click sends the same codes twice: both are answered as confirmed.
    assert _post(client, {"shown": split}).status_code == 200


def test_an_old_page_saves_no_code_on_mail_held_since(settings, store):
    client = _set_up(settings, store)
    assert client.post("/api/mail/j/fraud", json={"choice": "fraud"}, headers=PAGE).status_code == 200
    for body in ({"shown": ["1100.6420"]}, {"codes": ["1100.6420"]}):
        refused = _post(client, body)
        assert refused.status_code == 400 and "marked this one's email as fraud" in refused.json()["detail"]
    assert _saved(store) is None


def test_an_old_page_saves_no_code_on_mail_that_is_no_invoice_any_more(settings, store):
    client = _set_up(settings, store)
    store.delete_cost_coding("j")  # as when it was filed otherwise
    for body in ({"shown": ["1100.6420"]}, {"codes": ["1100.6420"]}):
        assert _post(client, body).status_code == 400
    assert _saved(store) is None


def test_confirming_a_long_split_keeps_every_code(settings, store):
    rows = [(f"Line {number}", f"1100.{6000 + number}") for number in range(1, 26)]
    client = _set_up(settings, store, codes=rows, text="AP stamp: " + " ".join(code for _, code in rows))
    shown = [code for _, code in rows]
    assert _saved(store) == ("suggested", shown)
    assert _post(client, {"shown": shown}).status_code == 200
    assert _saved(store) == ("confirmed", shown)


def test_the_classic_page_says_a_refusal_once(settings, store):
    client = _set_up(settings, store)
    assert _post(client, {"shown": ["1100.6420"]}).status_code == 200
    for notice in ("coding-already", "coding-held"):
        page = client.get(f"/inbox/j?notice={notice}").text
        assert page.count('<p class="notice">') == 1, notice


def test_codes_confirmed_before_a_hold_quote_nothing_of_the_file(settings, store):
    client = _set_up(settings, store, text="AP stamp: 1100.6420 approved PAY-NEW-ACCT-99887766, also 9999.1234")
    assert _post(client, {"shown": ["1100.6420"]}).status_code == 200
    assert client.post("/api/mail/j/fraud", json={"choice": "fraud"}, headers=PAGE).status_code == 200
    coding = client.get("/api/mail/j", headers=PAGE).json()["coding"]
    assert [item["code"] for item in coding["codes"]] == ["1100.6420"]  # what you confirmed is still said
    assert not coding["unlisted"] and not any(item.get("evidence") for item in coding["codes"])
    for url in ("/inbox/j", "/inbox/j/preview"):
        response = client.get(url)
        assert "99887766" not in response.text, url
