"""Mail files dropped on the page and picked with the Add mail files button, in both views."""

from __future__ import annotations

import re

import pytest

pytest.importorskip("playwright")

from playwright.sync_api import expect  # noqa: E402

from controller_inbox import web  # noqa: E402
from controller_inbox.overnight import run_overnight  # noqa: E402
from liveserver import serving  # noqa: E402
from test_mail_drop import email, subjects  # noqa: E402

# What a browser hands the page for a drag: files, or (the new Outlook, Outlook on the web) only words.
DRAG = """([names, bodies, on, steps]) => {
  const transfer = new DataTransfer();
  names.forEach((name, n) => transfer.items.add(new File([bodies[n]], name)));
  if (!names.length) transfer.setData("text/plain", "Schedule 1");
  const at = document.querySelector(on);
  for (const step of steps) at.dispatchEvent(new DragEvent(step, { bubbles: true, cancelable: true, dataTransfer: transfer }));
}"""

VIEWS = {"workspace": "/app", "classic": "/"}


@pytest.fixture
def empty(settings, store):
    settings.ensure_data_dir()
    with serving(web.create_app(settings, store)) as base:
        yield base


def drag(page, *files: tuple[str, bytes], on: str = "body", steps=("dragover", "drop")):
    page.evaluate(DRAG, [[name for name, _data in files], [data.decode() for _name, data in files], on, list(steps)])


@pytest.mark.parametrize("view", VIEWS)
def test_mail_dropped_on_the_page_is_read(empty, page, store, view):
    page.goto(empty + VIEWS[view], wait_until="networkidle")
    drag(page, ("one.eml", email(1)), steps=["dragover"])
    cover = page.locator(".mail-drop-cover")
    expect(cover).to_be_visible()
    expect(cover).to_contain_text("Drop mail here")
    expect(cover).to_be_hidden()  # the drag went away without a word
    drag(page, ("one.eml", email(1)), ("two.eml", email(2)))
    # With no mail yet it is the first set-up that takes them (setup.js), and says so in its own step.
    expect(page.get_by_text("2 emails are in.")).to_be_visible()
    assert subjects(store) == ["Schedule 1", "Schedule 2"]


@pytest.mark.parametrize("view", VIEWS)
def test_mail_dropped_where_there_is_mail_already_is_read(empty, page, store, settings, view):
    # Mail of one's own: the sample goes as the first email comes, and a page opened in that moment shows the set-up.
    (settings.inbox_incoming / "nine.eml").write_bytes(email(9))
    run_overnight(store, settings)
    page.goto(empty + VIEWS[view], wait_until="networkidle")
    drag(page, ("one.eml", email(1)), ("two.eml", email(2)))
    expect(page.get_by_text(re.compile("Read 2 new files")).first).to_be_visible()
    assert subjects(store) == ["Schedule 1", "Schedule 2", "Schedule 9"]


@pytest.mark.parametrize("view", VIEWS)
def test_the_button_is_there_for_the_keys(empty, page, store, view):
    # Asked to listen just as the key is pressed, the browser sometimes wasn't listening yet when the chooser opened.
    page.on("filechooser", lambda _chooser: None)
    page.goto(empty + VIEWS[view], wait_until="networkidle")
    button = page.locator("#main, #reader, #list").get_by_role("button", name="Add mail files").first
    button.focus()
    with page.expect_file_chooser() as asked:
        page.keyboard.press("Enter")
    assert asked.value.is_multiple()
    asked.value.set_files([{"name": "one.eml", "mimeType": "message/rfc822", "buffer": email(1)}])
    expect(page.get_by_text("1 email is in.")).to_be_visible()
    assert subjects(store) == ["Schedule 1"]


@pytest.mark.parametrize("view", VIEWS)
def test_a_button_is_beside_process_new_mail_once_there_is_mail(site, page, view):
    page.goto(site + VIEWS[view], wait_until="networkidle")
    expect(page.get_by_role("button", name="Add mail files").first).to_be_visible()
    with page.expect_file_chooser():
        page.get_by_role("button", name="Add mail files").first.click()


@pytest.mark.parametrize("view", VIEWS)
def test_a_drag_that_brings_no_file_says_what_to_do(empty, page, store, view):
    page.goto(empty + VIEWS[view], wait_until="networkidle")
    drag(page)
    expect(page.locator(".su-said")).to_contain_text("choose Save as")
    assert subjects(store) == []


@pytest.mark.parametrize("view", VIEWS)
def test_so_it_does_where_there_is_mail_already(site, page, view):
    page.goto(site + VIEWS[view], wait_until="networkidle")
    drag(page)
    expect(page.locator(".toast:visible")).to_contain_text("choose Save as")


@pytest.mark.parametrize("view", VIEWS)
def test_a_file_that_is_refused_is_named_as_it_is_written(empty, page, view):
    page.goto(empty + VIEWS[view], wait_until="networkidle")
    drag(page, ("<img src=x onerror=boom()>.url", b"x"), ("<b>one<b>.eml", email(1)))
    expect(page.locator(".su-said", has_text="only a link")).to_be_visible()
    expect(page.get_by_text("1 email is in.")).to_be_visible()
    assert page.locator(".su-said img, .su-said b").count() == 0


@pytest.mark.parametrize("view", VIEWS)
def test_so_it_is_where_there_is_mail_already(site, page, view):
    page.goto(site + VIEWS[view], wait_until="networkidle")
    drag(page, ("<img src=x onerror=boom()>.url", b"x"), ("<b>one<b>.eml", email(1)))
    said = page.locator(".toast:visible", has_text="only a link")
    expect(said).to_contain_text("1 file added.")
    assert page.locator(".toast img, .toast b").count() == 0


def test_the_classic_chat_keeps_its_own_drop(site, page, store):
    page.goto(site + "/", wait_until="networkidle")
    page.click("#chat-toggle")
    before = len(store.list_emails(limit=500))
    drag(page, ("one.eml", email(1)), on="#chat", steps=["dragenter", "dragover"])
    expect(page.locator(".chat-drop")).to_be_visible()
    expect(page.locator(".mail-drop-cover:visible")).to_have_count(0)
    with page.expect_response(re.compile("/chats/.+/files")):
        drag(page, ("one.eml", email(1)), on="#chat", steps=["drop"])
    assert len(store.list_emails(limit=500)) == before


@pytest.mark.parametrize("view", VIEWS)
def test_words_dragged_into_a_box_stay_the_boxs(site, page, view):
    page.goto(site + VIEWS[view], wait_until="networkidle")
    page.evaluate("""() => { const box = document.createElement('textarea'); box.id = 'box'; document.body.append(box);
      window.addEventListener('drop', event => window.taken = event.defaultPrevented); }""")
    drag(page, on="#box")
    assert page.evaluate("window.taken") is False
    expect(page.locator(".toast:visible")).to_have_count(0)
