"""Ask CloseDesk when the user looks elsewhere while an answer is written, in a real browser, in the workspace and in the
classic chat: another conversation, a new one, the next question, a second window. A question typed is never lost, and
an answer is only stopped by the Stop button (or by a new conversation). The answers are scripted (``answer_stream``
replaced). Skipped without Playwright's Chromium."""

from __future__ import annotations

import re
import threading

import pytest

pytest.importorskip("playwright")

from controller_inbox import chats, local_llm, web  # noqa: E402
from liveserver import serving  # noqa: E402

both = pytest.mark.parametrize("where", ["workspace", "classic"])
READING = {"type": "progress", "state": "reading", "text": "Reading 2 emails"}


def _says(text: str) -> dict:
    return {"type": "delta", "text": text}


@pytest.fixture
def scripted(monkeypatch):
    """``scripted(events, events, …)``: each question gets the next list of events; an Event in it is waited for.
    Returns the questions asked, in order."""

    def script(*answers):
        asked: list[str] = []
        queue = list(answers)

        def fake(_store, _settings, question, **_kw):
            asked.append(question)
            for event in queue.pop(0):
                if not isinstance(event, threading.Event):
                    yield event
                    continue
                while not event.wait(0.05):
                    if local_llm.hung_up():  # stopped, or the page has gone: the model's answer breaks off
                        return
            yield {"type": "done"}

        monkeypatch.setattr(web, "answer_stream", fake)
        return asked

    return script


def _open(page, base: str, where: str) -> None:
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"{base}/chat/window" if where == "classic" else f"{base}/app/all")
    if where == "workspace" and page.locator("#chat").is_hidden():
        page.click("#chat-btn")
    page.wait_for_selector("#chat .chat-log > *")


def _ask(page, question: str) -> None:
    page.fill("#chat textarea", question)
    page.press("#chat textarea", "Enter")


def _said(page, text: str) -> None:
    page.wait_for_selector(f"#chat .msg:has-text('{text}')")


def _history(page, title: str) -> None:
    page.click("#chat [aria-label='Past conversations']")
    page.locator("#chat .chat-history-open", has_text=title).click()


def _submit(page):
    return page.locator("#chat .chat-form button[type=submit]")


def _stopping(page) -> bool:
    """The Send button is Stop: an answer is being written."""
    button = _submit(page)
    return "Stop" in (button.get_attribute("aria-label") or button.inner_text())


def _until(page, condition, seconds: float = 8) -> bool:
    for _ in range(int(seconds * 20)):
        if condition():
            return True
        page.wait_for_timeout(50)
    return condition()


@both
def test_a_new_conversation_can_be_used_at_once_while_the_model_still_reads(settings, store, page, scripted, where):
    """In the classic chat, New conversation left the old question running: Send stayed grey and Enter did nothing
    until the model sent its next word, which can be minutes."""
    asked = scripted([READING, threading.Event()], [_says("Two need a reply.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "What is due?")
        page.wait_for_selector("#chat .msg:has-text('Reading 2 emails')")
        page.click("#chat [aria-label='New conversation']")
        _ask(page, "What needs a reply?")
        _said(page, "Two need a reply.")
        assert asked == ["What is due?", "What needs a reply?"]
        assert page.locator("#chat .msg", has_text="What is due?").count() == 0, "the new conversation starts empty"


@both
def test_opening_the_conversation_being_answered_again_keeps_its_answer(settings, store, page, scripted, where):
    """Clicked in Past conversations, the conversation on screen lost the answer being written: the workspace showed the
    question alone, for good, and the classic chat cancelled the answer."""
    more, rest = threading.Event(), threading.Event()
    scripted([_says("Two invoices")], [_says("The first words"), more, _says(" and more"), rest, _says(" to the end.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "Older question")
        _said(page, "Two invoices")
        page.click("#chat [aria-label='New conversation']")
        _ask(page, "What is due?")
        _said(page, "The first words")
        _history(page, "What is due?")
        _said(page, "The first words")
        more.set()
        _said(page, "The first words and more")
        # Another conversation is looked at meanwhile: the answer goes on behind it, and nothing of it shows there.
        _history(page, "Older question")
        _said(page, "Two invoices")
        assert page.locator("#chat .msg", has_text="The first words").count() == 0
        _history(page, "What is due?")
        _said(page, "The first words and more")
        _history(page, "Older question")
        _said(page, "Two invoices")
        rest.set()
        assert _until(page, lambda: not _stopping(page))
        assert page.locator("#chat .msg", has_text="to the end").count() == 0
        _history(page, "What is due?")
        _said(page, "The first words and more to the end.")
        assert page.locator("#chat .msg", has_text="Stopped").count() == 0
    saved = {chat["title"]: chats.shown_turns(store, chat["id"]) for chat in store.list_chats()}
    assert [turn["text"] for turn in saved["What is due?"]] == ["What is due?", "The first words and more to the end."]


@both
def test_deleting_another_conversation_leaves_the_answer_being_written_alone(settings, store, page, scripted, where):
    """In the workspace, deleting the conversation on screen stopped the answer being written in another, unsaid."""
    rest = threading.Event()
    scripted([_says("Two invoices")], [_says("The first words"), rest, _says(" to the end.")])
    page.on("dialog", lambda dialog: dialog.accept())
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "Older question")
        _said(page, "Two invoices")
        page.click("#chat [aria-label='New conversation']")
        _ask(page, "What is due?")
        _said(page, "The first words")
        _history(page, "Older question")
        _said(page, "Two invoices")
        page.click("#chat [aria-label='Past conversations']")
        page.locator("#chat .chat-history-item", has_text="Older question").locator("[aria-label='Delete conversation: Older question']").click()
        assert _until(page, lambda: page.locator("#chat .msg", has_text="Two invoices").count() == 0)
        if page.locator("#chat .chat-history-open").first.is_hidden():
            page.click("#chat [aria-label='Past conversations']")
        page.locator("#chat .chat-history-open", has_text="What is due?").click()
        _said(page, "The first words")
        assert _stopping(page)
        rest.set()
        _said(page, "The first words to the end.")


@both
def test_enter_on_the_next_question_keeps_the_answer_and_the_question(settings, store, page, scripted, where):
    """Enter on a follow-up stopped the answer being written in the workspace, and didn't send the follow-up either; the
    classic chat did nothing and didn't say why."""
    rest = threading.Event()
    asked = scripted([_says("The first words"), rest, _says(" to the end.")], [_says("Only one.")], [_says("On it"), threading.Event()])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "What is due?")
        _said(page, "The first words")
        _ask(page, "And next week?")
        page.wait_for_selector("#chat .chat-hint:has-text('Not sent yet: the answer above is still being written.')")
        assert page.input_value("#chat textarea") == "And next week?" and _stopping(page)
        rest.set()
        _said(page, "The first words to the end.")
        assert _until(page, lambda: "Not sent yet" not in page.inner_text("#chat .chat-hint")), "the line goes when it no longer holds"
        assert page.input_value("#chat textarea") == "And next week?" and asked == ["What is due?"]
        page.press("#chat textarea", "Enter")
        _said(page, "Only one.")
        assert page.input_value("#chat textarea") == ""
        # The Stop button does stop one.
        _ask(page, "Anything else?")
        _said(page, "On it")
        assert _until(page, lambda: _stopping(page))
        _submit(page).click()
        page.wait_for_selector("#chat .msg:has-text('Stopped.')")
        assert _until(page, lambda: not _stopping(page))
    assert asked == ["What is due?", "And next week?", "Anything else?"]


def test_a_question_from_quick_find_waits_in_the_box_while_an_answer_is_written(settings, store, page, scripted):
    """Asked from Quick find while the chat wrote another answer, the question went nowhere."""
    scripted([_says("The first words"), threading.Event()])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, "workspace")
        _ask(page, "What is due?")
        _said(page, "The first words")
        page.keyboard.press("Control+k")
        page.keyboard.type("who wrote about the freight bill")
        page.get_by_text(re.compile("^Ask", re.I)).last.click()
        assert _until(page, lambda: page.input_value("#chat textarea") == "who wrote about the freight bill")
        assert "Not sent yet" in page.inner_text("#chat .chat-hint")


@both
def test_a_second_window_shows_the_answer_written_in_the_first(settings, store, page, scripted, where):
    """The second window followed to the new conversation and showed the question alone: the answer never came, nor any
    question asked in it later."""
    first, second = threading.Event(), threading.Event()
    scripted([_says("Working"), first, _says(" and done.")], [_says("Still"), second, _says(" two.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        other = page.context.new_page()
        _open(other, base, where)
        _ask(page, "What is due?")
        _said(page, "Working")
        _said(other, "What is due?")
        _said(other, "Still being answered. The answer shows here once it is written…")
        first.set()
        _said(other, "Working and done.")
        assert other.locator("#chat .msg", has_text="Still being answered").count() == 0
        _ask(page, "And now?")
        _said(other, "And now?")
        second.set()
        _said(other, "Still two.")
        assert other.locator("#chat .msg", has_text="Working and done.").count() == 1


@both
def test_a_page_opened_again_while_its_answer_is_finished_elsewhere_shows_it(settings, store, page, scripted, where):
    """The window that asked was closed: no word comes from it, so the other one looks for the answer itself, which is
    written to its end all the same."""
    rest = threading.Event()
    scripted([_says("The first words"), rest, _says(" to the end.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        other = page.context.new_page()
        _open(other, base, where)
        _ask(other, "What is due?")
        _said(page, "Still being answered")
        other.close()
        rest.set()
        _said(page, "The first words to the end.")
        assert page.locator("#chat .msg", has_text="Stopped").count() == 0


def test_what_was_asked_in_the_classic_pop_out_shows_in_the_docked_chat(settings, store, page, scripted):
    scripted([_says("Two invoices.")], [_says("Only one.")])
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(base)
        page.click("#chat-toggle")
        _ask(page, "What is due?")
        _said(page, "Two invoices.")
        with page.expect_popup() as opened:
            page.click("[data-action='popout-chat']")
        window = opened.value
        _said(window, "Two invoices.")
        _ask(window, "And next week?")
        _said(window, "Only one.")
        window.close()
        page.click("#chat-toggle")
        _said(page, "Only one.")


@both
def test_past_conversations_say_when_closedesk_has_stopped(settings, store, page, scripted, where):
    """With CloseDesk closed they looked empty, as if there were none; and the conversation clicked was forgotten."""
    scripted([_says("Two invoices.")])
    app = web.create_app(settings, store)
    with serving(app) as base:
        _open(page, base, where)
        _ask(page, "What is due?")
        _said(page, "Two invoices.")
        assert _until(page, lambda: not _stopping(page))
        kept = page.evaluate("() => localStorage.getItem('closedesk-chat-id')")
        page.route("**/chats**", lambda route: route.abort())
        page.click("#chat [aria-label='Past conversations']")
        page.wait_for_selector("#chat .chat-history-list li:has-text(\"CloseDesk isn't answering.\")")
        assert "will show up here" not in page.inner_text("#chat .chat-history-list")
        page.unroute("**/chats**")
        page.click("#chat [aria-label='Past conversations']")
        page.click("#chat [aria-label='Past conversations']")
        page.wait_for_selector("#chat .chat-history-open")
        page.route("**/chats/**", lambda route: route.abort())
        page.click("#chat .chat-history-open")
        _shown = page.locator("#chat .chat-log", has_text="CloseDesk isn't answering.")
        _shown.wait_for()
        assert page.evaluate("() => localStorage.getItem('closedesk-chat-id')") == kept


def test_the_workspace_names_the_files_of_a_conversation(settings, store, page, scripted):
    """Files added in the classic chat were read for every answer in the workspace too, which never named them."""
    scripted([_says("Two invoices.")])
    chat_id = chats.new_id()
    store.create_chat(chat_id)
    chats.add_file(store, settings, chat_id, "memo.txt", "text/plain", b"Freight is due on Friday.")
    chats.add_file(store, settings, chat_id, "notes.txt", "text/plain", b"Call Maya.")
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, "workspace")
        page.click("#chat [aria-label='Past conversations']")
        page.locator("#chat .chat-history-open", has_text="0 questions · 2 files").click()
        page.wait_for_selector("#chat .chat-files a:has-text('memo.txt')")
        assert page.locator("#chat .chat-files li").all_inner_texts() == ["memo.txt", "notes.txt"]
        page.click("#chat [aria-label='Remove memo.txt']")
        assert _until(page, lambda: page.locator("#chat .chat-files li:not(.removed)").all_inner_texts() == ["notes.txt"])
        assert page.locator("#chat .chat-files li.removed").inner_text().startswith("Removed memo.txt")
        assert [row["filename"] for row in store.chat_files(chat_id)] == ["notes.txt"]
        page.click("#chat [aria-label='New conversation']")
        assert page.locator("#chat .chat-files").is_hidden()


def test_the_steps_close_once_the_answer_is_there_and_stay_as_the_user_left_them(settings, store, page, scripted):
    """The list stayed open above the finished answer, and closed by hand it opened again with the next word."""
    step = {"type": "step", "text": "Searching your mail"}
    more, rest = threading.Event(), threading.Event()
    scripted([step, _says("Two"), more, _says(" invoices"), rest, _says(".")], [step, _says("One"), _says(" bill.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, "workspace")
        _ask(page, "What is due?")
        _said(page, "Two")
        box = page.locator("#chat .msg.bot").last.locator(".msg-steps")
        assert box.get_attribute("open") is not None
        box.locator("summary").click()
        more.set()
        _said(page, "Two invoices")
        assert box.get_attribute("open") is None, "closed by hand, it stays closed"
        box.locator("summary").click()
        rest.set()
        _said(page, "Two invoices.")
        assert _until(page, lambda: not _stopping(page))
        assert box.get_attribute("open") is not None, "opened by hand, it stays open"
        _ask(page, "And next week?")
        _said(page, "One bill.")
        assert _until(page, lambda: not _stopping(page))
        assert page.locator("#chat .msg.bot").last.locator(".msg-steps").get_attribute("open") is None


@both
def test_how_a_short_question_was_read_stands_above_the_finished_answer(settings, store, page, scripted, where):
    scripted([{"type": "step", "text": "Read as: which bills are due Friday?"}, {"type": "step", "text": "Searched your mail"}, _says("One bill is due.")])
    with serving(web.create_app(settings, store)) as base:
        _open(page, base, where)
        _ask(page, "and Friday?")
        _said(page, "One bill is due.")
        page.wait_for_selector("#chat .msg-steps:not([open])")
        said = page.locator("#chat .msg-steps > summary").last
        assert said.is_visible() and said.inner_text().strip().endswith("Read as: which bills are due Friday? · 2 steps")
