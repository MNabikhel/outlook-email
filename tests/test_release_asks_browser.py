"""Letting held mail go is asked first, in both views, and a held or repeated key or a double-click never says yes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fraud, web
from liveserver import serving
from test_same_bill import read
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


def another(store, ours, held_id, number="SE-2300"):  # noqa: F811
    """An ordinary invoice from the sender of the held one."""
    mail(store, ours, number, subject="Invoice " + number)
    other = next(e for e in store.list_emails() if e.id != held_id)
    assert not fraud.attachments_locked(other) and other.sender_email == store.get_email(held_id).sender_email
    return other


@pytest.mark.browser
@pytest.mark.parametrize("address, panel", VIEWS)
@pytest.mark.parametrize("answer", ["Trust ar@", "Trust "])
def test_trusting_from_an_ordinary_email_is_asked_when_held_mail_would_go_with_it(store, ours, held, page, address, panel, answer):  # noqa: F811
    base, held_id = held
    other = another(store, ours, held_id)
    page.goto(base + address.format(other.id))
    page.locator(panel).evaluate("el => { for (let d = el; d; d = d.parentElement.closest('details')) if (d.tagName === 'DETAILS') d.open = true; }")
    page.locator(f"{panel} button", has_text=answer).last.click()
    assert "Held mail" in page.inner_text("dialog.sure")
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    assert store.trust_entries() == [] and still_held(store, held_id)
    page.locator(f"{panel} button", has_text=answer).last.click()
    page.locator("dialog.sure button", has_text="OK").click()
    page.wait_for_timeout(1500)
    assert store.trust_entries()


@pytest.mark.browser
def test_trusting_a_domain_above_held_mail_is_asked_on_the_fraud_page(store, held, page):
    base, email_id = held
    email = store.get_email(email_id)
    email.sender_email = "ar@pay.summitelectric.com"
    store.upsert_email(email)
    page.goto(base + "/fraud")
    page.get_by_label("Domain to trust").fill("summitelectric.com")
    page.get_by_label("Domain to trust").press("Enter")
    assert "@summitelectric.com" in page.inner_text("dialog.sure")
    assert store.trust_entries() == []


@pytest.mark.browser
def test_taking_a_report_back_that_holds_mail_is_asked(store, ours, held, page):  # noqa: F811
    base, held_id = held
    sender = store.get_email(held_id).sender_email
    fraud.record_fraud_verdict(store, ours, held_id, verdict="fraud", scope="sender")
    page.goto(base + "/fraud")
    page.get_by_role("button", name=f"Remove {sender}").click()
    assert "Held mail" in page.inner_text("dialog.sure")
    page.keyboard.press("Enter")  # Cancel
    page.wait_for_timeout(500)
    assert [row["verdict"] for row in store.trust_entries()] == ["fraud"]


@pytest.mark.parametrize("choice", ["safe:email", "safe:sender", "safe:domain"])
def test_a_page_that_did_not_ask_releases_nothing_held_meanwhile(store, ours, held, choice):  # noqa: F811
    """The page was loaded before the mail was held, so it asked nothing: the answer is refused, and says so."""
    _base, held_id = held
    client = TestClient(web.create_app(ours, store))
    said = client.post(f"/api/mail/{held_id}/fraud", json={"choice": choice, "release": False}, headers={"X-CloseDesk": "1"})
    assert said.status_code >= 400 and "held" in said.json()["detail"]
    page = client.post(f"/inbox/{held_id}/fraud", data={"choice": choice, "release": "0"}, follow_redirects=False)
    assert "notice=fraud-held-now" in page.headers["location"]
    assert store.trust_entries() == [] and still_held(store, held_id)


def test_a_page_that_did_not_ask_trusts_no_domain_with_held_mail(store, ours, held):  # noqa: F811
    _base, held_id = held
    client = TestClient(web.create_app(ours, store))
    said = client.post("/fraud/domain", data={"domain": "summitelectric.com", "release": "0"}, follow_redirects=False)
    assert "notice=fraud-held-now" in said.headers["location"]
    assert store.trust_entries() == [] and still_held(store, held_id)


@pytest.mark.browser
def test_another_category_on_the_classic_page_is_asked_with_cancel_first(store, held, page):
    base, email_id = held
    page.goto(f"{base}/inbox/{email_id}")
    page.locator("#correct").evaluate("el => { if (el.tagName === 'DETAILS') el.open = true; el.querySelector('details') && (el.querySelector('details').open = true); }")
    page.select_option("#correct select", "vendor_statement")
    page.fill("#correct textarea", "It is their statement.")
    page.locator("#correct button", has_text="Not fraud: save and learn").click()
    assert "by phone" in page.inner_text("dialog.sure")
    assert page.evaluate("() => document.activeElement.textContent") == "Cancel"
    page.keyboard.press("Enter")  # Cancel
    page.wait_for_selector("dialog.sure", state="detached")
    assert still_held(store, email_id)


def _held_by_a_lesson(store, settings, client):
    who = "Pat Lee <pat@lumen-supply.example>"
    body = "Hello,\nPlease see the note about how we are paid from now on, and the form.\n"
    first = read(store, settings, "a", sender=who, body=body)
    said = {"category": "payment_instruction_change", "reason": "This is how they ask for a change of bank"}
    assert client.post(f"/api/mail/{first}/category", json=said).status_code == 200
    second = read(store, settings, "b", sender=who, body=body, hours=4)
    assert fraud.attachments_locked(store.get_email(second))
    (lesson,) = store.list_corrections()
    return lesson["id"], second


def test_removing_a_lesson_that_holds_mail_is_not_done_unasked(store, settings):
    client = TestClient(web.create_app(settings, store), headers={"X-CloseDesk": "1"})
    lesson, held = _held_by_a_lesson(store, settings, client)
    refused = client.post(f"/api/lessons/{lesson}/forget", json={"release": False})
    assert refused.status_code == 400 and "check by phone" in refused.text
    where = client.post(f"/lessons/{lesson}/forget", data={"release": "0"}, follow_redirects=False).headers["location"]
    assert "fraud-held-now" in where and fraud.attachments_locked(store.get_email(held))
    assert client.get(f"/api/mail/{held}").json()["lesson"]["frees"] is True
    page = client.get(f"/inbox/{held}").text
    assert "Stop filing mail this way?" in page and "data-asks" in page
    assert "data-asks" in client.get("/settings").text
    assert client.post(f"/api/lessons/{lesson}/forget", json={"release": True}).status_code == 200
    assert not fraud.attachments_locked(store.get_email(held))


@pytest.mark.browser
@pytest.mark.parametrize("path, button", [
    ("/app/mail/{}", "button:has-text('Stop filing mail this way')"),
    ("/inbox/{}", "#lesson button[type=submit]"),
    ("/app/settings", "[aria-label], button:text-is('Remove')"),
    ("/settings", "form[action$='/forget'] button"),
])
def test_removing_a_lesson_asks_and_cancel_changes_nothing(store, settings, page, path, button):
    client = TestClient(web.create_app(settings, store), headers={"X-CloseDesk": "1"})
    _lesson, held = _held_by_a_lesson(store, settings, client)
    button = button.split(", ")[-1]
    with serving(web.create_app(settings, store)) as base:
        page.goto(base + path.format(held))
        page.locator(button).first.click()
        page.locator("dialog.sure button:text-is('Cancel')").click()
        page.wait_for_timeout(400)
        assert fraud.attachments_locked(store.get_email(held))
        page.locator(button).first.click()
        page.locator("dialog.sure button:text-is('OK')").click()
        for _ in range(50):
            if not fraud.attachments_locked(store.get_email(held)):
                break
            page.wait_for_timeout(100)
        assert not fraud.attachments_locked(store.get_email(held))
