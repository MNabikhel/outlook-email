"""Keys and names in both views: Esc in a reply being written leaves the field, not the preview, and
Enter held or pressed again doesn't answer a question by itself."""

from __future__ import annotations

import pytest

from controller_inbox import chats, outlook_sync, web
from liveserver import serving
from test_settings_page_browser import _settings, outlook  # noqa: F401  (a made-up classic Outlook)

TYPED = "Yes, go ahead. Dan"


def test_the_first_esc_in_a_reply_leaves_the_box_not_the_preview(site, page, loaded):
    page.goto(f"{site}/inbox")
    page.locator("tr[data-email='demo-approval'] a.subj").first.click()
    page.locator("#drawer").get_by_role("button", name="Draft a reply", exact=True).click()
    box = "#drawer .draft-text"
    page.wait_for_function("(box) => document.querySelector(box)?.value", arg=box)
    for field in (box, "#drawer .draft-ask"):
        page.fill(field, TYPED)
        page.press(field, "Escape")
        assert page.locator("#drawer").is_visible(), field
        assert page.input_value(field) == TYPED
        # The keys are still in the preview, out of the field, so the next Esc closes it.
        assert page.evaluate("() => document.querySelector('#drawer').contains(document.activeElement) && !document.activeElement.matches('input, textarea')"), field
    page.keyboard.press("Escape")
    assert not page.locator("#drawer").is_visible()
    page.locator("tr[data-email='demo-approval'] a.subj").first.click()
    page.locator(box).wait_for()
    assert page.input_value("#drawer .draft-ask") == TYPED and page.input_value(box) == TYPED


def _questions(page):
    """What the page asked, each answered Cancel."""
    asked = []
    page.on("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
    return asked


def _enter_held_then_pressed_twice(page, button, asked):
    # Held: the question waits until the key is let go, so the key's repeats can't answer it.
    button.focus()
    page.keyboard.down("Enter")
    page.wait_for_timeout(600)
    page.keyboard.down("Enter")  # the key repeating
    assert asked == []
    page.keyboard.up("Enter")
    page.wait_for_timeout(900)
    assert len(asked) == 1
    # Pressed twice, quickly: asked once, after the second press, not between the two where it would answer it.
    button.focus()
    page.keyboard.press("Enter")
    page.wait_for_timeout(100)
    assert len(asked) == 1
    page.keyboard.press("Enter")
    page.wait_for_timeout(900)
    assert len(asked) == 2


@pytest.mark.parametrize("path, history", [("inbox", "[data-action='chat-history']"), ("app", "#chat [aria-label='Past conversations']")])
def test_enter_held_or_pressed_twice_does_not_delete_a_conversation(site, page, loaded, settings, path, history):
    chat = chats.new_id()
    loaded.create_chat(chat)
    chats.add_file(loaded, settings, chat, "made-up.txt", "text/plain", b"Invoice A-1, total $10.00")
    asked = _questions(page)
    page.goto(f"{site}/{path}")
    page.click("#chat-toggle" if path == "inbox" else "#chat-btn")
    page.click(history)
    button = page.locator("#chat [aria-label^='Delete conversation:']")
    button.wait_for()
    _enter_held_then_pressed_twice(page, button, asked)
    assert loaded.chat_files(chat)


def test_enter_held_or_pressed_twice_does_not_disconnect_outlook(settings, store, page, outlook):  # noqa: F811
    outlook_sync.connect(store, calendar=False)
    asked = _questions(page)
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        button = page.locator("#set-outlook-disconnect")
        _enter_held_then_pressed_twice(page, button, asked)
        assert button.is_visible()


def test_enter_pressed_twice_on_connect_to_outlook_does_not_agree_to_it(settings, store, page, outlook):  # noqa: F811
    posted = []
    page.on("request", lambda request: posted.append(request.url) if request.url.endswith("/outlook/connect") else None)
    with serving(web.create_app(settings, store)) as base:
        _settings(page, base)
        page.focus("#set-outlook-connect")
        page.keyboard.press("Enter")
        page.locator("dialog.consent").wait_for()
        page.keyboard.press("Enter")
        page.wait_for_timeout(500)
        assert posted == [] and not page.locator("dialog.consent").count()


@pytest.mark.parametrize("path", ["bills", "app/bills"])
def test_a_bill_that_came_twice_has_buttons_that_say_which(site, page, loaded, path):
    page.goto(f"{site}/{path}")
    page.wait_for_selector("text=INV-10482")
    for label in ("Done" if path == "bills" else "Mark done", "Not a bill"):
        names = page.eval_on_selector_all(
            "button[aria-label]", "(buttons) => buttons.map((b) => b.getAttribute('aria-label')).filter((n) => n.includes('INV-10482'))"
        )
        mine = [name for name in names if name.startswith(label)]
        assert len(mine) == 2 and len(set(mine)) == 2, names


# The headings a screen reader finds at level 1: those on screen, by aria-level or else by their tag.
TOP_HEADINGS = """() => [...document.querySelectorAll('h1, h2, h3, h4, h5, h6')]
    .filter((el) => el.getClientRects().length && Number(el.getAttribute('aria-level') || el.tagName[1]) === 1)
    .map((el) => el.textContent)"""


@pytest.mark.parametrize("width", [1280, 600])
@pytest.mark.parametrize("path, heading", [
    ("app", ".page-title"), ("app/bills", ".page-title"), ("app/fraud", ".page-title"), ("app/coding", ".page-title"),
    ("app/mail/demo-approval", ".rd-subject"), ("app/trace/demo-inv-10482", ".rd-subject"), ("app/digest", ".page-title"),
])
def test_a_workspace_page_has_one_top_heading(site, page, loaded, width, path, heading):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{site}/{path}")
    page.wait_for_selector("body.ready")
    page.wait_for_selector(f"#reader {heading}", state="attached")
    page.wait_for_timeout(300)
    assert len(page.evaluate(TOP_HEADINGS)) == 1, page.evaluate(TOP_HEADINGS)
    # The window made narrow or wide again: still one.
    page.set_viewport_size({"width": 1880 - width, "height": 800})
    page.wait_for_timeout(300)
    assert len(page.evaluate(TOP_HEADINGS)) == 1, page.evaluate(TOP_HEADINGS)
