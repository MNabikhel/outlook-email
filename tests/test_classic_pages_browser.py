"""The classic pages in a real browser: they aren't loaded again under what is being typed, fit their window whatever
is in a mail, say what a button did in sight and once, and come back to the same place in a long list."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from controller_inbox import web
from controller_inbox.digest import build_digest
from controller_inbox.models import AttachmentRecord, DocumentType
from liveserver import serving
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
        assert "Processing started" in page.inner_text(".notice")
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
    page.keyboard.press("Escape")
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
    page.wait_for_timeout(200)
    key = path.split("notice=")[1].split("#")[0]
    said = page.locator(".notice", has_text=web.NOTICES[key][:40])
    assert said.count() == 1 and said.evaluate(IN_SIGHT)


def test_a_notice_is_said_once(desk, page):
    page.goto(f"{desk.url}/?notice=corrected")
    assert "Category corrected" in page.inner_text(".notice")
    assert page.url == f"{desk.url}/"
    page.click(".focus-item:not(.fraud) .focus-top a")
    page.click(".preview-done button:has-text('Mark done')")
    page.wait_for_function("() => !document.querySelector('#drawer:not([hidden])')")
    assert page.locator(".notice").count() == 0 and page.url == f"{desk.url}/"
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
    page.wait_for_url("**/folder/important?limit=400#mail-row-231")
    assert not page.locator("#mail-row-230").count()
    box = page.locator("#mail-row-231").bounding_box()
    assert 0 <= box["y"] < 700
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

    page.click(f"{box} button:has-text('Redo')")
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


# Find in this file ------------------------------------------------------------------------------------------------


def test_the_workspace_finds_in_a_file_as_the_classic_page_does(desk, page):
    page.goto(f"{desk.url}/app")
    parts = [{"label": f"part {i}", "text": line} for i, line in enumerate(LINES, start=1)]
    found = page.evaluate(
        "async ([parts, all]) => { const { findInParts } = await import('/static/ui/find.js'); return all.map((typed) => { const f = findInParts(parts, typed); return [f.whole, f.hits]; }); }",
        [parts, [typed for typed, _, _ in FINDS]],
    )
    assert found == [[whole, hits] for _, whole, hits in FINDS]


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
