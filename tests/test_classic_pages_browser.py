"""The classic pages in a real browser: they aren't loaded again under what is being typed, fit their window whatever
is in a mail, say what a button did in sight and once, and come back to the same place in a long list."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from controller_inbox import web
from liveserver import serving

AFTER_POLL = 2500  # ms: the pages ask every 1.2 s whether the run is over


@pytest.fixture
def desk(settings, loaded):
    app = web.create_app(settings, loaded)
    with serving(app) as base:
        yield SimpleNamespace(url=base, job=app.state.job, store=loaded)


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


def test_the_full_email_page_can_mark_it_done_and_undo_it(desk, page):
    page.goto(f"{desk.url}/inbox/demo-newsletter")
    page.click(".preview-done button:has-text('Mark done')")
    page.wait_for_selector(".preview-done:has-text('Marked done')")
    assert desk.store.is_done("demo-newsletter")
    page.click(".preview-done button:has-text('Undo done')")
    page.wait_for_selector(".preview-done button:has-text('Mark done')")
    assert not desk.store.is_done("demo-newsletter")
