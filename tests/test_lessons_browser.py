"""An email filed by a correction of another one says so, and the correction can be taken back, in both views."""

from __future__ import annotations

import pytest

from controller_inbox.folder_mail import ingest_folder
from controller_inbox.learn import record_correction
from msgfactory import write_msg

pytestmark = pytest.mark.browser


def _taught(store, settings) -> str:
    kwargs = {"sender_name": "QuickBooks", "sender_email": "quickbooks@notification.intuit.com"}
    write_msg(settings.inbox_incoming / "l1.msg", "New in QuickBooks: 5 tips", "See what's new. Unsubscribe here.", message_id="<l1@intuit.com>", **kwargs)
    first = ingest_folder(store, settings)[0].id
    record_correction(store, settings, email_id=first, corrected_category="internal_fyi", reason="just tips")
    write_msg(settings.inbox_incoming / "l2.msg", "3 ways to save time", "Tips and tricks. Unsubscribe here.", message_id="<l2@intuit.com>", **kwargs)
    return ingest_folder(store, settings)[0].id


def test_the_workspace_names_the_correction_and_takes_it_back(site, page, store, settings, mail):
    filed = _taught(store, settings)
    page.goto(f"{site}/app/settings")
    page.wait_for_selector("[data-lesson]:has-text('New in QuickBooks: 5 tips')")
    page.goto(f"{site}/app/mail/{filed}")
    page.wait_for_selector(".rd-lesson:has-text('because you corrected “New in QuickBooks: 5 tips”')")
    assert page.query_selector(".rd-tag:has-text('Filed as you taught')")
    page.click("button:has-text('Stop filing mail this way')")
    page.wait_for_selector(".rd-lesson", state="detached")
    assert store.list_corrections() == [] and "user_trained" not in store.get_email(filed).flags


def test_the_classic_pages_take_a_correction_back(site, page, store, settings, mail):
    filed = _taught(store, settings)
    page.goto(f"{site}/inbox/{filed}")
    assert "because you corrected" in page.inner_text("#lesson")
    page.goto(f"{site}/settings#teaching")
    page.click("#teaching li:has-text('New in QuickBooks: 5 tips') button")
    page.wait_for_url("**/settings?notice=lesson-forgotten*")
    assert page.query_selector("#teaching li") is None
    assert "user_trained" not in store.get_email(filed).flags
