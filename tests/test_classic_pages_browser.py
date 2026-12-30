"""The classic pages in a real browser: they aren't loaded again under what is being typed, fit their window whatever
is in a mail, say what a button did in sight and once, and come back to the same place in a long list."""

from __future__ import annotations

import io
import sqlite3
import unicodedata
import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from PIL import Image

from controller_inbox import documents, fraud, services, web
from controller_inbox import store as store_module
from controller_inbox.digest import build_digest
from controller_inbox.folder_mail import write_extracted
from controller_inbox.models import AttachmentRecord, DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from liveserver import chromium_path, serving
from test_classic_pages import FINDS, LINES

AFTER_POLL = 2500  # ms: the pages ask every 1.2 s whether the run is over


@pytest.fixture
def desk(settings, loaded):
    app = web.create_app(settings, loaded)
    with serving(app) as base:
        yield SimpleNamespace(url=base, job=app.state.job, store=loaded, settings=settings)


@contextmanager
def running(job, result=None):
    """Something is being processed until ``over()`` is called."""
    end = threading.Event()

    def work(progress):
        progress("reading", 1, 4, "An email")
        end.wait(60)
        return result or {"ingested": 2}

    def over():
        end.set()

    assert job.start(work)
    try:
        yield over
    finally:
        end.set()


def the_run_ends(page, over):
    with page.expect_response(lambda r: r.url.endswith("/process/status") and '"running"' not in r.text()):
        over()
    page.wait_for_timeout(300)


# The page isn't loaded again under what is being typed --------------------------------------------------------


def test_today_shows_the_new_mail_by_itself_when_nobody_is_using_it(desk, page):
    page.goto(f"{desk.url}/settings")
    with running(desk.job) as over:
        page.goto(f"{desk.url}/?notice=processing")
        assert page.locator(".job.running").is_visible() and page.locator(".notice").count() == 0  # said once, by the bar
        over()
        page.wait_for_selector(".job.done")
    assert "Read 2 new files" in page.inner_text(".job.done") and page.locator(".notice").count() == 0
    page.go_back()
    page.wait_for_url("**/settings")  # not Today again, saying that processing started


@pytest.mark.parametrize("using", ["preview", "question", "answer"])
def test_today_isnt_loaded_again_under_what_is_being_typed(desk, page, using):
    with running(desk.job) as over:
        page.goto(desk.url)
        if using == "preview":
            page.click(".focus-item:not(.fraud) .focus-top a")
            page.click(".preview summary:has-text('Wrong category?')")
            field = page.locator(".preview textarea[name=reason]")
        else:
            page.click("#chat-toggle")
            field = page.locator("#chat textarea")
        field.fill("Friday files from this vendor are")
        if using == "question":
            page.click("#chat [data-action='close-chat']")  # put aside, not sent
        the_run_ends(page, over)
        page.wait_for_selector(".job.done a")
        assert page.inner_text(".job.done").split() == "Processed. Show the new mail".split()
        assert not page.locator(".job .job-stop, .job progress").count()
        page.wait_for_timeout(AFTER_POLL)
        assert field.input_value() == "Friday files from this vendor are"
        assert page.locator("#drawer").is_visible() == (using == "preview")
    if using == "preview":
        page.keyboard.press("Escape")  # out of the field: the preview stays
        assert page.locator("#drawer").is_visible() and field.input_value() == "Friday files from this vendor are"
    page.keyboard.press("Escape")
    assert not page.locator("#drawer").is_visible()
    page.click(".job.done a")
    page.wait_for_selector(".job.done:has-text('Read 2 new files')")


def test_setup_isnt_loaded_again_under_a_choice_not_saved_yet(desk, page, monkeypatch):
    monkeypatch.setattr(web.semantic, "embedding_model", lambda settings: "nomic-embed-text")
    with running(desk.job, {"kind": "index", "indexed": 3}) as over:
        page.goto(f"{desk.url}/settings#search")
        page.select_option("[data-tz-select]", "America/Los_Angeles")
        the_run_ends(page, over)
        page.wait_for_selector(".search-job a")
        page.wait_for_timeout(AFTER_POLL)
        assert page.input_value("[data-tz-select]") == "America/Los_Angeles"
        page.click(".search-job a")
        page.wait_for_selector("#search .search-action")
    with running(desk.job, {"kind": "index", "indexed": 3}) as over:
        page.goto(f"{desk.url}/settings")
        page.wait_for_selector(".search-job")
        over()
        page.wait_for_selector("#search .search-action")  # nothing in use: by itself


# Every page fits its window -----------------------------------------------------------------------------------

LINK = "https://nam02.safelinks.protection.outlook.com/?url=" + "https%3A%2F%2Fportal.harbor.example%2Finvoices%2F" * 9
FILE = "Harbor_Packaging_2026-09_statement_of_account_and_open_invoices_FINAL_signed_by_controller_v12.pdf"
ADDRESS = "accounts.receivable.department.north.america.shared.mailbox@harbor-packaging-international.example"

TOO_WIDE = """() => {
  const main = document.querySelector('.main, body > main');
  const over = [];
  if (document.documentElement.scrollWidth > innerWidth) over.push('page ' + document.documentElement.scrollWidth);
  if (main.scrollWidth > main.clientWidth) over.push('main ' + main.scrollWidth + ' of ' + main.clientWidth);
  const drawer = document.querySelector('.drawer-body');
  if (drawer && drawer.scrollWidth > drawer.clientWidth) over.push('preview ' + drawer.scrollWidth);
  for (const button of document.querySelectorAll('.preview-done button, .actions button, .fraud-panel button')) {
    const box = button.getBoundingClientRect();
    if (box.width && button.checkVisibility() && box.right > innerWidth) over.push(button.textContent.trim() + ' ends at ' + Math.round(box.right));
  }
  return over;
}"""


def _long_mail(store, id="long-words"):
    email = replace(store.get_email("demo-inv-10482"))
    email.id = id
    email.sender_email = ADDRESS
    email.sender_name = ""
    email.subject = "Statement " + FILE
    email.body_text = f"Please see {LINK} and reply."
    email.summary = f"See {LINK}"
    text = f"Statement of account\n{LINK}\nTotal $1,980.00"
    email.attachments = [
        AttachmentRecord(
            id=f"{id}-1", email_id=email.id, filename=FILE, content_type="application/pdf", size_bytes=900, sha256="x",
            extracted_text=text, document_type=email.category, document_confidence=0.9,
        )
    ]
    email.actions = [replace(action, id=f"{id}-task-{i}", email_id=email.id, title=f"Open {LINK}", detail=LINK) for i, action in enumerate(email.actions[:1])]
    store.upsert_email(email)
    day = datetime(2026, 9, 22, 12, tzinfo=timezone.utc)
    build_digest(store, as_of=day.date(), generated_at=day)


@pytest.mark.parametrize(
    "path",
    ["/inbox/long-words", "/inbox/long-words/files/1", "/", "/folder/important", "/actions?status=all", "/later", "/digest", "/digest/2026-09-22.html",
     "/coding?status=all", "/fraud", "/settings", "/no-such-page", "preview"],
)
def test_no_page_is_wider_than_its_window(desk, page, path):
    _long_mail(desk.store)
    page.goto(desk.url + ("/folder/important" if path == "preview" else path))
    if path == "preview":
        page.click("a[href='/inbox/long-words']")
        page.wait_for_selector(".preview")
        page.click(".preview summary:has-text('Wrong category?')")
    wide = {}
    for width in (360, 390, 768, 981, 985, 1000, 1024, 1280, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        if over := page.evaluate(TOO_WIDE):
            wide[width] = over
    assert not wide


@pytest.mark.parametrize("width", [360, 390, 1280])
def test_the_later_menu_opens_inside_the_window(desk, page, width):
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{desk.url}/inbox/demo-inv-10482")
    page.click(".preview-done details.later summary")
    menu = page.locator(".later-pop").bounding_box()
    assert menu["x"] >= 0 and menu["x"] + menu["width"] <= width
    assert not page.evaluate(TOO_WIDE)


LISTS = ["/folder/important", "/inbox", "/actions?status=all", "/later", "/attachments", "/coding?status=all", "/bills", "/fraud", "/digests"]
SPLIT_WORDS = """() => [...document.querySelectorAll('table.mail .from')].filter((el) => {
  const natural = document.createElement('span');
  natural.style.cssText = 'position: absolute; width: min-content; overflow-wrap: normal; font: ' + getComputedStyle(el).font;
  natural.textContent = el.textContent;
  document.body.append(natural);
  const wide = !el.textContent.includes('@') && natural.offsetWidth > el.clientWidth;
  natural.remove();
  return wide;
}).map((el) => el.textContent)"""
LIST_WIDTHS = """() => [...document.querySelectorAll('.table-wrap')].map((box) => box.scrollWidth - box.clientWidth)"""


def test_one_long_link_or_name_makes_no_list_wider(desk, page):
    """A list scrolls sideways in its own box, so one mail's long link took every row's Done out of sight with it."""
    def widths():
        found = {}
        for path in LISTS:
            page.goto(desk.url + path)
            for width in (360, 768, 981, 1024, 1280, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                found[path, width] = max(page.evaluate(LIST_WIDTHS), default=0)
        return found

    def put_away(email_id):
        with desk.store.connect() as conn:
            conn.execute("UPDATE emails SET later_until = '2027-01-04' WHERE id = ?", (email_id,))

    put_away("demo-inv-10482-dup")
    before = widths()
    _long_mail(desk.store)
    _long_mail(desk.store, "long-later")
    put_away("long-later")
    with desk.store.connect() as conn:
        conn.execute(
            "INSERT INTO fraud_checks(email_id, score, level, signals, checked_at)"
            " VALUES ('long-words', 30, 'caution', '[{\"label\": \"A link to check\", \"points\": 30}]', '2026-09-22')"
        )
    after = widths()
    assert {where: (before[where], over) for where, over in after.items() if over > before[where] + 40} == {}
    assert {where: over for where, over in after.items() if where[1] >= 1280 and over} == {}
    page.set_viewport_size({"width": 1280, "height": 900})
    page.goto(f"{desk.url}/folder/important")
    done = page.locator("#mail-long-words button").first.bounding_box()
    assert done["x"] + done["width"] <= 1280, "Done is in sight"
    # Words are still whole beside it: a sender's name isn't squeezed to a few letters a line.
    for width in (981, 1280):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate(SPLIT_WORDS) == []


@pytest.mark.parametrize("width", [1000, 1100, 1240, 1280, 1366])
def test_a_folders_amounts_are_in_sight_in_a_small_window(desk, page, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{desk.url}/folder/important")
    amount = page.locator("table.mail td.num", has_text="$48,500.00").bounding_box()
    box = page.locator(".table-wrap").bounding_box()
    assert amount["x"] + amount["width"] <= box["x"] + box["width"]
    # The category is said once: in its column, or under the subject where there is no room for one.
    assert page.locator("tr[data-email='demo-inv-10482'] :is(.col-kind, .kind-under)").filter(visible=True).count() == 1


def test_the_email_panel_and_the_chat_are_whole_beside_a_scroll_bar(desk, page):
    """As wide as the window with its scroll bar (which a test's browser hides), they went past its left edge by as much."""
    shown = page.context.browser.browser_type.launch(executable_path=chromium_path(), ignore_default_args=["--hide-scrollbars"])
    try:
        page = shown.new_page(viewport={"width": 390, "height": 800})
        page.goto(f"{desk.url}/folder/important")
        assert page.evaluate("innerWidth - document.documentElement.clientWidth") > 0, "a scroll bar with a width"
        page.locator("table.mail a.subj").nth(1).click()
        page.wait_for_selector(".drawer .preview")
        page.wait_for_timeout(400)  # it slides in
        assert page.locator(".drawer").bounding_box()["x"] >= 0
        page.locator(".drawer [data-action=ask]").first.click()
        page.locator("#chat").wait_for()
        page.wait_for_timeout(400)
        assert page.locator("#chat").bounding_box()["x"] >= 0
    finally:
        shown.close()


# What a button did is said in sight, and once -------------------------------------------------------------------

IN_SIGHT = """el => { const box = el.getBoundingClientRect(); return box.top >= 0 && box.bottom <= innerHeight && box.width > 0; }"""


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize(
    "path",
    [
        "/settings?notice=vision-saved#vision",
        "/settings?notice=context#context",
        "/settings?notice=indexing#search",
        "/settings?notice=model-wait#model-wait",  # no such section while no model runs: at the top of the page, as it is
        "/inbox/demo-bec-wire?notice=fraud-freemail#fraud",
        "/inbox/demo-newsletter?notice=fraud-safe#fraud",
        "/inbox/demo-inv-10482?notice=coding-confirmed#coding",
        "/inbox/demo-inv-10482?notice=indexed#files",
        "/inbox/demo-newsletter?notice=correct-why#correct",
    ],
)
def test_what_a_button_did_is_said_where_the_page_goes_back_to(desk, page, path, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(desk.url + path)
    key = path.split("notice=")[1].split("#")[0]
    said = page.locator(".notice", has_text=web.NOTICES[key][:40])
    said.wait_for()
    for _ in range(30):  # the page goes to its section once its letters are in; a busy machine takes longer over it
        if said.evaluate(IN_SIGHT):
            break
        page.wait_for_timeout(100)
    page.wait_for_timeout(200)
    assert said.count() == 1 and said.evaluate(IN_SIGHT)


def test_a_notice_that_takes_many_lines_is_in_sight_whole(desk, page):
    page.set_viewport_size({"width": 390, "height": 800})
    page.add_init_script("document.addEventListener('DOMContentLoaded', () => { const s = document.createElement('style'); s.textContent = '.notice { font-size: 24px }'; document.head.append(s); })")
    page.goto(f"{desk.url}/inbox/demo-bec-wire?notice=fraud-freemail#fraud")
    said = page.locator(".notice", has_text="That is a free email service")
    said.wait_for()
    page.wait_for_timeout(300)
    assert said.bounding_box()["height"] > 120 and said.evaluate(IN_SIGHT)


def test_a_notice_is_said_once(desk, page):
    page.goto(f"{desk.url}/?notice=corrected")
    assert "Category corrected" in page.inner_text(".notice")
    assert page.url == f"{desk.url}/"
    page.click(".focus-item:not(.fraud) .focus-top a")
    page.click(".preview-done button:has-text('Mark done')")
    page.wait_for_function("() => !document.querySelector('#drawer:not([hidden])')")
    page.wait_for_url(f"{desk.url}/")
    assert page.locator(".notice").count() == 0
    page.goto(f"{desk.url}/inbox?q=invoice&notice=mail-gone")
    assert page.url == f"{desk.url}/inbox?q=invoice"
    page.goto(f"{desk.url}/actions")
    page.go_back()
    page.wait_for_url("**/inbox?q=invoice")
    assert page.locator(".notice").count() == 0


# Done in a long list ----------------------------------------------------------------------------------------------


def _long_folder(store, count=260):
    base = replace(store.get_email("demo-newsletter"), folder="important", attachments=[], actions=[])
    for i in range(count):
        store.upsert_email(replace(base, id=f"row-{i:03}", subject=f"Row {i:03}", importance_score=99 - i // 3))


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("path, row, button", [("/folder/important?limit=400", "#mail-row-230", "Done"), ("/actions?status=all", ".mail tbody tr:nth-child(20)", "Done")])
def test_done_far_down_a_list_comes_back_to_the_same_place(desk, page, path, row, button, width):
    _long_folder(desk.store)
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(desk.url + path)
    page.locator(row).scroll_into_view_if_needed()
    place = "() => [document.querySelector('.main').scrollTop, window.scrollY]"
    before = page.evaluate(place)
    assert sum(before) > 300
    with page.expect_navigation():
        page.locator(f"{row} button:has-text('{button}')").click()
    assert page.url == desk.url + path
    page.wait_for_load_state()
    after = page.evaluate(place)
    assert abs(sum(after) - sum(before)) < 200, (before, after)
    # The next page is at its top as ever.
    page.goto(f"{desk.url}/inbox")
    assert page.evaluate(place) == [0, 0]


def test_done_far_down_a_list_comes_back_beside_the_row_without_scripts(browser, desk):
    _long_folder(desk.store)
    context = browser.new_context(java_script_enabled=False, viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.goto(f"{desk.url}/folder/important?limit=400")
    page.locator("#mail-row-230 button").click()
    page.wait_for_url("**/folder/important?limit=400&closed=0#mail-row-231")
    assert not page.locator("#mail-row-230").count()
    box = page.locator("#mail-row-231").bounding_box()
    assert 0 <= box["y"] < 700
    context.close()


def test_without_scripts_done_says_what_it_did_and_no_button_does_nothing(browser, desk):
    """Done on Today only loaded the page again, and Draft a reply, Ask and Open in Outlook did nothing at all."""
    context = browser.new_context(java_script_enabled=False, viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.goto(desk.url)
    page.locator("#focus-rest > summary").click()
    page.locator("li[data-email=demo-inv-10482] form[action*='/complete'] button").click()
    page.wait_for_url("**/?last=*")
    assert page.locator("noscript .notice").all_inner_texts() == ["Task done. The bill stays in Bills to pay until you mark it done there. It is under Tasks, Done, if you want it back."]
    page.goto(f"{desk.url}/inbox/demo-missing-att")
    assert "off Bills to pay" in page.locator(".preview-done").first.inner_text()
    shown = [button.inner_text() for button in page.locator("button[type=button]").all() if button.is_visible()]
    assert shown == [] and page.get_by_text("Download").first.is_visible()
    page.get_by_role("button", name="Mark done").first.click()
    page.wait_for_url("**bills=1*")
    assert "Its bill is off Bills to pay too." in page.locator("noscript .notice").inner_text()
    context.close()


# The preview --------------------------------------------------------------------------------------------------------


def test_the_keyboard_stays_in_the_preview_until_it_is_closed(desk, page):
    page.goto(desk.url)
    opener = page.locator(".focus-item:not(.fraud) .focus-top a").first
    opener.focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".preview")
    where = "() => { const el = document.activeElement; return el === document.body ? 'none' : el.closest('#drawer') ? 'preview' : el.closest('#chat') ? 'chat' : 'behind'; }"
    assert page.evaluate(where) == "preview"
    for key in ["Tab"] * 60 + ["Shift+Tab"] * 70:
        page.keyboard.press(key)
        assert page.evaluate(where) != "behind", key
    page.focus(".drawer-close")
    page.keyboard.press("/")
    assert page.evaluate(where) == "preview" and page.input_value(".top-search input") == ""
    # The chat beside it can be used.
    page.click("#chat-toggle")
    page.fill("#chat textarea", "What is due?")
    assert page.evaluate(where) == "chat"
    page.click("#chat [data-action='close-chat']")
    page.keyboard.press("Escape")
    assert not page.locator("#drawer").is_visible()
    assert opener.evaluate("el => el === document.activeElement"), "back on what opened it"
    page.keyboard.press("/")
    assert page.locator(".top-search input").evaluate("el => el === document.activeElement")


def test_save_and_confirm_with_no_code_ticked_says_so_beside_it(desk, page, settings):
    from controller_inbox import cost_codes
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["Description", "Cost Code"])
    book.active.append(["Quarry stone", "1100.6110.100"])
    book.save(cost_codes.ensure_workbook(settings))
    page.goto(f"{desk.url}/inbox/demo-inv-10482")
    page.click("#coding summary")
    page.click("#coding button:has-text('Save and confirm')")
    assert "Tick at least one code first." in page.inner_text("#coding [data-code-pick]")
    assert page.url.endswith("/inbox/demo-inv-10482")
    page.check("#coding input[name=codes]")
    assert not page.locator("#coding [data-code-pick]").is_visible()
    page.click("#coding button:has-text('Save and confirm')")
    page.wait_for_selector("#coding .notice:has-text('Cost code changed and confirmed')")


def test_a_reply_typed_in_the_preview_is_kept_and_is_what_the_mail_app_gets(desk, page, monkeypatch):
    """Reading another email, loading the page again or asking for a draft again loses nothing typed; the mail link
    carries the words in the box, not the first draft's."""
    from urllib.parse import unquote

    drafts = iter(["First draft.", "Second draft."])
    monkeypatch.setattr(web, "draft_reply", lambda *_a, **_k: {
        "mode": "model", "text": next(drafts), "note": "", "mailto": "mailto:dana%40x.com?subject=RE%3A%20Hi&body=from%20the%20server"})
    box = ".draft-box[data-draft-for='demo-newsletter']"
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    page.click(".mail-tools [data-action='draft']")
    page.wait_for_function("box => document.querySelector(box + ' .draft-text').value === 'First draft.'", arg=box)
    page.fill(f"{box} .draft-text", "My own words, Dana & co.")
    href = page.get_attribute(f"{box} .draft-mailto", "href")
    assert href.startswith("mailto:dana%40x.com?subject=RE%3A%20Hi&body=") and unquote(href.split("&body=")[1]) == "My own words, Dana & co."

    page.goto(f"{desk.url}/inbox/demo-inv-10482")
    assert not page.locator(".draft-box").is_visible(), "another email's reply isn't here"
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    assert page.input_value(f"{box} .draft-text") == "My own words, Dana & co."
    page.click(".mail-tools [data-action='draft']")
    page.wait_for_timeout(300)
    assert page.input_value(f"{box} .draft-text") == "My own words, Dana & co.", "back to it, not a new draft over it"

    page.click(f"{box} button:has-text('Write it again')")
    page.wait_for_function("box => document.querySelector(box + ' .draft-text').value === 'Second draft.'", arg=box)
    page.click(f"{box} button:has-text('Bring back what I had')")
    assert page.input_value(f"{box} .draft-text") == "My own words, Dana & co."
    # The workspace, in the same tab, has it too.
    page.goto(f"{desk.url}/app/mail/demo-newsletter")
    page.wait_for_selector(".draft .draft-text")
    assert page.input_value(".draft .draft-text") == "My own words, Dana & co."


def test_the_full_email_page_can_mark_it_done_and_undo_it(desk, page):
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    page.click(".preview-done button:has-text('Mark done')")
    page.wait_for_selector(".preview-done:has-text('Marked done')")
    page.wait_for_timeout(600)  # Undo done stands where Mark done did: a click there at once is a double-click's second
    assert desk.store.is_done("demo-newsletter")
    page.click(".preview-done button:has-text('Undo done')")
    page.wait_for_selector(".preview-done button:has-text('Mark done')")
    assert not desk.store.is_done("demo-newsletter")


# Done, once, with Undo --------------------------------------------------------------------------------------------


def _toast(page):
    return page.inner_text("#toast span") if page.locator("#toast").is_visible() else ""


def _twice(page, x, y, gap, again=2):
    page.mouse.move(x, y)
    page.mouse.down(click_count=1)
    page.mouse.up(click_count=1)
    page.wait_for_timeout(gap)
    page.mouse.down(click_count=again)
    page.mouse.up(click_count=again)
    page.wait_for_timeout(900)
    page.wait_for_load_state("load")  # a busy computer takes longer
    page.wait_for_timeout(600)  # and a click at the same place counts once the page has been up half a second


# The second click of a double-click, or (a slow one) a click of its own where the first one's row was.
@pytest.mark.parametrize("gap, again", [(0, 2), (120, 2), (250, 2), (250, 1), (450, 1)])
@pytest.mark.parametrize("path, count", [("/folder/important", "important"), ("/actions", "open_actions")])
def test_a_double_click_on_done_marks_one_row(desk, page, path, count, gap, again):
    page.set_viewport_size({"width": 1280, "height": 1400})
    page.goto(desk.url + path)
    page.wait_for_timeout(600)
    for_one = desk.store.counts()[count]
    # Emails with no open task, or the tasks alone: one row is one less.
    box = page.locator("tbody tr button:has-text('Done')").nth(3).bounding_box()
    _twice(page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, gap, again)
    assert desk.store.counts()[count] == for_one - 1
    assert not page.locator("#drawer").is_visible(), "nor does it open the row that came up under it"
    # Later on, a click there marks the row that stands there now.
    box = page.locator("tbody tr button:has-text('Done')").nth(3).bounding_box()
    with page.expect_navigation():
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    assert desk.store.counts()[count] == for_one - 2


@pytest.mark.parametrize("gap, again", [(60, 2), (700, 1)])
@pytest.mark.parametrize("path, button", [
    ("/inbox/demo-bec-wire", "#fraud button:has-text('Not fraud')"),
    ("/inbox/demo-fyi", "#correct button:has-text('Save and learn')"),
    ("/inbox/demo-tax", ".preview-done button:has-text('Mark done')"),
])
def test_a_form_pressed_twice_is_sent_once(desk, page, path, button, gap, again):
    """A double-click, or a second click while CloseDesk still works on the first: one verdict, one correction."""
    sent = []
    page.on("request", lambda r: r.method == "POST" and sent.append(r.url))
    page.goto(desk.url + path)
    if "correct" in button:
        page.fill("#correct textarea", "It is only a notice")

    page.wait_for_timeout(600)
    at = page.locator(button).first
    at.scroll_into_view_if_needed()
    box = at.bounding_box()
    # The answer takes a second to come, as with a big mailbox.
    page.context.new_cdp_session(page).send("Network.emulateNetworkConditions", {"offline": False, "latency": 1000, "downloadThroughput": -1, "uploadThroughput": -1})
    _twice(page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, gap, again)
    if "Not fraud" in button:  # a held email: it is asked first, and nothing is sent until the OK
        assert sent == []
        page.locator("dialog.sure button", has_text="OK").click()
    page.wait_for_timeout(2500)
    assert len(sent) == 1, sent


@pytest.mark.parametrize("link, section", [("Wrong?", "correct"), ("Review", "coding")])
def test_a_link_to_a_part_of_the_emails_page_goes_there(desk, page, link, section):
    page.set_viewport_size({"width": 1280, "height": 600})
    page.goto(f"{desk.url}/inbox/demo-inv-10482-dup")
    page.click(f".tiny-link:text-is('{link}')")
    page.wait_for_timeout(300)
    assert page.locator("#drawer").is_hidden() and page.url.endswith(f"#{section}")
    assert page.locator(f"#{section}").evaluate("el => { const box = el.getBoundingClientRect(); return box.top >= -1 && box.top < innerHeight; }")


def test_see_why_in_a_preview_over_the_emails_own_page_goes_to_it(desk, page):
    page.goto(f"{desk.url}/inbox/demo-bec-wire")
    page.evaluate("""() => { const a = document.createElement('a'); a.href = '/inbox/demo-bec-wire'; a.id = 'cite'; a.textContent = '[1]';
                     document.querySelector('.detail').prepend(a); }""")  # as an answer's citation is
    page.click("#cite")
    page.wait_for_selector(".preview")
    page.evaluate("""() => { const a = document.createElement('a'); a.href = '/inbox/demo-bec-wire#fraud'; a.dataset.full = ''; a.id = 'why'; a.textContent = 'See why';
                     document.querySelector('.preview').prepend(a); }""")
    page.click("#why")
    assert page.locator("#drawer").is_hidden() and page.url.endswith("#fraud")


CONTRAST = r"""el => {
  const light = (color) => { const [r, g, b] = color.match(/[\d.]+/g).map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
                             return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const [a, b] = [light(getComputedStyle(el).color), light(getComputedStyle(el.closest('.warn-box')).backgroundColor)].sort((x, y) => y - x);
  return (a + 0.05) / (b + 0.05);
}"""


def test_a_held_file_links_to_the_fraud_check_readably(desk, page):
    fraud.record_fraud_verdict(desk.store, desk.settings, "demo-inv-10482", verdict="fraud")
    page.goto(f"{desk.url}/inbox/demo-inv-10482/files/1")
    link = page.locator(".warn-box a")
    assert link.evaluate(CONTRAST) >= 4.5
    link.click()
    page.wait_for_url("**/inbox/demo-inv-10482#fraud")
    assert page.locator("#fraud button:has-text('Not fraud')").is_visible()


def test_review_warning_on_a_bill_goes_to_the_fraud_check(desk, page):
    fraud.record_fraud_verdict(desk.store, desk.settings, "demo-inv-10482", verdict="fraud")
    page.goto(f"{desk.url}/bills")
    page.locator(".review-warning").first.click()
    page.wait_for_url("**/inbox/*#fraud")


def test_a_double_click_opens_the_preview_and_leaves_it_open(desk, page):
    page.goto(f"{desk.url}/folder/important")
    subject = page.locator("tbody tr a.subj").nth(3)
    subject.scroll_into_view_if_needed()
    box = subject.bounding_box()
    _twice(page, box["x"] + 30, box["y"] + 8, 0)
    assert page.locator("#drawer").is_visible()


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("path, row", [("/folder/important", "tr#mail-demo-tax"), ("/folder/important", "tr#mail-demo-missing-att"), ("/bills", "tr[data-email='demo-inv-10482']")])
def test_done_on_an_email_says_which_with_an_undo(desk, page, path, row, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(desk.url + path)
    page.wait_for_timeout(600)
    id = page.get_attribute(row, "data-email")
    open_before = [a.id for a in desk.store.get_email(id).actions if a.status.value == "open"]
    subject = page.locator(f"{row} .subj").inner_text()
    with page.expect_navigation():
        page.locator(f"{row} button:has-text('Done')").click()
    page.wait_for_selector("#toast button")
    closed = "open task" if len(open_before) == 1 else f"{len(open_before)} open tasks"
    bill = ". Its bill is off Bills to pay too" if "folder" in path and "missing" in id else ""
    assert _toast(page) == f"Marked done, with its {closed}: {subject}{bill}"
    assert page.url == desk.url + path and desk.store.is_done(id)
    with page.expect_navigation():
        page.click("#toast button:has-text('Undo')")
    page.wait_for_selector("#toast:not([hidden])")
    assert _toast(page) == f"Put back: {subject}" and not page.locator("#toast button").count()
    assert not desk.store.is_done(id) and page.locator(row).is_visible()
    assert [a.id for a in desk.store.get_email(id).actions if a.status.value == "open"] == open_before


def test_not_a_bill_says_which_with_an_undo(desk, page):
    page.goto(f"{desk.url}/bills")
    page.wait_for_timeout(600)
    rows = page.locator("table.bills tbody tr").count()
    row = "tr[data-email='demo-inv-10482']"
    with page.expect_navigation():
        page.locator(f"{row} button:has-text('Not a bill')").click()
    page.wait_for_selector("#toast button")
    assert _toast(page) == "Taken off, not a bill: INV-10482" and not page.locator(".main > .notice").count()
    assert page.url == f"{desk.url}/bills" and page.locator("#bills-off tbody tr").count() == 1
    with page.expect_navigation():
        page.click("#toast button:has-text('Undo')")
    page.wait_for_selector("#toast:not([hidden])")
    assert _toast(page) == "Put back: INV-10482" and not page.locator(".main > .notice").count()
    assert page.locator("#bills-off").count() == 0 and page.locator("table.bills tbody tr").count() == rows
    # Refused (its files were read again meanwhile): only the reason is said.
    page.evaluate(f"document.querySelector(\"{row} input[name=bill]\").value = 'gone'")
    with page.expect_navigation():
        page.locator(f"{row} button:has-text('Done')").click()
    page.wait_for_timeout(300)
    assert "read again since" in page.inner_text(".main > .notice") and not page.locator("#toast button").count()


@pytest.mark.parametrize("path, row", [("/", ".focus-item:has(form[action*='/complete'])"), ("/actions", "tbody tr:has(form[action*='/complete'])")])
def test_done_on_a_task_says_which_with_an_undo_for_that_task_alone(desk, page, path, row):
    page.goto(desk.url + path)
    page.wait_for_timeout(600)
    item = page.locator(row).nth(1)
    title = item.locator(".focus-top a, strong").first.inner_text()
    before = desk.store.counts()
    with page.expect_navigation():
        item.locator("form[action*='/complete'] button").click()
    page.wait_for_selector("#toast button")
    said, last = _toast(page), ". It was the last task, so the email is done too"
    assert said in (f"Marked done: {title}", f"Marked done: {title}{last}")
    assert desk.store.counts()["open_actions"] == before["open_actions"] - 1
    assert desk.store.counts()["important"] == before["important"] - said.endswith(last)
    with page.expect_navigation():
        page.click("#toast button:has-text('Undo')")
    assert desk.store.counts() == before


@pytest.mark.parametrize("asked, said", [("Can you send it by end of day?", "day? It was the last"), ("Call them now!", "now! It was the last"), ("Send the W-9", "W-9. It was the last")])
def test_no_full_stop_after_a_question(desk, page, asked, said):
    page.goto(f"{desk.url}/actions")
    page.wait_for_timeout(600)
    for form in page.locator("form[action*='/complete']").all():
        task = form.get_attribute("action").split("/")[2]
        email = next(email for email in desk.store.list_emails(limit=200) if task in {item.id for item in email.actions})
        if sum(item.status.value == "open" for item in email.actions) == 1 and email.category.value == "reply_needed":
            break
    form.evaluate("(form, what) => (form.dataset.what = what)", asked)
    with page.expect_navigation():
        form.locator("button").first.click()
    page.wait_for_selector("#toast button")
    assert said in _toast(page), _toast(page)


def test_marked_done_goes_by_itself_and_isnt_said_again(desk, page):
    page.goto(f"{desk.url}/folder/important")
    page.wait_for_timeout(600)
    with page.expect_navigation():
        page.locator("tbody tr button:has-text('Done')").nth(2).click()
    page.wait_for_selector("#toast button")
    page.reload()
    page.wait_for_timeout(300)
    assert not page.locator("#toast").is_visible(), "a reload does nothing, so it says nothing"
    # Refused (its email went meanwhile): the notice says so, and nothing says it was done.
    page.evaluate("document.querySelector('tbody tr form').action = '/inbox/gone/done?next=/folder/important'")
    with page.expect_navigation():
        page.locator("tbody tr button").first.click()
    page.wait_for_timeout(300)
    assert "no longer in CloseDesk" in page.inner_text(".notice") and "Marked done" not in _toast(page)


# The same place in a long list ------------------------------------------------------------------------------------

PLACE = "() => document.querySelector('.main').scrollTop + window.scrollY"


@pytest.mark.parametrize("width", [1280, 390])
def test_back_and_reload_come_back_to_the_place_in_a_long_list(desk, page, width):
    _long_folder(desk.store)
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{desk.url}/folder/important?limit=400")
    page.locator("#mail-row-230").scroll_into_view_if_needed()
    before = page.evaluate(PLACE)
    page.locator("#mail-row-230 a.subj").click()
    page.click(".drawer-full")
    page.wait_for_url("**/inbox/row-230")
    page.go_back()
    page.wait_for_selector("#mail-row-230")
    page.wait_for_timeout(300)
    assert before > 3000 and abs(page.evaluate(PLACE) - before) < 200
    page.reload()
    page.wait_for_timeout(300)
    assert abs(page.evaluate(PLACE) - before) < 200
    page.goto(f"{desk.url}/folder/important?limit=400")  # opened anew: from its top
    assert page.evaluate(PLACE) == 0


@pytest.mark.parametrize("width", [1280, 390])
def test_show_200_more_goes_on_where_the_list_stopped(desk, page, width):
    _long_folder(desk.store)
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{desk.url}/folder/important")
    last = page.locator("tbody tr").last.get_attribute("id")
    page.click("text=Show 200 more")
    page.wait_for_url(f"**/folder/important?limit=400#{last}")
    page.wait_for_timeout(200)
    assert 0 <= page.locator(f"#{last}").bounding_box()["y"] < 700


def _later(page):
    page.click(".preview details.later summary")
    page.locator(".preview .later-menu button").first.click()


def _held(desk):
    return fraud.attachments_locked(desk.store.get_email("demo-bec-wire"))


@pytest.mark.parametrize("where", ["page", "drawer"])
def test_a_correction_that_releases_a_held_email_says_so_and_asks(desk, page, where):
    if where == "page":
        page.goto(desk.url + "/inbox/demo-bec-wire")
        form = page.locator("#correct form")
    else:
        page.goto(desk.url + "/folder/important")
        page.locator("tbody a.subj[href*='demo-bec-wire']").click()
        page.locator(".preview summary:has-text('Wrong category?')").click()
        form = page.locator(".preview .correct form")
    button = form.locator("button")
    form.locator("select").select_option("payment_instruction_change")
    assert button.inner_text() == "Save and learn"
    form.locator("select").select_option("vendor_statement")
    assert button.inner_text() == "Not fraud: save and learn"
    form.locator("textarea").fill("It is their statement.")
    button.click()
    asked = page.inner_text("dialog.sure")
    page.locator("dialog.sure button", has_text="Cancel").click()
    page.wait_for_timeout(500)
    assert "Not fraud?" in asked and "by phone" in asked and _held(desk)
    button.click()
    with page.expect_navigation():
        page.locator("dialog.sure button", has_text="OK").click()
    assert not _held(desk)


def test_a_page_loaded_before_the_email_was_held_releases_nothing(desk, page):
    page.goto(desk.url + "/inbox/demo-fyi")
    services.correct_category(desk.store, desk.settings, "demo-fyi", "payment_instruction_change", "It asks for new details")
    page.select_option("#correct select", "vendor_statement")
    page.fill("#correct textarea", "It is their statement.")
    page.locator("#correct button:has-text('Save and learn')").click()
    page.wait_for_url("**notice=correct-held**")
    assert fraud.attachments_locked(desk.store.get_email("demo-fyi"))
    assert "press Not fraud" in page.inner_text("#correct .notice")


def test_a_correction_without_scripts_releases_nothing(desk, browser):
    context = browser.new_context(java_script_enabled=False)
    page = context.new_page()
    page.goto(desk.url + "/inbox/demo-bec-wire")
    page.select_option("#correct select", "vendor_statement")
    page.fill("#correct textarea", "It is their statement.")
    page.click("#correct button:has-text('Save and learn')")
    page.wait_for_url("**notice=correct-held**")
    assert _held(desk)
    context.close()


def _correct(page):
    page.click(".preview summary:has-text('Wrong category?')")
    page.select_option(".preview select[name=category]", "newsletter")
    page.fill(".preview textarea[name=reason]", "It is a newsletter.")
    page.click(".preview button:has-text('Save and learn')")


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("act, said", [(_later, "Put away until"), (_correct, "Category corrected")])
def test_what_the_preview_did_leaves_the_list_where_it_was(desk, page, act, said, width):
    _long_folder(desk.store)
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{desk.url}/folder/important?limit=400")
    page.locator("#mail-row-200").scroll_into_view_if_needed()
    page.locator("#mail-row-200 a.subj").click()
    page.wait_for_selector(".preview")
    before = page.evaluate(PLACE)
    with page.expect_navigation():
        act(page)
    page.wait_for_timeout(300)
    assert before > 3000 and abs(page.evaluate(PLACE) - before) < 250
    # The notice at the top is out of sight there, so it is said where the page is.
    assert said in _toast(page)


def test_a_group_of_bills_that_was_open_stays_open(desk, page):
    from controller_inbox.models import RawMessage
    from controller_inbox.pipeline import process_message

    now = datetime(2026, 9, 22, 12, tzinfo=timezone.utc)
    for i in range(3):
        raw = RawMessage(
            id=f"old-{i}", subject=f"Invoice OLD-10{i}", sender_name="Harbor", sender_email="ap@harbor.example", received_at=now.replace(month=7),
            body_text=f"Invoice number: OLD-10{i}\nAmount due: $700.00\nDue date: August 1, 2026", body_preview="", has_attachments=False, internet_message_id=f"<old-{i}@x>",
        )
        process_message(raw, desk.store, desk.settings, now=now)
    page.goto(f"{desk.url}/bills")
    page.wait_for_timeout(600)
    page.click("#bills-old summary")
    before = page.locator("#bills-old tbody tr").count()
    with page.expect_navigation():
        page.locator("#bills-old tbody button").first.click()
    page.wait_for_load_state()
    assert page.locator("#bills-old tbody tr").count() == before - 1 and page.locator("#bills-old tbody tr").first.is_visible()


# CloseDesk has closed ---------------------------------------------------------------------------------------------

CLOSED = "CloseDesk isn't answering. If it has closed, double-click CloseDesk to start it again."


def test_every_button_says_so_when_closedesk_has_closed(desk, page):
    page.goto(f"{desk.url}/folder/important")
    page.locator("#mail-demo-tax a.subj").click()
    page.click(".preview [data-action='draft']")
    page.wait_for_function("() => document.querySelector('.preview .draft-text').value")
    page.route("**/*", lambda route: route.abort())
    page.click(".preview .draft-box [data-action='draft']")
    page.wait_for_function("(said) => document.querySelector('.preview .draft-note').textContent === said", arg=CLOSED)
    page.click(".preview [data-action='open-original']")
    page.wait_for_selector("#toast:not([hidden])")
    assert _toast(page) == CLOSED
    page.keyboard.press("Escape")
    page.locator("#mail-demo-pbc a.subj").click()
    page.wait_for_selector(".drawer-body .warn-box")
    assert page.inner_text(".drawer-body") == CLOSED and page.url == f"{desk.url}/folder/important"
    # Started again: the next click opens it.
    page.unroute("**/*")
    page.keyboard.press("Escape")
    page.locator("#mail-demo-pbc a.subj").click()
    page.wait_for_selector(".preview")


def closing(page):
    """CloseDesk closes: nothing on this computer answers any more."""
    page.route("**/*", lambda route: route.abort("connectionrefused"))
    page.evaluate("dispatchEvent(new Event('focus'))")  # the page is come back to
    page.wait_for_timeout(300)


def test_a_button_or_a_link_pressed_after_closedesk_closed_leaves_the_page_as_it_is(desk, page):
    page.goto(desk.url)
    before = desk.store.counts()["open_actions"]
    done = page.locator("form[action*='/complete'] button").first
    closing(page)
    for press in (done, page.locator("nav a[href='/bills']")):
        press.click()
        page.wait_for_function("(said) => !document.querySelector('#toast').hidden && document.querySelector('#toast').textContent === said", arg=CLOSED)
        page.evaluate("document.querySelector('#toast').hidden = true")
        assert page.url == f"{desk.url}/" and done.is_visible()
    page.fill(".top-search input", "invoice")
    page.keyboard.press("Enter")
    page.wait_for_function("() => !document.querySelector('#toast').hidden")
    assert page.input_value(".top-search input") == "invoice"
    # Opened again: the same press goes through, though it was pressed a moment ago.
    page.unroute("**/*")
    with page.expect_navigation():
        done.click()
    page.wait_for_load_state()
    assert desk.store.counts()["open_actions"] == before - 1


def test_a_press_that_has_to_wait_for_the_database_says_it_is_still_at_it(desk, page):
    page.goto(desk.url)
    # The browser answers nothing here while a page is on its way: what the page showed meanwhile is kept for after.
    page.evaluate(
        "() => new MutationObserver(() => sessionStorage.setItem('said', document.querySelector('#toast').innerText))"
        ".observe(document.querySelector('#toast'), { childList: true, attributes: true })"
    )
    holding = sqlite3.connect(desk.store.path, isolation_level=None, check_same_thread=False)
    holding.execute("BEGIN IMMEDIATE")
    let_go = threading.Timer(5, lambda: (holding.execute("ROLLBACK"), holding.close()))
    let_go.start()
    with page.expect_navigation():
        page.locator("form[action*='/complete'] button").first.click(no_wait_after=True)
    let_go.join()
    page.wait_for_load_state()
    assert "still working" in page.evaluate("sessionStorage.getItem('said') || ''")
    assert "still working" not in page.inner_text("body")


def test_a_press_with_nothing_seen_before_it_leaves_the_page_too(desk, page):
    """CloseDesk closed while the pointer already rested on a button, or while words were being typed: no focus and no
    movement of the pointer comes before the press."""
    page.goto(desk.url)
    done = page.locator("form[action*='/complete'] button").first
    done.hover()
    page.wait_for_timeout(3300)
    page.route("**/*", lambda route: route.abort("connectionrefused"))
    page.mouse.down()
    page.mouse.up()
    page.wait_for_function("(said) => document.querySelector('#toast')?.textContent === said", arg=CLOSED)
    assert page.url == f"{desk.url}/" and done.is_visible()
    page.unroute("**/*")
    page.goto(desk.url)
    page.locator(".top-search input").press_sequentially("invo")
    page.wait_for_timeout(3300)
    page.route("**/*", lambda route: route.abort("connectionrefused"))
    page.keyboard.type("ice")
    page.keyboard.press("Enter")
    page.wait_for_function("(said) => document.querySelector('#toast')?.textContent === said", arg=CLOSED)
    assert page.input_value(".top-search input") == "invoice"


def test_the_run_on_today_says_so_when_closedesk_has_closed(desk, page):
    with running(desk.job) as over:
        page.goto(desk.url)
        page.wait_for_function("() => document.querySelector('.job strong').textContent.includes('1 of 4')")
        page.route("**/process/status", lambda route: route.abort())
        page.wait_for_function("() => document.querySelector('.job').innerText.includes(\"isn't answering\")", timeout=8000)
        assert " ".join(page.inner_text(".job").split()) == CLOSED
        page.unroute("**/process/status")
        page.wait_for_function("() => document.querySelector('.job strong').textContent.includes('1 of 4')")
        assert page.locator(".job progress").is_visible()
        over()
        page.wait_for_selector(".job.done")


def test_the_chat_popped_out_is_still_about_the_email_open(desk, page):
    page.goto(f"{desk.url}/inbox/demo-tax")
    page.click("#chat-toggle")
    with page.expect_popup() as opened:
        page.click("[data-action='popout-chat']")
    chat = opened.value
    chat.wait_for_selector(".chat-about")
    assert "Notice CP2000" in chat.inner_text(".chat-about")
    chat.fill("#chat textarea", "How much is it?")
    chat.keyboard.press("Enter")
    chat.wait_for_function("() => document.querySelector('.chat-log').innerText.includes('$3,410.00')")
    chat.click("text=Ask about all mail")
    assert chat.url == f"{desk.url}/chat/window" and not chat.locator(".chat-about").count()


# Find in this file ------------------------------------------------------------------------------------------------


def test_the_workspace_finds_in_a_file_as_the_classic_page_does(desk, page):
    page.goto(f"{desk.url}/app")
    parts = [{"label": f"part {i}", "text": line} for i, line in enumerate(LINES, start=1)]
    found = page.evaluate(
        """async ([parts, all]) => {
          const { findInParts, piecesFound } = await import('/static/ui/find.js');
          return all.map((typed) => {
            const f = findInParts(parts, typed);
            return [f.whole, f.hits, f.hits.map((i) => piecesFound(parts[i].text, f.pattern))];
          });
        }""",
        [parts, [typed for typed, _, _ in FINDS]],
    )
    here = [documents.find_in_parts([documents.Part(p["label"], p["text"]) for p in parts], typed) for typed, _, _ in FINDS]
    assert found == [[f.whole, f.hits, [[list(piece) for piece in f.pieces(LINES[i])] for i in f.hits]] for f in here]


def _ledger(store, pages=30, end=""):
    text = "\n".join(f"[page {i}]\n" + "Line of the ledger\n" * 30 + ("Harbor 12,850.00\n" if i > 9 else "") for i in range(1, pages + 1)) + end
    att = AttachmentRecord(
        id="demo-newsletter:ledger.pdf", email_id="demo-newsletter", filename="ledger.pdf", content_type="application/pdf", size_bytes=2_000,
        extracted_text=text, sha256="b" * 64, document_type=DocumentType.OTHER, document_confidence=0.5,
    )
    store.upsert_email(replace(store.get_email("demo-newsletter"), attachments=[att]))


@pytest.mark.parametrize("scripts", [True, False])
def test_find_goes_to_the_first_place_it_found(browser, desk, scripts):
    _ledger(desk.store)
    context = browser.new_context(java_script_enabled=scripts, viewport={"width": 1280, "height": 800})
    page = context.new_page()
    page.goto(f"{desk.url}/inbox/demo-newsletter/files/1")
    page.fill(".file-search input", "$12,850")
    page.click(".file-search button")
    page.wait_for_url("**/files/1?q=*#found")
    assert "is in 21 of 30 sections" in page.inner_text(".notice")
    assert 0 < page.locator("mark").first.bounding_box()["y"] < 700
    context.close()


def test_the_workspaces_find_says_when_the_file_wasnt_read_to_its_end(desk, page):
    _ledger(desk.store, end="\n[CloseDesk stopped reading here: the file is very long.]")
    page.goto(f"{desk.url}/app/mail/demo-newsletter/file/1?tab=text")
    page.fill("input[aria-label='Find in this file']", "12850.00")
    page.wait_for_function("() => document.querySelector('.find').innerText.includes('21 sections of 30')")
    assert "wasn't read to its end" in page.inner_text(".find-note") and page.locator(".part mark").count() == 21


# The look of it ---------------------------------------------------------------------------------------------------

BROKEN = """() => {
  const out = [];
  for (const el of document.querySelectorAll('.bill-totals b, table.bills td.num')) {
    const range = document.createRange();
    range.selectNodeContents(el);
    if (new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size > 1) out.push('in two lines: ' + el.textContent);
  }
  for (const el of document.querySelectorAll('table.bills code, table.bills .review-warning')) {
    const cell = el.closest('td').getBoundingClientRect(), box = el.getBoundingClientRect(), wrap = el.closest('.table-wrap').getBoundingClientRect();
    if (box.right > cell.right || box.right > wrap.right) out.push('past its cell: ' + el.textContent);
  }
  return out;
}"""


@pytest.mark.parametrize("width", [700, 768, 1000, 1024, 1100, 1280])
def test_bills_fit_their_columns(desk, page, monkeypatch, width):
    from controller_inbox import bills

    real = bills.board

    def board(*args):
        found = real(*args)
        for group in found["groups"]:
            group["totals"] = ["$1,176,740.01"]
            for bill in group["bills"]:
                bill.update(amount_label="$1,176,740.01", codes=["1100.6110.100"])
        found["held"] = [dict(bill) for group in found["groups"] for bill in group["bills"]][:1]
        return found

    monkeypatch.setattr(bills, "board", board)
    page.set_viewport_size({"width": width, "height": 800})
    page.goto(f"{desk.url}/bills")
    assert page.locator(".review-warning").count() and page.locator("table.bills code").count()
    assert page.evaluate(BROKEN) == []


# A sheet's width inside its margins, in CSS pixels: Letter and A4 with a browser's own margins, and Letter with an inch.
@pytest.mark.parametrize("paper", [739, 717, 624])
def test_every_list_fits_the_paper_with_all_its_columns(desk, page, paper):
    _long_mail(desk.store)
    page.set_viewport_size({"width": paper, "height": 900})
    page.emulate_media(media="print")
    for path in ("/", "/digest", "/digests", "/folder/important", "/actions", "/later", "/inbox", "/attachments", "/coding?status=all", "/bills", "/fraud", "/inbox/long-words"):
        page.goto(desk.url + path)
        wide = page.evaluate(
            "() => [...document.querySelectorAll('.main *')].filter((el) => el.checkVisibility() && el.getBoundingClientRect().right > innerWidth + 1).map((el) => el.tagName + '.' + el.className)"
        )
        assert wide == [], path
        for hidden in (".rail", ".top-search", "#chat-toggle", ".toolbar input", "table.mail button", ".today-note", ".written-hint", "a[download]"):
            assert not page.locator(hidden).filter(visible=True).count(), (path, hidden)
        heads = page.locator("table.mail thead th").all_inner_texts()
        assert all(page.locator("table.mail thead").nth(i).is_visible() for i in range(page.locator("table.mail thead").count())), (path, heads)


def test_a_printed_list_has_its_amounts(desk, page):
    import io

    from pypdf import PdfReader

    page.goto(f"{desk.url}/folder/important")
    for paper in ("Letter", "A4"):
        margin = {side: "0.4in" for side in ("top", "bottom", "left", "right")}
        text = "".join(sheet.extract_text() for sheet in PdfReader(io.BytesIO(page.pdf(format=paper, margin=margin))).pages)
        assert "$48,500.00" in text and "FILES" in text.upper() and "Search all mail" not in text, paper


def test_a_window_at_200_percent_has_each_row_whole(desk, page):
    """A laptop's window at 200% is 720 wide: no list is wider than its box there, and no name is squeezed to a few letters."""
    page.set_viewport_size({"width": 720, "height": 800})
    for path in ("/inbox", "/folder/important", "/actions", "/attachments", "/coding?status=all", "/bills"):
        page.goto(desk.url + path)
        hidden, narrowest = page.evaluate("""() => {
          const rows = [...document.querySelectorAll("table.mail tbody tr")].filter((row) => row.offsetWidth);
          const boxes = rows.map((row) => row.closest("table").parentElement);
          const names = rows.flatMap((row) => [...row.querySelectorAll("td strong, td .subj")]).filter((name) => name.offsetWidth);
          const squeezed = names.map((name) => name.closest("td").clientWidth - (name.textContent.trim().length > 12 ? 0 : 1000));
          return [Math.max(...boxes.map((box) => box.scrollWidth - box.clientWidth)), Math.min(...squeezed.filter((w) => w > 0), 1000)];
        }""")
        assert hidden <= 1, (path, hidden)
        assert narrowest >= 90, (path, narrowest)


def test_sums_on_paper_can_be_searched_and_line_up(desk, page):
    """The figures of even width come out of the PDF of some fonts as marks no search finds."""
    import io

    from pypdf import PdfReader

    page.emulate_media(media="print")
    for path in ("/bills", "/coding?status=all", "/inbox"):
        page.goto(desk.url + path)
        text = "".join(sheet.extract_text() for sheet in PdfReader(io.BytesIO(page.pdf(format="Letter"))).pages)
        assert "$12,850.00" in text, path
        columns = page.eval_on_selector_all(
            "table.mail", "all => all.map((t) => [...t.querySelectorAll('.num')].map((c) => getComputedStyle(c).textAlign))"
        )
        assert columns and all(set(column) == {"right"} for column in columns), (path, columns)


def test_a_list_printed_sideways_has_every_row(desk, page):
    import io

    from pypdf import PdfReader

    page.goto(f"{desk.url}/actions")
    rows = page.locator("tbody tr td.words a:not([href^='/vendor/']):not(.copy-note a)").all_inner_texts()  # each row's own link, not its vendor's or the other copy's
    assert len(rows) == page.locator("tbody tr").count()
    sheets = PdfReader(io.BytesIO(page.pdf(format="Letter", landscape=True))).pages
    assert len(sheets) > 1, "the list runs over the first sheet"

    def letters(text):  # the PDF's text leaves out some dashes and brackets, and writes some fonts' "ff" as one letter
        return "".join(filter(str.isalnum, unicodedata.normalize("NFKC", text)))

    text = letters("".join(sheet.extract_text() for sheet in sheets))
    assert [row for row in rows if text.count(letters(row)) < rows.count(row)] == []


def test_the_box_for_why_a_category_was_wrong_looks_like_the_others(desk, page):
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    look = "el => { const s = getComputedStyle(el); return [s.fontFamily, s.borderTopColor, s.borderTopWidth]; }"
    assert page.locator(".correct textarea").evaluate(look) == page.locator(".correct select").evaluate(look)


def test_a_phones_rows_name_their_figures(desk, page):
    page.set_viewport_size({"width": 390, "height": 800})
    page.goto(f"{desk.url}/folder/important")
    cell = page.locator("td[data-label='Files']:not(.empty)").first
    assert cell.is_visible() and "Files" in cell.evaluate("el => getComputedStyle(el, '::before').content")
    assert not page.locator("td.empty").filter(visible=True).count(), "a count of nothing isn't shown"
    page.set_viewport_size({"width": 1280, "height": 800})
    assert cell.evaluate("el => getComputedStyle(el, '::before').content") == "none"


def test_a_workbook_is_drawn_as_it_looks_with_its_text_folded_away(desk, page):
    email = desk.store.get_email("demo-payroll")
    at = f"{desk.url}/inbox/{email.id}/files/1"
    page.goto(at)
    page.wait_for_selector(".file-look .xl-grid")
    row = page.locator(".xl-grid tbody tr", has_text="A. Chen").inner_text().split()
    assert row[1:4] == ["A.", "Chen", "4200"], "a cell each, as Excel shows it"
    assert not page.locator(".file-part").first.is_visible()
    page.click(".file-text > summary")
    assert page.locator(".file-part").first.is_visible()
    # A file that can't be drawn has its text open.
    page.route("**/sheet", lambda route: route.fulfill(status=422, json={"detail": "This file couldn't be shown."}))
    page.goto(at)
    page.wait_for_selector(".file-look:has-text(\"couldn't be shown\")")
    assert page.locator(".file-part").first.is_visible()


@pytest.mark.parametrize("path", ["/inbox/{}/files/1", "/app/mail/{}/file/1"])
def test_a_fax_cut_short_shows_the_pages_before_the_damage_in_both_views(desk, page, path):
    fax, png = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (30, 20), "white").save(png, "PNG")
    Image.new("RGB", (300, 200), "white").save(fax, "TIFF", save_all=True, append_images=[Image.new("RGB", (300, 200), "white")])
    now = datetime.now(timezone.utc)
    whole = fax.getvalue()
    for name, data in (("whole", whole), ("cut", whole[: len(whole) * 7 // 10])):
        file = RawAttachment(id="a", filename="fax.tif", content_type="image/tiff", size_bytes=len(data), content=data)
        raw = RawMessage(id=f"fax-{name}", subject="Fax", sender_name="Harbor Steel", sender_email="ar@harbor.example", received_at=now, body_text="Our fax is attached.", body_preview="",
                         has_attachments=True, attachments=[file], internet_message_id=f"<fax-{name}@x>")
        write_extracted(desk.settings, raw)
        process_message(raw, desk.store, desk.settings, now=now)
    page.goto(desk.url + path.format("fax-whole"))
    page.wait_for_function("() => [...document.querySelectorAll('.pvw-page')].filter((img) => img.naturalWidth).length === 2")
    page.goto(desk.url + path.format("fax-cut"))
    page.wait_for_selector(".pvw-pages:has-text(\"Couldn't draw the pages after page 1\")")
    assert page.locator(".pvw-page").count() == 1
    # Only the first thirty pages are drawn; what is said of the rest fits the view.
    page.route("**/api/mail/fax-whole/files/1", lambda route: route.fulfill(json={**(got := route.fetch().json()), "file": {**got["file"], "pages": 31}}))
    page.route("**/pages/*.png", lambda route: route.fulfill(body=png.getvalue(), content_type="image/png"))
    page.goto(desk.url + path.format("fax-whole"))
    page.wait_for_selector(".pvw-pages:has-text('1 more page not drawn here')")
    assert ("see the Page tab" in page.inner_text(".pvw-pages")) == path.startswith("/app"), "the classic page has no such tab"


def test_a_printed_workbook_names_its_sheet_and_the_others_and_has_every_column(desk, page):
    email = desk.store.get_email("demo-payroll")
    row = {"n": 1, "cells": [{"c": n, "v": f"col{n}"} for n in range(1, 17)]}
    cols = [{"n": n, "letter": f"C{n}", "w": 90, "hidden": False} for n in range(1, 17)]
    sheets = [{"name": name, "hidden": False, "cols": cols, "rows": [row]} for name in ("Summary", "Detail")]
    page.route("**/sheet", lambda route: route.fulfill(json={"kind": "sheet", "sheets": sheets}))
    page.set_viewport_size({"width": 720, "height": 900})
    page.goto(f"{desk.url}/inbox/{email.id}/files/1")
    page.click(".xl-tab:has-text('Detail')")
    said = page.locator(".xl-paper")
    assert not said.is_visible()
    page.emulate_media(media="print")
    assert said.is_visible() and said.inner_text() == "Sheet: Detail (2 of 2). Not on this printout: Summary."
    last, frame = page.locator(".xl-grid td").last.bounding_box(), page.locator(".xl").bounding_box()
    assert last["x"] + last["width"] <= frame["x"] + frame["width"] + 1, "the last column is on the paper"
    # One so wide that it would be too small to read is cut off, and the paper says where.
    cols += [{"n": n, "letter": f"C{n}", "w": 90, "hidden": False} for n in range(17, 40)]
    page.emulate_media(media="screen")
    page.reload()
    page.wait_for_selector(".xl-grid")
    page.emulate_media(media="print")
    assert "It is too wide for the paper: the columns from C18 on may be cut off. Download the file to print them." in said.inner_text()
    fits = page.locator(".xl-grid thead th").nth(17).bounding_box()
    assert fits["x"] + fits["width"] <= frame["x"] + frame["width"] + 1


# The Done column is in sight ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("folder", ["important", "informational", "reference"])
def test_done_in_a_folder_list_is_never_off_the_right_edge(desk, page, folder):
    page.set_viewport_size({"width": 1100, "height": 700})
    page.goto(f"{desk.url}/folder/{folder}")
    button = page.locator(".mail tbody tr :is(button, a.review-warning)").first
    wrap = page.locator(".table-wrap").bounding_box()
    box = button.bounding_box()
    assert box["x"] >= wrap["x"] and box["x"] + box["width"] <= wrap["x"] + wrap["width"], (box, wrap)


# The keys: past the menu, and kept at the next row ------------------------------------------------------------------


HAS_KEYS = """() => { const at = document.activeElement; return {
  tag: at.tagName, words: at.innerText.trim(), row: (at.closest('[id^=task-], [id^=mail-], [data-email]') || {}).id
    || (at.closest('[data-email]') || {dataset: {}}).dataset.email || '' }; }"""


def press_and_wait(page, control):
    control.focus()
    with page.expect_navigation():
        page.keyboard.press("Enter")
    page.wait_for_load_state()
    page.wait_for_timeout(200)
    return page.evaluate(HAS_KEYS)


def test_the_first_tab_skips_past_the_menu(desk, page):
    page.goto(f"{desk.url}/inbox")
    page.keyboard.press("Tab")
    assert page.evaluate(HAS_KEYS)["words"] == "Skip to the page"
    assert page.locator(":focus").is_visible() and page.locator(":focus").bounding_box()["x"] >= 0
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.matches('main#main')") and page.url == f"{desk.url}/inbox"


@pytest.mark.parametrize("path, rows", [("/actions", ".mail tbody tr"), ("/folder/important", ".mail tbody tr[id]")])
def test_done_from_the_keyboard_goes_on_to_the_next_rows_button(desk, page, path, rows):
    page.goto(desk.url + path)
    first = page.locator(rows).filter(has=page.locator("form button"))
    after = first.nth(1).get_attribute("id")
    at = press_and_wait(page, first.nth(0).locator("form button"))
    assert (at["tag"], at["words"], at["row"]) == ("BUTTON", "Done", after)
    # Undo from the message goes back to the row it puts back.
    was = page.url
    at = press_and_wait(page, page.locator("#toast").get_by_role("button", name="Undo"))
    assert page.url == was and (at["tag"], at["words"]) == ("BUTTON", "Done") and at["row"] != after


def test_z_undoes_while_the_message_is_up(desk, page):
    page.goto(desk.url + "/folder/important")
    row = page.locator(".mail tbody tr[id]").filter(has=page.locator("form button")).first
    id = row.get_attribute("data-email")
    press_and_wait(page, row.locator("form button"))
    undo = page.locator("#toast").get_by_role("button", name="Undo", exact=True)
    assert undo.locator("kbd").inner_text() == "z" and undo.get_attribute("aria-keyshortcuts") == "z"
    # Not while typing: a z in the search box is a letter.
    page.locator(".top-search input").focus()
    page.keyboard.press("z")
    page.wait_for_timeout(300)
    assert page.locator(".top-search input").input_value() == "z" and desk.store.is_done(id)
    page.locator("main#main").focus()
    page.keyboard.press("Control+z")
    page.wait_for_timeout(300)
    assert desk.store.is_done(id)
    with page.expect_navigation():
        page.keyboard.press("z")
    page.wait_for_selector("#toast:not([hidden])")
    assert _toast(page).startswith("Put back: ") and not desk.store.is_done(id)


@pytest.mark.parametrize("path, button, words", [
    ("/", ".focus-list > .focus-item form[action*='/done'] button, .focus-list > .focus-item form[action*='/complete'] button", "Done"),
    ("/bills", ".mail.bills button[value=not_bill]", "Not a bill"),
    ("/bills", ".mail.bills button[value=done]", "Done"),
    ("/", "details.later > summary", "Later"),
])
def test_the_keys_go_to_the_same_button_of_the_next_row(desk, page, path, button, words):
    page.goto(desk.url + path)
    buttons = page.locator(button).filter(visible=True)
    count = buttons.count()
    assert count > 1
    if words == "Later":
        buttons.first.focus()
        page.keyboard.press("Enter")
        at = press_and_wait(page, page.locator("details.later[open] .later-menu button").first)
    else:
        at = press_and_wait(page, buttons.first)
    assert at["words"] == words and at["tag"] in ("BUTTON", "SUMMARY"), at
    assert page.evaluate("s => [...document.querySelectorAll(s)].filter(e => e.checkVisibility()).indexOf(document.activeElement)", button) == 0


def test_a_held_enter_marks_one_row_done(desk, page):
    page.goto(f"{desk.url}/actions")
    before = page.locator(".mail tbody tr").count()
    press_and_wait(page, page.locator(".mail tbody tr button").first)
    page.keyboard.down("Enter")
    page.wait_for_load_state()
    page.wait_for_timeout(600)
    for _ in range(4):
        page.keyboard.down("Enter")  # the key still held: each of these is a repeat
    page.wait_for_timeout(600)
    page.keyboard.up("Enter")
    assert page.locator(".mail tbody tr").count() == before - 2


@pytest.mark.parametrize("answer", ["Not fraud", "Trust everyone at", "Trust "])
def test_after_a_fraud_answer_the_keys_are_on_no_button(desk, page, answer):
    """A second Enter must not release another held email, or this one twice."""
    page.goto(f"{desk.url}/inbox/demo-bec-wire")
    page.locator(".verdict-form button", has_text=answer).first.focus()
    page.keyboard.press("Enter")  # asked first, with Cancel where the keys are
    at = press_and_wait(page, page.locator("dialog.sure button", has_text="OK"))
    assert at["tag"] in ("P", "H1", "H3"), at
    logged = len(desk.store.fraud_log(limit=100))
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert len(desk.store.fraud_log(limit=100)) == logged


def test_after_trusting_a_domain_on_fraud_check_the_keys_are_on_no_button(desk, page):
    page.goto(f"{desk.url}/fraud")
    page.locator("input[aria-label='Domain to trust']").fill("example.org")
    at = press_and_wait(page, page.locator(".trust-form button", has_text="Trust domain"))
    assert at["tag"] in ("P", "H1", "H3"), at


def test_after_a_correction_from_the_keys_they_are_on_what_is_said_at_the_top(desk, page):
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    page.locator("#correct textarea").fill("It is from the bank.")
    at = press_and_wait(page, page.locator("#correct button[type=submit]"))
    assert at["tag"] == "P" and "Category corrected" in at["words"], at


def test_the_focus_ring_shows_on_the_dark_strips(desk, page):
    page.goto(f"{desk.url}/actions")
    page.click("#chat-toggle")
    close = page.locator("#chat [data-action='close-chat']")
    close.focus()
    page.keyboard.press("Shift+Tab")
    page.keyboard.press("Tab")
    assert close.evaluate("el => getComputedStyle(el).outlineColor") == "rgb(255, 255, 255)"
    page.evaluate("""() => { const box = document.querySelector('#toast'); box.hidden = false;
      box.innerHTML = '<span>Done.</span><button type="button">Undo</button>'; box.querySelector('button').focus(); }""")
    assert page.locator("#toast button").evaluate("el => getComputedStyle(el).outlineColor") == "rgb(255, 255, 255)"


def test_nothing_slides_for_those_who_ask_for_less_movement(desk, page):
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{desk.url}/actions")
    page.click("#chat-toggle")
    page.evaluate("""() => { for (const name of ['drawer', 'chat-history']) { const el = document.createElement('div');
      el.className = name; el.id = `moves-${name}`; document.body.append(el); } }""")
    for selector in ("#moves-drawer", "#moves-chat-history"):
        assert page.locator(selector).evaluate("el => getComputedStyle(el).animationName") == "none"
    assert page.locator("#chat").evaluate("el => getComputedStyle(el).transitionDuration") == "0s"


@pytest.mark.parametrize("path", ["/settings", "/coding", "/bills", "/fraud"])
def test_headings_are_in_order_for_a_screen_reader(desk, page, path):
    page.goto(f"{desk.url}{path}")
    levels = page.locator(".main :is(h1,h2,h3,h4,h5,h6)").evaluate_all(
        "all => all.map(h => Number(h.getAttribute('aria-level') || h.tagName[1]))")
    assert levels[0] == 1 and all(after <= before + 1 for before, after in zip(levels, levels[1:])), levels


def test_a_link_within_grey_text_is_underlined(desk, page):
    for address in ("/settings", "/app/settings", "/app/calendar"):
        page.goto(f"{desk.url}{address}")
        page.wait_for_selector("h1")
        page.evaluate("""document.body.insertAdjacentHTML('beforeend', '<p class="muted">See <a id="grey-link" href="#x">this</a>.</p>')""")
        line = page.locator("#grey-link").evaluate("el => getComputedStyle(el).textDecorationLine")
        assert line == "underline", address


# Settings ----------------------------------------------------------------------------------------------------------


def test_settings_cards_are_stacked_with_sync_inbox_first_and_one_gap_between_all(desk, page):
    page.set_viewport_size({"width": 1366, "height": 768})
    page.goto(f"{desk.url}/settings")
    boxes = page.eval_on_selector_all(".main .panel", "all => all.map(e => { const b = e.getBoundingClientRect(); return [e.id, b.left, b.top, b.bottom, e.parentElement.className]; })")
    assert boxes[0][0] == "outlook" and boxes[0][1] == boxes[1][1], boxes[:2]
    gaps = [round(later[2] - earlier[3]) for earlier, later in zip(boxes, boxes[1:]) if later[1] == earlier[1]]
    assert gaps and min(gaps) == max(gaps) == 12, (gaps, boxes)


# Loading the sample -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path, full", [("/", False), ("/settings", True)])
def test_loading_the_sample_says_so_on_its_button(settings, store, request, page, path, full):
    app = web.create_app(settings, request.getfixturevalue("loaded") if full else store)
    with serving(app) as base:
        page.goto(base + path)
        page.route("**/demo/reload", lambda route: route.fulfill(status=204))  # no new page: this one, as it is while it loads
        button = page.locator("form[action='/demo/reload'] button")
        button.click()
        page.wait_for_timeout(300)
        assert button.inner_text() == "Loading the sample…" and button.is_disabled()


def test_laters_menu_is_scrolled_into_sight_where_it_opens_below_the_window(desk, page):
    page.set_viewport_size({"width": 1366, "height": 768})
    page.goto(desk.url)
    opener = page.locator(".focus-list details.later > summary").first
    opener.evaluate("e => { const main = document.querySelector('.main'); main.scrollTop += e.getBoundingClientRect().bottom - (innerHeight - 20); }")
    opener.click()
    page.wait_for_timeout(200)
    box = page.locator("details.later[open] .later-pop").bounding_box()
    assert box["y"] + box["height"] <= 769, box  # a part of a pixel over is in sight


def test_classic_link_buttons_and_tabs_have_the_round_corners_of_buttons(desk, page):
    for path, selector in (("/actions", ".tabs a"), ("/actions", ".toolbar a.ghost"), ("/coding", ".chips a")):
        page.goto(desk.url + path)
        assert page.locator(selector).first.evaluate("e => getComputedStyle(e).borderTopLeftRadius") == "8px", (path, selector)


# Another program has the database when something is pressed ----------------------------------------------------


def test_going_back_after_the_database_was_in_use_keeps_what_was_typed(desk, page, monkeypatch):
    monkeypatch.setattr(store_module, "BUSY_TIMEOUT_SECONDS", 0.5)
    address = f"{desk.url}/inbox/demo-chase-stmt"
    page.goto(address)
    reason = page.locator("textarea[name=reason]")
    reason.fill("This one is a remittance, not a statement")
    other = sqlite3.connect(desk.settings.db_path, isolation_level=None)
    try:
        other.execute("BEGIN EXCLUSIVE")
        page.locator('form[action$="/correct"] button[type=submit]').click()
        page.get_by_text("may not have been saved").wait_for()
        page.get_by_role("link", name="Go back").click()  # still in use: reading the page isn't held up by it
        reason.wait_for()
    finally:
        other.close()
    assert page.url == address
    assert reason.input_value() == "This one is a remittance, not a statement"


def test_the_full_page_keeps_why_it_was_wrong_when_the_correction_is_refused(site, page):
    page.goto(site + "/inbox")
    href = page.locator("a[href^='/inbox/']", has_text="Lakeside Tooling").first.get_attribute("href")
    page.goto(site + href)
    kind, why = page.locator("form[action$='/correct'] select"), page.locator("form[action$='/correct'] textarea")
    other = kind.evaluate("s => [...s.options].find((o) => !o.selected).value")
    kind.select_option(other)
    why.fill("no    ")  # long enough for the box, too short to learn from
    with page.expect_navigation():
        page.get_by_role("button", name="Save and learn").click()
    page.wait_for_selector(".notice")
    assert (why.input_value(), kind.input_value()) == ("no    ", other)
    # Another email's box stays empty.
    second = page.context.new_page()
    second.goto(site + "/inbox")
    second.goto(site + second.locator("a[href^='/inbox/']", has_text="Harbor Packaging").first.get_attribute("href"))
    assert second.locator("form[action$='/correct'] textarea").input_value() == ""
    second.close()
    # Saved, the words are done with: the box is empty, and stays so when the page is loaded again.
    why.fill("It is a remittance advice.")
    page.wait_for_timeout(1000)  # Chromium drops a click made the instant a sent form's page appears
    with page.expect_navigation():
        page.get_by_role("button", name="Save and learn").click()
    page.wait_for_selector(".notice")
    page.reload()
    assert why.input_value() == ""
