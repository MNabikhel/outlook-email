"""An amount well away from the usual one, as the classic pages and the workspace's answers have it (usual.py)."""

from __future__ import annotations

import html

import pytest
from fastapi.testclient import TestClient

from controller_inbox import web
from helpers import PAGE
from test_vendor_page import HELD, SUMMIT, usual
from test_vendor_views import _today  # noqa: F401 - the day the tests are on
from test_vendors import mail, ours  # noqa: F401 (a fixture)

LINE = "$4,900.00. The last eight were between $1,150.00 and $1,290.00."
HEADING = "Not what they usually charge"
CHART = "What they charged"


@pytest.fixture
def client(store, ours):  # noqa: F811
    return TestClient(web.create_app(ours, store), headers=PAGE)


def shown(client, address):
    return html.unescape(client.get(address).text)


def test_the_note_is_on_the_list_and_on_the_email_with_the_bills_it_goes_by(store, ours, client):  # noqa: F811
    usual(store, ours)
    far = mail(store, ours, "SE-2240", "4,900.00")
    page = shown(client, "/bills")
    assert page.count(LINE) == 1 and 'class="bill-usual"' in page
    email = shown(client, f"/inbox/{far.id}")
    assert HEADING in email and LINE in email and "and 2 more" in email
    told = client.get(f"/api/mail/{far.id}").json()["paying"][0]["unusual"]
    assert len(told["earlier"]) == 6
    for one in told["earlier"]:
        assert f'href="/inbox/{one["id"]}">{one["number"]}</a>' in email and one["amount_label"] in email and one["day_label"] in email


def test_a_usual_amount_has_no_note(store, ours, client):  # noqa: F811
    usual(store, ours)
    same = mail(store, ours, "SE-2240", "1,250.00")
    assert "bill-usual" not in shown(client, "/bills")
    assert HEADING not in shown(client, f"/inbox/{same.id}")
    page = shown(client, f"/vendor/{SUMMIT}")
    assert CHART in page and "Striped" not in page


def test_the_vendor_page_lists_every_bill_it_draws(store, ours, client):  # noqa: F811
    usual(store, ours)
    far = mail(store, ours, "SE-2240", "4,900.00")
    page, points = shown(client, f"/vendor/{SUMMIT}"), client.get(f"/api/vendor/{SUMMIT}").json()["charged"]["points"]
    drawn = page.split(CHART)[1].split("</section>")[0]
    assert drawn.count("<i") == len(points) == 9 and drawn.count('class="odd"') == 1 and "Striped: well away" in drawn
    for one in points:
        assert f'/inbox/{one["id"]}">{one["number"]}</a> <b>{one["amount_label"]}</b>' in drawn
    assert far.id in drawn and "aren't drawn" not in drawn


def test_too_few_bills_draw_nothing(store, ours, client):  # noqa: F811
    mail(store, ours, "SE-2240", "4,900.00")
    assert CHART not in shown(client, f"/vendor/{SUMMIT}")


def test_held_mail_and_what_was_taken_off_have_no_note(store, ours, client):  # noqa: F811
    usual(store, ours)
    held = mail(store, ours, "SE-2299", subject="New bank details", body=HELD)
    off = mail(store, ours, "SE-2240", "4,900.00")
    bill = client.get(f"/api/mail/{off.id}").json()["paying"][0]
    client.post(f"/bills/{off.id}/mark", data={"bill": bill["key"], "mark": "not_bill"})
    page = shown(client, "/bills")
    assert "Taken off this list" in page and "Do not pay" in page and "bill-usual" not in page
    assert HEADING not in shown(client, f"/inbox/{held.id}")


def test_the_list_comes_before_every_bill_is_compared_and_says_so(store, ours, client, monkeypatch):  # noqa: F811
    from controller_inbox import usual as rule

    usual(store, ours)
    mail(store, ours, "SE-2240", "4,900.00")
    monkeypatch.setattr(rule, "ready", lambda *a: None)
    monkeypatch.setattr(rule, "PATIENCE", 0.0)
    page, told = shown(client, "/bills"), client.get("/api/bills").json()
    assert "SE-2240" in page and "still comparing these bills" in page and "bill-usual" not in page and told["compared"] is False
    monkeypatch.setattr(rule, "PATIENCE", 60.0)
    page = shown(client, "/bills")
    assert LINE in page and "still comparing" not in page and client.get("/api/bills").json()["compared"] is True


def test_words_from_an_email_are_escaped(store, ours, client, monkeypatch):  # noqa: F811
    from controller_inbox import usual as rule

    far, bad = mail(store, ours, "SE-2240", "4,900.00"), "<img src=x onerror=alert(1)>"
    one = {"id": far.id, "day": "2026-09-01", "day_label": bad, "number": bad, "amount": 5.0, "amount_label": bad, "unusual": True}

    def attach(store, settings, rows, today, **more):
        for bill in rows:
            bill["unusual"] = {"line": bad, "before": bad, "above": True, "earlier": [one], "more": 0}
        return True

    monkeypatch.setattr(rule, "attach", attach)
    monkeypatch.setattr(rule, "picture", lambda *a: {"line": bad, "top": 5.0, "top_label": bad, "points": [one] * 3, "other_currency": True})
    for address in ("/bills", f"/inbox/{far.id}", f"/vendor/{SUMMIT}"):
        text = client.get(address).text
        assert "&lt;img" in text and "<img src=x" not in text
    assert "Bills in another currency aren't drawn." in html.unescape(text)
