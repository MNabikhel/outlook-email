"""Ask CloseDesk for someone who has never used it, in a real browser: first questions that fit the page, what the empty
chat says, how it is found, and Copy and Try again under an answer, in the workspace and the classic pages. Skipped
without Playwright's Chromium."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import serving  # noqa: E402

pytestmark = pytest.mark.browser

BOX = "#chat textarea"
ASK = {"workspace": "#chat-btn", "classic": "#chat-toggle"}
ANSWER = """**Two bills** are due, *both* soon [1], [2].

## Which
- **Harbor Packaging** · $1,980.00 [1]
* See `INV-10482.pdf`, not Invoice [1].pdf [2]
1. Call them

| Vendor | Due |
|---|---|
| **Harbor** | Oct 1 [1] |"""
PLAIN = "Two bills are due, both soon.\n\nWhich\n- Harbor Packaging · $1,980.00\n- See INV-10482.pdf, not Invoice [1].pdf\n1. Call them\n\nVendor\tDue\nHarbor\tOct 1"
# What was put on the clipboard, by either way, in ``window.copied``; ``refuses``: no permission for the newer way.
CLIPBOARD = """(refuses) => {
  window.copied = [];
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: (text) => refuses ? Promise.reject(new Error("no")) : (window.copied.push(text), Promise.resolve()) } });
  document.addEventListener("copy", () => window.copied.push(document.activeElement.value));
}"""


@pytest.fixture
def desk(settings, loaded, monkeypatch):
    """Each question is kept in ``asked`` with its email; its answer has marks, and waits for ``go``."""
    asked, go = [], threading.Event()
    go.set()

    def answer(_store, _settings, question, **kw):
        asked.append((question, kw.get("email_id")))
        yield {"type": "sources", "mode": "lookup", "sources": []}
        go.wait(20)
        yield {"type": "delta", "text": f"The local model isn't running, so this is a straight lookup. {ANSWER}"}
        yield {"type": "done"}

    monkeypatch.setattr(web, "answer_stream", answer)
    with serving(web.create_app(settings, loaded)) as base:
        yield SimpleNamespace(url=base, asked=asked, go=go)
        go.set()


def _labels(page):
    return page.eval_on_selector_all("#chat .chat-suggest button", "all => all.filter((b) => b.offsetWidth).map((b) => b.textContent)")


def _wait_label(page, label):
    page.wait_for_selector(f"#chat .chat-suggest button:text-is(\"{label}\")")


def _answered(page, count=1):
    page.wait_for_function("(n) => document.querySelectorAll('#chat .msg-tools').length >= n && !document.querySelector('#chat .msg.pending')", arg=count)


def _focused(page):
    return page.evaluate("document.activeElement.textContent || document.activeElement.tagName")


# First questions ----------------------------------------------------------------------------------------------------


def test_the_questions_follow_the_page_and_the_email_open(desk, page):
    page.goto(f"{desk.url}/app")
    page.click("#chat-btn")
    _wait_label(page, "What is held, and why?")
    assert _labels(page) == ["What's urgent today?", "What is held, and why?", "What needs my approval?", "What needs a reply?"]
    page.click("#rail-nav a[href='/app/bills']")
    _wait_label(page, "Which bills are due next week?")
    assert _labels(page)[:2] == ["Which bills are due next week?", "What do we owe, and to whom?"]
    page.goto(f"{desk.url}/app/mail/demo-bec-wire")
    _wait_label(page, "Why is this held?")
    assert _labels(page) == ["Why is this held?"]
    page.click("#chat .chat-suggest button")
    _answered(page)
    assert desk.asked == [("Why is this held?", "demo-bec-wire")]


def test_when_they_cant_be_had_the_usual_ones_stay(desk, page):
    page.route("**/api/chat/starters*", lambda route: route.abort())
    page.goto(f"{desk.url}/app")
    page.click("#chat-btn")
    page.wait_for_timeout(400)
    assert _labels(page) == ["What's urgent today?", "Needs a reply", "Approvals"]
    page.goto(f"{desk.url}/app/mail/demo-question")
    _wait_label(page, "Summarize this email")
    assert _labels(page) == ["Summarize this email", "What does it need from me?"]
    page.goto(f"{desk.url}/bills")
    page.click("#chat-toggle")
    page.wait_for_timeout(400)
    assert _labels(page) == ["What's urgent today?", "Needs a reply", "Approvals", "Setup help"]


def test_the_classic_chat_adds_two_that_fit(desk, page):
    page.goto(f"{desk.url}/bills")
    page.click("#chat-toggle")
    _wait_label(page, "Which bills are due next week?")
    assert _labels(page) == ["What's urgent today?", "Needs a reply", "Approvals", "Setup help", "Which bills are due next week?", "What do we owe, and to whom?"]
    page.click("#chat .chat-suggest button:text-is('Which bills are due next week?')")
    _answered(page)
    assert desk.asked == [("Which bills are due next week?", None)]


def test_in_the_classic_list_they_follow_the_preview(desk, page):
    page.goto(f"{desk.url}/inbox")
    page.click("#chat-toggle")
    page.wait_for_timeout(300)
    page.press(BOX, "Escape")
    page.click("tr[data-email='demo-tax'] .subj")
    page.click("#chat-toggle")
    _wait_label(page, "What does it need from me?")
    page.click("#chat .chat-suggest button:text-is('What does it need from me?')")
    _answered(page)
    assert desk.asked == [("What does this email need from me?", "demo-tax")]


# Finding it ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("width", [1280, 420])
def test_the_empty_chat_says_what_it_is_for_and_its_box_can_be_read(desk, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    for path in ("/app", "/app/tasks", "/app/bills", "/app/settings", "/app/mail/demo-question"):
        page.goto(f"{desk.url}{path}")
        page.wait_for_selector("body.ready")
        assert page.locator("#chat-btn").is_visible() and page.get_attribute("#chat-btn", "aria-keyshortcuts") == "c"
        page.keyboard.press("c")
        page.wait_for_selector("#chat .chat-empty")
        assert page.locator("#chat .chat-empty p").all_inner_texts() == ["Ask about your mail, files and bills.", "It works on every page: press c to open it."]
        # It was as good as no height until something was typed, so "Ask about your mail…" couldn't be read.
        assert page.evaluate("document.activeElement.matches('#chat textarea') && document.activeElement.clientHeight") >= 18
        page.keyboard.press("Escape")
        page.wait_for_selector("#chat", state="hidden")


def test_ask_on_an_open_email_leaves_the_keys_in_the_box(desk, page):
    page.goto(f"{desk.url}/app/mail/demo-question")
    page.focus("button[title='Ask CloseDesk about this email']")
    page.keyboard.press("Enter")
    _answered(page)
    assert desk.asked == [("What does this email need from me?", "demo-question")]
    assert page.evaluate("document.activeElement.matches('#chat textarea')")
    assert page.inner_text(".scope-text") == "Quick question on the Q4 headcount numbers"


# Copy and Try again ------------------------------------------------------------------------------------------------


def _ask(page, desk, where, path):
    page.goto(f"{desk.url}{path}")
    page.click(ASK[where])
    if where == "workspace" and "/mail/" in path:
        page.wait_for_selector(".scope-text")
    page.fill(BOX, "What is due?")
    page.press(BOX, "Enter")
    _answered(page)


@pytest.mark.parametrize("refuses", [False, True])
@pytest.mark.parametrize("where, path", [("workspace", "/app"), ("classic", "/")])
def test_copy_gives_plain_text_and_says_so(desk, page, where, path, refuses):
    _ask(page, desk, where, path)
    page.evaluate(CLIPBOARD, refuses)
    page.focus("#chat .msg-tools button:text-is('Copy')")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat .msg-tools button:text-is('Copied')")
    assert page.evaluate("window.copied") == [PLAIN]
    assert _focused(page) == "Copied"
    page.wait_for_selector("#chat .msg-tools button:text-is('Copy')")


@pytest.mark.parametrize("where, path, other", [("workspace", "/app/mail/demo-question", "/app/mail/demo-tax"), ("classic", "/inbox/demo-question", "/inbox/demo-tax")])
def test_try_again_asks_about_the_same_email(desk, page, where, path, other):
    _ask(page, desk, where, path)
    page.focus("#chat .msg-tools button:text-is('Try again')")
    page.keyboard.press("Enter")
    _answered(page, 2)
    assert desk.asked == [("What is due?", "demo-question")] * 2
    # The conversation opened again beside another email: still about the first.
    page.goto(f"{desk.url}{other}")
    if where == "classic":
        page.click("#chat-toggle")
    _answered(page, 2)
    page.locator("#chat .msg-tools button:text-is('Try again')").first.click()
    _answered(page, 3)
    assert desk.asked[2:] == [("What is due?", "demo-question")]


@pytest.mark.parametrize("where, path", [("workspace", "/app"), ("classic", "/")])
def test_try_again_waits_for_the_answer_being_written(desk, page, where, path):
    _ask(page, desk, where, path)
    desk.go.clear()
    page.fill(BOX, "And next week?")
    page.press(BOX, "Enter")
    page.wait_for_selector("#chat .msg.pending")
    page.click("#chat .msg-tools button:text-is('Try again')")
    assert page.inner_text("#chat .msg-tools-said") == "Another answer is being written. Once it is done, try again."
    assert page.input_value(BOX) == ""
    desk.go.set()
    _answered(page, 2)
    assert [question for question, _email in desk.asked] == ["What is due?", "And next week?"]


def test_a_question_that_doesnt_say_its_email_isnt_asked_again(desk, loaded, page):
    """Kept by an older version: which email it was about isn't known."""
    loaded.create_chat("a" * 12)
    loaded.add_chat_turn("a" * 12, "user", "What is due?")
    loaded.add_chat_turn("a" * 12, "assistant", "Two bills.")
    for path, button in (("/app", "#chat-btn"), ("/", "#chat-toggle")):
        page.goto(f"{desk.url}{path}")
        page.evaluate("localStorage.setItem('closedesk-chat-id', 'a'.repeat(12))")
        page.reload()
        if page.locator("#chat").is_hidden():
            page.click(button)
        _answered(page)
        assert page.eval_on_selector_all("#chat .msg-tools button", "all => all.map((b) => b.textContent)") == ["Copy"]


def test_a_warning_goes_along_with_what_is_copied(site, page):
    page.goto(f"{site}/app/mail/demo-wire-legit")
    page.click("#chat-btn")
    page.click("#chat .chat-suggest button:text-is('Summarize this email')")
    _answered(page)
    page.evaluate(CLIPBOARD, False)
    page.click("#chat .msg-tools button:text-is('Copy')")
    page.wait_for_selector("#chat .msg-tools button:text-is('Copied')")
    copied = page.evaluate("window.copied")[0]
    assert copied.startswith("Check before paying: one of these emails has a payment caution.") and "**" not in copied and "[1]" not in copied
