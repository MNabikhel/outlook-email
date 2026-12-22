"""A second mailbox or data file in Outlook (a shared AP mailbox, an archive) that isn't open just now: its mail stays in
CloseDesk with what was done on it, its folder stays picked, and the sync says which mailbox wasn't read. Outlook is
the stand-in test_outlook_desktop.py uses, read by the real reader."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from controller_inbox import outlook_sync
from controller_inbox.outlook_desktop import OutlookSession
from msgfactory import build_message, require
from test_outlook_desktop import ComError, Folder, Item, Namespace
from test_outlook_desktop import Store as Mailbox

NOW = datetime.now(timezone.utc).replace(microsecond=0)
PICKED = ["Inbox", "AP Team/Inbox"]


class Message(Item):
    def __init__(self, parent, data):
        self.data = data
        super().__init__(parent)

    def SaveAs(self, path, kind):
        Path(path).write_bytes(self.data)


class Offline(Mailbox):
    def GetRootFolder(self):
        raise ComError(-2147352567, "Exception occurred.", (4096, "Microsoft Outlook", "Microsoft Exchange is not available.", None, 0, -2147221219), None)


class Outlook(Namespace):
    """Outlook answers "not found" for a message of a mailbox that isn't open, as for a deleted one."""


def outlook(shared: str = "open", *, without: tuple = ()) -> OutlookSession:
    """Outlook with Maya's own mailbox and the shared "AP Team", which is "open", "offline" (listed, but it can't be
    opened) or "gone" (no longer in the profile). ``without``: AP Team's messages deleted there."""

    def row(entry: str, minutes: int) -> tuple:
        clock = (datetime.now() - timedelta(minutes=minutes)).replace(microsecond=0, tzinfo=timezone.utc)
        return (entry, clock, True, "IPM.Note", 1, f"<{entry}@x>", 0)

    def message(folder, entry: str, minutes: int, subject: str, body: str) -> Message:
        return Message(folder, build_message(subject, body, sender_email="ap@northwind.com", message_id=f"<{entry}@x>", sent=NOW - timedelta(minutes=minutes)).to_bytes())

    inbox, deleted = Folder("Inbox", "F-inbox", rows=[row("lunch", 30)]), Folder("Deleted Items", "F-deleted")
    items = {"lunch": message(inbox, "lunch", 30, "Lunch?", "Lunch on Friday?")}
    mailboxes = [Mailbox("S1", "maya@taz.com", Folder("maya@taz.com", "F-root", children=[inbox, deleted]), {3: deleted})]
    here = [n for n in range(4) if n not in without]
    ap_inbox = Folder("Inbox", "F-ap-inbox", store="S2", rows=[row(f"ap{n}", 40 + n) for n in here])
    root = Folder("AP Team", "F-ap-root", store="S2", children=[ap_inbox])
    if shared == "open":
        mailboxes.append(Mailbox("S2", "AP Team", root))
        for n in here:
            items[f"ap{n}"] = message(ap_inbox, f"ap{n}", 40 + n, f"Invoice INV-90{n} from Northwind", f"Please pay invoice INV-90{n} for $4,2{n}0.00 by October 30, 2026.")
    elif shared == "offline":
        mailboxes.append(Offline("S2", "AP Team", root))
    return OutlookSession(Outlook(mailboxes, {6: inbox, 3: deleted, 23: deleted}, items))


@pytest.fixture
def synced(store, settings):
    """Both inboxes picked and copied, with invoice INV-901 marked done."""
    require()
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")
    outlook_sync.remember_folders(store, outlook())
    outlook_sync.save_config(store, auto=True, interval=15, days=30, folders=PICKED, subfolders=True)
    assert outlook_sync.sync(store, settings, outlook(), now=NOW)["new"] == 5
    store.set_done(_invoice(store).id, True)
    return store


def _invoice(store):
    return next(email for email in store.list_emails(limit=20) if "INV-901" in email.subject)


def _later(store, settings, session, minutes: int = 15) -> dict:
    return outlook_sync.sync(store, settings, session, now=NOW + timedelta(minutes=minutes))


@pytest.mark.parametrize("shared", ["gone", "offline"])
def test_mail_of_a_mailbox_that_isnt_open_stays_with_its_done_marks(synced, settings, shared):
    for minutes in (15, 30):
        report = _later(synced, settings, outlook(shared), minutes)
        assert report["removed"] == 0, outlook_sync.describe(report)
    assert len(synced.list_emails(limit=20)) == 5
    assert len(list((settings.inbox_processed / "outlook").glob("*.msg"))) == 5
    back = _later(synced, settings, outlook(), 45)
    assert back["new"] == 0 and back["removed"] == 0, outlook_sync.describe(back)
    assert synced.is_done(_invoice(synced).id)


def test_mail_deleted_in_a_shared_mailbox_that_is_open_still_goes(synced, settings):
    report = _later(synced, settings, outlook(without=(2,)))
    assert report["removed"] == 1 and len(synced.list_emails(limit=20)) == 4


def test_a_mailbox_that_is_offline_is_said_to_be_offline_and_stays_picked(synced, settings):
    report = _later(synced, settings, outlook("offline"))
    (said,) = [row["error"] for row in report["failed"]]
    assert "AP Team" in said and "next time" in said and "isn't in Outlook any more" not in said
    listed = {row["path"]: row for row in outlook_sync.folder_list(synced)}
    assert listed["AP Team/Inbox"]["away"] and not listed["Inbox"].get("away")
    # Only the interval is changed: the page sends back the folders it lists as picked.
    kept = [path for path in outlook_sync.config(synced)["folders"] if path in listed]
    outlook_sync.save_config(synced, auto=True, interval=30, days=30, folders=kept, subfolders=True)
    assert outlook_sync.config(synced)["folders"] == PICKED
    back = _later(synced, settings, outlook(), 60)
    assert "AP Team/Inbox" in back["folders"] and not back["failed"]
    assert not any(row.get("away") for row in outlook_sync.folder_list(synced))


def test_a_mailbox_taken_out_of_outlook_is_named_and_its_folder_can_be_unticked(synced, settings):
    report = _later(synced, settings, outlook("gone"))
    (said,) = [row["error"] for row in report["failed"]]
    assert "The mailbox AP Team" in said and "stays" in said
    assert "AP Team/Inbox" in {row["path"] for row in outlook_sync.folder_list(synced)}
    outlook_sync.save_config(synced, auto=True, interval=15, days=30, folders=["Inbox"], subfolders=True)
    after = _later(synced, settings, outlook("gone"), 30)
    assert not after["failed"] and "AP Team/Inbox" not in {row["path"] for row in outlook_sync.folder_list(synced)}


def test_a_folder_list_kept_by_an_earlier_version_still_tells_the_mailbox(synced, settings):
    old = [{key: row[key] for key in ("path", "depth", "inbox", "trash")} for row in outlook_sync.folder_list(synced)]
    for rows in (old, [row for row in old if not row["path"].startswith("AP Team")]):  # and one that had dropped it
        synced.set_state(outlook_sync.FOLDER_LIST_KEY, json.dumps(rows))
        report = _later(synced, settings, outlook("offline"))
        assert "The mailbox AP Team" in report["failed"][0]["error"]
        assert "AP Team/Inbox" in {row["path"] for row in outlook_sync.folder_list(synced)}


def test_a_folder_deleted_in_the_default_mailbox_is_no_closed_mailbox(synced, settings):
    outlook_sync.save_config(synced, auto=True, interval=15, days=30, folders=["Inbox"], subfolders=True)
    synced.set_state(outlook_sync.FOLDERS_KEY, '["Inbox", "Projects/2026"]')
    rows = outlook_sync.folder_list(synced) + [{"path": "Projects/2026", "depth": 2, "inbox": False, "trash": False}]
    synced.set_state(outlook_sync.FOLDER_LIST_KEY, json.dumps(rows))
    for minutes in (15, 30):
        report = _later(synced, settings, outlook(), minutes)
        assert "The folder Projects/2026 isn't in Outlook any more" in report["failed"][0]["error"]
        assert "Projects/2026" not in {row["path"] for row in outlook_sync.folder_list(synced)}
