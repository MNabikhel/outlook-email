"""Ask CloseDesk in a real browser: which email a question is about, a question asked while a file is still being read,
reading back while an answer is written, and the chat beside an open email. The answers are scripted. Skipped without
Playwright's Chromium."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("playwright")

from controller_inbox import chats, local_llm, web  # noqa: E402
from liveserver import serving  # noqa: E402

BOX = "#chat textarea"
INVOICE, APPROVAL = "demo-inv-10482", "demo-approval"
ABOUT_FILE = ".preview [data-action='ask-file']:not([data-mode])"


@pytest.fixture
def desk(settings, loaded, monkeypatch):
    """Each question is kept in ``asked`` with its email and files; its answer is one line, or many until ``go`` is set."""
    asked, go = [], threading.Event()
    go.set()

    def answer(_store, _settings, question, **kw):
        uploads = kw.get("uploads")
        asked.append((question, kw.get("email_id"), [file.filename for file in uploads.attachments] if uploads else []))
        yield {"type": "sources", "mode": "model", "sources": []}
        line = 0
        while not go.wait(0.05):
            if local_llm.hung_up():
                return
            yield {"type": "delta", "text": f"Line {line}: one paragraph of a long answer about your mail.\n\n"}
            line += 1
        yield {"type": "delta", "text": "The answer is all here."}
        yield {"type": "done"}

    monkeypatch.setattr(web, "answer_stream", answer)
    with serving(web.create_app(settings, loaded)) as base:
        yield SimpleNamespace(url=base, asked=asked, go=go)
        go.set()


def _open_email(page, id):
    page.click(f"tr[data-email='{id}'] .subj")
    page.wait_for_selector(f".preview[data-email-id='{id}']")


def _ask(page, question=None):
    if question is not None:
        page.fill(BOX, question)
    page.press(BOX, "Enter")


def _answered(page, count=1):
    page.wait_for_function("(n) => document.querySelectorAll('#chat .msg.assistant:not(.pending) .msg-text').length >= n && document.querySelector('.chat-form button[type=submit]').textContent === 'Send'", arg=count)


# Which email a question is about ----------------------------------------------------------------------------------


def test_a_question_is_about_the_email_open_not_a_file_asked_about_before(desk, page):
    page.goto(f"{desk.url}/inbox")
    _open_email(page, INVOICE)
    page.click(ABOUT_FILE)
    assert page.input_value(BOX) == 'About "INV-10482.pdf": '
    page.press(BOX, "Escape")
    page.press("body", "Escape")
    _open_email(page, APPROVAL)
    page.click("#chat-toggle")
    _ask(page, "Who has to approve this?")
    _answered(page)
    assert desk.asked == [("Who has to approve this?", APPROVAL, [])]


def test_a_question_that_names_the_file_stays_about_its_email(desk, page):
    page.goto(f"{desk.url}/inbox")
    _open_email(page, INVOICE)
    page.click(ABOUT_FILE)
    page.keyboard.type("is it due?")
    page.click(".drawer-close")
    _ask(page)
    _answered(page)
    assert desk.asked == [('About "INV-10482.pdf": is it due?', INVOICE, [])]


def test_the_chats_own_questions_are_about_all_mail(desk, page):
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    page.click("#chat-toggle")
    for button in ("Approvals", "Needs a reply", "Summarize this email"):
        page.click(f".chat-suggest button:text-is('{button}')")
        page.wait_for_selector(".msg.user")
        _answered(page)
        page.click("[data-action='new-chat']")
        page.wait_for_selector(".chat-suggest")
    assert [email for _question, email, _files in desk.asked] == [None, None, "demo-newsletter"]


@pytest.mark.parametrize("where", ["classic", "workspace"])
def test_asking_about_a_file_keeps_the_words_already_typed(desk, page, where):
    typed = "Compare this with last month's invoice"
    if where == "classic":
        page.goto(f"{desk.url}/inbox/{INVOICE}")
        page.click("#chat-toggle")
        about = page.locator("[data-action='ask-file']:not([data-mode])").first
    else:
        page.goto(f"{desk.url}/app/mail/{INVOICE}/file/1?tab=text")
        page.click("#chat-btn")
        about = page.locator("button:has-text('Ask about this file')").first
        about.wait_for()
    page.fill(BOX, typed)
    for _ in range(2):  # pressed again: named once
        about.evaluate("(button) => button.click()")
        assert page.input_value(BOX) == f'About "INV-10482.pdf": {typed}'


# A file still being read ------------------------------------------------------------------------------------------


@pytest.fixture
def slow_file(monkeypatch, tmp_path):
    """A file whose reading ends once ``read`` is set."""
    read, add = threading.Event(), chats.add_file

    def slowly(*args, **kwargs):
        read.wait(30)
        return add(*args, **kwargs)

    monkeypatch.setattr(chats, "add_file", slowly)
    file = tmp_path / "invoice-a.txt"
    file.write_text("Invoice A total $197.00")
    yield SimpleNamespace(path=str(file), read=read)
    read.set()


def test_a_question_waits_for_a_file_still_being_read(desk, page, slow_file):
    page.goto(desk.url)
    page.click("#chat-toggle")
    page.set_input_files(".chat-file-input", slow_file.path)
    page.wait_for_selector(".chat-file.pending")
    _ask(page, "What is the total on this invoice?")
    page.wait_for_function("() => document.querySelector('.chat-hint').textContent.startsWith('Not sent yet')")
    assert page.inner_text(".chat-hint") == "Not sent yet: invoice-a.txt is still being read. Press Enter again once it is done."
    page.click(".chat-suggest button:text-is('Setup help')")
    assert page.input_value(BOX) == "What is the total on this invoice?\nHow do I set up CloseDesk?"
    page.fill(BOX, "What is the total on this invoice?")
    slow_file.read.set()
    page.wait_for_selector(".chat-file:not(.pending)")
    assert page.input_value(BOX) == "What is the total on this invoice?" and desk.asked == []
    _ask(page)
    _answered(page)
    assert desk.asked == [("What is the total on this invoice?", None, ["invoice-a.txt"])]


def test_one_of_the_chats_own_questions_asked_meanwhile_stays_about_all_mail(desk, page, slow_file):
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    page.click("#chat-toggle")
    page.set_input_files(".chat-file-input", slow_file.path)
    page.wait_for_selector(".chat-file.pending")
    page.click(".chat-suggest button:text-is('Approvals')")
    assert page.input_value(BOX) == "Anything waiting for my approval?"
    slow_file.read.set()
    page.wait_for_selector(".chat-file:not(.pending)")
    _ask(page)
    _answered(page)
    assert desk.asked == [("Anything waiting for my approval?", None, ["invoice-a.txt"])]


def test_a_file_shows_only_in_the_conversation_it_was_added_to(desk, page, slow_file):
    page.goto(desk.url)
    page.click("#chat-toggle")
    page.set_input_files(".chat-file-input", slow_file.path)
    page.wait_for_selector(".chat-file.pending")
    page.wait_for_function("() => localStorage.getItem('closedesk-chat-id')")
    page.click("[data-action='new-chat']")
    page.wait_for_function("() => !document.querySelector('.chat-file')")
    with page.expect_response(lambda reply: reply.url.endswith("/files")):
        slow_file.read.set()
    page.wait_for_timeout(300)
    assert not page.locator(".chat-file").count() and page.inner_text(".chat-hint") == ""
    _ask(page, "What is the total?")  # nothing to wait for here
    _answered(page)
    assert desk.asked == [("What is the total?", None, [])]
    page.click("[data-action='chat-history']")
    page.click(".chat-history-open:has-text('Files only')")
    page.wait_for_selector(".chat-file:has-text('invoice-a.txt')")


# While an answer is written ---------------------------------------------------------------------------------------


def test_reading_back_while_an_answer_is_written(desk, page):
    desk.go.clear()
    page.goto(desk.url)
    page.click("#chat-toggle")
    _ask(page, "What is due?")
    page.wait_for_selector("#chat .msg:has-text('Line 25')")
    end = "() => { const l = document.querySelector('.chat-log'); return l.scrollHeight - l.scrollTop - l.clientHeight; }"
    assert page.evaluate(end) < 80, "it follows the answer"
    page.evaluate("() => { document.querySelector('.chat-log').scrollTop = 40; }")
    page.wait_for_selector("#chat .msg:has-text('Line 40')")
    assert page.evaluate("() => document.querySelector('.chat-log').scrollTop") == 40
    page.evaluate("() => { const l = document.querySelector('.chat-log'); l.scrollTop = l.scrollHeight; }")
    page.wait_for_selector("#chat .msg:has-text('Line 55')")
    assert page.evaluate(end) < 80, "back at the end, it follows again"


@pytest.mark.parametrize("where", ["classic", "workspace"])
@pytest.mark.parametrize("gap", [0, 200])
def test_a_double_click_on_send_asks_once_and_doesnt_stop_it(desk, page, where, gap):
    desk.go.clear()
    page.goto(desk.url if where == "classic" else f"{desk.url}/app/all")
    page.click("#chat-toggle" if where == "classic" else "#chat-btn")
    page.fill(BOX, "What is due?")
    send = page.locator("#chat form button[type=submit]")
    box = send.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for count in (1, 2):
        page.mouse.down(click_count=count)
        page.mouse.up(click_count=count)
        page.wait_for_timeout(gap)
    page.wait_for_selector("#chat .msg:has-text('Line 8')")
    page.wait_for_timeout(600)
    send.click()  # a click of its own still stops it
    page.wait_for_selector("#chat :text-is('Stopped.')")
    assert len(desk.asked) == 1


# Beside an open email ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("size", ['{"large": true}', '{"width": 760, "height": 600}', "null"])
def test_the_chat_stays_whole_beside_an_open_email(desk, page, size):
    page.goto(desk.url)
    page.evaluate("(size) => localStorage.setItem('closedesk-chat-size', size)", size)
    page.goto(f"{desk.url}/inbox")
    page.click("#chat-toggle")
    page.locator("tr[data-email] .subj").first.evaluate("(link) => link.click()")
    page.wait_for_selector(".preview")
    for width in (700, 900, 990, 1050, 1100, 1280, 1366, 1920):
        page.set_viewport_size({"width": width, "height": 768})
        page.wait_for_timeout(400)
        chat, drawer = page.locator("#chat").bounding_box(), page.locator("#drawer").bounding_box()
        assert chat["x"] >= 0 and chat["x"] + chat["width"] <= width, (width, chat)
        assert chat["width"] >= 400, (width, chat)
        if width >= 1050:
            assert chat["x"] + chat["width"] <= drawer["x"], (width, "the email is in sight")
