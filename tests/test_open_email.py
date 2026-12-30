"""An open email: what is said under its subject, the order it is read in, and a long message's first lines."""

from datetime import date

import pytest
from fastapi.testclient import TestClient

from controller_inbox import open_email
from controller_inbox.cli import load_sample
from controller_inbox.models import DocumentType
from controller_inbox.web import create_app


@pytest.fixture
def client(store, settings):
    load_sample(store, settings)
    return TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})


def test_the_line_under_the_sender(store, client):
    email = store.get_email("demo-inv-10482")
    email.threading = {**(email.threading or {}), "to": ["ap@taz.com", "maya@taz.com", "sam@taz.com"]}
    store.upsert_email(email)
    data = client.get("/api/mail/demo-inv-10482").json()
    assert data["to"] == ["ap@taz.com", "maya@taz.com", "sam@taz.com"] and data["in_short"] == "INV-10482 · $12,850.00 · due Mon Oct 5"
    assert data["summary"] == "", "it only said the same again"
    assert client.get("/api/mail/demo-inv-10482-dup").json()["summary"] == "Possible duplicate — check before posting.", "the rest stands above"
    for path in ("/inbox/demo-inv-10482", "/inbox/demo-inv-10482/preview"):
        page = client.get(path).text
        assert "to ap@taz.com, +2</span>" in page and '<p class="in-short">INV-10482 · $12,850.00 · due Mon Oct 5</p>' in page


def test_an_amount_of_one_of_several_invoices_isnt_put_beside_another(client, store):
    email = store.get_email("demo-inv-10482")
    email.extracted.invoice_numbers = ["INV-10482", "55163"]
    assert open_email.in_short(email, date(2026, 9, 22)).startswith("INV-10482 · $12,850.00"), "a bill's own amount"
    email.category, email.extracted.invoice_numbers = DocumentType.REPLY_NEEDED, ["55120", "55163"]
    assert open_email.in_short(email, date(2026, 9, 22)).startswith("55120, 55163") and "$" not in open_email.in_short(email, date(2026, 9, 22))
    email.extracted.invoice_numbers = ["1", "2", "3", "4", "5"]
    assert "1, 2, 3, +2" in open_email.in_short(email, date(2026, 9, 22))


def test_held_mail_has_no_amount_to_pay_under_its_sender(store, client):
    assert client.get("/api/mail/demo-bec-wire").json()["in_short"] == ""
    assert 'class="in-short"' not in client.get("/inbox/demo-bec-wire").text


def test_the_message_comes_after_the_tasks_and_before_the_files_and_the_codes(client):
    page = client.get("/inbox/demo-inv-10482").text
    places = [page.index(words) for words in ("<h3>Tasks</h3>", "<h3>Email body</h3>", 'id="files"', 'id="coding"', "<h3>Why it is here</h3>", 'id="correct"')]
    assert places == sorted(places)


def test_only_a_long_message_is_cut_to_its_first_lines(store, client):
    assert not open_email.is_long("Two\nlines") and not open_email.is_long("")
    assert open_email.is_long("a line\n" * 30) and open_email.is_long("word " * 600)
    email = store.get_email("demo-fyi")
    assert client.get("/api/mail/demo-fyi").json()["long"] is False and "Show all" not in client.get("/inbox/demo-fyi").text
    email.body_text = "a line\n" * 30
    store.upsert_email(email)
    assert client.get("/api/mail/demo-fyi").json()["long"] is True and "Show all" in client.get("/inbox/demo-fyi").text


def test_only_held_or_cautioned_mail_is_said_to_be_flagged(client, store):
    """An ordinary invoice with nothing wrong isn't "flagged": it says why it is here."""
    page = client.get("/inbox/demo-inv-10482").text
    assert "<h3>Why it is here</h3>" in page and "flagged</h3>" not in page
    assert "<h3>Why this was flagged</h3>" in client.get("/inbox/demo-bec-wire").text
    email = store.get_email("demo-fyi")
    email.flags.append("payment_caution")
    store.upsert_email(email)
    assert "<h3>Why this was flagged</h3>" in client.get("/inbox/demo-fyi").text
