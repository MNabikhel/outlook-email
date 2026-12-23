"""Words typed in Ask CloseDesk and not sent, and an answer's links to the files added to a conversation, in a real
browser: the workspace's panel, the classic pages' panel and the chat's own window. The answers are scripted. Skipped
without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import chats, web  # noqa: E402
from liveserver import chromium_path, serving  # noqa: E402

WHERE = {"workspace": "/app/all", "classic": "/", "window": "/chat/window"}
everywhere = pytest.mark.parametrize("where", list(WHERE))


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    path = chromium_path()
    if path is None:
        pytest.skip("No Chromium")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=path)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.set_default_timeout(8000)
        page.on("dialog", lambda dialog: dialog.accept())
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        yield page
        browser.close()
    assert not errors


@pytest.fixture(autouse=True)
def scripted(monkeypatch):
    """Each answer cites the conversation's files by name, numbered as they are when it is asked."""

    def fake(store, _settings, question, **_kw):
        sources = []
        for row in store.list_chats():
            files = store.chat_files(row["id"])
            if files:
                cards = [{"n": n, "name": f["filename"], "view": False} for n, f in enumerate(files, 1)]
                sources = [{"n": 1, "id": f"chat-{row['id']}", "chat": True, "subject": "Files you added", "sender": "You", "files": cards}]
        yield {"type": "sources", "sources": sources, "mode": "model"}
        yield {"type": "delta", "text": "In apple.txt it says so [1]." if sources else f"About {question}."}
        yield {"type": "done"}

    monkeypatch.setattr(web, "answer_stream", fake)


def _open(page, where):
    box = page.locator("#chat textarea")
    page.wait_for_load_state("networkidle")
    if not box.is_visible():
        page.click("#chat-btn" if where == "workspace" else "#chat-toggle")
    box.wait_for()
    return box


def _start(page, base, where):
    page.goto(base + WHERE[where])
    return _open(page, where)


def _ask(page, question):
    page.fill("#chat textarea", question)
    page.press("#chat textarea", "Enter")
    page.wait_for_selector(f"#chat .msg:has-text('About {question}.')")


def _history(page):
    page.click("#chat [aria-label='Past conversations']")
    page.wait_for_selector("#chat .chat-history-open")


def _pick(page, title):
    _history(page)
    page.click(f"#chat .chat-history-open:has-text('{title}')")
    page.wait_for_selector(f"#chat .msg.user:has-text('{title}')")
    page.wait_for_load_state("networkidle")


def _delete(page, title):
    _history(page)
    page.click(f"#chat [aria-label='Delete conversation: {title}']")
    page.wait_for_selector(f"#chat [aria-label='Delete conversation: {title}']", state="detached")
    page.click("#chat [aria-label='Past conversations']")


@everywhere
def test_words_not_sent_stay_with_their_conversation(settings, store, page, where):
    sent = []
    page.on("request", lambda r: sent.append(r.url + (r.post_data or "")))
    with serving(web.create_app(settings, store)) as base:
        box = _start(page, base, where)
        _ask(page, "alpha")
        page.click("#chat [aria-label='New conversation']")
        _ask(page, "bravo")
        box.fill("secretwords for bravo")
        _pick(page, "alpha")
        assert box.input_value() == ""
        page.click("#chat [aria-label='New conversation']")
        assert box.input_value() == ""
        _pick(page, "bravo")
        assert box.input_value() == "secretwords for bravo"
        page.reload()
        assert _open(page, where).input_value() == "secretwords for bravo"
        # Deleting another conversation leaves them; deleting their own takes them.
        _delete(page, "alpha")
        assert box.input_value() == "secretwords for bravo"
        assert page.locator("#chat .msg:has-text('About bravo.')").count() == 1
        _delete(page, "bravo")
        assert box.input_value() == ""
        page.reload()
        assert _open(page, where).input_value() == ""
    assert not [s for s in sent if "secretwords" in s]


@everywhere
def test_words_kept_for_one_conversation_dont_show_in_one_another_tab_opened(settings, store, page, where):
    with serving(web.create_app(settings, store)) as base:
        box = _start(page, base, where)
        _ask(page, "alpha")
        page.click("#chat [aria-label='New conversation']")
        _ask(page, "bravo")
        box.fill("for bravo")
        alpha = next(c["id"] for c in store.list_chats() if c["title"] == "alpha")
        # As another tab does, while this one is being loaded again.
        page.evaluate("id => addEventListener('pagehide', () => localStorage.setItem('closedesk-chat-id', id))", alpha)
        page.reload()
        _open(page, where)
        page.wait_for_selector("#chat .msg.user:has-text('alpha')")
        assert box.input_value() == ""
        _pick(page, "bravo")
        assert box.input_value() == "for bravo"


@everywhere
@pytest.mark.parametrize("how", ["enter", "button"])
def test_a_question_that_never_got_there_is_not_lost(settings, store, page, where, how):
    with serving(web.create_app(settings, store)) as base:
        box = _start(page, base, where)
        page.route("**/chat", lambda route: route.abort())
        box.fill("unsent words")
        if how == "enter":
            box.press("Enter")
        else:
            page.click("#chat .chat-form [type='submit']")
        page.wait_for_selector("#chat .msg:not(.user):not(.pending):has-text('CloseDesk')")
        page.wait_for_function("document.querySelector('#chat textarea').value === 'unsent words'")
        page.reload()
        assert _open(page, where).input_value() == "unsent words"


def _with_files(page, base, settings, store, where):
    _start(page, base, where)
    chat_id = page.evaluate("async () => (await (await fetch('/chats', {method: 'POST', headers: {'X-CloseDesk': '1', 'Content-Type': 'application/json'}})).json()).id")
    for name in ("first.txt", "apple.txt"):
        chats.add_file(store, settings, chat_id, name, "text/plain", f"words of {name}".encode())
    page.evaluate("id => localStorage.setItem('closedesk-chat-id', id)", chat_id)
    page.reload()
    _open(page, where)
    page.fill("#chat textarea", "what do they say")
    page.press("#chat textarea", "Enter")
    page.wait_for_selector("#chat .msg-text a:text-is('[1]')")
    return chat_id


def _cited(page, base):
    """What the answer's [1] opens."""
    href = page.locator("#chat .msg-text a:text-is('[1]')").get_attribute("href")
    return page.request.get(base + href).text()


@everywhere
def test_a_citation_opens_its_file_after_the_file_is_added_again(settings, store, page, where):
    with serving(web.create_app(settings, store)) as base:
        chat_id = _with_files(page, base, settings, store, where)
        assert "words of apple.txt" in _cited(page, base)
        chats.add_file(store, settings, chat_id, "first.txt", "text/plain", b"first, corrected")
        chats.add_file(store, settings, chat_id, "zebra.txt", "text/plain", b"words of zebra.txt")
        assert "words of apple.txt" in _cited(page, base)
        page.reload()
        _open(page, where)
        page.wait_for_selector("#chat .msg-text a:text-is('[1]')")
        assert "words of apple.txt" in _cited(page, base)


@everywhere
def test_a_citation_opens_its_file_after_an_earlier_file_is_removed(settings, store, page, where):
    with serving(web.create_app(settings, store)) as base:
        _with_files(page, base, settings, store, where)
        page.click("#chat [aria-label='Remove first.txt']")
        page.wait_for_selector("#chat [aria-label='Remove first.txt']", state="detached")
        page.wait_for_timeout(200)
        assert "words of apple.txt" in _cited(page, base)
        page.reload()
        _open(page, where)
        page.wait_for_selector("#chat .msg-text a:text-is('[1]')")
        assert "words of apple.txt" in _cited(page, base)
