"""A field you showed on a file stays yours: the vendor's name stands on Bills to pay, and the same email arriving again
after it was deleted is read as you showed it."""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from controller_inbox import bills, web
from controller_inbox.folder_mail import ingest_folder
from helpers import PAGE
from msgfactory import PDF, write_msg
from pdffactory import Text, build_pdf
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


def _numbered(settings, name, sender, address, about):
    """An invoice 1001 for 500.00, from a sender whose name is only a desk's."""
    page = [Text(54, 740, "INVOICE", size=20, bold=True), Text(54, 700, "Invoice number: 1001"), Text(54, 680, "Total due: $500.00"), Text(54, 660, about)]
    write_msg(settings.inbox_incoming / f"{name}.msg", f"Invoice 1001 {name}", "Please see the attached.", sender_name=sender,
              sender_email=address, attachments=[(f"{name}.pdf", build_pdf([page]), PDF)], message_id=f"<{name}@made-up.example>")


def _show_each(store, settings, names):
    client = TestClient(web.create_app(settings, store))
    for email in store.list_emails(limit=5):
        _teach(client, email, "vendor", names[email.subject.split()[-1]])


def test_two_vendors_you_named_apart_are_two_bills(store, settings):
    settings.ensure_data_dir()
    _numbered(settings, "alpha", "Accounts", "accounts@alpha-made-up.com", "Alpha Supplies")
    _numbered(settings, "beta", "Accounts", "accounts@beta-made-up.com", "Beta Freight")
    ingest_folder(store, settings)
    _show_each(store, settings, {"alpha": "Alpha Supplies", "beta": "Beta Freight"})
    rows = _on_the_list(store, settings)
    assert sorted(bill["vendor"] for bill in rows) == ["Alpha Supplies", "Beta Freight"]
    assert [bill["counted"] for bill in rows] == [True, True], [bill["note"] for bill in rows]
