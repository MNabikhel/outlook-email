"""A button that takes away something a person made (notes, a file, a table they drew, a name on the trust list) has an
Undo where it was pressed, in a real browser. Skipped without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import chats, fraud, web  # noqa: E402
from controller_inbox.folder_mail import ingest_folder  # noqa: E402
from controller_inbox.learn import record_correction  # noqa: E402
from liveserver import serving  # noqa: E402
from msgfactory import write_msg  # noqa: E402
from pdffactory import Text, build_pdf  # noqa: E402

pytestmark = pytest.mark.browser

MAIL = "demo-approval"


def _noted(store):
    store.add_finding(MAIL, "The total is 1,250.00 (page 2).", question="What is the total?", at="2026-12-01T10:00:00+00:00")
    store.add_finding(MAIL, "Due on 15 December.", at="2026-12-01T10:05:00+00:00", drew_on=[MAIL])
    return store.findings(MAIL)


def test_workspace_clear_notes_can_be_undone_by_keyboard(site, page, loaded):
    before = _noted(loaded)
    page.goto(f"{site}/app/mail/{MAIL}")
    page.get_by_role("button", name="Clear notes").press("Enter")
    page.locator(".rd-notes").wait_for(state="detached")
    assert loaded.findings(MAIL) == []
    page.locator(".toast", has_text="Notes cleared").wait_for()
    page.keyboard.press("z")
    page.locator(".rd-notes li", has_text="1,250.00").wait_for()
    assert loaded.findings(MAIL) == before
    # The keys are back on the button that was pressed.
    assert page.evaluate("document.activeElement.textContent") == "Clear notes"


def test_classic_clear_notes_can_be_undone(site, page, loaded):
    before = _noted(loaded)
    page.goto(f"{site}/inbox/{MAIL}")
    page.get_by_role("button", name="Clear notes").press("Enter")
    page.locator("form.take-back").wait_for()
    assert loaded.findings(MAIL) == []
    undo = page.locator("form.take-back button")
    undo.wait_for()
    page.wait_for_function("document.activeElement.closest('form.take-back')")
    page.keyboard.press("Enter")
    page.locator("#notes li", has_text="1,250.00").wait_for()
    assert loaded.findings(MAIL) == before
    assert page.evaluate("document.activeElement.textContent.trim()") == "Clear notes"


def _chat_with_files(page, base, settings, store, where):
    page.goto(base + where)
    page.wait_for_load_state("networkidle")
    chat_id = page.evaluate("async () => (await (await fetch('/chats', {method: 'POST', headers: {'X-CloseDesk': '1', 'Content-Type': 'application/json'}})).json()).id")
    for name in ("first.txt", "apple.txt"):
        chats.add_file(store, settings, chat_id, name, "text/plain", f"words of {name}".encode())
    store.add_finding(f"chat-{chat_id}", "first.txt says 12.", at="2026-12-01T10:00:00+00:00")
    page.evaluate("id => localStorage.setItem('closedesk-chat-id', id)", chat_id)
    page.reload()
    page.wait_for_load_state("networkidle")
    if not page.locator("#chat textarea").is_visible():
        page.click("#chat-btn" if where.startswith("/app") else "#chat-toggle")
    return chat_id


@pytest.mark.parametrize("where", ["/app/all", "/"], ids=["workspace", "classic"])
def test_a_file_taken_out_of_a_conversation_can_be_put_back(settings, store, page, where):
    with serving(web.create_app(settings, store)) as base:
        chat_id = _chat_with_files(page, base, settings, store, where)
        kept = chats.files_dir(settings, chat_id) / "first.txt"
        before = store.chat_files(chat_id)
        notes = store.findings(f"chat-{chat_id}")
        page.locator("#chat [aria-label='Remove first.txt']").press("Enter")
        undo = page.get_by_role("button", name="Undo removing first.txt")
        undo.wait_for()
        assert not kept.exists() and [row["filename"] for row in store.chat_files(chat_id)] == ["apple.txt"]
        assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Undo removing first.txt"
        page.keyboard.press("Enter")
        page.locator("#chat [aria-label='Remove first.txt']").wait_for()
        undo.wait_for(state="detached")
        assert kept.read_bytes() == b"words of first.txt"
        assert store.chat_files(chat_id) == before and store.findings(f"chat-{chat_id}") == notes
        assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Remove first.txt"


def _a_scan(store, settings) -> str:
    text = [Text(54, 740, "Harbor Lines", size=16), Text(54, 640, "Please see the lines below.")]
    write_msg(settings.inbox_incoming / "h1.msg", "Files", "Attached.", sender_name="Harbor Lines", sender_email="ar@harborlines.com",
              message_id="<h1@harborlines.com>", attachments=[("bill.pdf", build_pdf([text]), "application/pdf")])
    return ingest_folder(store, settings)[0].id


def _fixes(store, email_id):
    return store.page_fixes(store.get_email(email_id).attachments[0].id)


def test_remove_my_table_can_be_undone(site, page, store, settings):
    email = _a_scan(store, settings)
    page.goto(f"{site}/app/mail/{email}/file/1?tab=page")
    page.wait_for_selector(".pv-sheet img")
    page.evaluate("""async id => fetch(`/api/mail/${id}/files/1/pages/1/fixes`, {method: 'POST', headers: {'X-CloseDesk': '1', 'Content-Type': 'application/json'},
        body: JSON.stringify({kind: 'table', box: {x: 0.05, y: 0.08, w: 0.6, h: 0.15}})})""", email)
    before = _fixes(store, email)
    assert len(before) == 1
    page.reload()
    page.locator(".pv-chip").first.click()
    page.get_by_role("button", name="Remove my table").press("Enter")
    page.locator(".toast", has_text="Fix taken back").wait_for()
    assert _fixes(store, email) == []
    page.keyboard.press("z")
    page.locator(".pv-chip").first.wait_for()
    page.locator(".toast", has_text="Put back").wait_for()
    assert _fixes(store, email) == before


@pytest.mark.parametrize("verdict", ["safe", "fraud"])
@pytest.mark.parametrize("kind,value", [("domain", "harborlines.com"), ("sender", "ar@harborlines.com")])
def test_a_name_removed_on_fraud_check_can_be_put_back(site, page, loaded, kind, value, verdict):
    loaded.set_trust(kind, value, verdict, source="you", note="our steel", at="2026-11-02T09:00:00+00:00")
    before = loaded.trust_entries()
    page.goto(f"{site}/fraud")
    name = f"Remove {'@' if kind == 'domain' else ''}{value}"
    page.get_by_role("button", name=name, exact=True).press("Enter")
    page.locator("form.take-back").wait_for()
    assert loaded.trust_entries() == []
    page.wait_for_function("document.activeElement.closest('form.take-back')")
    page.keyboard.press("Enter")
    page.locator("form.take-back").wait_for(state="detached")
    page.get_by_role("button", name=name, exact=True).wait_for()
    assert loaded.trust_entries() == before


def test_putting_a_trusted_domain_back_asks_when_held_mail_is_from_it(site, page, loaded):
    held = next(iter(loaded.held_ids()))
    domain = fraud.domain_of(loaded.get_email(held).sender_email.lower())
    loaded.set_trust("domain", domain, "safe", source="you", at="2026-11-02T09:00:00+00:00")
    page.goto(f"{site}/fraud")
    page.get_by_role("button", name=f"Remove @{domain}", exact=True).click()
    page.locator("form.take-back").wait_for()
    page.locator("form.take-back button").click()
    box = page.get_by_role("alertdialog")
    box.wait_for()
    assert "Trust everyone at @" in box.inner_text() and "phone" in box.inner_text()
    box.get_by_role("button", name="Cancel").click()
    assert loaded.trust_entries() == [] and held in loaded.held_ids()
    page.locator("form.take-back button").click()
    page.get_by_role("alertdialog").get_by_role("button", name="OK").click()
    page.get_by_role("button", name=f"Remove @{domain}", exact=True).wait_for()
    assert [row["value"] for row in loaded.trust_entries()] == [domain]


def test_taking_a_correction_back_asks_first_in_both_views(site, page, store, settings, mail):
    kwargs = {"sender_name": "QuickBooks", "sender_email": "quickbooks@notification.intuit.com"}
    write_msg(settings.inbox_incoming / "l1.msg", "New in QuickBooks: 5 tips", "See what's new. Unsubscribe here.", message_id="<l1@intuit.com>", **kwargs)
    first = ingest_folder(store, settings)[0].id
    record_correction(store, settings, email_id=first, corrected_category="internal_fyi", reason="just tips")
    write_msg(settings.inbox_incoming / "l2.msg", "3 ways to save time", "Tips and tricks. Unsubscribe here.", message_id="<l2@intuit.com>", **kwargs)
    filed = ingest_folder(store, settings)[0].id
    remove = page.locator("[data-lesson]", has_text="New in QuickBooks: 5 tips").get_by_role("button", name="Remove")
    for address, button in ((f"/app/mail/{filed}", page.get_by_role("button", name="Stop filing mail this way")), ("/app/settings", remove),
                            (f"/inbox/{filed}", page.locator("#lesson button")), ("/settings#teaching", page.locator("#teaching li button"))):
        page.goto(site + address)
        button.click()
        box = page.get_by_role("alertdialog")
        box.wait_for()
        assert "Stop filing mail this way?" in box.inner_text() and "phone" not in box.inner_text()
        box.get_by_role("button", name="Cancel").click()
    assert len(store.list_corrections()) == 1
