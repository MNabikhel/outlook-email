"""A month of cost coding: codes you confirmed stay with the invoice you confirmed them for, and only with it."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from controller_inbox import cost_codes, outlook_sync, web
from controller_inbox.demo import make_pdf
from helpers import PAGE
from msgfactory import PDF
from test_cost_codes import CODES, _write_codes
from test_outlook_sync import NOW, FakeOutlook, sync

# A scanner that gives every scan the same Message-ID.
SCANNER = "<scan@copier.northwind.com>"


def _scan(outlook, entry, number, *, minutes):
    pdf = make_pdf([["Northwind Supplies Ltd", f"Invoice {number}", "Total due $4,210.00"]])
    outlook.add(entry, f"Invoice {number} from Northwind", minutes=minutes, message_id=SCANNER, attachments=[(f"{number}.pdf", pdf, PDF)])


def _saved(store):
    found = {}
    for email in store.list_emails(limit=50):
        coding = store.cost_coding(email.id)
        found[email.subject.split()[1]] = coding and (coding["status"], [item["code"] for item in coding["codes"]])
    return found


def _set_up(settings, store):
    settings.ensure_data_dir()
    _write_codes(settings, CODES)
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    outlook = FakeOutlook()
    times = iter(range(1, 100))

    def run():
        sync(store, settings, outlook, now=NOW + timedelta(minutes=next(times)))
        cost_codes.refresh(store, settings)

    return outlook, run, TestClient(web.create_app(settings, store))


def _confirm(client, store, number, code):
    [email] = [one for one in store.list_emails(limit=50) if number in one.subject]
    assert client.post(f"/api/mail/{email.id}/coding", json={"codes": [code]}, headers=PAGE).status_code == 200


def test_another_invoice_with_the_same_message_id_isnt_confirmed_with_a_deleted_ones_codes(settings, store):
    outlook, run, client = _set_up(settings, store)
    _scan(outlook, "a", "INV-1001", minutes=60)
    run()
    _confirm(client, store, "INV-1001", "1100.6420")
    first = outlook.messages.pop("a")
    run()  # deleted in Outlook
    _scan(outlook, "b", "INV-2002", minutes=5)
    run()
    assert _saved(store)["INV-2002"][0] != "confirmed", "nobody confirmed a code for this invoice"
    outlook.messages["a"] = first  # put back
    run()
    assert _saved(store)["INV-1001"] == ("confirmed", ["1100.6420"])
    assert _saved(store)["INV-2002"][0] != "confirmed"


def test_the_second_of_two_scans_keeps_its_own_codes_when_both_are_deleted_and_it_is_put_back(settings, store):
    outlook, run, client = _set_up(settings, store)
    _scan(outlook, "a", "INV-1001", minutes=60)
    run()
    _scan(outlook, "b", "INV-2002", minutes=5)
    run()
    _confirm(client, store, "INV-2002", "1100.6420")
    outlook.messages.pop("a")  # nothing was confirmed or done on this one
    second = outlook.messages.pop("b")
    run()
    outlook.messages["b"] = second
    run()
    assert _saved(store) == {"INV-2002": ("confirmed", ["1100.6420"])}


def test_a_deleted_invoices_codes_are_still_its_own_after_the_sample_takes_the_mails_place(settings, store):
    outlook, run, client = _set_up(settings, store)
    _scan(outlook, "a", "INV-1001", minutes=60)
    run()
    _confirm(client, store, "INV-1001", "1100.6420")
    outlook.messages.pop("a")
    run()
    store.clear_mail()
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    _scan(outlook, "b", "INV-2002", minutes=5)
    run()
    assert _saved(store)["INV-2002"][0] != "confirmed"


@pytest.mark.parametrize("subject,sender", [("[EXTERNAL] {}", None), ("CAUTION: {}", None), ("{}", "")])
def test_the_same_email_put_back_retitled_by_the_mail_gateway_keeps_its_codes(settings, store, subject, sender):
    outlook, run, client = _set_up(settings, store)
    _scan(outlook, "a", "INV-1001", minutes=60)
    run()
    _confirm(client, store, "INV-1001", "1100.6420")
    first = outlook.messages.pop("a")
    run()
    changes = {"subject": subject.format(first["subject"])}
    if sender is not None:
        changes["sender"] = sender  # Outlook couldn't look the address up this time
    outlook.messages["a"] = {**first, **changes}
    run()
    [email] = store.list_emails(limit=50)
    assert store.cost_coding(email.id)["status"] == "confirmed"
