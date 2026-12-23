"""Outlook closed, or the disk filled, while a sync copied mail: said once, never once per email."""

from __future__ import annotations

import shutil
from contextlib import contextmanager

import pytest

import test_outlook_desktop
from controller_inbox import outlook_desktop, outlook_sync, overnight, trouble
from test_outlook_sync import NOW, FakeOutlook

outlook_objects = test_outlook_desktop.outlook

GONE = "Outlook closed or stopped answering. Open it and click Sync now."


class ComError(Exception):
    """Like pywintypes.com_error: (hresult, text, excepinfo, arg)."""


@pytest.fixture(autouse=True)
def _agreed(store):
    store.set_state(outlook_sync.CONSENT_KEY, "2026-09-01T00:00:00+00:00")


def _run(store, settings, outlook, monkeypatch):
    @contextmanager
    def connect(**_options):
        yield outlook

    monkeypatch.setattr(outlook_desktop, "connect", connect)
    return overnight._sync_outlook(store, settings, True, NOW, None)


@pytest.mark.parametrize("code", [-2147023174, -2147417848, -2147023170])
def test_outlook_closing_part_way_stops_the_sync_with_one_message(store, settings, monkeypatch, code):
    outlook = FakeOutlook()
    for number in range(5):
        outlook.add(f"e{number}", f"Invoice INV-{number}", minutes=5 - number)
    copy, tried = outlook.save_copy, []

    def closes_after_two(entry_id, store_id, dest):
        tried.append(entry_id)
        if len(tried) > 2:
            raise outlook_desktop.OutlookError(outlook_desktop.trouble("Outlook wouldn't let CloseDesk copy this message", ComError(code, "gone", None, None)))
        copy(entry_id, store_id, dest)

    outlook.save_copy = closes_after_two
    report = _run(store, settings, outlook, monkeypatch)
    assert report["note"] == GONE and report["new"] == 2 and len(report["new_ids"]) == 2
    assert len(tried) == 3, "nothing more is asked of an Outlook that has gone"
    assert not report["failed"] and not outlook_sync.missing(store)
    assert outlook_sync.last_failure(store)["error"] == GONE

    outlook.save_copy = copy
    report = _run(store, settings, outlook, monkeypatch)
    assert report["new"] == 3 and not report.get("note") and not outlook_sync.last_failure(store), "the rest come next time"


def test_outlook_gone_while_looking_for_moved_mail_stops_too(store, settings, monkeypatch):
    outlook = FakeOutlook()
    for number in range(3):
        outlook.add(f"e{number}", f"Invoice INV-{number}", minutes=number)
    _run(store, settings, outlook, monkeypatch)
    outlook.messages.clear()
    asked = []

    def gone(entry_id, store_id):
        asked.append(entry_id)
        raise ComError(-2147023174, "The RPC server is unavailable.", None, None)

    outlook.locate = gone
    assert _run(store, settings, outlook, monkeypatch)["note"] == GONE
    assert len(asked) == 1 and len(store.list_emails(limit=-1)) == 3


@pytest.mark.parametrize("free", [0, 10**9])
def test_a_copy_that_failed_on_a_full_disk_is_the_disks_not_outlooks(store, settings, monkeypatch, free):
    outlook = FakeOutlook()
    for number in range(3):
        outlook.add(f"e{number}", f"Invoice INV-{number}", minutes=number)
    tried = []

    def refused(entry_id, *_):
        tried.append(entry_id)
        raise outlook_desktop.OutlookError("Outlook wouldn't let CloseDesk copy this message (The operation failed.).")

    outlook.save_copy = refused
    usage = shutil.disk_usage
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage(path)._replace(free=free))
    report = _run(store, settings, outlook, monkeypatch)
    if free:
        assert len(tried) == 3 and len(report["failed"]) == 3, "one email Outlook refuses is still only that email's"
    else:
        assert len(tried) == 1 and report["note"] == trouble.FULL, "said once, as the disk's"
        assert outlook_sync.last_failure(store)["error"] == trouble.FULL


@pytest.mark.parametrize("dies_at", ["Item", "GetRootFolder", "Folders"])
def test_outlook_closing_while_its_folders_are_listed_is_said_as_that(outlook_objects, dies_at):
    """Not that a folder is gone, nor a sync that found nothing new."""
    def dies(*_):
        raise ComError(-2147023174, "The RPC server is unavailable.", None, None)

    class Dying:
        """A mailbox, or its top folder, that stops answering."""

        StoreID, ExchangeStoreType = "S2", 0

        def __getattr__(self, name):
            dies()

    session = outlook_objects[0]
    stores = session.ns.Stores
    if dies_at == "Item":
        object.__setattr__(stores, "Item", dies)
    elif dies_at == "GetRootFolder":
        object.__setattr__(stores, "Item", lambda _n: Dying())
    else:
        top = type("Top", (), {"GetRootFolder": lambda self: Dying(), "StoreID": "S2", "ExchangeStoreType": 0})()
        object.__setattr__(stores, "Item", lambda _n: top)
    with pytest.raises(outlook_desktop.OutlookError, match="Outlook closed or stopped answering"):
        session.folders()
