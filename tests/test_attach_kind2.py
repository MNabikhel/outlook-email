"""A held email's files are never opened to see what they are, and a file with no ending that is shown as what it is
can be saved the same way."""

from __future__ import annotations

from controller_inbox import file_kinds
from helpers import PAGE
from test_attach_kind import _png, _xlsx
from test_web_files import _zip_client


def test_a_held_emails_files_are_not_looked_inside_to_make_a_page(store, settings, monkeypatch):
    client, email, _ = _zip_client(store, settings, files={"sheet.pdf": _xlsx(), "scan.pdf": _png()})
    email = store.get_email(email.id)
    email.flags.append("fraud_risk")
    store.upsert_email(email)

    looked = []
    monkeypatch.setattr(file_kinds, "_what_it_is", lambda data: looked.append(data) or "")
    pages = [f"/api/mail/{email.id}", f"/inbox/{email.id}", f"/inbox/{email.id}/preview"]
    for n in range(1, len(email.attachments) + 1):
        for url in (f"/api/mail/{email.id}/files/{n}", f"/inbox/{email.id}/files/{n}"):
            pages.append(url)
        assert client.get(f"/inbox/{email.id}/files/{n}/view").status_code == 403
        assert client.get(f"/inbox/{email.id}/files/{n}/download").status_code == 403
    for url in pages:
        assert client.get(url, headers=PAGE).status_code < 500
    assert looked == []


def test_a_picture_with_no_ending_can_be_saved_as_well_as_shown(store, settings):
    client, email, _ = _zip_client(store, settings, files={"scan": _png()})
    detail = client.get(f"/api/mail/{email.id}", headers=PAGE).json()
    scan = next(f for f in detail["attachments"] if f["name"].endswith("scan"))
    assert scan["view"] and scan["download"] and not scan["blocked_type"]
    assert client.get(f"/api/mail/{email.id}/files/{scan['n']}", headers=PAGE).json()["file"]["download"]
    assert f"/files/{scan['n']}/download" in client.get(f"/inbox/{email.id}/files/{scan['n']}").text
    saved = client.get(f"/inbox/{email.id}/files/{scan['n']}/download")
    assert saved.status_code == 200 and "scan.png" in saved.headers["content-disposition"]
