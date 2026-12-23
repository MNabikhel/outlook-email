"""Real mail takes the sample's place: what CloseDesk wrote for the sample goes with it, and nothing else does."""

from __future__ import annotations

from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

from controller_inbox import folder_mail
from controller_inbox.cli import DEMO_NOW
from controller_inbox.config import Settings
from controller_inbox.digest import build_digest, write_digest_files
from controller_inbox.folder_mail import ingest_folder, remove_sample
from controller_inbox.store import Store


def _drop(settings: Settings, subject: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Acme <ar@acme.example>", "me@example.com", subject
    message.set_content("Invoice AC-100 for $512.00 is due January 8, 2027. Please pay.")
    settings.ensure_data_dir()
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    (settings.inbox_incoming / "real.eml").write_bytes(message.as_bytes())


def _digest(store: Store, settings: Settings, when: datetime) -> list[Path]:
    write_digest_files(build_digest(store, as_of=when.date(), generated_at=when), settings.digest_dir, when.date().isoformat())
    return [settings.digest_dir / f"{when.date().isoformat()}.{kind}" for kind in ("md", "html", "json")]


def _sample_files(store: Store, settings: Settings) -> list[Path]:
    files = [settings.inbox_extracted / e.id / a.filename for e in store.list_emails(limit=-1) if e.source == "demo" for a in e.attachments]
    assert files and all(path.is_file() for path in files)
    return files


def test_the_samples_files_go_with_it(loaded: Store, settings: Settings, as_of_now):
    files = _sample_files(loaded, settings)
    digest = _digest(loaded, settings, as_of_now)
    _drop(settings, "Invoice AC-100")
    report: dict = {}
    ingest_folder(loaded, settings, report=report)
    assert report["sample_cleared"]
    assert not [path for path in files + digest if path.exists()]
    assert not list(settings.inbox_extracted.glob("demo-*"))
    assert [e.subject for e in loaded.list_emails()] == ["Invoice AC-100"]


def test_your_own_files_stay_when_the_sample_goes(loaded: Store, settings: Settings, as_of_now):
    files = _sample_files(loaded, settings)
    # Yours: a file you put beside a sample one, one you saved over, and one in a folder that only looks like the sample's.
    beside = files[0].parent / "my notes.txt"
    changed = files[-1]
    lookalike = settings.inbox_extracted / "demo-mine" / "keep.pdf"
    lookalike.parent.mkdir(parents=True)
    for path in (beside, changed, lookalike):
        path.write_bytes(b"my own words")
    # A digest of an earlier day with real mail in it, and a file of yours among the digests.
    _digest(loaded, settings, as_of_now)
    earlier = as_of_now - timedelta(days=3)
    real = settings.digest_dir / f"{earlier.date().isoformat()}.json"
    real.write_text('{"date": "x", "focus": [{"email_id": "demo-pbc"}, {"email_id": "a-real-one"}]}', encoding="utf-8")
    (real.with_suffix(".md")).write_text("real day", encoding="utf-8")
    own = settings.digest_dir / "2026-09-01.md"
    own.write_text("my own words", encoding="utf-8")
    remove_sample(loaded, settings)
    assert all(path.exists() for path in (beside, changed, lookalike, real, real.with_suffix(".md"), own))
    assert not files[0].exists()


def test_a_sample_file_open_elsewhere_is_left_without_an_error(loaded: Store, settings: Settings, monkeypatch):
    files = _sample_files(loaded, settings)
    unlink = Path.unlink

    def held(path, *args, **kwargs):
        if path.name == files[0].name:
            raise PermissionError("in use")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", held)
    _drop(settings, "Invoice AC-100")
    report: dict = {}
    ingest_folder(loaded, settings, report=report)
    assert report["sample_cleared"] and not report.get("failed")
    assert files[0].exists() and not files[-1].exists()


def test_a_sample_put_back_has_its_files_again(loaded: Store, settings: Settings, monkeypatch):
    """Your first email couldn't be read after all, so the sample comes back: with its attachments and its digest."""
    files = _sample_files(loaded, settings)
    digest = _digest(loaded, settings, DEMO_NOW)
    real = folder_mail.process_message

    def fails_on_yours(raw, *args, **kwargs):
        if not raw.id.startswith("demo-"):
            raise ValueError("couldn't read it")
        return real(raw, *args, **kwargs)

    monkeypatch.setattr(folder_mail, "process_message", fails_on_yours)
    _drop(settings, "Invoice AC-100")
    report: dict = {}
    ingest_folder(loaded, settings, report=report)
    assert report["failed"] and not report.get("sample_cleared")
    assert all(path.exists() for path in files + digest)
    assert loaded.latest_digest()
