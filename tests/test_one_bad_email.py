"""One email that can't be read, for whatever reason, is kept and said, and takes no other with it."""

from __future__ import annotations

import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, extract, fraud, invoices, memo, month_end, pay_word, services
from controller_inbox.config import Settings
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.graph import GraphError
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import ingest_mailbox, process_message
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


def _forget() -> None:
    """Nothing read before is kept, as after CloseDesk was started: neither a page nor the words of one email."""
    memo.clear_all()
    for name, module in list(sys.modules.items()):
        if name.startswith("controller_inbox."):
            for one in list(vars(module).values()):
                if callable(clear := getattr(one, "cache_clear", None)):
                    clear()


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


def test_a_stored_bill_that_fails_is_listed_with_no_amount_and_says_so(store: Store, settings: Settings, monkeypatch):
    _stored(store, settings)
    _fails_on_mark(monkeypatch, (invoices, "on_show"), (bills, "own_words"), (extract, "in_english"))
    shown = {bill["invoice"]: bill for bill in _shown(store, settings)}
    assert set(shown) == {"AB-1", "AB-2"}
    assert shown["AB-1"]["amount"] is None and bills.NOT_READ_AGAIN in shown["AB-1"]["note"]
    assert shown["AB-2"]["amount"] == 75.0 and shown["AB-2"]["note"] == ""
    assert month_end.board(store, settings, TODAY, TODAY.replace(day=1))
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


# --- What the bill of an email that can't be read again says, and what can be done with it ------------------------------

OLSEN = """Hi Pat,

Invoice OF-7731 for $27,615.30 is attached, due January 8, 2027. It covers the November loads.

Greta Olsen
Olsen Freight"""
OLSEN_FILE = b"Olsen Freight\nINVOICE OF-7731\nInvoice date: December 1, 2026\nDue date: January 8, 2027\nTotal amount due: $27,615.30"


def _came(store: Store, settings: Settings, msg_id: str, subject: str, sender: str, body: str, files: tuple = (), *, minutes: int = 60, days: int = 0):
    return process_message(RawMessage(
        id=msg_id, subject=subject, sender_name=sender.split("@")[0].title(), sender_email=sender, received_at=NOW - timedelta(days=days, minutes=minutes), body_text=body, body_preview=body[:200],
        has_attachments=bool(files), internet_message_id=f"<{msg_id}@x>", source="folder", threading={"to": ["pat@taz.example"]},
        attachments=[RawAttachment(id=str(n), filename=name, content_type="text/plain", size_bytes=len(data), content=data) for n, (name, data) in enumerate(files)],
    ), store, settings, now=NOW)


def _held_and_passed_on(store: Store, settings: Settings, *, files: tuple = (("OF-7731.txt", OLSEN_FILE),)):
    """A colleague's forward of an invoice that you then reported as fraud."""
    _came(store, settings, "o1", "Invoice OF-7731", "greta@olsenfreight.example", OLSEN, (("OF-7731.txt", OLSEN_FILE),))
    quoted = f"From: Greta Olsen <greta@olsenfreight.example>\nSent: Tuesday, December 22, 2026 7:00 AM\nTo: Pat <pat@taz.example>\nSubject: Invoice OF-7731\n\n{OLSEN}"
    _came(store, settings, "j1", "FW: Invoice OF-7731", "jamie@taz.example", f"Pat, please pay this one with Tuesday's run. {MARK}\n\nJamie\n\n{quoted}", files, minutes=30)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert "o1" in store.held_ids() and "j1" not in store.held_ids()


def _cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """The invoices of an email with the word can't be told any more."""
    real = invoices.of_email

    def of_email(email, received):
        if MARK in (email.body_text or "") or any(MARK in (att.extracted_text or "") for att in email.attachments):
            raise RuntimeError("no reading of this one")
        return real(email, received)

    monkeypatch.setattr(invoices, "of_email", of_email)
    _forget()  # as after a start: what was read before is not to stand in for it


def test_a_forward_of_a_held_invoice_that_fails_is_no_bill(store: Store, settings: Settings, monkeypatch):
    _held_and_passed_on(store, settings)
    before = [bill["id"] for bill in _shown(store, settings)]
    _cannot_be_read(monkeypatch)
    page = bills.board(store, settings, TODAY)
    assert before == [] == [bill["id"] for bill in _shown(store, settings)] and page["totals"] == []
    assert [bill["id"] for bill in page["held"]] == ["o1"]
    assert not [bill for bill in bills.of_one(store, settings, store.get_email("j1"), TODAY) if bill["amount"] is not None]
    assert "27,615" not in str({**month_end.board(store, settings, TODAY, TODAY.replace(day=1)), "held": ""})


def test_a_forward_of_held_mail_that_fails_still_lists_the_file_that_is_its_own(store: Store, settings: Settings, monkeypatch):
    _held_and_passed_on(store, settings, files=(("OF-7731.txt", OLSEN_FILE), ("AB-2.txt", _invoice("AB-2", "$75.00").encode())))
    assert [(bill["invoice"], bill["amount"]) for bill in _shown(store, settings)] == [("AB-2", 75.0)]
    _cannot_be_read(monkeypatch)
    [bill] = _shown(store, settings)
    assert (bill["id"], bill["invoice"], bill["amount"], bill["counted"]) == ("j1", "AB-2", None, False)
    assert bills.board(store, settings, TODAY)["totals"] == []


def test_when_it_cannot_be_told_whether_it_passes_on_held_mail_nothing_of_it_is_said(store: Store, settings: Settings, monkeypatch):
    _held_and_passed_on(store, settings)
    real = fraud.as_model_reads
    monkeypatch.setattr(fraud, "as_model_reads", lambda store, email, **kwargs: 1 / 0 if email.id == "j1" else real(store, email, **kwargs))
    _forget()
    page = bills.board(store, settings, TODAY)
    [bill] = _shown(store, settings)
    assert (bill["id"], bill["invoice"], bill["amount"], bill["amount_label"], bill["due"], bill["counted"], bill["file"]) == ("j1", "", None, "", "", False, "")
    assert bills.NOT_READ_AGAIN in bill["note"] and page["totals"] == []
    assert month_end.board(store, settings, TODAY, TODAY.replace(day=1))
    assert services.mark_bill(store, settings, "j1", bill["key"], "done", TODAY)["email_done"]


def _two(store: Store, settings: Settings):
    files = tuple((f"{number}.txt", f"{_invoice(number, total)}\n{MARK}".encode()) for number, total in (("AB-1", "$1,200.00"), ("AB-2", "$75.00")))
    email = _came(store, settings, "two", "Two invoices", "ar@harborsteel.example", "Please see the attached.", files)
    return {att.filename[:4]: att.sha256 for att in email.attachments}


def test_each_bill_of_an_email_that_fails_keeps_its_own_mark_and_hold(store: Store, settings: Settings, monkeypatch):
    keys = _two(store, settings)
    services.mark_bill(store, settings, "two", keys["AB-1"], "done", TODAY)
    services.mark_paying(store, settings, "two", keys["AB-2"], "hold", TODAY, reason="Wrong price")
    _cannot_be_read(monkeypatch)
    page = bills.board(store, settings, TODAY)
    [left] = _shown(store, settings)
    assert (left["invoice"], left["key"], left["amount"], left["counted"], left["group"]) == ("AB-2", keys["AB-2"], None, False, "hold")
    assert [(bill["invoice"], bill["mark"]) for bill in page["off"]] == [("AB-1", "done")]
    assert page["totals"] == [] == page["on_hold"]["totals"]
    month = month_end.board(store, settings, TODAY, TODAY.replace(day=1))
    assert [row["email_id"] for group in month["open"] for row in group["rows"] if group["key"] == "hold"] == ["two"], "Month-end says it is held too"
    services.mark_paying(store, settings, "two", keys["AB-2"], "lifted", TODAY)
    assert services.mark_bill(store, settings, "two", keys["AB-2"], "done", TODAY)["email_done"], "the last one closes the email"
    services.mark_bill(store, settings, "two", keys["AB-1"], "", TODAY)
    assert [bill["key"] for bill in _shown(store, settings)] == [keys["AB-1"]]


def test_a_bill_inside_a_file_of_several_keeps_its_mark_too(store: Store, settings: Settings, monkeypatch):
    pages = "\n".join(f"[page {n}]\nHarbor Steel\n{_invoice(number, total)}" for n, (number, total) in enumerate((("AB-1", "$1,200.00"), ("AB-2", "$75.00")), 1))
    email = _came(store, settings, "pages", "Two invoices", "ar@harborsteel.example", "Please see the attached.", (("both.txt", f"{pages}\n{MARK}".encode()),))
    read = {bill["invoice"]: bill["key"] for bill in _shown(store, settings)}
    assert set(read) == {"AB-1", "AB-2"} and email.extracted.several == 2
    services.mark_bill(store, settings, "pages", read["AB-1"], "done", TODAY)
    _cannot_be_read(monkeypatch)
    assert [(bill["key"], bill["invoice"], bill["amount"]) for bill in _shown(store, settings)] == [(read["AB-2"], "AB-2", None)]


@pytest.mark.parametrize("place", ["reading", "the bill"])
@pytest.mark.parametrize("files", [True, False], ids=["a file", "only words"])
def test_a_bill_that_fails_can_be_marked_by_its_own_buttons(store: Store, settings: Settings, monkeypatch, files: bool, place: str):
    words = f"{_invoice('AB-1', '$1,200.00')}\n{MARK}"
    _came(store, settings, "one", "Invoice AB-1", "ar@harborsteel.example", "Please see the attached." if files else words, (("AB-1.txt", words.encode()),) if files else ())
    [was] = _shown(store, settings)
    if place == "reading":
        _cannot_be_read(monkeypatch)
    else:
        real = bills._vendor
        monkeypatch.setattr(bills, "_vendor", lambda email, invoice, *rest: 1 / 0 if MARK in invoice.text else real(email, invoice, *rest))
        _forget()
    [bill] = _shown(store, settings)
    assert (bill["key"], bill["amount"], bill["counted"]) == (was["key"], None, False) and bills.NOT_READ_AGAIN in bill["note"]
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"}, raise_server_exceptions=False)
    assert services.mark_paying(store, settings, "one", bill["key"], "hold", TODAY) == "bill-on-hold"
    assert [one["group"] for one in _shown(store, settings)] == ["hold"]
    assert services.mark_paying(store, settings, "one", bill["key"], "undo", TODAY) == "bill-undone"
    services.mark_bill(store, settings, "one", bill["key"], "not_bill", TODAY)
    assert _shown(store, settings) == [] and [one["mark"] for one in bills.of_one(store, settings, store.get_email("one"), TODAY)] == ["not_bill"]
    assert [one.not_bill for one in month_end._read_bills(store, settings, ["one"], TODAY, bills.held_near(store), ())] == [True], "nor does it come back in Month-end"
    services.mark_bill(store, settings, "one", bill["key"], "", TODAY)
    assert services.mark_bill(store, settings, "one", bill["key"], "done", TODAY)["email_done"]
    assert {client.get(page).status_code for page in ("/", "/bills", "/month-end", "/api/bills")} == {200}


@pytest.mark.parametrize("total", ["Total: -$450.00", "Total: $450.00\nPAID IN FULL\nBalance due: $0.00"])
def test_a_credit_or_a_paid_bill_that_fails_is_not_added_up(store: Store, settings: Settings, monkeypatch, total: str):
    _came(store, settings, "one", "Invoice AB-1", "ar@harborsteel.example", "Please see the attached.", (("AB-1.txt", f"Invoice number: AB-1\n{total}\n{MARK}".encode()),))
    _cannot_be_read(monkeypatch)
    assert bills.board(store, settings, TODAY)["totals"] == []


def test_another_copy_of_a_bill_that_fails_is_still_added_up(store: Store, settings: Settings, monkeypatch):
    _two(store, settings)
    _came(store, settings, "again", "Invoice AB-1", "ar@harborsteel.example", "Please see the attached.", (("again.txt", _invoice("AB-1", "$1,200.00").encode()),), minutes=5)
    _cannot_be_read(monkeypatch)
    assert bills.board(store, settings, TODAY)["totals"] == ["$1,200.00"]


@pytest.mark.parametrize("days, done", [(0, True), (60, False), (60, True), (115, False)])
def test_an_unread_email_is_named_wherever_a_hold_in_it_would_count(store: Store, settings: Settings, monkeypatch, days: int, done: bool):
    _put(settings, "a", "Invoice AB-1", _invoice("AB-1", "$1,200.00"))
    _put(settings, "b", "Invoice AB-2", _invoice("AB-2", "$75.00"))
    ingest_folder(store, settings, now=NOW)
    _came(store, settings, "hold", "AB-1", "mike@ridgeline.example", f"Dana, please hold payment on invoice AB-1. {MARK}", days=days)
    if done:
        services.mark_done(store, "hold", True)
    assert {bill["invoice"]: bool(bill["hold"]) for bill in _shown(store, settings)} == {"AB-1": True, "AB-2": False}, "read, it holds the bill"
    real = pay_word.read
    monkeypatch.setattr(pay_word, "read", lambda subject, body: 1 / 0 if MARK in body else real(subject, body))
    _forget()
    [ask] = bills.board(store, settings, TODAY)["asks"]
    assert ask["id"] == "hold" and "Open it to see whether it holds a payment" in ask["line"]
    services.mark_paying(store, settings, "hold", "", "not", TODAY)
    assert bills.board(store, settings, TODAY)["asks"] == [], "until you say it is about none of them"


# --- Named on Today until it is here -----------------------------------------------------------------------------------


def _eml(raw: RawMessage) -> bytes:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = f"{raw.sender_name} <{raw.sender_email}>", "Dana <dana@ridgeline.example>", raw.subject
    message["Date"] = raw.received_at.strftime("%a, %d %b %Y %H:%M:%S +0000")
    message["Message-ID"] = raw.internet_message_id
    message.set_content(raw.body_text)
    return bytes(message)


def _with_message_id(message_id: str, subject: str, *, minutes: int = 30) -> RawMessage:
    raw = _raw(message_id, subject)
    raw.internet_message_id, raw.received_at = "<same@harborsteel.example>", NOW - timedelta(minutes=minutes)
    return raw


def test_a_message_moved_in_outlook_after_it_failed_is_no_longer_named(store: Store, settings: Settings, monkeypatch):
    monkeypatch.setattr(Settings, "graph_configured", property(lambda self: True))
    after = NOW - timedelta(days=2)
    mailbox = _Mailbox([_with_message_id("inbox-id", "Invoice AB-1")], {"inbox-id"})
    ingest_mailbox(mailbox, store, settings, received_after=after, now=NOW)
    assert "Invoice AB-1" in str(services.not_read(store, settings))
    mailbox.raws = [_with_message_id("moved-id", "Invoice AB-1")]  # Outlook gives a moved message a new id
    ingest_mailbox(mailbox, store, settings, received_after=after, now=NOW + timedelta(hours=1))
    assert store.has_email("moved-id") and "Invoice AB-1" not in str(services.not_read(store, settings))


def test_a_message_that_failed_and_was_then_dropped_in_the_folder_is_no_longer_named(store: Store, settings: Settings, monkeypatch):
    monkeypatch.setattr(Settings, "graph_configured", property(lambda self: True))
    raw = _with_message_id("graph-id", "Invoice AB-1")
    ingest_mailbox(_Mailbox([raw], {"graph-id"}), store, settings, received_after=NOW - timedelta(days=2), now=NOW)
    settings.ensure_data_dir()
    (settings.inbox_incoming / "saved.eml").write_bytes(_eml(raw))
    assert len(ingest_folder(store, settings, now=NOW)) == 1 and not store.has_email("graph-id")
    assert "Microsoft 365" not in str(services.not_read(store, settings))


def test_a_file_of_a_message_that_is_here_already_failed_once_and_is_no_longer_named(store: Store, settings: Settings, monkeypatch):
    monkeypatch.setattr(Settings, "graph_configured", property(lambda self: True))
    raw = _with_message_id("graph-id", "Invoice AB-1")
    settings.ensure_data_dir()
    (settings.inbox_incoming / "saved.eml").write_bytes(_eml(raw))
    ingest_folder(store, settings, now=NOW)
    later = _with_message_id("graph-id", "Invoice AB-1")
    later.received_at += timedelta(seconds=30)  # near enough to be the same message, and it may bring another scan
    mailbox = _Mailbox([later], {"graph-id"})
    after = NOW - timedelta(days=2)
    ingest_mailbox(mailbox, store, settings, received_after=after, now=NOW)
    said = str(services.not_read(store, settings))
    assert "It may bring a file that isn't in CloseDesk" in said and "It isn't in CloseDesk" not in said, "the email itself is here"
    mailbox.broken.clear()
    ingest_mailbox(mailbox, store, settings, received_after=after, now=NOW + timedelta(hours=1))
    assert "Microsoft 365" not in str(services.not_read(store, settings))


def test_another_message_of_a_copier_that_reuses_its_message_id_stays_named(store: Store, settings: Settings, monkeypatch):
    monkeypatch.setattr(Settings, "graph_configured", property(lambda self: True))
    first, second = _with_message_id("scan-1", "Scan from the copier", minutes=90), _with_message_id("scan-2", "Scan from the copier", minutes=20)
    ingest_mailbox(_Mailbox([first, second], {"scan-1"}), store, settings, received_after=NOW - timedelta(days=2), now=NOW)
    assert store.has_email("scan-2") and "An email in Microsoft 365 couldn't be read" in str(services.not_read(store, settings))


# --- One email that fails takes none of the pages that go through all of them ------------------------------------------


def _fails_for(monkeypatch: pytest.MonkeyPatch, module: object, name: str, *ids: str) -> None:
    """The reader ``name`` fails on the emails ``ids``, and reads the others."""
    real = getattr(module, name)

    def reader(*args, **kwargs):
        if any(getattr(one, "id", None) in ids for one in args):
            raise RuntimeError("no reading of this one")
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, reader)
    _forget()


def _pages(store: Store, settings: Settings, *more: str) -> dict[str, int]:
    client = TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"}, raise_server_exceptions=False)
    return {page: code for page in ("/", "/bills", "/bills.csv", "/month-end", "/api/bills", "/attachments", *more) if (code := client.get(page).status_code) != 200}


def _file_bill(store: Store, settings: Settings, msg_id: str, number: str, total: str, *, words: str = "", **more):
    return _came(store, settings, msg_id, f"Invoice {number}", "ar@harborsteel.example", "Please see the attached.", ((f"{number}.txt", f"{_invoice(number, total)}\n{words}".encode()),), **more)


def test_a_held_email_that_fails_stops_no_page_and_its_forward_is_still_known(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import classify

    _held_and_passed_on(store, settings)
    _file_bill(store, settings, "fine", "AB-1", "$1,200.00")
    real = classify.own_words
    monkeypatch.setattr(classify, "own_words", lambda body, *rest, **more: 1 / 0 if body.startswith(OLSEN[:20]) else real(body, *rest, **more))
    _forget()
    page = bills.board(store, settings, TODAY)
    assert [bill["id"] for bill in _shown(store, settings)] == ["fine"] and page["totals"] == ["$1,200.00"]
    assert [bill["id"] for bill in page["held"]] == ["o1"]
    assert _pages(store, settings) == {}
    _file_bill(store, settings, "next", "AB-2", "$75.00")  # and new mail is still read
    assert bills.board(store, settings, TODAY)["totals"] == ["$1,275.00"]


APPLICATION = """APPLICATION AND CERTIFICATE FOR PAYMENT
APPLICATION NO: 4
PERIOD TO: 12/31/2026
1. ORIGINAL CONTRACT SUM $100,000.00
2. Net change by Change Orders $0.00
3. CONTRACT SUM TO DATE $100,000.00
4. TOTAL COMPLETED & STORED TO DATE $40,000.00
5. RETAINAGE $4,000.00
6. TOTAL EARNED LESS RETAINAGE $36,000.00
7. LESS PREVIOUS CERTIFICATES FOR PAYMENT $27,000.00
8. CURRENT PAYMENT DUE $9,000.00
9. BALANCE TO FINISH $64,000.00"""


def test_a_pay_app_or_statement_that_may_pass_on_held_mail_stops_no_page(store: Store, settings: Settings, monkeypatch):
    _held_and_passed_on(store, settings)
    _file_bill(store, settings, "fine", "AB-1", "$1,200.00")
    _came(store, settings, "app", "Pay app 4", "ar@subco.example", "Please see the attached.", (("app4.txt", APPLICATION.encode()),))
    _came(store, settings, "stmt", "Statement of account", "ar@stmtco.example", "Please see the attached.", (("statement.txt", b"STATEMENT OF ACCOUNT\nInvoice | Date | Amount\nST-1 | 11/01/2026 | $100.00\nST-2 | 12/01/2026 | $200.00\nTotal due: $300.00"),))
    _came(store, settings, "talk", "Lunch on Friday", "kim@taz.example", "Shall we have lunch on Friday?")
    assert store.pay_app_emails() == ["app"]
    assert {bill["id"]: bill["amount"] for bill in _shown(store, settings)} == {"fine": 1200.0, "app": 9000.0}
    _fails_for(monkeypatch, fraud, "_held_in", "app", "stmt", "talk", "j1")
    page = bills.board(store, settings, TODAY)
    assert page["totals"] == ["$1,200.00"]
    assert {bill["id"]: bill["amount"] for bill in _shown(store, settings)} == {"fine": 1200.0, "app": None, "j1": None}
    assert _pages(store, settings) == {}


def test_the_excerpt_of_a_held_file_stays_hidden_when_its_forward_fails(store: Store, settings: Settings, monkeypatch):
    _held_and_passed_on(store, settings)
    _fails_for(monkeypatch, fraud, "_held_in", "j1")
    rows = [{"id": att.id, "email_id": "j1", "filename": att.filename, "sha256": att.sha256, "extracted_text": att.extracted_text, "held": False} for att in store.get_email("j1").attachments]
    fraud.hide_held_copies(store, rows)
    assert [(row["held"], row["extracted_text"]) for row in rows] == [(True, None)]


def test_a_later_email_of_the_vendor_that_fails_is_named_on_the_bill(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import cancelled

    _file_bill(store, settings, "one", "AB-1", "$1,200.00")
    _came(store, settings, "off", "Invoice AB-1", "ar@harborsteel.example", "Invoice AB-1 was cancelled. Please disregard it.", minutes=5)
    note = lambda: next(bill["note"] for bill in _shown(store, settings) if bill["id"] == "one")  # noqa: E731
    assert "it was cancelled" in note()
    _fails_for(monkeypatch, cancelled, "says", "off")
    assert "couldn't go through their email of Dec 22" in note() and "open it before paying" in note()
    assert _pages(store, settings) == {}


def test_a_receipt_that_fails_is_named_on_the_bill(store: Store, settings: Settings, monkeypatch):
    _file_bill(store, settings, "one", "AB-1", "$1,200.00", days=3)
    _came(store, settings, "got", "Payment received", "ar@harborsteel.example", f"We received your payment of $1,200.00 for invoice AB-1 {MARK} on December 22.", minutes=5)
    note = lambda: next(bill["note"] for bill in _shown(store, settings) if bill["id"] == "one")  # noqa: E731
    assert "that they received $1,200.00" in note()
    _fails_on_mark(monkeypatch, (bills, "_says_got"))
    _forget()
    assert "couldn't go through their email of Dec 22" in note()


def test_a_credit_memo_that_fails_is_still_said_on_its_invoice(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import links

    _file_bill(store, settings, "one", "AB-1", "$1,200.00")
    _came(store, settings, "credit", "Credit memo CM-17", "ar@harborsteel.example", "Please see the attached.",
          (("CM-17.txt", f"CREDIT MEMO\nCredit memo number: CM-17\nInvoice number: AB-1\nTotal credit: $200.00\n{MARK}".encode()),), minutes=5)
    line = lambda: next(bill["credit"] for bill in _shown(store, settings) if bill["id"] == "one")  # noqa: E731
    was = line()
    assert "CM-17" in was["line"]
    _fails_on_mark(monkeypatch, (links, "_numbers_written"))
    _forget()
    assert line() == was


def test_a_done_invoice_that_fails_stops_no_page(store: Store, settings: Settings, monkeypatch):
    _file_bill(store, settings, "old", "AB-1", "$1,200.00", words=MARK, days=3)
    services.mark_done(store, "old", True)
    _file_bill(store, settings, "again", "AB-1", "$1,200.00")
    _fails_on_mark(monkeypatch, (invoices, "made_out_to"))
    _forget()
    page = bills.board(store, settings, TODAY)
    # What it came to isn't known now, so the later one is still added up, and says to check.
    assert page["totals"] == ["$1,200.00"] and "You marked an email with this invoice number done" in _shown(store, settings)[0]["note"]


def test_a_colleagues_forward_that_fails_leaves_the_pages_of_the_other_emails(store: Store, settings: Settings, monkeypatch):
    _file_bill(store, settings, "fine", "AB-1", "$1,200.00")
    quoted = "From: Lumen <billing@lumen.example>\nSent: Monday, December 21, 2026 9:00 AM\nTo: Jamie\nSubject: Invoice AB-2\n\nPlease see the attached."
    _came(store, settings, "fw", "FW: Invoice AB-2", "jamie@taz.example", f"Pat, please pay. {MARK}\n\n{quoted}", (("AB-2.txt", _invoice("AB-2", "$75.00").encode()),))
    _fails_on_mark(monkeypatch, (invoices, "forwarded_from"))
    _forget()
    assert _pages(store, settings, "/inbox/fine", "/api/mail/fine", "/inbox/fw", "/api/mail/fw", "/api/vendors") == {}


def test_the_email_that_the_page_says_to_open_does_open(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import mail_words

    _came(store, settings, "one", "Invoice AB-1", "ar@harborsteel.example", f"{_invoice('AB-1', '$1,200.00')}\n{MARK}")
    _fails_on_mark(monkeypatch, (mail_words, "unwrap"))
    _forget()
    [bill] = _shown(store, settings)
    assert bills.NOT_READ_AGAIN in bill["note"]
    assert _pages(store, settings, "/inbox/one", "/api/mail/one") == {}


# --- What a page, the chat and a hold say of what can't be gone through -------------------------------------------------


def _client(store: Store, settings: Settings) -> TestClient:
    return TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"}, raise_server_exceptions=False)


@pytest.mark.parametrize("words", ["", "This corrected invoice replaces the one before.", "Paid by direct debit on December 1.", "We paid this already."])
@pytest.mark.parametrize("files", [True, False], ids=["a file", "only words"])
def test_the_bill_of_an_email_that_fails_never_has_an_amount(store: Store, settings: Settings, monkeypatch, words: str, files: bool):
    said = f"{_invoice('AB-1', '$1,200.00')}\n{words}\n{MARK}"
    _came(store, settings, "one", "Invoice AB-1", "ar@harborsteel.example", "Please see the attached." if files else said, (("AB-1.txt", said.encode()),) if files else ())
    _cannot_be_read(monkeypatch)
    [bill] = _shown(store, settings)
    assert (bill["amount"], bill["counted"]) == (None, False) and bills.NOT_READ_AGAIN in bill["note"]
    assert bills.board(store, settings, TODAY)["totals"] == []


@pytest.mark.parametrize("place", ["reading", "the bill", "asking", "what is held, and asking"])
def test_nothing_of_a_held_invoice_comes_back_when_its_quote_fails(store: Store, settings: Settings, monkeypatch, place: str):
    """Whatever fails: a reminder that quotes the held invoice has none of its sum."""
    from controller_inbox import pipeline

    _came(store, settings, "o1", "Invoice OF-7731", "greta@olsenfreight.example", OLSEN)
    _came(store, settings, "again", "Invoice OF-7731", "greta@olsenfreight.example",
          f"Invoice OF-7731 for $27,615.30 is due January 8, 2027. Please pay. {MARK}\n\nGreta\n\nFrom: Greta Olsen <greta@olsenfreight.example>\nSent: Tuesday, December 22, 2026 7:00 AM\nSubject: Invoice OF-7731\n\n{OLSEN}", minutes=20)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert set(store.held_ids()) == {"o1"}
    if place == "reading":
        _cannot_be_read(monkeypatch)
    else:
        _fails_for(monkeypatch, *((bills, "_kept_bill") if place == "the bill" else (pipeline, "entered_elsewhere")), "again")
        if place.startswith("what is held"):
            _fails_for(monkeypatch, fraud, "_held_in", "again")
    assert [(bill["id"], bill["amount"], bill["counted"]) for bill in _shown(store, settings)] == [("again", None, False)]
    assert bills.board(store, settings, TODAY)["totals"] == []


def test_month_end_opens_when_whose_bill_it_is_cannot_be_told(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import senders

    _file_bill(store, settings, "odd", "AB-1", "$1,200.00", words=MARK)
    _file_bill(store, settings, "fine", "AB-2", "$75.00")
    real = senders.many_senders
    monkeypatch.setattr(senders, "many_senders", lambda email, *rest: 1 / 0 if any(MARK in (att.extracted_text or "") for att in email.attachments) else real(email, *rest))
    _forget()
    assert month_end.board(store, settings, TODAY, TODAY.replace(day=1))
    assert _pages(store, settings) == {}


def _three_with_holds(store: Store, settings: Settings) -> None:
    for number, total, vendor in (("AB-1", "$1,200.00", "harborsteel"), ("AB-2", "$75.00", "lumen"), ("AB-3", "$310.00", "oakrow")):
        _came(store, settings, number, f"Invoice {number}", f"ar@{vendor}.example", "Please see the attached.", ((f"{number}.txt", _invoice(number, total).encode()),))
    for n, number in enumerate(("AB-1", "AB-2")):
        _came(store, settings, f"hold{n}", number, "mike@taz.example", f"Dana, please hold payment on invoice {number}.", minutes=5)


@pytest.mark.parametrize("odd", ["AB-1", "AB-3"])
def test_a_bill_that_trips_the_matching_takes_no_hold_with_it(store: Store, settings: Settings, monkeypatch, odd: str):
    _three_with_holds(store, settings)
    was = {bill["invoice"]: bool(bill["hold"]) for bill in _shown(store, settings)}
    assert was == {"AB-1": True, "AB-2": True, "AB-3": False}
    real = pay_word._vendor_words
    monkeypatch.setattr(pay_word, "_vendor_words", lambda bill, *rest: 1 / 0 if odd in bill["subject"] else real(bill, *rest))
    _forget()
    page = bills.board(store, settings, TODAY)
    shown = {bill["invoice"]: bill for bill in _shown(store, settings)}
    assert {number: bool(bill["hold"]) for number, bill in shown.items()} == was and page["asks"] == []
    assert {number for number, bill in shown.items() if pay_word.NOT_COMPARED in bill["note"]} == {odd}
    assert shown[odd]["amount"] is not None, "it was read: only the comparing failed"


@pytest.mark.parametrize("many", [4, 6, 8])
def test_many_bills_that_trip_the_matching_take_no_hold_with_them(store: Store, settings: Settings, monkeypatch, many: int):
    """One vendor's odd words are on all of its bills, not on three of them at most."""
    for n in range(8):
        words = MARK if n < many else ""
        _came(store, settings, f"b{n}", f"Invoice AB-{n + 10} {words}", f"ar@vend{n}.example", "Please see the attached.", ((f"AB-{n + 10}.txt", _invoice(f"AB-{n + 10}", f"${100 + n}.00").encode()),))
        _came(store, settings, f"h{n}", f"AB-{n + 10}", f"mike{n}@taz.example", f"Dana, please hold payment on invoice AB-{n + 10}.", minutes=5)
    real = pay_word._vendor_words
    monkeypatch.setattr(pay_word, "_vendor_words", lambda bill, *rest: 1 / 0 if MARK in bill["subject"] else real(bill, *rest))
    _forget()
    page = bills.board(store, settings, TODAY)
    shown = _shown(store, settings)
    assert len(shown) == 8 and all(bill["hold"] for bill in shown) and page["asks"] == []
    assert sum(pay_word.NOT_COMPARED in bill["note"] for bill in shown) == many


def test_an_email_that_trips_the_matching_is_the_one_that_is_unread(store: Store, settings: Settings, monkeypatch):
    _three_with_holds(store, settings)
    real = pay_word._named_in
    monkeypatch.setattr(pay_word, "_named_in", lambda text, note, *rest: 1 / 0 if note.id == "hold0" else real(text, note, *rest))
    _forget()
    page = bills.board(store, settings, TODAY)
    assert [(ask["id"], ask["unread"]) for ask in page["asks"]] == [("hold0", True)]
    assert {bill["invoice"]: bool(bill["hold"]) for bill in _shown(store, settings)} == {"AB-1": False, "AB-2": True, "AB-3": False}
    assert not any(pay_word.NOT_COMPARED in bill["note"] for bill in _shown(store, settings))


def test_the_chat_does_not_call_an_email_it_could_not_read_a_hold(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import bills_asked

    _three_with_holds(store, settings)
    real = pay_word.read
    monkeypatch.setattr(pay_word, "read", lambda subject, body: 1 / 0 if "AB-1" in body else real(subject, body))
    _forget()
    question = "Which bills are on hold?"
    said = bills_asked.answer("", bills_asked.look(store, settings, question, TODAY), {})
    assert "also asked to hold a payment" not in said
    assert "An email from a colleague couldn't be gone through" in said


def _own_pages(client: TestClient, email_id: str) -> dict[str, str]:
    """The email's own page in each view, which all open."""
    pages = {}
    for path in (f"/inbox/{email_id}", f"/inbox/{email_id}/preview", f"/api/mail/{email_id}"):
        got = client.get(path)
        assert got.status_code == 200, path
        pages[path] = got.text
    return pages


@pytest.mark.parametrize("place", ["said_in", "statement", "known", "copy", "paying", "files", "related", "facts", "code", "left"])
def test_an_emails_own_page_opens_whatever_fails_beside_it(store: Store, settings: Settings, monkeypatch, place: str):
    from controller_inbox import cost_codes, links, payment_questions, same_bill, semantic, statements

    module, name = {
        "said_in": (pay_word, "said_in"), "statement": (statements, "check"), "known": (payment_questions, "known"), "copy": (same_bill, "view"), "paying": (bills, "paying"), "files": (semantic, "file_states"),
        "related": (links, "related"), "facts": (bills, "read_facts"), "code": (cost_codes, "refresh"), "left": (bills, "left_to_pay")}[place]
    _file_bill(store, settings, "one", "AB-1", "$1,200.00", words="The words of the file")
    monkeypatch.setattr(module, name, lambda *args, **kwargs: 1 / 0)
    _forget()
    pages = _own_pages(_client(store, settings), "one")
    assert "Please see the attached." in pages["/inbox/one"] and "Please see the attached." in pages["/api/mail/one"]
    assert "part of what this page shows of it is missing" in pages["/api/mail/one"]


def test_the_page_of_a_bill_that_fails_gives_no_sum_to_pay(store: Store, settings: Settings, monkeypatch):
    """Bills to pay has no amount for it and says to open it: its own page doesn't give the one read when it came either."""
    _came(store, settings, "one", "Invoice AB-1", "ar@harborsteel.example", f"Please see the attached. {MARK}", (("AB-1.txt", _invoice("AB-1", "$1,200.00").encode()),))
    client = _client(store, settings)
    assert client.get("/api/mail/one").json()["fields"]["amount"] == "$1,200.00"
    _cannot_be_read(monkeypatch)
    pages, shown = _own_pages(client, "one"), client.get("/api/mail/one").json()
    assert (shown["amount"], shown["in_short"], shown["fields"]["to_pay"], shown["fields"]["amount"]) == (None, "", False, "")
    for text in pages.values():
        assert "part of what this page shows of it is missing" in text and "To pay</span>" not in text
    assert store.get_email("one").extracted.payable == 1200.0, "only the page leaves it out"


def test_an_email_whose_held_check_fails_opens_as_held(store: Store, settings: Settings, monkeypatch):
    _held_and_passed_on(store, settings)
    _fails_for(monkeypatch, fraud, "_held_in", "j1")
    client = _client(store, settings)
    pages = _own_pages(client, "j1")
    for text in pages.values():
        assert "so it is shown as if it were held" in text.replace("&#39;", "'")
    shown = client.get("/api/mail/j1").json()
    assert shown["locked"] and shown["original_locked"] and [file["locked"] for file in shown["attachments"]] == [True]
    assert "27,615" not in str({**shown, "body": "", "tasks": "", "related": ""}), "no figure read from it"
    assert client.get("/inbox/j1/files/1").status_code == 403
    for path in ("/inbox/j1/files/1/download", "/inbox/j1/files/1/view", "/inbox/j1/original"):
        assert client.get(path).status_code == 403, path
    assert "fraud_risk" not in store.get_email("j1").flags, "only the page has it so"


def test_a_file_that_seems_to_hold_several_says_so_beside_what_you_marked_done(store: Store, settings: Settings):
    """The note that it came after one you marked done doesn't take the place of the other."""
    from test_several_on_a_page import _beside

    pdf = _beside()
    _came(store, settings, "old", "Invoice HS-7701", "ar@harborsteel.example", "Please see the attached.", (("old.txt", _invoice("HS-7701", "$1,350.00").encode()),), days=3)
    services.mark_done(store, "old", True)
    process_message(RawMessage(
        id="new", subject="Invoices", sender_name="Harbor", sender_email="ar@harborsteel.example", received_at=NOW - timedelta(minutes=5), body_text="Please see the attached.", body_preview="", has_attachments=True,
        internet_message_id="<new@x>", source="folder", threading={"to": ["pat@taz.example"]}, attachments=[RawAttachment(id="1", filename="three.pdf", content_type="application/pdf", size_bytes=len(pdf), content=pdf)],
    ), store, settings, now=NOW)
    [bill] = _shown(store, settings)
    assert "You marked an email with this invoice number done" in bill["note"] and "seems to hold 3 invoices" in bill["note"]


def test_a_bill_that_fails_says_so_beside_what_you_marked_done(store: Store, settings: Settings, monkeypatch):
    _file_bill(store, settings, "one", "AB-1", "$1,200.00", words=MARK)
    _file_bill(store, settings, "two", "AB-1", "$1,200.00", minutes=5)
    _cannot_be_read(monkeypatch)
    real = bills._mark_copies

    def another_note(store, listed, *rest):
        done = real(store, listed, *rest)
        for bill in listed:
            bill["note"] = "Another note"
        return done

    monkeypatch.setattr(bills, "_mark_copies", another_note)
    _forget()
    notes = {bill["id"]: bill["note"] for bill in _shown(store, settings)}
    assert "Another note" in notes["one"] and bills.NOT_READ_AGAIN in notes["one"] and bills.NOT_READ_AGAIN not in notes["two"]


def test_one_stored_bill_that_fails_stops_none_of_the_others_from_being_read_again(store: Store, settings: Settings, monkeypatch):
    from controller_inbox import teach

    for n in range(3):
        _file_bill(store, settings, f"b{n}", f"AB-{n + 1}", "$75.00", words=MARK if n == 1 else "")
    seen = []
    real = teach.bill_read_again
    monkeypatch.setattr(teach, "bill_read_again", lambda store, settings, email: 1 / 0 if email.id == "b1" else seen.append(email.id) or real(store, settings, email))
    store.set_state("figures_read", "0:all")
    while teach.bills_read_again(store, settings, batch=2):
        pass
    assert seen == ["b0", "b2"] and store.get_state("figures_read").endswith(":all")


@pytest.mark.parametrize("reader", ["_carried", "own_words"])
def test_marking_an_email_as_fraud_works_when_one_that_passes_it_on_fails(store: Store, settings: Settings, monkeypatch, reader: str):
    """The verdict is taken, and nothing that was read of the forward before stays in a task, a list or its page."""
    from controller_inbox import classify

    _came(store, settings, "o1", "Invoice OF-7731", "greta@olsenfreight.example", OLSEN, (("OF-7731.txt", OLSEN_FILE),))
    _came(store, settings, "j1", "FW: Invoice OF-7731", "jamie@taz.example",
          f"Pat, please pay this one with Tuesday's run. {MARK}\n\nJamie\n\nFrom: Greta Olsen <greta@olsenfreight.example>\nSent: Tuesday, December 22, 2026 7:00 AM\nTo: Pat <pat@taz.example>\nSubject: Invoice OF-7731\n\n{OLSEN}",
          (("OF-7731.txt", OLSEN_FILE),), minutes=30)
    with monkeypatch.context() as patched:
        if reader == "_carried":
            _fails_for(patched, fraud, "_carried", "j1")
        else:
            _fails_on_mark(patched, (classify, "own_words"))
        services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
        assert set(store.held_ids()) == {"o1"} and not fraud.rechecks_waiting(store)
        client = _client(store, settings)
        assert "27,615" not in client.get("/api/tasks").text and "27,615" not in str({**client.get("/api/mail/j1").json(), "body": "", "related": ""})
        assert bills.board(store, settings, TODAY)["totals"] == []
        assert "couldn't tell whether this passes on" in store.get_email("j1").summary
    _forget()
    services.fraud_verdict(store, settings, "o1", "safe", now=NOW)  # once it can be read, the next verdict files it again
    assert store.get_email("j1").extracted.payable == 27615.30 and "carries_held_mail" not in store.get_email("j1").flags


@pytest.mark.parametrize("scope", ["email", "sender"])
def test_your_verdict_on_an_email_that_fails_is_taken(store: Store, settings: Settings, monkeypatch, scope: str):
    from controller_inbox import classify

    _came(store, settings, "odd", "Invoice AB-1", "ar@harborsteel.example", f"{_invoice('AB-1', '$1,200.00')}\n{MARK}")
    client = _client(store, settings)
    assert "1,200" in client.get("/api/tasks").text
    _fails_on_mark(monkeypatch, (classify, "own_words"))
    _forget()
    fraud.record_fraud_verdict(store, settings, "odd", verdict="fraud", scope=scope, now=NOW)
    assert set(store.held_ids()) == {"odd"} and bills.board(store, settings, TODAY)["totals"] == []
    assert "Code and enter" not in client.get("/api/tasks").text


def test_your_verdict_counts_for_an_email_stored_before_the_fraud_check(store: Store, settings: Settings, monkeypatch):
    _came(store, settings, "odd", "Invoice AB-1", "ar@harborsteel.example", _invoice("AB-1", "$1,200.00"))
    monkeypatch.setattr(store, "fraud_check", lambda email_id: None)
    monkeypatch.setattr(fraud, "assess_email", lambda *args, **kwargs: 1 / 0)
    fraud.record_fraud_verdict(store, settings, "odd", verdict="fraud", scope="email", now=NOW)
    assert set(store.held_ids()) == {"odd"} and bills.board(store, settings, TODAY)["totals"] == []
