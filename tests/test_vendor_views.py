"""The vendor page as people reach it: the address in both views, and the links to it from bills, mail, tasks, search and
the chat's sources (vendor_page.py)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, services, statements, vendor_page, web
from helpers import PAGE
from test_vendor_page import HELD, SUMMIT
from test_vendors import TODAY, mail, ours  # noqa: F401 (a fixture)

LINK = f'href="/vendor/{SUMMIT}"'


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *args, **kwargs: TODAY)
    monkeypatch.setattr(statements, "board_day", lambda *args, **kwargs: TODAY)


@pytest.fixture
def client(store, ours):  # noqa: F811
    mail(store, ours, "SE-2201", days=9)
    return TestClient(web.create_app(ours, store), headers=PAGE)


def held_of(store, ours):  # noqa: F811
    from controller_inbox import fraud

    email = mail(store, ours, "SE-2299", days=1, subject="New bank details", body=HELD)
    assert fraud.attachments_locked(store.get_email(email.id))
    return email


def test_the_page_opens_in_both_views_and_each_leads_to_the_other(client):
    page = client.get(f"/vendor/{SUMMIT}")
    assert page.status_code == 200 and "Owed now" in page.text and "as Bills to pay has it." in page.text
    assert f'/app/vendor/{SUMMIT}' in page.text
    assert client.get(f"/api/vendor/{SUMMIT}").json()["key"] == SUMMIT


@pytest.mark.parametrize("key", ["nobody.example", "../bills", "<b>x", "a/b", "paper~<script>alert(1)</script>"])
def test_an_unknown_vendor_is_said_plainly(client, key):
    from urllib.parse import quote

    api, page = client.get(f"/api/vendor/{quote(key, safe='')}"), client.get(f"/vendor/{quote(key, safe='')}")
    assert api.status_code == page.status_code == 404
    assert vendor_page.NOBODY in api.json()["detail"] and "<script>alert" not in page.text and "<b>x" not in page.text


def test_names_link_to_it_in_the_classic_view(client, store):
    bill = next(iter(store.list_emails()))
    for address in ("/bills", "/inbox", f"/inbox/{bill.id}", "/actions", "/inbox?q=summit"):
        assert LINK in client.get(address).text, address


def test_the_workspace_is_told_which_vendor_a_bill_and_an_email_are_from(client, store):
    bill = next(iter(store.list_emails()))
    groups = client.get("/api/bills").json()["groups"]
    assert [bill["vendor_key"] for group in groups for bill in group["bills"]] == [SUMMIT]
    assert client.get(f"/api/mail/{bill.id}").json()["vendor_links"] == {"sender": SUMMIT, "vendor": SUMMIT}
    assert client.get(f"/api/vendor-of/{bill.id}").json() == {"key": SUMMIT}
    assert client.get("/api/vendors?q=summit").json()["items"][0]["key"] == SUMMIT


def test_held_mail_links_to_no_vendor_and_its_words_are_on_neither_page(client, store, ours):  # noqa: F811
    held = held_of(store, ours)
    assert client.get(f"/api/mail/{held.id}").json()["vendor_links"] == {"sender": "", "vendor": ""}
    assert client.get(f"/api/vendor-of/{held.id}").json() == {"key": ""}
    assert LINK not in client.get(f"/inbox/{held.id}").text
    classic, api = client.get(f"/vendor/{SUMMIT}").text, client.get(f"/api/vendor/{SUMMIT}").text
    for words in ("New bank details", "Zanzibar", "5566773322", "021000021", "SE-2299"):
        assert words not in api.replace(held.id, "") and words not in classic.replace(held.id, "")
    assert f"/inbox/{held.id}#fraud" in classic
    card = assistant.source_cards([store.get_email(held.id)], ours, store)[0]
    assert "vendor" not in card


def test_a_passed_on_bill_links_its_vendor_and_not_the_colleague(client, store, ours):  # noqa: F811
    passed = mail(store, ours, "SE-2300", sender="dana@ourfirm.example", name="Dana Reyes", subject="Fwd: Invoice SE-2300", paper="Summit Electric LLC\nInvoice SE-2300\nTotal due $75.00\nDue 09/30/2026")
    links = client.get(f"/api/mail/{passed.id}").json()["vendor_links"]
    assert links["sender"] == ""


def test_the_chats_sources_lead_to_the_vendor(client, store, ours):  # noqa: F811
    bill = next(iter(store.list_emails()))
    card = assistant.source_cards([store.get_email(bill.id)], ours, store)[0]
    assert card["vendor"] == {"key": SUMMIT, "where": SUMMIT}
