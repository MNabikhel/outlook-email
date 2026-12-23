"""A field you showed on a file stays yours: the vendor's name stands on Bills to pay, and the same email arriving again
after it was deleted is read as you showed it."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from controller_inbox import bills, web
from controller_inbox.folder_mail import ingest_folder
from helpers import PAGE
from test_teach_and_preview import _drop, _teach
from test_teach_edges import _vendor_invoice

TODAY = date(2026, 10, 20)


def _arrive(store, settings, name="v"):
    _drop(settings, name, "Keystone V-1", _vendor_invoice("KP-7001"), "KP-7001.pdf")
    ingest_folder(store, settings)
    return store.list_emails(limit=5)[0]


def _on_the_list(store, settings):
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]


def test_the_vendor_you_showed_is_the_name_on_bills_to_pay_and_undo_takes_it_back(store, settings):
    settings.trusted_domains = "keystonepaper.com"
    settings.ensure_data_dir()
    email = _arrive(store, settings)
    (before,) = _on_the_list(store, settings)
    client = TestClient(web.create_app(settings, store))
    reply = _teach(client, email, "vendor", "Acme Industrial Supply")
    (bill,) = _on_the_list(store, settings)
    assert bill["vendor"] == "Acme Industrial Supply", bill["vendor"]
    assert bill["vendor_key"] == before["vendor_key"], "the mail is from the same company still"
    client.post(f"/api/mail/{email.id}/files/1/pages/1/fixes/{reply['id']}/undo", headers=PAGE)
    (after,) = _on_the_list(store, settings)
    assert (after["vendor"], after["who"]) == (before["vendor"], before["who"])


def test_the_same_email_arriving_again_is_read_as_you_showed_it(store, settings):
    settings.trusted_domains = "keystonepaper.com"
    settings.ensure_data_dir()
    email = _arrive(store, settings)
    _teach(TestClient(web.create_app(settings, store)), email, "vendor", "Acme Industrial Supply")
    store.delete_emails([email.id])
    again = _arrive(store, settings)
    assert again.id == email.id
    assert again.attachments[0].extracted_fields.taught["vendor"]["value"] == "Acme Industrial Supply"
    assert again.extracted.taught["vendor"]["value"] == "Acme Industrial Supply"
    (bill,) = _on_the_list(store, settings)
    assert bill["vendor"] == "Acme Industrial Supply"
