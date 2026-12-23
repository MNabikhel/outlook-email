"""A button that waits for CloseDesk keeps the keys: switched off, it dropped them off the page."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta

import pytest

pytest.importorskip("playwright")

from controller_inbox import model_choice, services, sort_again, web  # noqa: E402
from liveserver import serving  # noqa: E402
from test_chat_elsewhere_browser import READING, _open, scripted  # noqa: E402,F401
from test_chat_elsewhere_browser import _ask as _asks  # noqa: E402
from test_chat_time_browser import _ask, _scripted  # noqa: E402
from test_undo_as_it_was import BILL, _mail  # noqa: E402

pytestmark = pytest.mark.browser

PLACED = "() => document.activeElement !== document.body"


def _ready(page, url):
    page.goto(url)
    page.wait_for_selector("body.ready")
    page.wait_for_load_state("networkidle")


def _press(page, button):
    button.focus()
    with page.expect_response(lambda r: r.request.method == "POST"):
        page.keyboard.press("Enter")
    page.wait_for_timeout(1200)
    assert page.evaluate(PLACED)


@pytest.mark.parametrize("path", ["/app/coding", "/app/settings"])
def test_opening_the_workbook_keeps_the_keys(site, page, path):
    page.route("**/coding/open", lambda route: route.fulfill(json={"ok": True, "message": "Opened."}))
    _ready(page, site + path)
    _press(page, page.locator("#reader").get_by_role("button", name="Open workbook"))


def test_needs_me_on_today_keeps_the_keys(site, page):
    _ready(page, f"{site}/app")
    button = page.locator("#reader button", has_text="Needs me").first
    button.wait_for(state="attached")
    button.evaluate("b => { for (let d = b.closest('details'); d; d = d.parentElement.closest('details')) d.open = true; }")
    _press(page, button)


@pytest.mark.parametrize("name", ["Same bill: close this copy", "Different bills"])
def test_answering_about_a_second_copy_keeps_the_keys(site, page, name):
    _ready(page, f"{site}/app/mail/demo-inv-10482-dup")
    _press(page, page.locator("#reader").get_by_role("button", name=name))


def _waits(page, pattern, button, name=None):
    """Press ``button`` from the keys while CloseDesk doesn't answer yet: the keys stay on it (or on the one drawn in
    its place, ``name``), and a second press sends nothing."""
    held = []
    page.route(pattern, lambda route: held.append(route))
    button.focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert len(held) == 1
    assert page.evaluate(PLACED), "the keys dropped off the page while it waits"
    assert page.evaluate("() => document.activeElement.getAttribute('aria-disabled')") == "true"
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert len(held) == 1, "a second press sends nothing"
    return held[0]


def _answered(page, route, **reply):
    route.fulfill(**reply) if reply else route.continue_()
    page.wait_for_timeout(1500)
    assert page.evaluate(PLACED), "the keys dropped off the page once it was answered"


FINE = {"json": {"ok": True, "message": "Done.", "started": False}}


def test_marking_the_old_bills_done_keeps_the_keys(settings, store, page):
    _mail(store, settings, "old0", "Invoice OLD-900", BILL.format("900", "March 2, 2026"), when=datetime.now().astimezone() - timedelta(days=240))
    with serving(web.create_app(settings, store)) as base:
        _ready(page, f"{base}/app/bills")
        route = _waits(page, "**/api/bills/old/done", page.locator("#reader button", has_text="Mark it done"))
        _answered(page, route)


@pytest.mark.parametrize("name", ["Sort again", "Not now"])
def test_the_sort_again_question_on_today_keeps_the_keys(site, page, monkeypatch, name):
    monkeypatch.setattr(services, "sort_offer", lambda *_: {"count": 2, "message": "Sort again?", "detail": ""})
    _ready(page, f"{site}/app")
    route = _waits(page, "**/api/sort-again", page.locator("#reader .sort-offer button", has_text=name))
    _answered(page, route, **FINE)


@pytest.mark.parametrize("name", ["Load better", "Keep this"])
def test_the_model_suggestion_on_today_keeps_the_keys(site, page, monkeypatch, name):
    tip = {"suggested": "better", "current": "this", "message": "Another model fits this computer better."}
    monkeypatch.setattr(model_choice, "recommendation", lambda *_: tip)
    _ready(page, f"{site}/app")
    route = _waits(page, "**/api/settings/chat-model**", page.locator("#reader .model-tip button", has_text=name))
    _answered(page, route, **FINE)


def test_sort_my_mail_again_in_settings_keeps_the_keys(site, page, monkeypatch):
    said = {"left": 2, "sorted": 0, "message": "2 emails were read by an older version.", "button": "Sort my mail again"}
    monkeypatch.setattr(sort_again, "describe", lambda _store: said)
    _ready(page, f"{site}/app/settings")
    route = _waits(page, "**/api/sort-again", page.locator("#set-outlook-sort-again"))
    _answered(page, route, **FINE)


def test_look_for_more_keeps_the_keys(site, page):
    def can_look(route):
        found = route.fetch()
        body = found.json()
        body["related"]["can_look"] = True
        route.fulfill(response=found, json=body)

    page.route("**/api/mail/demo-approval", can_look)
    _ready(page, f"{site}/app/mail/demo-approval")
    button = page.locator("#reader button", has_text="Look for more")
    route = _waits(page, "**/related/look", button)
    _answered(page, route, json={"message": "Nothing more.", "related": {"thread": [], "groups": [], "can_look": True}})


MORE_TIME = {"type": "more_time", "model": "m", "minutes": 5, "suggest": 9, "text": "It needed more time.", "question": "What is due?", "email_id": ""}
STEP_BACK = {"type": "step_back", "model": "m", "loaded": 16384, "size": 8192, "text": "Reload?", "question": "What is due?", "email_id": ""}
VISION = {"type": "vision", "email_id": "demo-approval", "n": 1, "file": "scan.pdf", "text": "It is a scan.", "question": "What is due?"}


@pytest.mark.parametrize(
    "offer, name, pattern, reply",
    [
        (MORE_TIME, "Save and ask again", "**/chat/wait", {"json": {"message": "Saved."}}),
        (MORE_TIME, "Save and ask again", "**/chat/wait", {"status": 409, "json": {"detail": "Not now."}}),
        (STEP_BACK, "Reload and ask again", "**/chat/step-back", {"json": {"message": "Reloaded."}}),
        (STEP_BACK, "Reload and ask again", "**/chat/step-back", {"status": 409, "json": {"detail": "Not now."}}),
        (VISION, "Read with the vision model", "**/files/1/vision", {"json": {"started": False, "message": "Not now."}}),
        (VISION, "Read with the vision model", "**/files/1/vision", {"json": {"started": True, "message": "Reading.", "pages": [1]}}),
    ],
)
@pytest.mark.parametrize("chat", ["workspace", "classic"])
def test_the_chats_offers_keep_the_keys(settings, store, page, monkeypatch, chat, offer, name, pattern, reply):
    _scripted(monkeypatch, [{"type": "delta", "text": "A lookup."}, offer])
    with serving(web.create_app(settings, store)) as base:
        if chat == "workspace":
            _ask(page, base, "What is due?")
        else:
            page.goto(f"{base}/chat/window")
            page.fill("#chat textarea", "What is due?")
            page.press("#chat textarea", "Enter")
        button = page.locator("#chat button", has_text=name)
        button.wait_for()
        page.wait_for_timeout(500)
        route = _waits(page, pattern, button)
        _answered(page, route, **reply)


@pytest.mark.parametrize("chat", ["workspace", "classic"])
def test_keeping_the_model_as_it_is_leaves_the_keys_in_the_chat(settings, store, page, monkeypatch, chat):
    _scripted(monkeypatch, [{"type": "delta", "text": "A lookup."}, STEP_BACK])
    with serving(web.create_app(settings, store)) as base:
        if chat == "workspace":
            _ask(page, base, "What is due?")
        else:
            page.goto(f"{base}/chat/window")
            page.fill("#chat textarea", "What is due?")
            page.press("#chat textarea", "Enter")
        button = page.locator("#chat button", has_text="Keep as is")
        button.wait_for()
        page.wait_for_timeout(500)
        button.focus()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert page.evaluate(PLACED)


@pytest.mark.parametrize("chat", ["workspace", "classic"])
def test_stopping_an_answer_asked_elsewhere_keeps_the_keys(settings, store, page, scripted, chat):  # noqa: F811
    scripted([READING, threading.Event()])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, chat)
        _asks(page, "What is due?")
        page.wait_for_selector("#chat .msg:has-text('Reading 2 emails')")
        page.reload()
        if chat == "workspace" and page.locator("#chat").is_hidden():
            page.click("#chat-btn")
        button = page.locator("#chat .msg-elsewhere button")
        button.wait_for()
        route = _waits(page, "**/chat/stop**", button)
        _answered(page, route)
