"""An attachment with a long name in a deep folder (Documents in OneDrive): Windows opens a path of 260 characters or
more only when it is written in its long form, so every place that keeps or looks up an email's files uses that."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

import pytest

from controller_inbox import agent, chats, config, folder_mail
from controller_inbox.demo import make_pdf
from controller_inbox.folder_mail import ingest_folder, safe_filename

NAME = "Northwind Industries - Consolidated Trial Balance and Intercompany Eliminations - September 2026 - FINAL v3 (reviewed by Controller).pdf"
INVOICE = make_pdf([["Northwind Supply", "Invoice INV-9000", "Total due $4,250.00"]])


def drop(settings, *, name: str = NAME, stem: str = "m") -> None:
    message = EmailMessage()
    message["From"], message["Subject"], message["Message-ID"] = "ap@northwind.com", "Trial balance", "<tb@northwind.com>"
    message["Date"] = "Mon, 21 Sep 2026 08:00:00 -0400"
    message.set_content("Please see the attached.")
    message.add_attachment(INVOICE, maintype="application", subtype="pdf", filename=name)
    settings.ensure_data_dir()
    (settings.inbox_incoming / f"{stem}.eml").write_bytes(bytes(message))


def test_the_long_form_of_a_windows_path():
    assert config.long_form(r"C:\Users\Maya\CloseDesk\inbox") == r"\\?\C:\Users\Maya\CloseDesk\inbox"
    assert config.long_form(r"\\server\share\CloseDesk") == r"\\?\UNC\server\share\CloseDesk"
    assert config.long_form(r"\\?\C:\Users\Maya") == r"\\?\C:\Users\Maya"


def test_every_place_that_keeps_or_finds_an_emails_files_uses_the_long_form(store, settings, monkeypatch):
    # Played with another folder in the long form's place: a file kept or looked for in the short form isn't there.
    monkeypatch.setattr(config, "long_path", lambda path: Path(str(path).replace(f"{os.sep}extracted", f"{os.sep}long-form")))
    drop(settings)
    ingest_folder(store, settings)
    (email,) = store.list_emails(limit=5)
    (att,) = email.attachments
    assert not list(settings.inbox_extracted.iterdir())
    assert agent.original_file(settings, email, att).name == NAME and agent.original_data(settings, email, att) == INVOICE
    store.set_attachment_text(att.id, "as an older reader left it")
    store.set_state(folder_mail.READER_KEY, "")
    assert folder_mail.reread_attachments(store, settings) == 1
    store.create_chat("a" * 32)
    chats.add_file(store, settings, "a" * 32, "notes.txt", "text/plain", b"hello")
    kept = chats.files_dir(settings, "a" * 32) / "notes.txt"
    assert kept.is_file() and "long-form" in str(kept)
    chats.delete(store, settings, "a" * 32)
    assert not kept.parent.exists() and not list(settings.inbox_extracted.iterdir())


def test_a_dropped_email_is_put_away_under_a_name_that_fits(store, settings, monkeypatch):
    folder = settings.inbox_processed / datetime.now(settings.tz).strftime("%Y-%m-%d")
    longest = len(str(folder.absolute())) + 60
    monkeypatch.setattr(folder_mail, "LONGEST_PATH", longest)
    drop(settings, name="a.pdf", stem="Trial balance and eliminations " + "x" * 90)
    ingest_folder(store, settings)
    (landed,) = folder.iterdir()
    assert landed.suffix == ".eml" and landed.name.startswith("Trial balance and") and len(str(landed.absolute())) <= longest
    assert not list(settings.inbox_incoming.iterdir())


@pytest.mark.parametrize("name,kept", [
    ("AUX.pdf", "_AUX.pdf"), ("con.txt", "_con.txt"), ("NUL", "_NUL"), ("COM1.final.xlsx", "_COM1.final.xlsx"), ("LPT9 .pdf", "_LPT9 .pdf"),
    ("Console.pdf", "Console.pdf"), ("COM10.pdf", "COM10.pdf"), ("Auxiliary ledger.xlsx", "Auxiliary ledger.xlsx"),
])
def test_a_name_windows_keeps_for_itself_is_changed(name, kept):
    assert safe_filename(name) == kept


@pytest.mark.skipif(os.name != "nt", reason="Windows' own limit on a path")
def test_a_long_name_in_a_deep_folder_on_windows(store, settings, tmp_path):
    settings.inbox_dir = tmp_path / ("OneDrive - Northwind Industries Inc " + "x" * 60) / "Documents" / "inbox"
    drop(settings)
    report: dict = {}
    ingest_folder(store, settings, report=report)
    assert not report["failed"], report["failed"]
    (email,) = store.list_emails(limit=5)
    (att,) = email.attachments
    assert agent.original_data(settings, email, att) == INVOICE
    assert email.received_at.startswith(datetime(2026, 9, 21, 12, tzinfo=timezone.utc).date().isoformat())
