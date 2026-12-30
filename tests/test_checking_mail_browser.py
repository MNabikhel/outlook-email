"""While Outlook's mail is still being read, the open pages say what isn't checked for payment fraud yet, and show what it
came to by themselves."""

from __future__ import annotations

from datetime import timedelta

import pytest

from controller_inbox import outlook_desktop, outlook_found, outlook_sync, web
from liveserver import serving
from outlook_standin import NOW, Mailbox
from test_outlook_keeps_up import _letter, _outlook_closes_early, _run

pytestmark = pytest.mark.browser

BY_ITSELF = 40_000  # ms: the pages ask every 15 seconds


@pytest.fixture
def reading(store, settings, monkeypatch):
    """A CloseDesk whose first reading Outlook closed on: its address, and what has the rest of the mail read."""
    outlook = Mailbox()
    outlook_sync.connect(store, calendar=False)
    _outlook_closes_early(store, settings, outlook, monkeypatch)
    outlook.closes_after = None
    with serving(web.create_app(settings, store)) as url:
        yield url, lambda: _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=30))


def _about(store, subject: str) -> str:
    return next(email.id for email in store.list_emails(limit=-1) if email.subject == subject)


def test_a_file_opened_too_early_opens_by_itself_or_says_it_is_held(reading, page, store):
    site, read_on = reading
    good, letter = _about(store, "Invoice CT-9001"), _letter(store).id
    tabs = {}
    for name, path in (("file", f"/app/mail/{good}/file/1"), ("letter", f"/app/mail/{letter}/file/1"),
                       ("classic", f"/inbox/{good}/files/1"), ("classic letter", f"/inbox/{letter}/files/1")):
        tabs[name] = page.context.new_page()
        tabs[name].goto(site + path)
        tabs[name].get_by_text("still reading your mail").first.wait_for()
    read_on()
    tabs["file"].locator("#reader .file-view, #reader .file-head, #reader h1", has_text="CT-9001.pdf").first.wait_for(timeout=BY_ITSELF)
    tabs["letter"].locator("#reader", has_text="flagged as possible payment fraud").wait_for(timeout=BY_ITSELF)
    tabs["classic"].get_by_role("link", name="Download original").wait_for(timeout=BY_ITSELF)
    tabs["classic letter"].get_by_text("This email may be payment fraud").wait_for(timeout=BY_ITSELF)
    assert not [name for name, tab in tabs.items() if "still reading your mail" in tab.inner_text("body")]


def test_the_fraud_check_says_not_checked_yet_until_it_is(reading, page, store):
    site, read_on = reading
    page.goto(f"{site}/app/mail/{_about(store, 'Invoice CT-9001')}")
    check = page.locator("#rd-fraud")
    check.locator(".tag", has_text="Not checked yet").wait_for()
    assert "score" not in check.locator(".tag").inner_text() and check.locator(".tag-ok").count() == 0
    fraud_page = page.context.new_page()
    fraud_page.goto(f"{site}/app/fraud")
    fraud_page.get_by_text("what is flagged so far may not be all").wait_for()
    read_on()
    check.locator(".tag-ok", has_text="Nothing suspicious").wait_for(timeout=BY_ITSELF)
    fraud_page.get_by_text("what is flagged so far may not be all").wait_for(state="detached", timeout=BY_ITSELF)


def test_bills_to_pay_says_which_bill_isnt_checked_yet(reading, page):
    site, read_on = reading
    page.goto(f"{site}/app/bills")
    row = page.locator("#list .item", has_text="CT-9001")
    row.get_by_text("Not checked for payment fraud yet").wait_for()
    read_on()
    row.get_by_text("Not checked for payment fraud yet").wait_for(state="detached", timeout=BY_ITSELF)


@pytest.mark.parametrize("path", ["/app", "/app/month-end", "/app/all"])
def test_connected_to_outlook_no_page_asks_for_files_before_the_first_mail(page, store, settings, monkeypatch, path):
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(True, True, False, False, True, True, ""))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    outlook_sync.connect(store, calendar=False)
    outlook_sync._Reading(NOW).keep(store)  # as a reading that has just begun leaves it
    with serving(web.create_app(settings, store)) as site:
        page.goto(site + path)
        # The first set-up is on the page until mail is here: its step says the reading is on its way.
        page.locator("#reader", has_text="The first reading starts in a minute").wait_for()
        said = page.inner_text("body")
        assert "Save emails from Outlook as files" not in said and "Load sample mailbox" not in said and "No mail yet" not in said
        page.goto(f"{site}/app/fraud")
        page.get_by_text("Nothing is flagged so far.").first.wait_for()
        assert "Nothing is flagged right now" not in page.inner_text("body")


def test_a_folder_outlook_never_opened_is_named_and_no_check_is_green(page, store, settings, monkeypatch):
    outlook = Mailbox()
    outlook_sync.connect(store, calendar=False)
    outlook.mail("vendor", "Invoice HP-100", "Invoice attached.", days=9, sender="ap@harborpoint.com", folder="Inbox/Vendors")
    outlook.broken = {"Inbox/Vendors"}
    _outlook_closes_early(store, settings, outlook, monkeypatch)
    outlook.closes_after = None
    for minutes in (15, 80):
        _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=minutes))
    with serving(web.create_app(settings, store)) as site:
        page.goto(f"{site}/app/mail/{_about(store, 'Invoice CT-9001')}")
        check = page.locator("#rd-fraud")
        check.locator(".tag", has_text="Not compared with all your mail").wait_for()
        assert check.locator(".tag-ok").count() == 0
        page.goto(f"{site}/app")
        page.locator("#reader .not-read", has_text="The folder Inbox/Vendors in Outlook couldn't be read").wait_for()
        page.goto(f"{site}/app/settings#set-outlook")
        page.locator("#set-outlook-now", has_text="went on without it").wait_for()
