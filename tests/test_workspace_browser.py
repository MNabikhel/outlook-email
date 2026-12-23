"""The workspace (/app) in a real browser: the calendar, the back arrow and Esc, a slow email, held mail, Ask
CloseDesk on a phone, the Page tab's card, and long subjects. Skipped without Playwright's Chromium."""

from __future__ import annotations

import pytest

pytest.importorskip("playwright")

from controller_inbox import web  # noqa: E402
from liveserver import serving  # noqa: E402

PHONE = {"width": 390, "height": 844}
WIDE = {"width": 1280, "height": 900}


def _path(page) -> str:
    return page.evaluate("location.pathname + location.search")


# The calendar ------------------------------------------------------------------------------------------------


def test_a_meeting_opens_beside_the_calendar_without_stray_text(site, page):
    for size in (WIDE, PHONE):
        page.set_viewport_size(size)
        page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
        page.click(".cal-chip[aria-label*='Northwind invoice INV-10482 review']")
        page.wait_for_selector(".cal-panel .cal-panel-title")
        panel = page.inner_text(".cal-panel")
        assert "null" not in panel and "When" in panel, panel
        # Only the sample is loaded: the note says these are the sample's meetings, not invitations in the mail.
        note = page.inner_text(".cal-note")
        assert "sample calendar" in note and "drop folder" not in note, note


def test_a_calendar_address_with_a_wrong_date_shows_the_calendar(site, page):
    for query in ("view=week&date=abc", "view=month&date=2026-11"):
        page.goto(f"{site}/app/calendar?{query}")
        page.wait_for_selector(".cal-title")
        assert "date=abc" not in _path(page) and "date=2026-11&" not in _path(page) + "&"


def test_esc_goes_back_to_the_meeting_after_its_email_s_file_was_opened(site, page):
    page.set_viewport_size(WIDE)
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.click(".cal-chip[aria-label*='Northwind invoice INV-10482 review']")
    page.click(".cal-related a.rel-link[href='/app/mail/demo-inv-10482']")
    page.wait_for_selector(".rd[data-email='demo-inv-10482']")
    page.click(".file-actions a[href*='/file/1']")
    page.wait_for_function("() => location.pathname.includes('/file/1')")
    page.keyboard.press("Escape")
    page.wait_for_function("() => location.pathname === '/app/mail/demo-inv-10482'")
    page.wait_for_selector(".rd[data-email='demo-inv-10482']")
    page.keyboard.press("Escape")
    page.wait_for_function("() => location.pathname === '/app/calendar'")
    assert "meeting=" in _path(page)
    page.wait_for_selector(".cal-panel .cal-panel-title")


# The top bar's back arrow, and a slow email ---------------------------------------------------------------


def test_the_back_arrow_leaves_the_calendar_settings_digest_and_whole_matter(site, page):
    page.set_viewport_size(PHONE)
    page.goto(f"{site}/app/all")
    page.wait_for_selector("#list .item")
    for rail in ("settings", "digest", "calendar"):
        page.click(f".rail-item[data-id='{rail}']")
        page.wait_for_function("id => location.pathname === '/app/' + id", arg=rail)
        assert page.is_visible(".top-back")
        page.click(".top-back")
        page.wait_for_function("() => location.pathname === '/app/all'")
    page.goto(f"{site}/app/trace/demo-inv-10482")
    page.wait_for_selector(".top-back")
    page.click(".top-back")
    page.wait_for_function("() => location.pathname === '/app/mail/demo-inv-10482'")


@pytest.mark.parametrize("rail", ["calendar", "settings", "digest"])
def test_an_email_that_answers_late_doesnt_cover_the_page_opened_meanwhile(site, page, rail):
    page.set_viewport_size(WIDE)
    page.add_init_script(
        """(() => {
          const real = window.fetch;
          window.fetch = (url, options) => /\\/api\\/mail\\/demo-pbc$/.test(String(url))
            ? new Promise((done) => setTimeout(done, 1200)).then(() => real(url, options))
            : real(url, options);
        })()"""
    )
    page.goto(f"{site}/app/all")
    page.click("#list a[href^='/app/mail/demo-pbc?']")
    page.click(f".rail-item[data-id='{rail}']")
    page.wait_for_timeout(2000)
    assert page.evaluate("location.pathname") == f"/app/{rail}"
    assert page.query_selector("#reader .rd[data-email]") is None
    assert "PBC" not in page.title()


# Held mail -----------------------------------------------------------------------------------------------------


def test_a_held_email_without_files_isnt_marked_files_locked(site, page):
    page.set_viewport_size(WIDE)
    page.goto(f"{site}/app/all")
    row = page.locator("#list .item", has_text="Urgent: Updated wiring instructions for Apex Vendor")
    row.wait_for()
    chips = row.locator(".chip").all_inner_texts()
    assert "Files locked" not in chips and "Held: possible fraud" in chips, chips


def test_a_held_email_s_file_gives_a_way_to_its_fraud_check_not_try_again(settings, store, mail, page):
    scam = mail["Updated remittance details"]
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size(PHONE)
        page.goto(f"{base}/app/mail/{scam.id}/file/1")
        page.wait_for_selector("#reader .rd-empty")
        assert page.locator("#reader button", has_text="Try again").count() == 0
        page.click("#reader a:has-text('See the fraud check')")
        page.wait_for_function("id => location.pathname === '/app/mail/' + id", arg=scam.id)
        page.wait_for_function("() => document.activeElement && document.activeElement.id === 'rd-fraud'")


# Today ---------------------------------------------------------------------------------------------------------


def test_the_open_the_calendar_link_keeps_its_arrow_on_its_line(site, page):
    for size in (WIDE, PHONE):
        page.set_viewport_size(size)
        page.goto(f"{site}/app")
        shown = "links => links.filter((a) => a.offsetParent && a.textContent.includes('Open the calendar'))"
        page.wait_for_function(f"() => ({shown})([...document.querySelectorAll('a')]).length > 0")
        lines = page.eval_on_selector_all("a", f"links => ({shown})(links).map((a) => a.getClientRects().length)")
        assert lines and set(lines) == {1}, lines


# Ask CloseDesk on a phone ----------------------------------------------------------------------------------------


def test_ask_closedesk_on_a_phone_keeps_tab_and_esc_inside_it(site, page):
    page.set_viewport_size(PHONE)
    page.goto(f"{site}/app/mail/demo-pbc")
    page.wait_for_selector(".rd[data-email='demo-pbc']")
    page.click("#chat-btn")
    page.wait_for_selector("#chat:not([hidden])")
    for _ in range(8):
        page.keyboard.press("Tab")
        assert page.evaluate("() => Boolean(document.activeElement.closest('#chat'))"), page.evaluate("document.activeElement.outerHTML.slice(0, 120)")
    page.evaluate("() => document.activeElement.blur()")
    page.keyboard.press("Escape")
    page.wait_for_selector("#chat", state="hidden")
    assert page.evaluate("location.pathname") == "/app/mail/demo-pbc"
    assert not page.evaluate("() => document.querySelector('#reader').inert")
    # Beside the page in a wide window: the page stays usable.
    page.set_viewport_size(WIDE)
    page.click("#chat-btn")
    page.wait_for_selector("#chat:not([hidden])")
    assert not page.evaluate("() => document.querySelector('#reader').inert")


# The Page tab's card ---------------------------------------------------------------------------------------------


def test_the_page_tab_s_card_closes_with_the_file_and_gives_focus_back(settings, store, page):
    from msgfactory import PDF
    from test_page_view import _detailed_invoice
    from test_workspace import _harbor, _open_page_tab

    email = _harbor(settings, store, ("HS-10482.pdf", _detailed_invoice(), PDF))
    with serving(web.create_app(settings, store)) as base:
        # A box pointed at with the keyboard, then Esc back to the email: its card goes with the file.
        _open_page_tab(page, base, email)
        page.focus(".pv-box")
        page.wait_for_selector("#pv-tip:not([hidden])")
        page.keyboard.press("Escape")
        page.wait_for_function("id => location.pathname === '/app/mail/' + id", arg=email.id)
        page.wait_for_selector(".rd[data-email]")
        assert page.is_hidden("#pv-tip")

        # The fix form: Tab stays inside it, and Esc or Cancel gives the focus back to its box.
        _open_page_tab(page, base, email)
        page.focus(".pv-box")
        page.keyboard.press("Enter")
        page.wait_for_selector("#pv-tip.pinned .pv-fix-input")
        for key in ("Tab", "Tab", "Tab", "Tab", "Shift+Tab", "Shift+Tab", "Shift+Tab"):
            page.keyboard.press(key)
            assert page.evaluate("() => document.getElementById('pv-tip').contains(document.activeElement)"), key
        page.keyboard.press("Escape")
        assert page.evaluate("() => document.activeElement.classList.contains('pv-box')")
        assert page.query_selector("#pv-tip.pinned") is None
        page.keyboard.press("Enter")
        page.wait_for_selector("#pv-tip.pinned .pv-fix-input")
        page.click("#pv-tip button:text-is('Cancel')")
        assert page.evaluate("() => document.activeElement.classList.contains('pv-box')")


# Long subjects on a phone ----------------------------------------------------------------------------------------


def test_a_long_unbroken_subject_wraps_on_a_phone(settings, store, page):
    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    subject = "Emailing: Statement_of_account_ACCT0000123456789_for_period_2026-10-01_to_2026-10-31_final.pdf"
    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "statement.msg", subject, "Please reply by Friday with the signed statement.",
              sender_name="Scanner", sender_email="scanner@taz.com")
    [email] = ingest_folder(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size(PHONE)
        page.goto(f"{base}/app/mail/{email.id}")
        page.wait_for_selector(".rd-subject")
        wide = page.evaluate("() => { const r = document.querySelector('#reader'); return [r.scrollWidth, r.clientWidth]; }")
        assert wide[0] <= wide[1], wide
        for classic in (f"/inbox/{email.id}", "/inbox", "/digest"):
            page.goto(base + classic)
            wide = page.evaluate("() => [document.documentElement.scrollWidth, window.innerWidth]")
            assert wide[0] <= wide[1], (classic, wide)


# Settings ------------------------------------------------------------------------------------------------------


def test_choosing_a_model_too_big_for_this_computer_says_so_on_both_settings_pages(settings, store, page, monkeypatch):
    from test_lm_studio_models import CHAT, CODER, LMStudio, _serve

    from controller_inbox import model_roles

    gb = 1024**3
    settings.llm = None
    server = LMStudio(loaded=[CHAT])
    server.sizes = {CODER: 19 * gb, CHAT: 5 * gb}
    _serve(monkeypatch, server)
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 16 * gb)
    with serving(web.create_app(settings, store)) as base:
        for size in (WIDE, PHONE):
            page.set_viewport_size(size)
            page.goto(f"{base}/app/settings")
            page.wait_for_selector("#set-chat")
            note = page.locator("#set-chat-too-big")
            assert not note.is_visible(), "the one loaded fits"
            page.select_option("#set-chat", CODER)
            assert note.is_visible() and "needs about 24 GB" in note.inner_text() and "3B to 8B" in note.inner_text()
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), "no sideways scroll"
            page.select_option("#set-chat", CHAT)
            assert not note.is_visible()
        page.goto(f"{base}/settings")
        note = page.locator("[data-too-big-note]")
        assert not note.is_visible()
        page.select_option("#chat-model select[name=model]", CODER)
        assert note.is_visible() and "needs about 24 GB" in note.inner_text()


def test_a_model_that_fits_better_is_suggested_and_loaded_only_on_a_click(settings, loaded, page, monkeypatch):
    from test_lm_studio_models import CHAT, LMStudio, _serve

    from controller_inbox import local_llm, model_choice, model_roles

    gb, small = 1024**3, "qwen/qwen3-8b"
    settings.llm = None
    server = LMStudio(loaded=[CHAT])
    server.extra = [small]
    server.sizes = {CHAT: 8 * gb, small: 5 * gb}
    _serve(monkeypatch, server)
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 16 * gb)
    model_choice.record_speed(loaded, CHAT, 70.0, 5)
    message = f"{CHAT} takes about 70 s an email on this computer. {small} would fit and answer faster."
    with serving(web.create_app(settings, loaded)) as base:
        # A phone shows it above Today's list; a wide window above Today's overview.
        for size in (PHONE, WIDE):
            page.set_viewport_size(size)
            page.goto(f"{base}/app/today")
            tip = page.locator(".model-tip:visible")
            tip.wait_for()
            assert message in tip.inner_text()
            assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), "no sideways scroll"
        assert server.calls == [], "showing it switches nothing"
        # Keep: the line goes and isn't shown again.
        tip.locator("button", has_text=f"Keep {CHAT}").click()
        page.wait_for_selector(".model-tip", state="detached")
        page.reload()
        page.wait_for_selector(".kpis")
        assert page.locator(".model-tip").count() == 0 and server.calls == []
        # Asked again (the choice forgotten): Load, on Today, switches to the smaller model.
        loaded.set_state(model_choice.KEPT_KEY, "[]")
        page.reload()
        page.locator(".model-tip:visible button", has_text=f"Load {small}").click()
        page.wait_for_selector(".model-tip", state="detached")
        assert server.loaded == [small] and ("unload", CHAT) in server.calls
        # And from Settings, the same buttons.
        model_choice.record_speed(loaded, small, 70.0, 5)
        server.extra.append("qwen/qwen3-4b")
        server.sizes["qwen/qwen3-4b"] = 3 * gb
        local_llm._status_cache.clear()  # LM Studio is asked afresh (its list is kept 30 seconds)
        page.goto(f"{base}/app/settings")
        tip = page.locator("#set-model-tip")
        tip.wait_for()
        assert f"{small} takes about 70 s an email" in tip.inner_text() and server.calls[-1] == ("load", small, settings.min_context_tokens)
        tip.locator("button", has_text=f"Keep {small}").click()
        page.wait_for_selector("#set-model-tip", state="detached")
        assert server.loaded == [small] and "won't suggest another model" in page.inner_text("#set-chat-model")


@pytest.mark.parametrize("way", ["button", "link"])
def test_review_warning_shows_the_verdict_under_the_button_bar(site, page, way):
    """The bar stays at the top and is one to three rows tall: the fraud check's heading lands under it, not behind it."""
    page.set_viewport_size(PHONE)
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{site}/app/mail/demo-bec-wire")
    page.wait_for_selector("#rd-fraud")
    if way == "button":
        page.locator(".rd-bar").get_by_role("button", name="Review warning").click()
    else:
        page.click("a.rd-alert-link")
    page.wait_for_function("() => document.querySelector('.reader-pane').scrollTop > 0")
    bar = page.locator(".rd-bar").bounding_box()
    heading = page.locator("#rd-fraud .rd-h").first.bounding_box()
    assert heading["y"] >= bar["y"] + bar["height"], (bar, heading)


def test_this_is_fraud_stays_readable_under_the_mouse(site, page, loaded):
    held = next(email.id for email in loaded.list_emails(held=True))
    page.goto(f"{site}/app/mail/{held}")
    button = page.locator("#rd-fraud .btn-danger")
    look = "el => [getComputedStyle(el).backgroundColor, getComputedStyle(el).color]"
    for theme in ("light", "dark"):
        page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
        page.mouse.move(0, 0)
        page.wait_for_timeout(400)  # colors fade in
        before = button.evaluate(look)
        button.hover()
        page.wait_for_timeout(400)
        assert button.evaluate(look) == before, theme  # its red and its words; only a shade darker


def test_a_second_enter_after_a_refused_correction_saves_nothing(site, page, loaded):
    """Held from another tab since this one was loaded: the correction is refused and the page drawn again, with the
    category now on file chosen. The keys are not left on the button, so Enter again can't save that one."""
    page.goto(f"{site}/app/mail/demo-inv-10482")
    fold = page.locator("details", has=page.locator("summary", has_text="Wrong category?"))
    fold.locator("summary").click()
    fold.locator("textarea").fill("It is from the bank.")
    page.request.post(f"{site}/api/mail/demo-inv-10482/fraud", data={"choice": "fraud:email"}, headers={"X-CloseDesk": "1"})
    sent = []
    page.on("request", lambda r: sent.append(r.url) if r.url.endswith("/category") else None)
    fold.get_by_role("button", name="Save and learn").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".rd-alert")
    page.wait_for_timeout(500)
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    assert len(sent) == 1, sent
    assert "It is from the bank." in fold.locator("textarea").input_value()


@pytest.mark.parametrize(
    "path", ["/app/settings", "/app/digest", "/app/calendar", "/app/trace/demo-inv-10482", "/app/mail/demo-inv-10482/file/1"]
)
def test_a_page_without_a_list_opens_without_an_empty_list_column(site, page, path):
    """Before CloseDesk has answered, too: a column drawn and then taken away made the page jump sideways."""
    held = []
    page.route("**/api/state", lambda route: held.append(route))
    page.set_viewport_size(WIDE)
    page.goto(f"{site}{path}")
    page.wait_for_function("() => document.querySelector('.ws')")
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert held and not page.locator("#list").is_visible()
    held[0].continue_()


@pytest.mark.parametrize(
    "path, api, drawn",
    [
        ("/app/calendar?view=week&date=2026-09-22", "**/api/calendar?**", ".cal-title"),
        ("/app/digest", "**/api/digest*", "#reader .page-title"),
        ("/app/trace/demo-inv-10482", "**/api/trace/**", "#reader .trace-steps, #reader .rd-subject, #reader h1"),
    ],
)
def test_a_page_that_didnt_load_offers_to_try_again(site, page, path, api, drawn):
    page.set_viewport_size(WIDE)
    page.route(api, lambda route: route.abort())
    page.goto(f"{site}{path}")
    again = page.locator("#reader button", has_text="Try again")
    again.wait_for()
    page.unroute(api)
    again.click()
    page.wait_for_selector(drawn)


def test_a_list_that_didnt_load_leaves_no_grey_loading_shapes_beside_it(site, page):
    page.set_viewport_size(WIDE)
    page.route("**/api/bills*", lambda route: route.abort())
    page.goto(f"{site}/app/bills")
    again = page.locator("#list button", has_text="Try again")
    again.wait_for()
    assert page.locator("#reader .sk").count() == 0
    page.unroute("**/api/bills*")
    again.click()
    page.wait_for_selector("#list .item")
    page.wait_for_selector("#reader .bills-overview")


def test_a_file_with_no_tables_has_no_tables_tab(site, page):
    page.route("**/api/mail/demo-inv-10482/files/1", lambda route: _without_tables(route))
    page.goto(f"{site}/app/mail/demo-inv-10482/file/1")
    page.wait_for_selector("#reader .tab")
    assert "Tables" not in page.locator("#reader .tabs").inner_text()


def _without_tables(route):
    reply = route.fetch()
    route.fulfill(response=reply, json={**reply.json(), "tables": []})


# A window at 200% zoom: a laptop screen's, halved.
ZOOM = {"width": 683, "height": 384}


def test_the_side_bar_shows_where_you_are_in_a_short_window(site, page):
    page.set_viewport_size(ZOOM)
    for path, item in (("/app/bills", "bills"), ("/app/fraud", "fraud"), ("/app/settings", "settings")):
        page.goto(f"{site}{path}")
        page.wait_for_selector(f".rail-item[data-id='{item}'][aria-current='page']")
        menu = page.locator("#rail-nav").bounding_box()
        chosen = page.locator(f".rail-item[data-id='{item}']").bounding_box()
        assert chosen["y"] >= menu["y"] - 1 and chosen["y"] + chosen["height"] <= menu["y"] + menu["height"] + 1, path


def test_a_narrow_one_line_meeting_shows_its_name_not_its_time(site, page):
    """Its place in the grid says the time, and so does its tooltip and spoken name."""
    page.set_viewport_size(ZOOM)
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    block = page.locator(".cal-block.short[aria-label*='AP team standup']").first
    block.wait_for()
    assert not block.locator(".cal-time").is_visible()
    assert block.locator(".cal-subj").bounding_box()["width"] >= 30
    assert "9:30am" in block.get_attribute("title")
    # With room for both, the time is there.
    page.set_viewport_size({"width": 1900, "height": 900})
    page.goto(f"{site}/app/calendar?view=day&date=2026-09-22")
    page.locator(".cal-block.short .cal-time").first.wait_for()


# How far each card of the digest reaches below the last thing in it.
CARD_SLACK = """(cards) => [...document.querySelectorAll(cards)].map((card) => {
  const last = [...card.children].filter((el) => el.getBoundingClientRect().height).pop();
  return Math.round(card.getBoundingClientRect().bottom - last.getBoundingClientRect().bottom);
})"""


@pytest.mark.parametrize("path, cards", [("/app/digest", ".cards3 > .card, .cards3 ~ .cards2 > .card"), ("/digest", ".split > .panel")])
def test_each_digest_card_is_as_tall_as_what_is_in_it(site, page, path, cards):
    """No tall empty box beside a long list."""
    page.set_viewport_size(WIDE)
    assert page.request.post(f"{site}/api/digest/rebuild", headers={"X-CloseDesk": "1"}).ok
    page.goto(f"{site}{path}")
    page.locator(cards).first.wait_for()
    slack = page.evaluate(CARD_SLACK, cards)
    assert slack and max(slack) <= 40, slack


def test_only_held_or_cautioned_mail_is_said_to_be_flagged(site, page, loaded):
    email = loaded.get_email("demo-fyi")
    email.flags.append("payment_caution")
    loaded.upsert_email(email)
    for id, heading in (("demo-inv-10482", "Why it is here"), ("demo-bec-wire", "Why it was flagged"), ("demo-fyi", "Why it was flagged")):
        page.goto(f"{site}/app/mail/{id}")
        why = page.locator("#reader .rd-grid2 .rd-h", has_text="Why it")
        why.wait_for()
        assert why.text_content() == heading, id


def test_esc_in_a_file_s_more_menu_closes_the_menu_and_not_the_email(site, page):
    page.goto(f"{site}/app/mail/demo-inv-10482")
    menu = page.locator("details.file-more").first
    menu.locator("summary").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector("details.file-more[open]")
    page.keyboard.press("Tab")  # into the menu
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    assert page.locator("details.file-more[open]").count() == 0
    assert _path(page).startswith("/app/mail/demo-inv-10482")
    assert page.evaluate("document.activeElement.matches('details.file-more > summary')")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_focus_ring_shows_on_the_dark_message(site, page, theme):
    import palette_math as pm

    page.goto(f"{site}/app/all")
    page.wait_for_selector("#list .item")
    page.evaluate(f"document.documentElement.dataset.theme = '{theme}'")
    page.locator("#list .items").focus()
    page.keyboard.press("ArrowDown")
    page.keyboard.press("e")
    page.locator(".toast-action").focus()
    for button in (".toast-action", ".toast-close"):
        page.locator(button).focus()
        page.wait_for_timeout(300)
        ring, ground = page.locator(button).evaluate(
            "el => [getComputedStyle(el).outlineColor, getComputedStyle(el.closest('.toast')).backgroundColor]"
        )
        hex_of = lambda rgb: "#" + "".join(f"{int(float(n)):02x}" for n in rgb[rgb.index("(") + 1:-1].split(",")[:3])
        assert pm.contrast(hex_of(ring), hex_of(ground)) >= 3, (button, ring, ground)


def test_those_who_ask_for_less_movement_get_no_smooth_scroll_to_a_draft(site, page):
    page.emulate_media(reduced_motion="reduce")
    page.add_init_script("""window.__scrolls = []; const real = Element.prototype.scrollIntoView;
      Element.prototype.scrollIntoView = function (how) { window.__scrolls.push(how && how.behavior); return real.call(this, how); };""")
    page.goto(f"{site}/app/mail/demo-inv-10482")
    page.get_by_role("button", name="Draft reply").click()
    page.wait_for_selector(".draft-text")
    assert "smooth" not in page.evaluate("window.__scrolls")


def test_the_side_bar_button_and_the_task_tabs_say_how_they_stand(site, page):
    page.goto(f"{site}/app/tasks")
    page.wait_for_selector("#list .seg")
    assert page.locator("#list .seg[aria-current='true']").inner_text() == "Open"
    toggle = page.locator(".rail-toggle")
    assert toggle.get_attribute("aria-label") == "Collapse the side bar"
    toggle.click()
    assert toggle.get_attribute("aria-label") == "Show the side bar labels"
    page.reload()
    page.wait_for_selector("body.ready")
    assert toggle.get_attribute("aria-label") == "Show the side bar labels"
