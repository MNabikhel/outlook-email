"""One email that can't be read, for whatever reason, is kept and said, and takes no other with it."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, extract, invoices, month_end, pay_word, services
from controller_inbox.config import Settings
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.graph import GraphError
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import ingest_mailbox
from controller_inbox.store import Store
from controller_inbox.web import create_app

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)


def _put(settings: Settings, name: str, subject: str, body: str, *, sender: str = "Harbor Steel <ar@harborsteel.example>", to: str = "Dana <dana@ridgeline.example>", files: tuple = ()) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, to, subject
    message["Date"] = "Mon, 21 Dec 2026 09:00:00 +0000"
    message["Message-ID"] = f"<{name}@odd.example>"
    message.set_content(body)
    for filename, (kind, sub), data in files:
        message.add_attachment(data, maintype=kind, subtype=sub, filename=filename)
    settings.ensure_data_dir()
    (settings.inbox_incoming / f"{name}.eml").write_bytes(bytes(message))


def _shown(store: Store, settings: Settings) -> list[dict]:
    return [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]


MARK = "zebrawood"


def _fails_on_mark(monkeypatch: pytest.MonkeyPatch, *places: tuple[object, str]) -> None:
    for module, name in places:
        real = getattr(module, name)

        def reader(text, *args, _real=real, **kwargs):
            if isinstance(text, str) and MARK in text:
                raise RuntimeError("no reading of this one")
            return _real(text, *args, **kwargs)

        monkeypatch.setattr(module, name, reader)


def _invoice(number: str, amount: str) -> str:
    return f"Invoice number: {number}\nAmount due: {amount}\nDue date: December 28, 2026"


def test_an_email_that_fails_as_it_comes_in_is_kept_and_said(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import pipeline

    _put(settings, "a", "Invoice AB-1", _invoice("AB-1", "$1,200.00") + f"\n{MARK}")
    _put(settings, "b", "Invoice AB-2", _invoice("AB-2", "$75.00"))
    with monkeypatch.context() as patched:
        _fails_on_mark(patched, (pipeline, "extract_fields"))
        assert [email.subject for email in ingest_folder(store, settings, now=NOW)] == ["Invoice AB-2"]
    assert [path.name for path in settings.inbox_failed.glob("*.eml")], "the file is kept"
    assert services.not_read(store, settings), "and said on Today"


class _Mailbox:
    """Microsoft 365, where one message can't be fetched for as long as it is in ``broken``."""

    def __init__(self, raws: list[RawMessage], broken: set[str]):
        self.raws, self.broken = raws, broken

    def list_messages(self, received_after=None):
        return iter([raw for raw in self.raws if received_after is None or raw.received_at >= received_after])

    def get_attachments(self, message_id):
        if message_id in self.broken:
            raise GraphError("Microsoft Graph sent something odd")
        return []

    def apply_categories(self, message_id, categories, flag):
        return "skipped"


def _raw(message_id: str, subject: str) -> RawMessage:
    return RawMessage(
        id=message_id, source="graph", subject=subject, sender_name="Harbor Steel", sender_email="ar@harborsteel.example", body_text="Please see the attached invoice.",
        body_preview="", received_at=NOW - timedelta(minutes=30), has_attachments=True)


def test_a_microsoft_365_message_that_cannot_be_read_is_said_until_it_is(store: Store, settings: Settings, monkeypatch):
    monkeypatch.setattr(Settings, "graph_configured", property(lambda self: True))
    mailbox = _Mailbox([_raw("bad", "Invoice AB-1"), _raw("fine", "Invoice AB-2")], {"bad"})
    after = NOW - timedelta(days=2)
    assert [email.subject for email in ingest_mailbox(mailbox, store, settings, received_after=after, now=NOW)] == ["Invoice AB-2"]
    said = str(services.not_read(store, settings))
    assert "An email in Microsoft 365 couldn't be read" in said and "Invoice AB-1" in said and "Invoice AB-2" not in said
    mailbox.broken.clear()
    ingest_mailbox(mailbox, store, settings, received_after=after, now=NOW + timedelta(hours=1))
    assert store.get_email("bad") is not None and "Microsoft 365" not in str(services.not_read(store, settings))


def _stored(store: Store, settings: Settings) -> None:
    _put(settings, "a", "Invoice AB-1", _invoice("AB-1", "$1,200.00") + f"\n{MARK}")
    _put(settings, "b", "Invoice AB-2", _invoice("AB-2", "$75.00"))
    assert len(ingest_folder(store, settings, now=NOW)) == 2


def test_a_stored_bill_that_fails_is_listed_as_it_was_read_and_says_so(store: Store, settings: Settings, monkeypatch):
    _stored(store, settings)
    _fails_on_mark(monkeypatch, (invoices, "on_show"), (bills, "own_words"), (extract, "in_english"))
    shown = {bill["invoice"]: bill for bill in _shown(store, settings)}
    assert set(shown) == {"AB-1", "AB-2"}
    assert shown["AB-1"]["amount"] == 1200.0 and bills.NOT_READ_AGAIN in shown["AB-1"]["note"]
    assert shown["AB-2"]["amount"] == 75.0 and shown["AB-2"]["note"] == ""
    assert month_end.board(store, settings, TODAY)
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"}, raise_server_exceptions=False)
    assert {client.get(page).status_code for page in ("/", "/bills", "/month-end", "/coding", "/api/bills", "/api/tasks")} == {200}


def test_one_bill_marked_done_does_not_take_the_others_of_an_email_that_fails(store: Store, settings: Settings, monkeypatch):
    files = tuple((f"{number}.txt", ("text", "plain"), f"{_invoice(number, total)}\n{MARK}".encode()) for number, total in (("AB-1", "$1,200.00"), ("AB-2", "$75.00")))
    _put(settings, "two", "Two invoices", "Please see the attached.", files=files)
    [email] = ingest_folder(store, settings, now=NOW)
    first = next(att for att in email.attachments if att.filename == "AB-1.txt")
    store.mark_bill(email.id, first.sha256, "done", tasks=[])
    _fails_on_mark(monkeypatch, (invoices, "on_show"), (bills, "own_words"), (extract, "in_english"))
    [left] = _shown(store, settings)
    assert bills.NOT_READ_AGAIN in left["note"], "AB-2 is still to pay, so the email stays on the page"


def test_a_damaged_database_is_not_laid_on_an_email(store: Store, settings: Settings, monkeypatch):
    _stored(store, settings)

    def broken(*args, **kwargs):
        raise sqlite3.DatabaseError("database disk image is malformed")

    monkeypatch.setattr(bills, "_brought", broken)
    with pytest.raises(sqlite3.DatabaseError):
        bills.board(store, settings, TODAY)


@pytest.mark.parametrize("reader", ["read", "_named_in"])
def test_a_colleagues_email_that_fails_is_asked_about_and_the_others_count(store: Store, settings: Settings, monkeypatch, reader: str):
    _put(settings, "a", "Invoice AB-1", _invoice("AB-1", "$1,200.00"))
    _put(settings, "b", "Invoice AB-2", _invoice("AB-2", "$75.00"))
    _put(settings, "c", "AB-1", f"Dana, please hold payment on invoice AB-1. {MARK}", sender="Mike Reyes <mike@ridgeline.example>")
    _put(settings, "d", "AB-2", "Dana, please hold payment on invoice AB-2.", sender="Ann Cole <ann@ridgeline.example>")
    ingest_folder(store, settings, now=NOW)
    if reader == "read":
        real = pay_word.read
        monkeypatch.setattr(pay_word, "read", lambda subject, body: 1 / 0 if MARK in body else real(subject, body))
    else:
        _fails_on_mark(monkeypatch, (pay_word, "_named_in"))
    page = bills.board(store, settings, TODAY)
    held = {bill["invoice"]: bool(bill["hold"]) for group in page["groups"] for bill in group["bills"]}
    assert held == {"AB-1": False, "AB-2": True}
    assert [(ask["who"], ask["bills"]) for ask in page["asks"]] == [("Mike Reyes", [])] and "Open it to see" in page["asks"][0]["line"]


def test_the_colleagues_email_that_fails_is_found_without_going_through_each_alone(store: Store, settings: Settings, monkeypatch):
    _put(settings, "a", "Invoice AB-1", _invoice("AB-1", "$1,200.00"))
    for n in range(32):
        words = MARK if n == 20 else "Thank you."
        _put(settings, f"n{n}", f"AB-1 {n}", f"Dana, please hold payment on invoice AB-1. {words} {n}", sender=f"Mike {n} <mike{n}@ridgeline.example>")
    ingest_folder(store, settings, now=NOW)
    _fails_on_mark(monkeypatch, (pay_word, "_named_in"))
    real, tried = pay_word._attached, []
    monkeypatch.setattr(pay_word, "_attached", lambda store, settings, bills, today, found, *rest: tried.append(len(found)) or real(store, settings, bills, today, found, *rest))
    page = bills.board(store, settings, TODAY)
    assert [ask["who"] for ask in page["asks"]] == ["Mike 20"]
    assert len(tried) < 16, "a year of a company's mail, each gone through alone, would take the page minutes"
