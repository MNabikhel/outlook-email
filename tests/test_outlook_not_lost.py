"""Mail in Outlook that CloseDesk could lose sight of: a message Outlook won't hand over is named and shown until it
comes in, a second scan under the same Message-ID keeps its file, and a message with no sent time has Outlook's."""

from __future__ import annotations

import html
import struct
from datetime import timedelta

import pytest

from controller_inbox import outlook_desktop, outlook_sync, overnight, services
from controller_inbox.outlook_desktop import OutlookError, OutlookSession
from msgfactory import PDF, build_message
from test_outlook_desktop import ComError, Item
from test_outlook_sync import NOW, FakeOutlook

PAGE = {"X-CloseDesk": "1"}


@pytest.fixture
def outlook(store, monkeypatch):
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    from contextlib import contextmanager

    fake = FakeOutlook()

    @contextmanager
    def connect(*, start=True):
        yield fake

    monkeypatch.setattr(outlook_desktop, "connect", connect)
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    return fake


def refuse(outlook, *entries, error="Outlook wouldn't let CloseDesk copy this message."):
    real = FakeOutlook.save_copy

    def save_copy(entry_id, store_id, dest):
        if entry_id in entries:
            raise OutlookError(error)
        real(outlook, entry_id, store_id, dest)

    outlook.save_copy = save_copy


# --- A message that couldn't be copied ----------------------------------------------------------------------------------


def test_a_message_outlook_wont_hand_over_is_named_said_once_and_shown_until_it_comes_in(store, settings, outlook):
    outlook.add("e1", "Q3 accruals: approve by Friday", minutes=60 * 24)
    refuse(outlook, "e1")
    first = overnight.outlook_run(store, settings, now=NOW, auto=True)
    assert "Q3 accruals: approve by Friday" in first["message"] and "Oct 19" in first["message"] and "Inbox" in first["message"]
    assert not first["quiet"], "said when it first fails"
    again = overnight.outlook_run(store, settings, now=NOW + timedelta(minutes=15), auto=True)
    assert again["quiet"], "and not every fifteen minutes"
    (shown,) = services.not_read(store, settings)
    assert "Q3 accruals: approve by Friday" in shown["items"][0]["title"]
    # Another one that fails is said, though the first was said before.
    outlook.add("e2", "Payroll register", minutes=5)
    refuse(outlook, "e1", "e2")
    more = overnight.outlook_run(store, settings, now=NOW + timedelta(minutes=30), auto=True)
    assert not more["quiet"] and "Payroll register" in more["message"]
    assert len(services.not_read(store, settings)[0]["items"]) == 2
    refuse(outlook)
    assert overnight.outlook_run(store, settings, now=NOW + timedelta(minutes=45), auto=True)["outlook"]["new"] == 2
    assert services.not_read(store, settings) == []


def test_a_message_deleted_in_outlook_meanwhile_is_no_longer_shown_and_disconnecting_clears_it(store, settings, outlook):
    outlook.add("e1", "Blocked")
    outlook.add("e2", "Blocked too")
    refuse(outlook, "e1", "e2")
    overnight.outlook_run(store, settings, now=NOW)
    del outlook.messages["e1"]
    overnight.outlook_run(store, settings, now=NOW + timedelta(minutes=15))
    assert ["Blocked too" in item["title"] for item in services.not_read(store, settings)[0]["items"]] == [True]
    outlook.broken.add("Inbox")  # not read this time: still missing, as far as anyone knows
    overnight.outlook_run(store, settings, now=NOW + timedelta(minutes=30))
    assert services.not_read(store, settings)
    outlook_sync.disconnect(store)
    assert services.not_read(store, settings) == []


def test_both_views_show_the_message_on_today(client, store, outlook, settings):
    outlook.add("e1", "Q3 accruals <b>approve</b>")
    refuse(outlook, "e1")
    overnight.outlook_run(store, settings, now=NOW)
    (shown,) = client.get("/api/state", headers=PAGE).json()["not_read"]
    assert "Q3 accruals" in shown["items"][0]["title"] and shown["title"]
    page = client.get("/").text
    assert "Q3 accruals &lt;b&gt;approve" in page and shown["title"] in html.unescape(page)


def test_the_account_number_in_a_messages_subject_is_masked(store, settings, outlook):
    outlook.add("e1", "New bank account number 123456789012")
    refuse(outlook, "e1")
    result = overnight.outlook_run(store, settings, now=NOW)
    assert "123456789012" not in result["message"] and "123456789012" not in str(services.not_read(store, settings))


@pytest.mark.parametrize("step", ["open", "save"])
def test_outlook_being_busy_is_said_as_busy(step, tmp_path):
    busy = ComError(-2147418111, "Call was rejected by callee.", None, None)

    class Busy(Item):
        def SaveAs(self, path, kind):
            raise busy

    class Session:
        def GetItemFromID(self, entry_id, store_id):
            if step == "open":
                raise busy
            return Busy(None)

    with pytest.raises(OutlookError) as said:
        OutlookSession(Session()).save_copy("e", "s", tmp_path / "copy.msg")
    assert str(said.value) == outlook_desktop.BUSY


# --- The same Message-ID on every scan --------------------------------------------------------------------------------


def pdf(number: int) -> bytes:
    from controller_inbox.demo import make_pdf

    return make_pdf([[f"Invoice INV-50{number}", f"Total due $1,{number}00.00"]])


def test_a_second_scan_with_the_same_message_id_keeps_its_file(store, settings, outlook):
    for n in range(3):
        outlook.add(f"s{n}", "Scanned from a Xerox", minutes=5 - n, message_id="<scan@xerox>", sender="scanner@taz.com", attachments=[(f"Scan{n}.pdf", pdf(n), PDF)])
    report = outlook_sync.sync(store, settings, outlook, now=NOW)
    (email,) = store.list_emails(limit=5)
    assert sorted(att.filename for att in email.attachments) == ["Scan0.pdf", "Scan1.pdf", "Scan2.pdf"]
    assert report["new"] == 1 and report["updated"] == 2 and report["already"] == 0
    kept = {path.name for path in (settings.inbox_extracted / email.id).iterdir()}
    assert kept == {"Scan0.pdf", "Scan1.pdf", "Scan2.pdf"}
    # Done, and synced again: nothing is read twice.
    store.set_done(email.id, True)
    later = outlook_sync.sync(store, settings, outlook, now=NOW + timedelta(minutes=15))
    assert not outlook_sync.changed(later) and store.is_done(email.id)


def test_a_second_scan_read_from_microsoft_365_keeps_its_file(store, settings):
    from controller_inbox.models import RawAttachment, RawMessage
    from controller_inbox.pipeline import ingest_mailbox

    def scan(n: int, seconds: int) -> RawMessage:
        return RawMessage(id=f"m{n}", subject="Scanned from a Xerox", sender_name="Scanner", sender_email="scanner@taz.com", received_at=NOW + timedelta(seconds=seconds),
                          body_text="See attached.", body_preview="", has_attachments=True, internet_message_id="<scan@xerox>")

    class Mailbox:
        asked: list[str] = []
        listed = [scan(0, 0), scan(1, 45), scan(2, 45)]  # the third is the second, moved to another folder

        def list_messages(self, received_after=None):
            return self.listed

        def get_attachments(self, message_id):
            self.asked.append(message_id)
            data = pdf(0 if message_id == "m0" else 1)
            return [RawAttachment(id="f", filename=f"Scan{0 if message_id == 'm0' else 1}.pdf", content_type=PDF, size_bytes=len(data), content=data)]

    mailbox = Mailbox()
    ingest_mailbox(mailbox, store, settings, now=NOW)
    (email,) = store.list_emails(limit=5)
    assert sorted(att.filename for att in email.attachments) == ["Scan0.pdf", "Scan1.pdf"]
    mailbox.listed, mailbox.asked = [scan(3, 45)], []  # one moved: the same time
    ingest_mailbox(mailbox, store, settings, now=NOW)
    assert not mailbox.asked and len(store.get_email(email.id).attachments) == 2


def test_the_same_message_in_two_folders_adds_nothing(store, settings, outlook):
    outlook_sync.remember_folders(store, outlook)
    outlook_sync.save_config(store, auto=True, interval=15, days=30, folders=["Inbox", "Archive"], subfolders=True)
    for entry, folder in (("a", "Inbox"), ("b", "Archive")):
        outlook.add(entry, "Invoice", folder=folder, message_id="<i@x>", attachments=[("Scan0.pdf", pdf(0), PDF)])
    report = outlook_sync.sync(store, settings, outlook, now=NOW)
    assert (report["new"], report["already"], report["updated"]) == (1, 1, 0)


# --- No sent time of its own --------------------------------------------------------------------------------------------


def undated(message, *, header: bool, delivered: bool) -> bytes:
    """The .msg without the time it was sent (as imported mail has none), and maybe without the Date in its headers
    or the time it was delivered."""
    import re

    from aspose.email_foss.msg import MsgWriter

    document = message.to_msg_document()
    stream = document.root.find_stream("__properties_version1.0")
    kept = bytearray(stream.data[:32])
    for at in range(32, len(stream.data), 16):
        (tag,) = struct.unpack_from("<I", stream.data, at)
        if tag != 0x00390040 and (delivered or tag != 0x0E060040):
            kept += stream.data[at : at + 16]
    stream.data = bytes(kept)
    if not header:
        for headers in document.root.streams:
            if headers.name.startswith("__substg1.0_007D"):
                headers.data = re.sub(r"Date: [^\r]*\r\n", "", headers.data.decode("utf-16-le")).encode("utf-16-le")
    return MsgWriter.to_bytes(document)


@pytest.mark.parametrize("header,delivered", [(True, False), (False, True), (False, False)])
def test_a_message_without_a_sent_time_has_outlooks(store, settings, outlook, header, delivered):
    outlook.add("e1", "Please approve", minutes=60 * 24 * 10)  # received October 10, a Saturday
    received = outlook.messages["e1"]["received"]

    def save_copy(entry_id, store_id, dest):
        message = build_message("Please approve", "Please approve the attached by Friday. Thanks.", sent=received, message_id="<u1@taz.com>")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(undated(message, header=header, delivered=delivered))

    outlook.save_copy = save_copy
    outlook_sync.sync(store, settings, outlook, now=NOW)
    (email,) = store.list_emails(limit=5)
    assert email.received_at[:16] == received.isoformat()[:16]
    assert "2026-10-16" in {action.due_date for action in store.get_email(email.id).actions}, "the Friday after it came"


def test_a_dropped_message_without_a_sent_time_has_the_time_it_was_delivered(settings):
    from controller_inbox.folder_mail import parse_msg

    path = settings.data_dir / "old.msg"
    path.parent.mkdir(parents=True, exist_ok=True)
    sent = NOW - timedelta(days=40)
    path.write_bytes(undated(build_message("Old one", "Hello", sent=sent), header=False, delivered=True))
    raw = parse_msg(path)
    assert raw.received_at == sent and raw.from_file == ()
