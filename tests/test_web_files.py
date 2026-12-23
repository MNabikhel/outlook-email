"""The email page with real .msg files: reading and downloading attachments, the fraud lock, verdicts, and the fraud page."""

from __future__ import annotations

import csv
import io
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fraud, web
from controller_inbox.local_llm import ModelStatus
from helpers import PAGE


@pytest.fixture
def client(store, settings, mail):
    return TestClient(web.create_app(settings, store))


def _n(email, filename: str) -> int:
    return [att.filename for att in email.attachments].index(filename) + 1


def test_email_page_lists_files_to_read_download_and_ask_about(client, mail):
    budget = mail["Q4 budget draft"]
    page = client.get(f"/inbox/{budget.id}")
    assert page.status_code == 200
    assert "Q4 budget.xlsx" in page.text and "Excel workbook" in page.text
    sheet = _n(budget, "Q4 budget.xlsx")
    assert f'href="/inbox/{budget.id}/files/{sheet}"' in page.text
    assert f'href="/inbox/{budget.id}/files/{sheet}/download"' in page.text
    assert 'data-action="ask-file"' in page.text and 'data-file="Offsite memo.docx"' in page.text
    assert "Fraud check" in page.text and "nothing suspicious" in page.text
    assert "Trust everyone at @taz.com" not in page.text, "taz.com is already trusted in settings"
    assert "Summarize this email" in page.text

    preview = client.get(f"/inbox/{budget.id}/preview")
    assert 'data-action="ask-file"' in preview.text and "Excel workbook" in preview.text


def test_file_page_shows_every_section_and_finds_words(client, mail):
    budget = mail["Q4 budget draft"]
    page = client.get(f"/inbox/{budget.id}/files/{_n(budget, 'Q4 budget.xlsx')}")
    assert page.status_code == 200
    assert "sheet &#34;Budget&#34;" in page.text
    assert "C4 (Q4): =SUM(C2:C3)" in page.text

    memo = client.get(f"/inbox/{budget.id}/files/{_n(budget, 'Offsite memo.docx')}", params={"q": "venue deposit"})
    assert "“venue deposit” is in this file, marked below." in memo.text
    assert 'file-part hit' in memo.text
    assert client.get(f"/inbox/{budget.id}/files/9").status_code == 404


def test_downloads_are_the_original_file_and_never_rendered(client, settings, mail):
    budget = mail["Q4 budget draft"]
    response = client.get(f"/inbox/{budget.id}/files/{_n(budget, 'Q4 budget.xlsx')}/download")
    assert response.status_code == 200
    saved = (settings.inbox_extracted / budget.id / "Q4 budget.xlsx").read_bytes()
    assert response.content == saved and response.content[:2] == b"PK"
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_fraud_email_files_are_readable_but_locked_until_cleared(client, store, mail):
    scam = mail["Updated remittance details"]
    page = client.get(f"/inbox/{scam.id}")
    assert "Files locked" in page.text and "Download locked" in page.text
    assert 'data-action="ask-file"' not in page.text
    assert f'/inbox/{scam.id}/original" download' not in page.text
    assert "possible payment fraud" in page.text and "Asks to change bank or payment details" in page.text

    text = client.get(f"/inbox/{scam.id}/files/1")
    assert text.status_code == 403 and "8899" not in text.text and "may be payment fraud" in text.text
    assert client.get(f"/inbox/{scam.id}/files/1/download").status_code == 403
    assert client.get(f"/inbox/{scam.id}/original").status_code == 403

    cleared = client.post(f"/inbox/{scam.id}/fraud", data={"choice": "safe:email", "release": "1", "note": "Called Acme on 555-0100"})
    assert cleared.status_code == 200 and "Saved as not fraud" in cleared.text
    assert "You marked this email as not fraud" in cleared.text
    assert client.get(f"/inbox/{scam.id}/files/1/download").status_code == 200
    event = store.fraud_log(limit=5, events=("marked_safe",))[0]
    assert event["email_id"] == scam.id and "Called Acme" in event["note"]


def test_a_cited_pdf_opens_in_the_browser_only_once_the_fraud_lock_is_lifted(client, mail):
    scam = mail["Updated remittance details"]
    assert client.get(f"/inbox/{scam.id}/files/1/view").status_code == 403
    assert "Open original" not in client.get(f"/inbox/{scam.id}/files/1").text
    client.post(f"/inbox/{scam.id}/fraud", data={"choice": "safe:email", "release": "1"})
    response = client.get(f"/inbox/{scam.id}/files/1/view")
    assert response.status_code == 200 and response.content.startswith(b"%PDF")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("inline")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert f'href="/inbox/{scam.id}/files/1/view"' in client.get(f"/inbox/{scam.id}/files/1").text

    budget = mail["Q4 budget draft"]
    assert client.get(f"/inbox/{budget.id}/files/{_n(budget, 'Q4 budget.xlsx')}/view").status_code == 403


def test_a_citation_opens_the_file_at_the_cited_cell_or_page(client, mail):
    budget = mail["Q4 budget draft"]
    page = client.get(f"/inbox/{budget.id}/files/{_n(budget, 'Q4 budget.xlsx')}", params={"at": "Budget!C4"})
    assert 'file-part target' in page.text
    assert '<mark class="cited">A4 (Line): Total' in page.text and "C4 (Q4): =SUM(C2:C3)" in page.text
    memo = client.get(f"/inbox/{budget.id}/files/{_n(budget, 'Offsite memo.docx')}", params={"at": "page 9"})
    assert memo.status_code == 200 and "file-part target" not in memo.text


def test_chat_sources_list_their_files_so_citations_can_open_them(settings, mail):
    from controller_inbox.assistant import source_cards

    budget, scam = mail["Q4 budget draft"], mail["Updated remittance details"]
    cards = source_cards([budget, scam], settings)
    sheet = _n(budget, "Q4 budget.xlsx")
    assert {"n": sheet, "name": "Q4 budget.xlsx", "text": True, "view": False} in cards[0]["files"]
    assert len(cards[0]["files"]) == 2
    assert cards[1]["files"] == [], "a possible fraud email's files don't open from the chat"


def test_reporting_and_trusting_from_the_email_page(client, store, mail):
    quote = mail["FW: Acme quote"]
    reported = client.post(f"/inbox/{quote.id}/fraud", data={"choice": "fraud:email"})
    assert "Reported as fraud" in reported.text
    assert "fraud_confirmed" in store.get_email(quote.id).flags
    assert client.get(f"/inbox/{quote.id}/files/1/download").status_code == 403

    scam = mail["Updated remittance details"]
    nonsense = client.post(f"/inbox/{scam.id}/fraud", data={"choice": "safe:nonsense"})
    assert "didn&#39;t save. Use the buttons" in nonsense.text


def test_fraud_page_manages_trusted_domains_and_exports_the_log(client, store, settings, mail):
    page = client.get("/fraud")
    assert page.status_code == 200
    assert "@taz.com" in page.text and "from settings" in page.text
    assert "Updated remittance details" in page.text, "the blocked email is listed"
    assert "What it has learned" in page.text
    assert "acme-payments.net" not in dict(fraud.suggested_domains(store, settings)), "never suggest a flagged sender"

    assert "free email service" in client.post("/fraud/domain", data={"domain": "gmail.com"}).text
    assert "enter a domain such as taz.com" in client.post("/fraud/domain", data={"domain": "not a domain"}).text
    added = client.post("/fraud/domain", data={"domain": "@Acme.com", "note": "vendor since 2019"})
    assert "Domain saved" in added.text and "vendor since 2019" in added.text
    assert any(row["value"] == "acme.com" and row["verdict"] == "safe" for row in store.trust_entries())
    removed = client.post("/fraud/domain/remove", data={"domain": "acme.com"})
    assert "Removed" in removed.text
    assert not store.trust_entries()

    # With the mark that says it is UTF-8: without it Excel shows "—" and "é" as other characters.
    download = client.get("/fraud/log.csv")
    assert download.content.startswith(b"\xef\xbb\xbf") and download.headers["content-type"] == "text/csv; charset=utf-8"
    rows = list(csv.reader(io.StringIO(download.content.decode("utf-8-sig"))))
    assert rows[0][:3] == ["at", "event", "level"]
    assert {"flagged", "trusted", "untrusted"} <= {row[1] for row in rows[1:]}


def test_log_export_keeps_spreadsheets_from_running_subjects(store):
    from controller_inbox.fraud import log_csv

    store.log_fraud({"at": "2026-09-01T00:00:00+00:00", "event": "flagged", "level": "none", "subject": "=HYPERLINK(\"x\")", "score": -30})
    row = list(csv.reader(io.StringIO(log_csv(store))))[1]
    assert row[5].startswith("'=") and row[3] == "-30"


def test_other_websites_cannot_post_to_the_dashboard(client, mail):
    scam = mail["Updated remittance details"]
    for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Sec-Fetch-Site": "cross-site"}):
        response = client.post(f"/inbox/{scam.id}/fraud", data={"choice": "safe:domain"}, headers=headers)
        assert response.status_code == 403, headers
        assert client.post("/fraud/domain", data={"domain": "evil.example"}, headers=headers).status_code == 403
    same = client.post("/fraud/domain", data={"domain": "acme.com"}, headers={"Origin": "http://testserver"})
    assert same.status_code == 200


def test_notes_from_reading_show_on_the_email_and_can_be_cleared(client, store, mail):
    budget = mail["Q4 budget draft"]
    store.add_finding(budget.id, "Q4 total is =SUM(C2:C3) on sheet Budget", question="is the total right?", at="2026-09-01T10:00:00+00:00")
    page = client.get(f"/inbox/{budget.id}")
    assert "Notes from Ask CloseDesk" in page.text and "Q4 total is =SUM(C2:C3)" in page.text
    cleared = client.post(f"/inbox/{budget.id}/findings/clear")
    assert "Notes cleared" in cleared.text and not store.findings(budget.id)


def test_setup_shows_the_context_window_and_how_to_raise_it(client, settings, monkeypatch):
    status = ModelStatus(mode="auto", reachable=True, models=["qwen2.5-7b"], model="qwen2.5-7b", base_url="x", context_length=4096)
    monkeypatch.setattr(web, "check_model", lambda *args, **kwargs: status)
    page = client.get("/settings")
    assert "4,096 tokens" in page.text and "Context Length 16,384" in page.text
    status.context_length = 32768
    assert "Enough to read whole attachments" in client.get("/settings").text


def test_setup_asks_nobody_to_type_a_command(client, monkeypatch):
    """The classic Setup page is linked from the app: like Settings there, it says what to do without a terminal."""
    import html
    import re

    from controller_inbox import ocr, vision

    monkeypatch.setattr(ocr, "engine_name", lambda: "")
    monkeypatch.setattr(vision, "can_render", lambda: False)
    text = html.unescape(re.sub(r"<[^>]+>", " ", client.get("/settings").text))  # your own mail is loaded here
    for command in ("pip install", "python -m", "AZURE_CLIENT_ID", "CONTROLLER_INBOX_", "llm-check", ".venv)"):
        assert command not in text, command
    assert ocr.missing_note() in text and "Ask IT" in text


def test_the_classic_pages_say_where_outlook_is_connected(client, settings, tmp_path):
    """CloseDesk opens on the classic pages, which only said to drag mail in; and their menu called Settings "Setup"."""
    from fastapi.testclient import TestClient

    from controller_inbox.store import Store
    from controller_inbox.web import create_app

    link = 'href="/app/settings#set-outlook"'
    page = client.get("/settings").text
    assert "<h3>Sync inbox</h3>" in page and link in page
    assert 'data-icon="settings">Settings</a>' in page and "<title>Settings" in page
    empty = TestClient(create_app(settings, Store(tmp_path / "empty.db"))).get("/").text
    assert "Get started" in empty and link in empty


def test_the_note_on_reading_scans_fits_the_python_it_runs_on():
    from controller_inbox import ocr

    assert "Python 3.12" in ocr.missing_note((3, 13)) and "Python 3.12" in ocr.missing_note((3, 14))
    assert "couldn't be added" in ocr.missing_note((3, 12)) and "couldn't be added" in ocr.missing_note((3, 11), why_only=True)
    for version in ((3, 11), (3, 12), (3, 13)):
        assert "pip" not in ocr.missing_note(version) and "open CloseDesk again" in ocr.missing_note(version)
    # The workspace's Settings shows the same note, and no command either.
    from pathlib import Path

    script = (Path(ocr.__file__).parent / "static" / "ui" / "settings.js").read_text(encoding="utf-8")
    assert "data.ocr_missing" in script and "pip install" not in script


# A file that came inside a zip opens like any other -----------------------------------------------


def _zip_client(store, settings, *, subject: str = "Invoices for September", body: str = "Both files are in the zip.", files=None):
    """The app with one email whose zip was opened: its files are the email's own attachments."""
    import zipfile

    from openpyxl import Workbook

    from controller_inbox.demo import make_pdf
    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    if files is None:
        book, out = Workbook(), io.BytesIO()
        book.active.append(["Vendor", "Amount"])
        book.active.append(["Beta Paper", 2000])
        book.save(out)
        files = {"invoice.pdf": make_pdf([["Invoice INV-2002 from Beta Paper", ["Item", "Amount"], ["Paper", "$2,000.00"]]]), "lines.xlsx": out.getvalue()}
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "zipped.msg", subject, body, sender_name="Beta Paper", sender_email="ap@betapaper.com",
              attachments=[("september.zip", packed.getvalue(), "application/zip")])
    [email] = ingest_folder(store, settings)
    return TestClient(web.create_app(settings, store)), email, files


def test_a_file_from_a_zip_has_the_same_preview_page_and_download_as_any_other(store, settings):
    client, email, files = _zip_client(store, settings)
    names = [att.filename for att in email.attachments]
    detail = client.get(f"/api/mail/{email.id}", headers=PAGE).json()
    pdf, sheet = (next(f for f in detail["attachments"] if f["name"].endswith(name)) for name in ("invoice.pdf", "lines.xlsx"))
    assert pdf["show"] == "pdf" and pdf["view"] and pdf["preview"] and pdf["download"], names
    assert pdf["zip"] == sheet["zip"] == "september.zip"
    assert sheet["show"] == "sheet" and sheet["download"]

    opened = client.get(f"/api/mail/{email.id}/files/{pdf['n']}", headers=PAGE).json()["file"]
    assert opened["show"] == "pdf" and opened["view"] and opened["preview"] and opened["download"]
    view = client.get(f"/inbox/{email.id}/files/{pdf['n']}/view")
    assert view.status_code == 200 and view.content == files["invoice.pdf"]
    assert view.headers["content-type"] == "application/pdf" and view.headers["content-disposition"].startswith("inline")
    assert view.headers["x-content-type-options"] == "nosniff"
    saved = client.get(f"/inbox/{email.id}/files/{sheet['n']}/download")
    assert saved.status_code == 200 and saved.content == files["lines.xlsx"]
    assert saved.headers["content-type"] == "application/octet-stream" and saved.headers["content-disposition"].startswith("attachment")
    assert "lines.xlsx" in saved.headers["content-disposition"]
    grid = client.get(f"/api/mail/{email.id}/files/{sheet['n']}/sheet", headers=PAGE)
    assert grid.status_code == 200 and "Beta Paper" in grid.text
    # Its page as a picture, with where each piece of text was read.
    page = client.get(f"/api/mail/{email.id}/files/{pdf['n']}/pages/1/regions", headers=PAGE)
    assert page.status_code == 200 and any("INV-2002" in region["text"] for region in page.json()["regions"])


def test_a_held_emails_zipped_file_stays_locked(store, settings, monkeypatch):
    client, email, _files = _zip_client(store, settings)
    monkeypatch.setattr(fraud, "attachments_locked", lambda _email: True)
    detail = client.get(f"/api/mail/{email.id}", headers=PAGE).json()
    assert detail["attachments"] and not any(key in f for f in detail["attachments"] for key in ("clip", "download", "view", "preview", "show"))
    for n in range(1, len(email.attachments) + 1):
        for path in (f"/inbox/{email.id}/files/{n}/view", f"/inbox/{email.id}/files/{n}/download", f"/api/mail/{email.id}/files/{n}",
                     f"/api/mail/{email.id}/files/{n}/sheet", f"/api/mail/{email.id}/files/{n}/pages/1/regions"):
            assert client.get(path, headers=PAGE).status_code == 403, path


def test_a_zipped_file_that_is_not_the_one_read_is_not_served(store, settings):
    # The zip on disk was replaced since: the file inside it is no longer the one the email came with.
    import zipfile

    client, email, _files = _zip_client(store, settings)
    [kept] = settings.data_dir.rglob("*.zip")
    with zipfile.ZipFile(kept, "w") as archive:
        archive.writestr("invoice.pdf", b"%PDF-1.4 something else")
    n = _n(email, "invoice.pdf")
    assert client.get(f"/inbox/{email.id}/files/{n}/view").status_code == 404


def test_a_zip_another_program_has_open_is_tried_again(store, settings, monkeypatch):
    # A virus scanner holds the zip for a moment: the page still opens, and the next look at it has the file.
    from controller_inbox import folder_mail, memo

    client, email, files = _zip_client(store, settings)
    memo.clear_all()
    read = folder_mail._zipped_files

    def busy(_folder):
        raise PermissionError("The process cannot access the file because it is being used by another process")

    n = _n(email, next(att.filename for att in email.attachments if att.filename.endswith("invoice.pdf")))
    monkeypatch.setattr(folder_mail, "_zipped_files", busy)
    detail = client.get(f"/api/mail/{email.id}", headers=PAGE)
    assert detail.status_code == 200 and not detail.json()["attachments"][n - 1]["download"]
    assert client.get(f"/inbox/{email.id}/files/{n}/download").status_code == 404
    monkeypatch.setattr(folder_mail, "_zipped_files", read)
    assert client.get(f"/api/mail/{email.id}", headers=PAGE).json()["attachments"][n - 1]["download"]
    assert client.get(f"/inbox/{email.id}/files/{n}/download").content == files["invoice.pdf"]


# An empty file, and one that is no document --------------------------------------------------------


def test_an_empty_file_says_it_is_empty_and_no_program_is_called_a_scan(store, settings):
    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "odd.msg", "Files for you", "See attached.", sender_name="Maya Chen", sender_email="maya@taz.com",
              attachments=[("empty.pdf", b"", "application/pdf"), ("statement.pdf", b"", "application/pdf"), ("setup.exe", b"MZ" + bytes(4000), "application/octet-stream")])
    [email] = ingest_folder(store, settings)
    client = TestClient(web.create_app(settings, store))
    files = {f["name"]: f for f in client.get(f"/api/mail/{email.id}", headers=PAGE).json()["attachments"]}
    empty, program = files["empty.pdf"], files["setup.exe"]
    assert empty["clip"] == "This file is empty (0 bytes). Ask the sender to send it again."
    assert empty["type_label"] == "Empty file" and not empty["confidence"]
    assert empty["zip"] == "" and not (empty["has_text"] or empty["view"] or empty["preview"] or empty["show"])
    assert "scan" not in program["type_label"].lower()
    # Its name alone makes no work: there is no statement in it to reconcile.
    assert files["statement.pdf"]["type_label"] == "Empty file" and email.actions == []
    opened = client.get(f"/api/mail/{email.id}/files/{empty['n']}", headers=PAGE).json()
    assert opened["file"]["unreadable"] == empty["clip"] and opened["vision"]["offer"] is None and not opened["file"]["view"]


def test_the_attachments_page_opens_each_file_and_speaks_plainly(client, store, mail):
    budget = mail["Q4 budget draft"]
    files = [
        replace(budget.attachments[0], id=f"{budget.id}:{name}", filename=name, size_bytes=size, extracted_text=text, sha256=name)
        for name, size, text in [("b.xlsx", 11, "[extraction error: File is not a zip file]"), ("c.pdf", 0, ""), ("a.xlsx", 900, "Rent 1,200.00")]
    ]
    store.upsert_email(replace(budget, attachments=files))
    page = client.get("/attachments").text
    for n, name in enumerate(["a.xlsx", "b.xlsx", "c.pdf"], start=1):
        assert f'<a href="/inbox/{budget.id}/files/{n}">{name}</a>' in page
        assert f"<h2>{name}" in client.get(f"/inbox/{budget.id}/files/{n}").text, "the link opens that file"
    assert "Excel workbook" in page and "openxmlformats" not in page
    assert "extraction error" not in page and "damaged or cut short" in page
    assert "This file is empty" in page and "Empty file" in page
    empty = client.get(f"/inbox/{budget.id}/files/3").text
    assert "Ask the sender to send it again." in empty and "Open the original" not in empty and "vision model" not in empty
    scam = next(email for email in mail.values() if "fraud_risk" in email.flags)
    assert f"/inbox/{scam.id}/files/" not in page


def test_a_workbooks_page_shows_it_as_it_looks_unless_words_are_looked_for(client, mail):
    budget = mail["Q4 budget draft"]
    at = f"/inbox/{budget.id}/files/{_n(budget, 'Q4 budget.xlsx')}"
    page = client.get(at).text
    assert "data-look" in page and "preview.css" in page and "The text CloseDesk read from it" in page
    found = client.get(at, params={"q": "Q4"}).text
    assert "data-look" not in found and "See the file as it looks" in found and "file-text" not in found
