"""An email filed by a correction of another one says so, and the correction can be taken back, in both views."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox.folder_mail import ingest_folder
from controller_inbox.learn import record_correction
from controller_inbox.web import create_app
from helpers import PAGE
from liveserver import serving
from msgfactory import write_msg
from pdffactory import Text, build_pdf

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
    page.get_by_role("alertdialog").get_by_role("button", name="OK").click()
    page.wait_for_selector(".rd-lesson", state="detached")
    assert store.list_corrections() == [] and "user_trained" not in store.get_email(filed).flags


def test_the_classic_pages_take_a_correction_back(site, page, store, settings, mail):
    filed = _taught(store, settings)
    page.goto(f"{site}/inbox/{filed}")
    assert "because you corrected" in page.inner_text("#lesson")
    page.goto(f"{site}/settings#teaching")
    page.click("#teaching li:has-text('New in QuickBooks: 5 tips') button")
    page.get_by_role("alertdialog").get_by_role("button", name="OK").click()
    page.wait_for_url("**/settings?notice=lesson-forgotten*")
    assert page.query_selector("#teaching li") is None
    assert "user_trained" not in store.get_email(filed).flags


def test_a_plain_question_never_says_held_mail_was_checked_by_phone(site, page, store, settings, mail):
    """OK on "Stop filing mail this way?" told the server the person had rung about held mail, which nobody had asked."""
    _taught(store, settings)
    page.goto(f"{site}/settings#teaching")
    page.click("#teaching li:has-text('New in QuickBooks: 5 tips') button")
    with page.expect_request("**/lessons/*/forget") as sent:
        page.get_by_role("alertdialog").get_by_role("button", name="OK").click()
    assert "release=0" in sent.value.post_data


def test_a_table_hidden_for_a_fix_on_another_file_can_be_shown(page, store, settings):
    """Nothing said that a table was left out of a page because of an outline removed on last month's bill."""
    settings.ensure_data_dir()
    ids = []
    for n in (1, 2):
        text = [Text(54, 740, "Harbor Lines", size=16), Text(54, 640, "Item"), Text(300, 640, "Qty"), Text(500, 640, "Amount")]
        for row, (item, qty, amount) in enumerate([("Beams", "4", f"25{n}.00"), ("Bolts", "90", "150.00"), ("Delivery", "1", "200.00")]):
            text += [Text(54, 620 - 18 * row, item), Text(300, 620 - 18 * row, qty), Text(500, 620 - 18 * row, amount)]
        write_msg(settings.inbox_incoming / f"h{n}.msg", f"Files {n}", "Attached.", sender_name="Harbor Lines", sender_email="ar@harborlines.com",
                  message_id=f"<h{n}@harborlines.com>", attachments=[(f"bill{n}.pdf", build_pdf([text]), "application/pdf")])
        ids.append(ingest_folder(store, settings)[0].id)
    client = TestClient(create_app(settings, store), headers=PAGE)
    base = "/api/mail/{}/files/1/pages/1"
    [table] = client.get(base.format(ids[0]) + "/regions").json()["tables"]
    assert client.post(base.format(ids[0]) + "/fixes", json={"kind": "not_table", "box": table["box"]}).status_code == 200
    with serving(create_app(settings, store)) as address:
        page.goto(f"{address}/app/mail/{ids[1]}/file/1?tab=page")
        note = page.locator(".pv-left-out", has_text="A table is hidden here")
        note.wait_for()
        note.locator("button").click()
        note.wait_for(state="detached")
        page.locator(".pv-chip").first.wait_for()
    assert len(client.get(base.format(ids[1]) + "/regions").json()["tables"]) == 1
