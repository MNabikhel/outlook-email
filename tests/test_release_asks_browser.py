"""Letting held mail go is asked first, in both views, and a held or repeated key or a double-click never says yes."""

from __future__ import annotations

import pytest

from controller_inbox import fraud, web
from liveserver import serving
from test_vendor_page import HELD
from test_vendors import mail, ours  # noqa: F401 (a fixture)


@pytest.fixture
def held(store, ours):  # noqa: F811
    mail(store, ours, "SE-2299", subject="New bank details", body=HELD)
    email = store.list_emails()[0]
    assert fraud.attachments_locked(email)
    with serving(web.create_app(ours, store)) as base:
        yield base, email.id


VIEWS = [("/app/mail/{}", "#rd-fraud"), ("/inbox/{}", "#fraud")]


def still_held(store, email_id) -> bool:
    return fraud.attachments_locked(store.get_email(email_id))


@pytest.mark.browser
@pytest.mark.parametrize("address, panel", VIEWS)
@pytest.mark.parametrize("answer", ["Not fraud", "Trust ar@", "Trust "])
def test_a_held_enter_never_lets_held_mail_go(store, held, page, address, panel, answer):
    base, email_id = held
    page.goto(base + address.format(email_id))
    page.locator(f"{panel} button", has_text=answer).last.focus()
    for _ in range(8):
        page.keyboard.down("Enter")  # a key held down: the presses after the first are repeats
        page.wait_for_timeout(60)
    page.keyboard.up("Enter")
    page.keyboard.press("Enter")  # and once more: Cancel has the keys
    page.wait_for_timeout(500)
    assert still_held(store, email_id)


@pytest.mark.browser
@pytest.mark.parametrize("address, panel", VIEWS)
def test_it_is_asked_with_cancel_first_and_ok_lets_it_go(store, held, page, address, panel):
    base, email_id = held
    page.goto(base + address.format(email_id))
    page.locator(f"{panel} button", has_text="Not fraud").dblclick()
    assert "by phone" in page.inner_text("dialog.sure")
    assert page.evaluate("() => document.activeElement.textContent") == "Cancel" and still_held(store, email_id)
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.sure", state="detached")
    assert still_held(store, email_id)
    page.locator(f"{panel} button", has_text="Not fraud").click()
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    for _ in range(50):
        if not still_held(store, email_id):
            break
        page.wait_for_timeout(100)
    assert not still_held(store, email_id)


@pytest.mark.browser
def test_another_category_on_a_held_email_is_asked_in_the_workspace(store, held, page):
    base, email_id = held
    page.goto(f"{base}/app/mail/{email_id}")
    page.locator("summary", has_text="Wrong category").click()
    page.get_by_label("Correct category").select_option("vendor_statement")
    page.get_by_label("Why was this wrong?").fill("It is a statement")
    page.locator("button", has_text="Not fraud: save and learn").click()
    page.locator("dialog.sure button", has_text="Cancel").click()
    page.wait_for_timeout(300)
    assert still_held(store, email_id)


@pytest.mark.browser
def test_trusting_the_domain_of_held_mail_on_the_fraud_page_is_asked(store, held, page):
    base, email_id = held
    page.goto(base + "/fraud")
    page.get_by_label("Domain to trust").fill("summitelectric.com")
    page.get_by_label("Domain to trust").press("Enter")
    assert "@summitelectric.com" in page.inner_text("dialog.sure")
    page.keyboard.press("Enter")  # Cancel
    page.wait_for_timeout(500)
    assert store.trust_entries() == [] and still_held(store, email_id)
