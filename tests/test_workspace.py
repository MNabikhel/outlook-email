"""The workspace page at /app: it loads at every address the workspace uses, its scripts come from this
computer with a version in their address, the classic pages link to it, and its scripts never put text
from the server into the page as HTML."""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from controller_inbox import web
from controller_inbox.pipeline import ingest_demo

UI = Path(web.__file__).parent / "static" / "ui"


def test_the_workspace_page_loads_at_every_address_with_versioned_scripts(client):
    for path in ("/app", "/app/folder/important", "/app/mail/demo-payroll", "/app/mail/demo-payroll/file/1?tab=tables", "/app/digest", "/app/trace/demo-inv-10482"):
        page = client.get(path)
        assert page.status_code == 200, path
        assert '<script type="importmap">' in page.text and "/static/ui/main.js?v=" in page.text
        assert page.headers["cache-control"] == "no-store"
    page = client.get("/app").text
    assert '"/static/ui/api.js": "/static/ui/api.js?v=' in page.replace("\\u002f", "/")
    for name in ("main.js", "api.js", "dom.js", "lists.js", "reader.js", "chat.js", "format.js", "pages.js", "settings.js", "palette.js", "theme.js", "trace.js", "app.css"):
        assert client.get(f"/static/ui/{name}").status_code == 200, name
    # Nothing is fetched from outside this computer.
    assert not re.search(r"""(src|href)=["']?(https?:)?//""", page)


def test_the_browser_keeps_this_versions_scripts_and_styles_and_only_those(client):
    kept = "max-age=31536000, immutable"
    named = []
    for path in ("/app", "/", "/inbox/demo-tax"):
        named += re.findall(r"/static/[\w/.]+\?v=\w+", client.get(path).text.replace("\\u002f", "/"))
    assert {"/static/app.css", "/static/app.js", "/static/ui/main.js", "/static/ui/app.css"} <= {address.split("?")[0] for address in named}
    for address in named:
        answer = client.get(address)
        assert answer.status_code == 200 and answer.headers.get("cache-control") == kept, address
        again = client.get(address, headers={"If-None-Match": answer.headers["etag"]})
        assert again.status_code == 304 and again.headers.get("cache-control") == kept
    # Without a version, or with another one's, the browser asks again.
    for address in ("/static/ui/main.js", "/static/ui/main.js?v=0123456789", "/static/icon.svg"):
        assert "cache-control" not in client.get(address).headers, address


def test_a_script_put_in_by_an_update_meanwhile_isnt_kept_as_this_versions(tmp_path):
    from starlette.applications import Starlette

    folder = tmp_path / "static"
    folder.mkdir()
    (folder / "app.css").write_text("a { color: red; }")
    app = Starlette()
    app.mount("/static", web.PageFiles(folder))
    client, address = TestClient(app), f"/static/app.css?v={web.templates.env.globals['static_version']}"
    assert "immutable" in client.get(address).headers["cache-control"]
    (folder / "app.css").write_text("a { color: blue; } /* the next version */")
    changed = client.get(address)
    assert "blue" in changed.text and "cache-control" not in changed.headers


def test_an_update_of_the_set_up_styles_gives_them_a_new_address(settings, store):
    shown = TestClient(web.create_app(settings, store)).get("/").text
    assert f'/static/ui/setup.css?v={web.UI_VERSION}"' in shown


def test_the_classic_pages_link_to_the_workspace_and_back(client):
    assert 'href="/app"' in client.get("/").text
    assert "Classic view" in client.get("/static/ui/main.js").text


@pytest.mark.parametrize(("classic", "workspace"), [
    ("/inbox", "/app/all"), ("/inbox?q=harbor+%26+co", "/app/all?q=harbor+%26+co"), ("/inbox/demo-tax", "/app/mail/demo-tax"),
    ("/folder/important?done=1", "/app/folder/important?done=1"), ("/actions?status=done", "/app/tasks?status=done"), ("/bills", "/app/bills"),
    ("/coding", "/app/coding"), ("/later", "/app/later"), ("/fraud", "/app/fraud"), ("/digest", "/app/digest"), ("/settings", "/app/settings"),
    ("/digests", "/app"), ("/attachments", "/app"),
])
def test_the_link_to_the_workspace_opens_what_this_page_shows(client, classic, workspace):
    """It always went to Today, and the email you were on had to be found again."""
    page = client.get(classic).text
    assert f'class="workspace-link" href="{workspace}"' in page


def test_scripts_never_put_server_text_into_html_unescaped():
    folder = UI
    for path in folder.glob("*.js"):
        text = path.read_text(encoding="utf-8")
        uses = text.count(".innerHTML")
        if path.name == "chat.js":
            # The one use: an answer, escaped first by formatAnswer (see format.js).
            assert uses == 1 and "innerHTML = formatAnswer(" in text
        else:
            assert uses == 0, path.name
    assert "escapeHtml(sentence)" in (folder / "format.js").read_text(encoding="utf-8")


def test_a_file_name_with_a_bracketed_number_stays_one_link(tmp_path):
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js isn't installed")
    sources = [{"n": 1, "id": "e1", "subject": "Remittance", "files": [{"n": 1, "name": "Invoice [1].pdf", "text": True}]}]
    script = tmp_path / "answer.mjs"
    script.write_text(
        f"import {{ formatAnswer }} from {json.dumps((UI / 'format.js').as_uri())};\n"
        f"console.log(formatAnswer('See Invoice [1].pdf for the total [1].', {json.dumps(sources)}));\n",
        encoding="utf-8",
    )
    html = subprocess.run([node, str(script)], capture_output=True, encoding="utf-8", check=True).stdout
    assert html.count("<a ") == 2 and "<a" not in html.split("Invoice [1].pdf</a>")[0].split("<a ", 2)[-1].split(">", 1)[1]
    assert 'title="Open Invoice [1].pdf">Invoice [1].pdf</a> for the total <a class="cite"' in html


def test_a_cell_cited_in_a_csv_links_to_the_cell(settings, store, tmp_path):
    # A CSV's one sheet is named after the file, blanked out of the sentence: the link asks for the cell alone.
    import json
    import shutil
    import subprocess
    from urllib.parse import parse_qs, urlparse

    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js isn't installed")
    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "q4.msg", "Q4 numbers", "Attached.", sender_name="Maya", sender_email="maya@taz.com",
              attachments=[("q4.csv", b"Line,Q3,Q4\nAds,1000,1500\nTravel,250,300\nTotal,1250,1800\n", "text/csv")])
    [email] = ingest_folder(store, settings)
    source = {"n": 1, "id": email.id, "subject": email.subject, "files": [{"n": 1, "name": "q4.csv", "text": True}]}
    script = tmp_path / "href.mjs"
    script.write_text(
        f"import {{ fileHref }} from {json.dumps((UI / 'format.js').as_uri())};\n"
        f"const [source, file] = [{json.dumps(source)}, {json.dumps(source['files'][0])}];\n"
        "console.log(fileHref(source, file, 'Travel in sheet \"q4.csv\", cell C3 is 300 [1].'));\n"
        "console.log(fileHref(source, file, \"Travel in 'q4.csv'!C3 is 300 [1].\"));\n",
        encoding="utf-8",
    )
    hrefs = subprocess.run([node, str(script)], capture_output=True, encoding="utf-8", check=True).stdout.split()
    assert len(hrefs) == 2
    client = TestClient(web.create_app(settings, store))
    for href in hrefs:
        at = parse_qs(urlparse(href).query)["at"][0]
        assert at == "C3", href
        assert "file-part target" in client.get(f"/inbox/{email.id}/files/1", params={"at": at}).text, href


# ---------- The workspace's own scripts in a real browser, one test per fixed bug ----------


def _draft(page, words: str) -> str:
    """Opens the reply draft on the email shown, adds words to it and gives what it then says."""
    page.click("button:has-text('Draft reply')")
    page.wait_for_function("() => { const t = document.querySelector('.draft-text'); return t && !t.placeholder; }")
    page.click(".draft-text")
    page.keyboard.press("End")
    page.keyboard.type(words)
    return page.input_value(".draft-text")


def test_next_leaves_an_email_with_two_tasks_in_the_task_list(site, page, loaded):
    # Next looked for the email's first row, so on an email with two tasks in a row it came back to itself.
    # The sample's email with several tasks in a row is the last of the list: a less important task follows it here.
    from controller_inbox.models import ActionItem, Importance

    after = loaded.get_email("demo-newsletter")
    after.actions.append(ActionItem("after", after.id, "Read the newsletter", "", None, Importance.LOW))
    loaded.upsert_email(after)
    page.goto(f"{site}/app/tasks")
    page.wait_for_selector(".items li")
    rows = page.eval_on_selector_all(".items li a.item-main", "els => els.map(e => new URL(e.href).pathname)")
    twice = next(i for i in range(len(rows) - 1) if rows[i] == rows[i + 1])
    page.click(f".items li:nth-child({twice + 1}) a.item-main")
    email = rows[twice].rsplit("/", 1)[-1]
    page.wait_for_selector(f'.rd[data-email="{email}"]')
    page.click('button[aria-label="Next email"]')
    page.wait_for_function("id => document.querySelector('.rd') && document.querySelector('.rd').dataset.email !== id", arg=email)
    after_it = next(row for row in rows[twice:] if row != rows[twice])
    assert page.get_attribute(".rd", "data-email") == after_it.rsplit("/", 1)[-1]


def test_the_search_box_shows_the_filter_still_on_after_settings(site, page):
    # Back from Settings, the list was still filtered but its search box came back empty.
    page.goto(f"{site}/app/all")
    page.wait_for_selector(".items li")
    page.fill(".list-search", "payroll")
    filtered = page.text_content(".list-count")
    page.click("body")
    page.keyboard.press("g")
    page.keyboard.press("s")
    page.wait_for_selector(".page-title")
    page.keyboard.press("g")
    page.keyboard.press("a")
    page.wait_for_selector(".list-search")
    page.wait_for_function("n => document.querySelector('.list-count').textContent === n", arg=filtered)
    assert page.input_value(".list-search") == "payroll"


def test_escape_in_the_reply_draft_keeps_the_email_and_the_draft(site, page):
    # Esc closed the email (and the draft with it) even while typing in one of the reading pane's fields.
    page.goto(f"{site}/app/mail/demo-inv-10482?in=all")
    page.wait_for_selector('.rd[data-email="demo-inv-10482"]')
    typed = _draft(page, " Thanks, I will pay on Friday.")
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    assert "/app/mail/demo-inv-10482" in page.url
    assert page.input_value(".draft-text") == typed
    assert not page.evaluate("document.activeElement.classList.contains('draft-text')"), "Esc leaves the field"
    page.keyboard.press("Escape")
    page.wait_for_url(f"{site}/app/all")


def test_escape_after_ticking_a_checkbox_closes_the_email(site, page):
    # Any input counted as typing, so Esc after ticking a cost-code checkbox only took focus off it.
    page.goto(f"{site}/app/mail/demo-inv-10482?in=all")
    page.wait_for_selector('.rd[data-email="demo-inv-10482"]')
    page.evaluate("""() => {
        const box = Object.assign(document.createElement('input'), {type: 'checkbox', id: 'esc-box'});
        document.querySelector('.rd').append(box);
    }""")
    page.click("#esc-box")
    page.keyboard.press("Escape")
    page.wait_for_url(f"{site}/app/all")


def test_ticking_a_task_keeps_the_reply_draft(site, page):
    # Ticking a task redrew the whole email and dropped the reply being written.
    page.goto(f"{site}/app/mail/demo-pbc?in=all")
    page.wait_for_selector('.rd[data-email="demo-pbc"]')
    typed = _draft(page, "Hi, attaching the August bank recs now. ")
    page.click(".rd-tasks .task-check >> nth=0")
    page.wait_for_selector('.rd-tasks .task-check[aria-checked="true"]')
    assert page.input_value(".draft-text") == typed


def test_a_late_digest_answer_leaves_the_email_opened_since(site, page):
    # A digest that answered (here: failed) after you'd moved on replaced the email you were reading.
    page.add_init_script(
        """(() => {
          const real = window.fetch;
          window.fetch = (url, options) => /\\/api\\/digest\\?date=1999-01-01/.test(String(url))
            ? new Promise((done) => setTimeout(done, 800)).then(() => real(url, options))
            : real(url, options);
        })()"""
    )
    page.goto(f"{site}/app/folder/important")
    page.wait_for_selector(".items li")
    go = "url => { history.pushState({}, '', url); dispatchEvent(new PopStateEvent('popstate')); }"
    page.evaluate(go, "/app/digest?date=1999-01-01")
    page.evaluate(go, "/app/mail/demo-pbc?in=folder:important")
    page.wait_for_selector('.rd[data-email="demo-pbc"]')
    page.wait_for_timeout(1500)
    assert page.query_selector('.rd[data-email="demo-pbc"]')


def test_ask_closedesk_reopened_on_load_says_so_on_its_button(site, page):
    # The panel came back open after a reload while its button said it was closed.
    page.goto(f"{site}/app")
    page.wait_for_selector("body.ready")
    page.click("#chat-btn")
    assert page.get_attribute("#chat-btn", "aria-expanded") == "true"
    page.reload()
    page.wait_for_selector("body.ready")
    assert page.eval_on_selector("#chat", "e => e.hidden") is False
    assert page.get_attribute("#chat-btn", "aria-expanded") == "true"
    assert page.eval_on_selector("#chat-btn", "e => e.classList.contains('on')")



def test_settings_save_each_change_and_keep_one_not_saved_yet(site, page, settings, loaded):
    # The Setup page's settings work in the workspace: each Save says what happened under it, and drawing the
    # page again after one change leaves another section's change that isn't saved yet as it was.
    page.goto(f"{site}/app/settings")
    page.wait_for_selector("#set-timezone select")
    page.select_option("#set-tz", "Europe/London")
    assert "London is UTC+" in page.text_content("#set-timezone .set-preview")
    page.click(".set-fold > summary")
    page.fill("#set-context-slider", "4")
    assert "32,768 tokens" in page.text_content("#set-context label")
    page.click("#set-timezone button[type=submit]")
    page.wait_for_selector("#set-timezone .set-status.ok")
    assert settings.timezone == "Europe/London" and page.evaluate("document.body.dataset.tz") == "Europe/London"
    assert page.input_value("#set-context-slider") == "4", "the slider not saved yet kept its place"
    page.click("#set-context button[type=submit]")
    page.wait_for_selector("#set-context .set-status.ok")
    assert settings.min_context_tokens == 32768
    page.check("#set-profile input[value=finance]")
    page.click("#set-profile button[type=submit]")
    page.wait_for_selector("#set-profile .set-status.ok")
    assert loaded.get_state("profile") == "finance"
    page.check("#set-vision input[value=off]")
    page.click("#set-vision button[type=submit]")
    page.wait_for_selector("#set-vision .set-status.ok")
    assert settings.vision_mode == "off"
    # A change the server refuses says why under it, and stays as it was chosen.
    page.check("#set-profile input[value=general]")
    page.evaluate("document.querySelector('#set-profile input[value=general]').value = 'sales'")
    page.click("#set-profile button[type=submit]")
    page.wait_for_selector("#set-profile .set-status.error")
    assert "General or Finance" in page.text_content("#set-profile .set-status") and page.is_checked("#set-profile input[value=sales]")
    assert loaded.get_state("profile") == "finance"
    # Nothing on the page links back to the classic Settings page for a setting: only the way to the other view does.
    assert page.locator('#reader a[href^="/settings"]').all_inner_texts() == ["Open the classic view"]


def test_the_open_mail_list_shows_a_new_time_zone_saved_in_settings(site, page, settings):
    # Saving a time zone asks again for the list left open behind Settings, so going back to it doesn't show
    # its times in the old zone.
    first_time = "() => { const el = document.querySelector('.item-when[title]'); return el && el.title; }"
    page.goto(f"{site}/app/all")
    page.wait_for_function(first_time)
    before = page.evaluate(first_time)
    page.click('a[href="/app/settings"]')
    page.wait_for_selector("#set-tz")
    page.select_option("#set-tz", "Asia/Tokyo")
    page.click("#set-timezone button[type=submit]")
    page.wait_for_selector('[data-status="timezone"].ok')
    assert settings.timezone == "Asia/Tokyo"
    page.click('a[href="/app/all"]')
    page.wait_for_function(f"() => ({first_time})() !== {json.dumps(before)}")
    fresh = page.context.new_page()
    fresh.goto(f"{site}/app/all")
    fresh.wait_for_function(first_time)
    assert page.evaluate(first_time) == fresh.evaluate(first_time)


def test_check_again_comes_back_with_a_chat_model_chosen_and_not_loaded_yet(site, page):
    # Picking another chat model without loading it leaves that choice as it is, but Check again still
    # finishes: its button comes back and the section says it checked.
    def with_chat_models(route):
        response = route.fetch()
        data = response.json()
        data["model"].update(mode="auto", active=True, reachable=True, describe="LM Studio: qwen", loaded=["qwen"], server="LM Studio")
        data["chat"] = {"pinned": False, "env_model": "", "current": "qwen", "models": [{"key": "qwen", "loaded": True}, {"key": "gemma", "loaded": False}], "min_context_tokens": 16384}
        route.fulfill(response=response, body=json.dumps(data), headers={**response.headers, "content-type": "application/json"})

    page.route("**/api/settings*", lambda route: with_chat_models(route) if route.request.method == "GET" else route.continue_())
    page.goto(f"{site}/app/settings")
    page.wait_for_selector("#set-chat")
    page.select_option("#set-chat", "gemma")
    button = page.locator("#set-model-recheck")
    button.click()
    page.wait_for_selector('#set-model [data-status="model"].ok')
    assert button.is_enabled() and "Check again" in button.inner_text()
    assert page.input_value("#set-chat") == "gemma", "the choice not loaded yet kept its place"


def test_the_page_tab_marks_where_text_was_read_and_says_what_on_hover(settings, store, page):
    # A PDF opens on its page, a box over each piece of text read there; pointing at one says what was read.
    from controller_inbox.folder_mail import ingest_folder
    from liveserver import serving
    from msgfactory import PDF, write_msg
    from test_page_view import _invoice

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "invoice.msg", "Invoice INV-1042", "Our invoice is attached.", sender_name="Harbor Steel",
              sender_email="ar@taz.com", attachments=[("invoice.pdf", _invoice(pages=2), PDF)])
    [email] = ingest_folder(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(f"{base}/app/mail/{email.id}/file/1?tab=page")
        page.wait_for_selector(".tab.on:has-text('Page')")
        page.wait_for_selector(".pv-sheet img")
        page.wait_for_function("() => document.querySelector('.pv-sheet img').naturalWidth > 0")
        assert page.text_content(".pv-where") == "Page 1 of 2"
        assert "Read from the file's own text (exact)" in page.text_content(".pv-about")
        total = page.locator(".pv-box[aria-label='1,560.50']")
        assert page.locator(".pv-box").count() >= 10
        total.hover()
        page.wait_for_selector(".pv-tip:not([hidden])")
        # A scroll that lands just after (hovering scrolls the box into view first) moves the card with its box.
        page.evaluate("() => document.querySelector('.pv-box[aria-label=\"1,560.50\"]').closest('.rd-scroll, .pv-scroll, main')?.scrollBy(0, 1)")
        page.evaluate("() => document.dispatchEvent(new Event('scroll'))")
        page.wait_for_timeout(100)
        assert page.is_visible(".pv-tip"), "a scroll with the box still in sight keeps the card"
        card = page.text_content(".pv-tip")
        assert "From the file's own text" in card and "exact" in card and "1,560.50" in card
        box = page.evaluate("() => { const r = document.querySelector('.pv-tip').getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom]; }")
        assert box[0] >= 0 and box[1] <= 1440 and box[2] >= 0 and box[3] <= 900, "the card stays in the window"
        page.click("button[aria-label='Next page']")
        page.wait_for_function("() => document.querySelector('.pv-where').textContent === 'Page 2 of 2'")
        page.wait_for_selector(".pv-box[aria-label='Terms and conditions, page 2']")


def _harbor(settings, store, *attachments):
    from controller_inbox.folder_mail import ingest_folder
    from msgfactory import write_msg

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "harbor.msg", "Invoice HS-10482", "Our invoice is attached.", sender_name="Harbor Steel",
              sender_email="ar@taz.com", attachments=list(attachments))
    [email] = ingest_folder(store, settings)
    return email


def test_a_file_opens_on_its_preview_and_the_email_shows_a_picture_of_it(page, store, settings):
    from controller_inbox.folder_mail import ingest_folder
    from liveserver import serving
    from msgfactory import PDF, write_msg
    from test_page_view import _invoice

    settings.trusted_domains = "taz.com"
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / "invoice.msg", "Invoice INV-1042", "Our invoice is attached.", sender_name="Harbor Steel",
              sender_email="ar@taz.com", attachments=[("invoice.pdf", _invoice(pages=2), PDF)])
    [email] = ingest_folder(store, settings)
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(f"{base}/app/mail/{email.id}")
        page.wait_for_function("() => { const img = document.querySelector('.file-thumb img'); return img && img.naturalWidth > 0; }")
        page.click(".file-thumb")
        page.wait_for_selector(".tab.on:has-text('Preview')")
        frame = page.wait_for_selector("iframe.pvw-pdf")
        assert frame.get_attribute("src").endswith("/files/1/view#view=FitH")
        page.click(".tab:has-text('Page')")
        page.wait_for_selector(".pv-teach-pick")


def _open_page_tab(page, base, email):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{base}/app/mail/{email.id}/file/1?tab=page")
    page.wait_for_selector(".tab.on:has-text('Page')")
    page.wait_for_function("() => { const i = document.querySelector('.pv-sheet img'); return i && i.naturalWidth > 0; }")


def test_the_page_tab_shows_tables_and_key_details_where_they_are_printed(settings, store, page):
    from liveserver import serving
    from msgfactory import PDF
    from test_page_view import _detailed_invoice

    email = _harbor(settings, store, ("HS-10482.pdf", _detailed_invoice(), PDF))
    with serving(web.create_app(settings, store)) as base:
        _open_page_tab(page, base, email)
        # Every box is the file's own text: nothing to check.
        assert page.is_disabled(".pv-next") and page.text_content(".pv-next") == "Nothing to check"
        # Key details, found on the page.
        assert page.text_content(".pv-field[data-label='Invoice no.'] .pv-field-text") == "HS-10482"
        page.click(".pv-field[data-label='Total due']")
        total = page.locator(".pv-box[aria-label='$6,327.59']")
        assert "pv-flash" in total.get_attribute("class") and "ok" in total.get_attribute("class")
        # A table's outline opens it as a grid; pointing at a cell marks its box on the page.
        outline = page.locator(".pv-tbl:has(.pv-tbl-tag:text-is('Line items'))")
        outline.locator(".pv-tbl-tag").click()
        page.wait_for_selector(".pv-panel:not([hidden]) .pv-grid")
        assert page.text_content(".pv-panel-head b") == "Line items"
        assert page.get_attribute(".pv-chip[aria-pressed='true']", "data-table") == outline.get_attribute("data-table")
        cell = page.locator(".pv-grid td:text-is('1,874.40')")
        cell.hover()
        region = cell.get_attribute("data-region")
        box = page.locator(f".pv-box[data-region='{region}']")
        assert box.get_attribute("aria-label") == "1,874.40" and "pv-hl" in box.get_attribute("class")
        # And pointing at the box marks its cell.
        page.mouse.move(5, 5)
        assert "pv-hl" not in box.get_attribute("class")
        page.locator(".pv-box[aria-label='412.50']").hover()
        assert "pv-hl" in page.get_attribute(".pv-grid td:text-is('412.50')", "class")
        # Esc closes the table and stays on the page.
        page.keyboard.press("Escape")
        page.wait_for_selector(".pv-panel", state="hidden")
        assert "/file/1" in page.url and page.locator(".pv-box").count() > 20
        # The size it is drawn at is kept, and the boxes stay on their words.
        page.click(".pv-zoom .seg:text-is('150%')")
        width = page.evaluate("() => document.querySelector('.pv-sheet').getBoundingClientRect().width")
        assert width > 1100
        sheet = page.evaluate("() => document.querySelector('.pv-sheet').getBoundingClientRect().left")
        left = page.evaluate("() => document.querySelector(\".pv-box[aria-label='$6,327.59']\").getBoundingClientRect().left")
        assert 0.8 < (left - sheet) / width < 0.85
        page.reload()
        page.wait_for_function("() => { const i = document.querySelector('.pv-sheet img'); return i && i.naturalWidth > 0; }")
        assert page.get_attribute(".pv-zoom .seg[aria-pressed='true']", "data-zoom") == "150"


def scan_to_check(settings, store, monkeypatch):
    """A scan of Harbor Steel's invoice whose page has green, amber and red boxes: OCR unsure of one description, and
    the vision model reading the plate's amount differently. Gives the email."""
    from controller_inbox import ocr, page_view, vision
    from test_page_view import LINES, OVIS, _detailed_invoice

    pdf = _detailed_invoice()
    scan = vision.render(pdf, "HS-10482.pdf", 1, reader=page_view.VIEW)
    width, height = page_view.png_size(scan)
    # OCR as RapidOCR gives it, from where the words are printed: unsure of one description.
    lines = [
        {"left": r["x"] * width, "top": r["y"] * height, "right": (r["x"] + r["w"]) * width, "bottom": (r["y"] + r["h"]) * height,
         "text": r["text"], "score": 0.62 if r["text"].startswith("Anchor bolts") else 0.97}
        for r in page_view._text_layer(pdf, 1)
    ]
    monkeypatch.setattr(ocr, "image_text", lambda _data: "")
    monkeypatch.setattr(ocr, "line_boxes", lambda _png: lines)
    email = _harbor(settings, store, ("HS-10482 signed.png", scan, "image/png"))
    att = email.attachments[0]
    rows = "".join(f"<tr><td>{d}</td><td>{q}</td><td>{p:,.2f}</td><td>{'1,847.40' if q == 6 else f'{q * p:,.2f}'}</td></tr>" for d, q, p in LINES)
    # The vision model read the page the same, but for the plate's amount.
    reading = (
        "# Harbor Steel LLC\n88 Dockside Way, Tacoma WA 98421\n\nInvoice no.: HS-10482\nInvoice date: 09/28/2026\nDue date: 10/28/2026\n"
        f"PO number: 4500-1163\n\n<table><tr><td>Description</td><td>Qty</td><td>Unit price</td><td>Amount</td></tr>{rows}"
        "<tr><td>Subtotal</td><td></td><td></td><td>$5,941.40</td></tr><tr><td>Sales tax 6.5%</td><td></td><td></td><td>$386.19</td></tr>"
        "<tr><td>Total due</td><td></td><td></td><td>$6,327.59</td></tr></table>"
    )
    store.save_page_reading(att.id, 1, first="", model_text=reading, model=OVIS, seconds=30, comparison="{}", sha256=att.sha256)
    return email


def test_next_to_check_steps_through_a_scans_amber_and_red_boxes(settings, store, page, monkeypatch):
    from liveserver import serving

    email = scan_to_check(settings, store, monkeypatch)
    with serving(web.create_app(settings, store)) as base:
        _open_page_tab(page, base, email)
        assert page.locator(".pv-box.differs").count() == 1
        to_check = page.locator(".pv-box.check, .pv-box.differs").count()
        assert to_check >= 2
        assert page.text_content(".pv-count-check") == f"{to_check} boxes to check"
        seen = []
        for step in range(1, 3):
            page.click(".pv-next")
            page.wait_for_function(f"() => document.querySelector('.pv-count-check').textContent === '{step} of {to_check} to check'")
            page.wait_for_selector(".pv-tip:not([hidden])")
            flashed = page.locator(".pv-box.pv-flash")
            assert flashed.count() == 1
            seen.append(page.evaluate("() => parseFloat(document.querySelector('.pv-box.pv-flash').style.top)"))
        # In reading order: down the page.
        assert seen[0] <= seen[1]
        # The red box's card says the two read it differently.
        while "1,874.40" not in page.text_content(".pv-tip"):
            page.click(".pv-next")
            page.wait_for_timeout(150)
        assert "differs" in page.text_content(".pv-tip") and "1,847.40" in page.text_content(".pv-tip")
        # Only what needs checking: the green boxes hide.
        page.check(".pv-only input")
        assert page.locator(".pv-box.ok").first.is_hidden() and page.locator(".pv-box.differs").is_visible()


def test_enter_on_a_page_box_opens_its_fix_card_and_stays_on_the_file(settings, store, page):
    # The boxes are role=button: Enter is theirs, not the page-wide "open the selected email".
    from liveserver import serving
    from msgfactory import PDF
    from test_page_view import _invoice

    email = _harbor(settings, store, ("invoice.pdf", _invoice(pages=2), PDF))
    with serving(web.create_app(settings, store)) as base:
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto(f"{base}/app/folder/{email.folder}")
        page.click(f".item[data-key='{email.id}'] .item-main")
        page.click(".rd .file-more summary")
        page.click(".rd .file-actions a:has-text('Page')")
        page.wait_for_function("() => { const i = document.querySelector('.pv-sheet img'); return i && i.naturalWidth > 0; }")
        page.focus(".pv-box[aria-label='Amount']")
        page.keyboard.press("Enter")
        page.wait_for_selector(".pv-fix-input")
        page.wait_for_timeout(300)
        assert "/file/1" in page.url, page.url
        assert page.locator(".pv-fix-input").count() == 1


def test_a_fix_on_the_page_tab_shows_on_the_text_tab_and_its_undo_too(settings, store, page):
    # The file's reading was kept from before the fix; a fix (and its undo) fetch it again.
    from liveserver import serving
    from msgfactory import PDF
    from test_page_view import _invoice

    email = _harbor(settings, store, ("invoice.pdf", _invoice(pages=2), PDF))
    with serving(web.create_app(settings, store)) as base:
        _open_page_tab(page, base, email)
        page.click(".pv-box[aria-label='Amount']")
        page.fill(".pv-fix-input", "ZEBRAWORD")
        page.click(".pv-fix button[type=submit]")
        page.wait_for_selector(".pv-box[aria-label='ZEBRAWORD']")
        page.click(".tab:has-text('Text')")
        page.wait_for_selector(".text-view .parts")
        assert "ZEBRAWORD" in page.text_content(".text-view .parts")
        # Undone from its note while on the Text tab: the tab fetches the reading again when next shown.
        with page.expect_response(lambda response: response.url.endswith("/undo")):
            page.click(".toast-action:has-text('Undo')")
        page.click(".tab:has-text('Page')")
        page.wait_for_selector(".pv-box[aria-label='Amount']")
        page.click(".tab:has-text('Text')")
        page.wait_for_selector(".text-view .parts")
        assert "ZEBRAWORD" not in page.text_content(".text-view .parts")


def test_the_fix_form_stays_open_while_the_page_scrolls_and_follows_its_box(settings, store, page):
    # Clicking a box scrolls it into view first, and that scroll can arrive after the form opened; a reader also
    # scrolls a little while typing. The form moves with its box rather than closing; scrolled out of sight, it closes.
    from liveserver import serving
    from msgfactory import PDF
    from test_page_view import _invoice

    email = _harbor(settings, store, ("invoice.pdf", _invoice(pages=2), PDF))
    with serving(web.create_app(settings, store)) as base:
        _open_page_tab(page, base, email)
        page.click(".pv-box[aria-label='Amount']")
        page.wait_for_selector(".pv-tip.pinned .pv-fix")
        page.evaluate("document.dispatchEvent(new Event('scroll'))")
        assert page.is_visible(".pv-fix button[type=submit]"), "a scroll keeps the form open"
        page.evaluate("document.querySelector(\".pv-box[aria-label='Amount']\").style.top = '-500%'")
        page.evaluate("document.dispatchEvent(new Event('scroll'))")
        assert not page.is_visible(".pv-fix button[type=submit]"), "its box out of sight, the form closes"


def test_slash_on_the_digest_opens_an_empty_palette(site, page):
    page.goto(f"{site}/app/digest")
    page.wait_for_selector("body.ready")
    page.wait_for_selector(".state-page .page-title")  # no digest is saved yet: the page says so, with no other day to go to
    page.keyboard.press("/")
    page.wait_for_selector(".palette input")
    assert page.input_value(".palette input") == ""


NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)


def _age(path: Path) -> None:
    """Files written just now look like they are still being copied; date them a minute back."""
    old = time.time() - 60
    os.utime(path, (old, old))


# A close pack with a workbook is not an AP invoice --------------------------------------------------
def _invoice_eml(settings) -> Path:
    message = EmailMessage()
    message["From"] = "Acme AR <ar@acme-industrial.example>"
    message["To"] = "ap@horizongoods.example"
    message["Subject"] = "Invoice INV-88123 from Acme Industrial Supply"
    message["Date"] = format_datetime(NOW)
    message["Message-ID"] = "<acme-inv-1@acme-industrial.example>"
    message.set_content("Hello,\n\nPlease find attached invoice INV-88123 for PO-4410. Total due $4,319.50 by 11/11/2026.\n\nThanks,\nAcme AR")
    path = settings.inbox_incoming / "acme-inv-1.eml"
    path.write_bytes(bytes(message))
    _age(path)
    return path


# The workspace in a real browser ------------------------------------------------------------------------
@pytest.fixture
def serve(settings, store):
    """Starts the app on the store as it is when called and gives its address."""
    from contextlib import ExitStack

    from liveserver import serving

    with ExitStack() as stack:
        yield lambda: stack.enter_context(serving(web.create_app(settings, store)))


_OPEN: list = []


@pytest.fixture(autouse=True)
def _close_pages():
    """Every tab a test opened is closed, even when the test fails: a tab left open keeps its routes and timers
    running against a server that has stopped, and breaks the next test."""
    yield
    while _OPEN:
        try:
            _OPEN.pop().close()
        except Exception:
            pass


def _page(browser, *, width=1280, height=900, dark=False):
    context = browser.new_context(viewport={"width": width, "height": height}, color_scheme="dark" if dark else "light")
    context.set_default_timeout(15000)
    _OPEN.append(context)
    return context.new_page()


def test_process_new_mail_says_how_many_files_could_not_be_read(browser, serve, settings):
    settings.ensure_data_dir()
    _invoice_eml(settings)
    broken = settings.inbox_incoming / "broken.msg"
    broken.write_bytes(b"this is not an outlook message at all" * 10)
    _age(broken)
    base = serve()
    page = _page(browser)
    page.goto(f"{base}/app")
    page.wait_for_selector("body.ready")
    page.click("#process-btn")
    page.wait_for_selector(".toast:has-text('Processed')", timeout=60000)
    text = page.inner_text(".toast:has-text('Processed')")
    assert "broken.msg couldn't be read: Today says what to do." in text, text
    page.context.close()


def test_process_new_mail_says_when_the_model_stopped_reading(browser, serve, settings, monkeypatch):
    """A 31B ran out of memory on every email: the toast said only that it had loaded the model, "it answers your
    questions and reads the mail", in green, though none of the mail was read."""
    from controller_inbox import overnight

    note = "Stopped reading: the local model ran out of memory on three messages in a row. Choose one in Settings."
    loaded = "Loaded google/gemma-4-31b in LM Studio: it answers your questions and reads the mail."

    def processed(*_args, **_kw):
        time.sleep(1)  # the page sees the run going, then finish
        return {"ingested": 0, "model": "google/gemma-4-31b", "model_note": note, "model_load": {"message": loaded, "failed": False}}

    monkeypatch.setattr(overnight, "run_overnight", processed)
    base = serve()
    page = _page(browser)
    page.goto(f"{base}/app")
    page.wait_for_selector("body.ready")
    page.click("#process-btn")
    page.wait_for_selector(".toast:has-text('Processed')", timeout=60000)
    toast = page.locator(".toast:has-text('Processed')")
    assert note in toast.inner_text() and "error" in (toast.get_attribute("class") or "")
    assert toast.locator("svg").count() >= 2, "a warning sign before the words, as well as the red (and the close button)"


# Toolbars fit the reading pane -----------------------------------------------------------------------
OUTSIDE = """() => {
  const pane = document.querySelector('.reader-pane').getBoundingClientRect();
  const out = [];
  for (const el of document.querySelectorAll('.reader-pane .rd-bar > *, .reader-pane .rd-bar .btn, .reader-pane .tabs .tab')) {
    const box = el.getBoundingClientRect();
    if (box.width && (box.right > pane.right + 0.5 || box.left < pane.left - 0.5)) out.push((el.textContent || el.className).trim());
  }
  const scroller = document.querySelector('.reader-pane');
  if (scroller.scrollWidth > scroller.clientWidth + 1) out.push('the pane scrolls sideways');
  if (document.documentElement.scrollWidth > innerWidth + 1) out.push('the page scrolls sideways');
  return out;
}"""


@pytest.mark.parametrize("width,chat", [(390, False), (1280, True)])
def test_the_reader_and_file_toolbars_fit(browser, serve, store, settings, as_of_now, width, chat):
    ingest_demo(store, settings, now=as_of_now)
    base = serve()
    page = _page(browser, width=width)
    page.goto(f"{base}/app")
    page.wait_for_selector("body.ready")
    if chat:
        page.click("#chat-btn")
        page.wait_for_selector("#chat:not([hidden])")
    for path, ready in (
        ("/app/mail/demo-bec-wire?in=all", '.rd[data-email="demo-bec-wire"]'),
        ("/app/mail/demo-payroll/file/1?in=all&tab=tables", ".file-view .tabs"),
    ):
        page.goto(f"{base}{path}")
        page.wait_for_selector(ready)
        page.wait_for_timeout(300)
        assert page.evaluate(OUTSIDE) == [], path
    page.context.close()


# A first start says how to get mail in --------------------------------------------------------------
def test_today_with_no_mail_shows_how_to_get_started(browser, serve, store, settings):
    settings.ensure_data_dir()
    base = serve()
    page = _page(browser)
    page.goto(f"{base}/app")
    page.wait_for_selector("#reader .get-started")
    text = page.inner_text("#reader .get-started")
    assert str(settings.inbox_incoming) in text and "Nothing new since" not in page.inner_text("#reader")
    assert page.is_visible("#reader .get-started button:has-text('Process new mail')")
    page.click("#reader .get-started button:has-text('Load sample mailbox')")
    page.wait_for_function("() => document.querySelector('.kpis')", timeout=30000)
    assert store.counts()["emails"] > 0
    assert not page.query_selector(".get-started")
    page.context.close()


# The top bar at 1280 pixels -------------------------------------------------------------------------
CUT = "sel => { const e = document.querySelector(sel); return e ? e.scrollWidth > e.clientWidth + 1 : 'missing'; }"


def test_the_top_bar_shows_the_date_and_the_progress_whole_at_1280(browser, serve, store, settings, as_of_now):
    import json as _json

    ingest_demo(store, settings, now=as_of_now)
    base = serve()
    page = _page(browser, width=1280)
    page.goto(f"{base}/app")
    page.wait_for_selector("body.ready")
    # A wide fallback font, as on a computer without the system font the page asks for (CI's Linux has DejaVu).
    page.add_style_tag(content="* { font-family: 'DejaVu Sans', sans-serif !important; }")
    page.wait_for_timeout(300)
    assert page.evaluate(CUT, ".top-date") is False

    def running(route):
        reply = route.fetch()
        state = reply.json()
        state["job"].update(state="running", stage="rereading", stage_label="Re-reading attachments", done=6, total=6, note="Close workbook.xlsx")
        route.fulfill(response=reply, body=_json.dumps(state))

    page.route("**/api/state", running)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_selector(".top-job .job")
    page.wait_for_timeout(300)
    assert page.evaluate(CUT, ".top-job .job") is False
    # What is cut short is the note, with the whole line on hover; the stage and the count are always shown.
    assert page.evaluate(CUT, ".top-job .job-text b") is False
    assert "Close workbook.xlsx" in page.get_attribute(".top-job .job-text", "title")
    page.context.close()


def test_past_digests_are_listed_in_the_workspace(browser, serve, store, settings):
    for day in ("2026-09-20", "2026-09-21", "2026-09-22"):
        store.save_digest(day, f"{day}T12:00:00+00:00", f"# {day}", "<p></p>", {"date": day, "headline": f"Digest {day}"})
    base = serve()
    page = _page(browser, width=1280)
    page.goto(f"{base}/app/digest?date=2026-09-22")
    page.wait_for_selector(".doc-nav")
    page.click(".doc-nav a:has-text('Past digests')")
    page.click("#past-digests a[href$='date=2026-09-20']")
    page.wait_for_url(f"{base}/app/digest?date=2026-09-20")
    page.context.close()


# Dark mode text keeps its contrast -------------------------------------------------------------------
CONTRAST = """sel => {
  const parse = (c) => c.match(/[\\d.]+/g).map(Number);
  const lum = ([r, g, b]) => [r, g, b].map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); })
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const background = (el) => { for (; el; el = el.parentElement) { const c = parse(getComputedStyle(el).backgroundColor); if (c.length < 4 || c[3] > 0.5) return c; } return [255, 255, 255]; };
  const el = document.querySelector(sel);
  if (!el) return 'missing';
  const [a, b] = [lum(parse(getComputedStyle(el).color)), lum(background(el))];
  return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 100) / 100;
}"""


@pytest.mark.parametrize("colors", ["standard", "color-blind"])
@pytest.mark.parametrize("dark", [True, False])
def test_badges_and_buttons_keep_their_contrast_in_dark_mode(browser, serve, store, settings, as_of_now, dark, colors):
    from controller_inbox import appearance

    ingest_demo(store, settings, now=as_of_now)
    appearance.save(store, colors=colors, importance_words=True)
    base = serve()
    page = _page(browser, width=1280, dark=dark)
    checks = {
        "/app/mail/demo-bec-wire?in=fraud": [".brand-mark", ".rd-head .pill.imp-critical", "#rd-fraud .btn-danger", "#rd-fraud .tag-fraud"],
        "/app/mail/demo-approval?in=all": [".rd-head .pill.imp-high", ".items .imp-critical .item-level", ".items .imp-high .item-level"],
        "/app/fraud": [".items .tag-fraud"],
        "/app/tasks": [".items .tag-prio-critical", ".items .tag-prio-high"],
    }
    seen = {}
    for path, selectors in checks.items():
        page.goto(f"{base}{path}")
        for selector in selectors:
            page.wait_for_selector(selector, state="attached")  # the list and the reader are drawn one after the other
            seen[selector] = page.evaluate(CONTRAST, selector)
    # Light mode too: the High pill's white words on its amber were 2.83:1.
    assert all(ratio >= 4.5 for ratio in seen.values()), seen
    page.context.close()


@pytest.mark.parametrize("chosen", [False, True])
def test_the_classic_pages_fit_a_phone(browser, serve, store, settings, as_of_now, chosen):
    from controller_inbox import appearance

    ingest_demo(store, settings, now=as_of_now)
    if chosen:  # the colors for color blindness and the importance words on
        appearance.save(store, colors="color-blind", importance_words=True)
    base = serve()
    page = _page(browser, width=390, height=844)
    wide = {}
    for path in ("/", "/inbox", "/coding", "/settings", "/actions", "/attachments"):
        page.goto(f"{base}{path}")
        page.wait_for_selector(".main")
        width = page.evaluate("document.documentElement.scrollWidth")
        if width > 390:
            wide[path] = page.evaluate("[...document.querySelectorAll('.main *')].filter(e => e.getBoundingClientRect().right > 391 && !e.closest('.table-wrap')).map(e => e.tagName + '.' + e.className + ' ' + e.textContent.slice(0, 50))")
    assert wide == {}
    page.context.close()


def test_classic_setup_fits_a_phone_with_a_long_model_name(browser, serve, store, settings, as_of_now, monkeypatch):
    """The Local model drop-down took the width of its longest choice ("google/gemma-4-31b (loaded) (likely too big
    for this computer)", 431px), and the whole Setup page scrolled sideways at 390px."""
    from test_lm_studio_models import LMStudio, _serve

    from controller_inbox import model_roles

    big = "google/gemma-4-31b"
    settings.llm = None
    server = LMStudio(loaded=[big])
    server.extra = [big]
    server.sizes = {big: 19 * 1024**3}
    _serve(monkeypatch, server)
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 16 * 1024**3)
    ingest_demo(store, settings, now=as_of_now)
    base = serve()
    page = _page(browser, width=390, height=844)
    page.goto(f"{base}/settings")
    page.wait_for_selector("#chat-model select")
    assert f"{big} (loaded) (likely too big for this computer)" in page.inner_text("#chat-model select")
    wide = page.evaluate("[...document.querySelectorAll('.main *')].filter(e => e.getBoundingClientRect().right > 391).map(e => e.tagName + '.' + e.className)")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390, wide
    page.context.close()


def test_coming_back_to_the_tab_while_a_status_check_is_out_keeps_one_poll_loop(site, page):
    """A visibilitychange during an in-flight status poll neither sends a second request nor starts a second loop."""
    page.clock.install()
    page.goto(f"{site}/app")
    page.wait_for_selector("body.ready")
    held = []
    page.route("**/api/state", lambda route: held.append(route))
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(300)
    assert len(held) == 1
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.wait_for_timeout(300)
    assert len(held) == 1, "a second poll went out while the first was still on its way"
    for route in held:
        route.continue_()
    page.unroute("**/api/state")
    page.wait_for_timeout(500)  # the look asked for meanwhile goes out once the first is answered
    sent = []
    page.on("request", lambda request: sent.append(request.url) if request.url.endswith("/api/state") else None)
    page.clock.run_for(16000)
    page.wait_for_timeout(300)
    assert len(sent) == 1, f"one poll loop runs, not {len(sent)}"


def test_open_in_outlook_shows_the_servers_refusal_when_it_is_not_json(site, page):
    """A non-JSON error from the open-original endpoint shows as an error, not a silent download."""
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    page.route("**/inbox/*/open", lambda route: route.fulfill(status=500, body="Internal Server Error", content_type="text/plain"))
    page.goto(f"{site}/app/mail/demo-payroll")
    page.wait_for_selector('.rd[data-email="demo-payroll"]')
    page.click("button:has-text('Open in Outlook')")
    page.wait_for_selector(".toast.error")
    assert "500" in page.inner_text(".toast.error")
    page.wait_for_timeout(300)
    assert not [url for url in asked if url.endswith("/original")]


def test_open_in_outlook_shows_the_servers_message_on_a_refusal(site, page):
    """A JSON refusal from the open-original endpoint shows the server's own words."""
    page.route("**/inbox/*/open", lambda route: route.fulfill(status=403, body='{"detail": "Files open on the computer running CloseDesk only."}', content_type="application/json"))
    page.goto(f"{site}/app/mail/demo-payroll")
    page.wait_for_selector('.rd[data-email="demo-payroll"]')
    page.click("button:has-text('Open in Outlook')")
    page.wait_for_selector(".toast.error")
    assert "computer running CloseDesk only" in page.inner_text(".toast.error")


def test_workspace_scripts_link_to_the_workspace_settings_not_the_classic_page():
    """No workspace script links to the classic /settings page, which has a workspace equivalent."""
    found = [
        f"{path.name}:{n}"
        for path in sorted(UI.glob("*.js"))
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"""["'`]/settings\b""", line)
    ]
    assert found == []


def test_an_email_shows_its_conversation_and_moves_along_it(site, page):
    page.goto(f"{site}/app/mail/demo-inv-10482")
    related = page.wait_for_selector("#rd-related")
    assert "This conversation, oldest first" in related.inner_text()
    assert page.locator("#rd-related .rel-row.here [aria-current]").count() == 1
    page.click('#rd-related a[href="/app/mail/demo-inv-10482-dup"]')
    page.wait_for_selector('.rd[data-email="demo-inv-10482-dup"] #rd-related')
    assert page.url.endswith("/app/mail/demo-inv-10482-dup")


def test_the_whole_matter_is_one_page_and_esc_goes_back(site, page):
    page.goto(f"{site}/app/mail/demo-inv-10482")
    page.wait_for_selector("#rd-related")
    page.click("#rd-related a:has-text('Whole matter')")
    page.wait_for_selector(".trace .tr-steps")
    assert page.url.endswith("/app/trace/demo-inv-10482")
    steps = page.locator(".tr-step")
    assert steps.count() == 2 and page.locator(".tr-step.here").count() == 1
    assert "In the conversation" in page.text_content(".tr-steps")
    page.keyboard.press("Escape")
    page.wait_for_selector('.rd[data-email="demo-inv-10482"]')


def test_the_whole_matter_marks_a_newcomer_and_a_payment_caution(loaded, site, page):
    from test_links import _record

    loaded.upsert_email(_record("t-root", sender="priya@northwind.com", mid="<t-root@northwind.com>", threading={"to": ["ap@taz.com"]}))
    loaded.upsert_email(_record("t-hijack", sender="priya@northwnd.com", mid="<t-h@northwnd.com>", received="2026-10-06T09:00:00+00:00",
                                threading={"in_reply_to": "t-root@northwind.com", "to": ["ap@taz.com"]}))
    loaded.upsert_email(_record("t-caution", sender="priya@northwind.com", mid="<t-c@northwind.com>", received="2026-10-07T09:00:00+00:00",
                                threading={"in_reply_to": "t-root@northwind.com", "to": ["ap@taz.com"]}, flags=["payment_caution"]))
    page.goto(f"{site}/app/trace/t-root")
    page.wait_for_selector(".trace .tr-steps")
    text = page.text_content(".tr-steps")
    assert "New in this conversation: northwnd.com" in text and "Caution: payment details" in text


def test_related_says_how_long_the_whole_conversation_is(loaded, site, page):
    from test_links import _record

    for n in range(70):
        loaded.upsert_email(_record(f"long-{n:02d}", mid=f"<long{n}@northwind.com>", received=f"2026-10-{1 + n // 24:02d}T{n % 24:02d}:00:00+00:00",
                                    threading={"conversation": "cd" * 16, "to": ["ap@taz.com"]}))
    page.goto(f"{site}/app/mail/long-69")
    related = page.wait_for_selector("#rd-related")
    assert "69 other emails in this conversation (the 59 around this one shown)" in related.inner_text()


def test_a_link_the_model_made_shows_with_its_reason(loaded, site, page):
    loaded.save_ai_link("demo-question", "demo-approval", same=True, why="Both are about the Senior Analyst hire.", key="k")
    page.goto(f"{site}/app/mail/demo-question")
    related = page.wait_for_selector("#rd-related")
    text = related.inner_text()
    assert "CloseDesk thinks these are about the same matter" in text and "Both are about the Senior Analyst hire." in text
    assert page.locator("#rd-related button:has-text('Look for more')").count() == 0, "no model running: no button"


def test_connecting_outlook_asks_first_and_cancel_reads_nothing(loaded, settings, page, monkeypatch):
    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")  # as on a Windows computer with classic Outlook
    with serving(web.create_app(settings, loaded)) as base:
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Connect to Outlook')")
        dialog = page.wait_for_selector("dialog.consent[open]")
        text = dialog.inner_text()
        assert "It only reads." in text and "deleted or sent" in text and "Read my calendar too" in text
        assert "(the Inbox and the folders inside it, mail received in the last 30 days)" in text, "which folders are copied is said before the yes"
        page.click("dialog.consent button:has-text('Cancel')")
        page.wait_for_selector("dialog.consent", state="detached")
        assert not outlook_sync.config(loaded)["consent"], "cancelled: nothing agreed, nothing read"
        page.click("#set-outlook button:has-text('Connect to Outlook')")
        assert not page.is_checked("#consent-calendar"), "the calendar is a yes of its own"
        page.click("dialog.consent button:has-text('Connect')")
        page.wait_for_selector("#set-outlook .src-card.on")
        cfg = outlook_sync.config(loaded)
        assert cfg["consent"] and cfg["auto"] and not cfg["calendar"]
        assert page.is_visible("#set-outlook button:has-text('Disconnect')")


def test_the_calendar_shows_a_week_a_meeting_with_its_mail_and_moves_by_keys(site, page):
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.wait_for_selector(".cal-week")
    assert "September 21 – 27, 2026" in page.text_content(".cal-title")
    assert page.locator(".cal-block:has-text('AP team standup')").count() == 5
    page.click(".cal-block:has-text('Northwind invoice INV-10482 review')")
    page.wait_for_selector(".cal-related .rel-link")
    assert page.locator('.cal-related a[href="/app/mail/demo-inv-10482"]').count() == 1
    assert "Conference room B" in page.text_content(".cal-facts")
    page.keyboard.press("m")
    page.wait_for_selector(".cal-month")
    assert "September 2026" in page.text_content(".cal-title")
    page.keyboard.press("ArrowRight")
    page.wait_for_function("document.querySelector('.cal-title') && document.querySelector('.cal-title').textContent.includes('October 2026')")
    page.keyboard.press("d")
    page.wait_for_selector(".cal-week.view-day")
    assert page.locator(".seg-btn.on").text_content() == "Day"


# Sync inbox: what happened shows on the card --------------------------------------------------------
def test_sync_inbox_says_what_happened_on_the_card_and_keeps_advanced_open(loaded, settings, page, monkeypatch):
    # The card's only status line was in the closed Advanced part, and each change drew the page again with
    # Advanced closed; a sync that didn't work wasn't shown at all.
    from contextlib import contextmanager

    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync

    @contextmanager
    def closed(**_options):
        raise outlook_desktop.OutlookUnavailable("Outlook isn't open, so it wasn't synced. It syncs once Outlook is open.")
        yield

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", closed)
    outlook_sync.connect(loaded, calendar=False)
    outlook_sync.note_failure(loaded, "Outlook couldn't be read this time (the MAPI store is offline).")
    asked = []
    page.on("dialog", lambda dialog: (asked.append(dialog.message), dialog.accept()))
    with serving(web.create_app(settings, loaded)) as base:
        page.goto(f"{base}/app/settings#set-outlook")
        banner = page.wait_for_selector("#set-outlook-banner.error")
        assert "Last sync didn't work" in banner.inner_text() and "the MAPI store is offline" in banner.inner_text()
        page.click("#set-outlook-more > summary")
        page.click("#set-outlook-more button:has-text('Check Outlook')")
        line = page.wait_for_selector('#set-outlook-more [data-status="outlook-more"].error')
        assert page.is_visible("#set-outlook-more form"), "Advanced stays open after the page is drawn again"
        assert line.is_visible() and "Outlook isn't open" in line.inner_text()
        page.check("#set-outlook-calendar")
        said = page.wait_for_selector('#set-outlook .src-card.on [data-status="outlook"].ok')
        assert said.is_visible() and "calendar is read" in said.inner_text()
        assert page.is_visible("#set-outlook-more form")
        page.goto(f"{base}/app/calendar")
        note = page.wait_for_selector(".cal-note")
        assert "hasn't been read yet" in note.inner_text() and "read only;" not in note.inner_text()
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Disconnect')")
        gone = page.wait_for_selector('#set-outlook .src-card [data-status="outlook"].ok')
        assert gone.is_visible() and "Disconnected" in gone.inner_text(), "the card not connected says it too"
        # The mail stays, but the meetings read from Outlook go: said before the yes, and after.
        assert "Outlook calendar are removed" in asked[-1] and "calendar are gone" in gone.inner_text()
        page.click("#set-outlook-more > summary")
        advanced = page.inner_text("#set-outlook-more")
        assert "Ask IT" in advanced and "python -m" not in advanced and "AZURE_CLIENT_ID" not in advanced


def test_a_sync_that_didnt_work_turns_the_card_red_and_connecting_says_copying_only_until_done(loaded, settings, page, monkeypatch):
    # The card stayed green until the page was opened again; "copying your mail now" stayed after the copy ended.
    from contextlib import contextmanager

    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync

    @contextmanager
    def offline(**_options):
        raise outlook_desktop.OutlookError("Outlook couldn't find a message just now (The server is busy.).")
        yield

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", offline)
    with serving(web.create_app(settings, loaded)) as base:
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Connect to Outlook')")
        page.click("dialog.consent button:has-text('Connect')")
        page.wait_for_selector("#set-outlook .src-card.on")
        banner = page.wait_for_selector("#set-outlook-banner.error", timeout=20000)
        assert banner.inner_text().count("couldn't find a message just now") == 1
        page.wait_for_function("() => !document.querySelector('#set-outlook').innerText.includes('is copying your mail')", timeout=20000)
        outlook_sync.note_failure(loaded, "")
        loaded.set_state(outlook_sync.LAST_ERROR_KEY, "")
        page.goto(f"{base}/app/settings#set-outlook")
        page.wait_for_selector("#set-outlook-banner:not(.error)")
        page.click("#set-outlook button:has-text('Sync now')")
        page.wait_for_selector("#set-outlook-banner.error", timeout=20000)


def test_copying_is_not_said_when_the_sync_failed_before_connecting_was_answered(loaded, settings, page, monkeypatch):
    # A slow computer: the run had ended, and the page had seen it, before the answer to Connect arrived.
    from contextlib import contextmanager

    from liveserver import serving

    from controller_inbox import outlook_desktop

    @contextmanager
    def offline(**_options):
        raise outlook_desktop.OutlookError("Outlook couldn't find a message just now (The server is busy.).")
        yield

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", offline)
    held: list = []
    with serving(web.create_app(settings, loaded)) as base:
        page.route("**/api/settings/outlook/connect", lambda route: held.append((route, route.fetch())))
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Connect to Outlook')")
        page.click("dialog.consent button:has-text('Connect')")
        page.wait_for_selector("#set-outlook-banner.error", timeout=30000)
        route, answer = held[0]
        route.fulfill(response=answer)
        page.wait_for_selector("#set-outlook [data-status='outlook']:has-text('Connected')", state="attached")
        page.wait_for_function("() => !document.querySelector('#set-outlook').innerText.includes('is copying your mail')", timeout=20000)


# The calendar and the mail about a meeting ----------------------------------------------------------
_FOCUS = "() => { const e = document.activeElement; return e ? `${e.tagName}.${e.className}|${e.textContent.trim().slice(0, 60)}|${e.getAttribute('href') || ''}` : ''; }"


def test_a_meeting_from_today_opens_marked_and_its_mail_closes_back_to_it(site, page):
    page.goto(f"{site}/app")
    page.click("#reader .meetings a:has-text('Northwind invoice INV-10482 review')")
    page.wait_for_selector(".cal-panel-title:has-text('Northwind')")
    assert "meeting=mtg-" in page.url
    assert page.evaluate(_FOCUS).startswith("H2.cal-panel-title"), "keys go to the meeting opened"
    assert page.locator(".cal-chip.open").count() == 1 and "Northwind" in page.text_content(".cal-chip.open")
    page.wait_for_selector('.cal-related a[href="/app/mail/demo-inv-10482"]')
    page.focus('.cal-related a[href="/app/mail/demo-inv-10482"]')
    page.keyboard.press("Enter")
    page.wait_for_selector('.rd[data-email="demo-inv-10482"]')
    page.wait_for_function("() => document.activeElement && document.activeElement.classList.contains('rd-subject')")
    page.keyboard.press("Escape")
    page.wait_for_selector(".cal-panel-title:has-text('Northwind')")
    assert "/app/calendar" in page.url and "meeting=mtg-" in page.url
    assert page.evaluate(_FOCUS).startswith("H2.cal-panel-title")
    # Another meeting chosen in the grid goes into the address too.
    page.click(".cal-block:has-text('AP team standup')")
    page.wait_for_selector(".cal-panel-title:has-text('AP team standup')")
    standup = page.get_attribute(".cal-chip.open", "data-id")
    assert page.url.endswith(f"meeting={standup}")


def test_enter_on_a_related_email_and_esc_from_its_whole_matter_keep_the_keys_on_it(site, page):
    page.goto(f"{site}/app/mail/demo-inv-10482")
    page.wait_for_selector("#rd-related")
    page.focus('#rd-related a[href="/app/mail/demo-inv-10482-dup"]')
    page.keyboard.press("Enter")
    page.wait_for_selector('.rd[data-email="demo-inv-10482-dup"]')
    page.wait_for_function("() => document.activeElement && document.activeElement.closest('.rd[data-email=\"demo-inv-10482-dup\"] .rd-subject')")
    page.click("#rd-related a:has-text('Whole matter')")
    page.wait_for_selector(".trace .tr-steps")
    page.keyboard.press("Escape")
    page.wait_for_selector('.rd[data-email="demo-inv-10482-dup"]')
    page.wait_for_function("() => document.activeElement && document.activeElement.matches('#rd-related a[href^=\"/app/trace/\"]')")


def test_meetings_in_the_week_are_buttons_with_their_titles_cut_with_an_ellipsis(site, page):
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.wait_for_selector(".cal-week")
    assert page.locator("[role=listitem]").count() == 0, "a meeting is a button, not a list item"
    assert page.locator("ul.cal-col > li > button.cal-block").count() == page.locator(".cal-block").count() > 5
    pbc = page.locator(".cal-block:has-text('PBC list walkthrough')")
    assert pbc.evaluate("b => getComputedStyle(b.querySelector('.cal-subj')).webkitLineClamp") == "1", "an hour holds one line, then …"
    assert "11am–12pm" in pbc.get_attribute("aria-label")


def test_the_calendar_fits_a_phone_and_the_desktop_keeps_its_week(browser, serve, loaded):
    base = serve()
    page = _page(browser, width=390, height=844)
    page.goto(f"{base}/app/calendar?view=month&date=2026-09-22")
    page.wait_for_selector(".cal-month")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390
    assert page.evaluate("(() => { const b = document.querySelector('.cal-body'); return b.scrollWidth <= b.clientWidth + 1; })()"), "Fri to Sun in view"
    assert page.inner_text(".cal-month thead").split() == ["M", "T", "W", "T", "F", "S", "S"]
    page.goto(f"{base}/app/calendar?view=week&date=2026-09-22")
    page.wait_for_selector(".cal-week")
    assert page.evaluate("document.documentElement.scrollWidth") <= 390, "the week scrolls in its own box, not the page"
    assert page.evaluate("Math.min(...[...document.querySelectorAll('.cal-block')].map(b => b.getBoundingClientRect().width))") >= 100
    wide = _page(browser, width=1280)
    wide.goto(f"{base}/app/calendar?view=month&date=2026-09-22")
    wide.wait_for_selector(".cal-month")
    assert wide.inner_text(".cal-month thead").split() == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert wide.locator(".cal-month .cal-subj:visible").count() > 5, "the desktop month shows titles"


def test_a_phone_shows_todays_held_mail_as_rows_and_meetings_below_the_list(browser, serve, loaded):
    base = serve()
    page = _page(browser, width=390, height=844)
    page.goto(f"{base}/app")
    page.wait_for_selector(".items")
    foot = page.wait_for_selector(".list-foot")
    assert foot.is_visible() and "Today's meetings" in foot.text_content()
    assert page.locator(".items .item.is-locked").first.is_visible(), "the warning is a row of the list"
    assert "Do not process — verify by phone" not in " ".join(page.locator(".list-brief").all_text_contents()), "not said twice"
    wide = _page(browser, width=1280)
    wide.goto(f"{base}/app")
    wide.wait_for_selector(".items")
    assert not wide.is_visible(".list-brief"), "beside the list on a wide screen, not twice"


def test_an_answers_meeting_citation_opens_that_meeting_on_its_day(tmp_path):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js isn't installed")
    sources = [{"n": 1, "id": "calendar", "subject": "Your calendar", "calendar": True, "files": [],
                "meetings": [{"id": "mtg-a", "day": "2026-09-22", "subject": "AP team standup"}, {"id": "mtg-b", "day": "2026-09-23", "subject": "PBC list walkthrough with the auditors"}]}]
    script = tmp_path / "answer.mjs"
    script.write_text(
        f"import {{ formatAnswer }} from {json.dumps((UI / 'format.js').as_uri())};\n"
        f"const sources = {json.dumps(sources)};\n"
        "console.log(formatAnswer('The PBC list walkthrough with the auditors is at 11am [1].', sources));\n"
        "console.log(formatAnswer('Your meetings [1]:\\n- Wed Sep 23, 11am–12pm · PBC list walkthrough with the auditors', sources));\n"
        "console.log(formatAnswer('Nothing then [1].', [{ ...sources[0], meetings: [] }]));\n",
        encoding="utf-8",
    )
    named, listed, none = subprocess.run([node, str(script)], capture_output=True, encoding="utf-8", check=True).stdout.splitlines()
    assert 'href="/app/calendar?view=day&amp;date=2026-09-23&amp;meeting=mtg-b"' in named
    assert 'href="/app/calendar?view=day&amp;date=2026-09-23&amp;meeting=mtg-b"' in listed, "the meeting the answer lists"
    assert 'href="/app/calendar"' in none


def test_a_meeting_over_several_days_says_its_last_day(tmp_path):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js isn't installed")
    script = tmp_path / "times.mjs"
    script.write_text(
        f"import {{ meetingTime, meetingWhen }} from {json.dumps((UI / 'format.js').as_uri())};\n"
        "globalThis.document = { documentElement: { dataset: {} } };\n"  # a page of a computer not set to 24 hours
        "const m = (start, end) => ({ start, end, all_day: !start.includes('T') });\n"
        "for (const [a, b] of [['2026-10-05T09:00', '2026-10-05T10:30'], ['2026-10-05T22:00', '2026-10-06T02:00'], ['2026-10-05T09:00', '2026-10-06T00:00'],\n"
        "  ['2026-10-05T09:00', '2026-10-07T17:00'], ['2026-10-05T17:00', '2026-10-06T09:00'], ['2026-10-05', '2026-10-06'], ['2026-10-05', '2026-10-08'], ['2026-10-30', '2026-11-03']])\n"
        "  console.log(`${meetingTime(m(a, b))} | ${meetingWhen(m(a, b))}`);\n",
        encoding="utf-8",
    )
    said = subprocess.run([node, str(script)], capture_output=True, encoding="utf-8", check=True, env={**os.environ, "LC_ALL": "en_US.UTF-8"}).stdout.splitlines()
    assert said == [
        "9am–10:30am | Monday, October 5 · 9am–10:30am",
        "10pm–2am | Monday, October 5 · 10pm–2am",  # one that merely passes midnight stays short
        "9am–12am | Monday, October 5 · 9am–12am",
        "Mon, Oct 5, 9am – Wed, Oct 7, 5pm | Monday, October 5, 9am – Wednesday, October 7, 5pm",
        "Mon, Oct 5, 5pm – Tue, Oct 6, 9am | Monday, October 5, 5pm – Tuesday, October 6, 9am",
        "All day | Monday, October 5 · all day",
        "All day, Mon, Oct 5 – Wed, Oct 7 | Monday, October 5 – Wednesday, October 7 · all day",
        "All day, Fri, Oct 30 – Mon, Nov 2 | Friday, October 30 – Monday, November 2 · all day",
    ]


# The calendar and Settings: what the end-to-end review found ------------------------------------------------
def test_an_answer_from_the_calendar_says_it_looked_at_your_calendar(tmp_path):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js isn't installed")
    script = tmp_path / "looked.mjs"
    script.write_text(
        f"import {{ lookedAt }} from {json.dumps((UI / 'format.js').as_uri())};\n"
        "console.log(lookedAt([{ calendar: true }, { id: 'e1' }]));\n"
        "console.log(lookedAt([{ calendar: true }]));\n"
        "console.log(lookedAt([{ id: 'e1' }, { id: 'e2' }]));\n",
        encoding="utf-8",
    )
    both, calendar, mail = subprocess.run([node, str(script)], capture_output=True, encoding="utf-8", check=True).stdout.splitlines()
    assert (both, calendar, mail) == ("Looked at your calendar and 1 email", "Looked at your calendar", "Looked at 2 emails")


def test_a_cancelled_meeting_reads_well_open_and_month_to_week_keeps_the_day(loaded, site, page):
    from controller_inbox.calendar_events import Meeting

    loaded.save_invites("cx-mail", [Meeting(uid="cx", start="2026-09-24T18:00:00+00:00", end="2026-09-24T18:30:00+00:00",
                                            subject="Canceled: Vendor sync", cancelled=True, email_id="cx-mail")], sender="ap@northwind.com")
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.click(".cal-block:has-text('Vendor sync')")
    page.wait_for_selector(".cal-panel-title:has-text('Vendor sync')")
    assert page.text_content(".cal-panel-title").startswith("Vendor sync"), "no “Canceled:” beside the Cancelled tag"
    ratio = page.evaluate("""() => {
        const subj = document.querySelector('.cal-chip.open.cancelled .cal-subj');
        const rgb = (c) => c.match(/[\\d.]+/g).slice(0, 3).map(Number).map((v) => v / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
        const lum = (c) => { const [r, g, b] = rgb(c); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
        const fg = lum(getComputedStyle(subj).color), bg = lum(getComputedStyle(subj.closest('.cal-chip')).backgroundColor);
        return (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05);
    }""")
    assert ratio >= 4.5, f"the open cancelled meeting's title is readable ({ratio:.1f}:1)"
    page.goto(f"{site}/app/calendar?view=month&date=2026-09-22")
    page.wait_for_selector(".cal-month")
    page.keyboard.press("ArrowRight")
    page.wait_for_function("document.querySelector('.cal-title').textContent.includes('October 2026')")
    page.keyboard.press("w")
    page.wait_for_selector(".cal-week")
    assert "October 19 – 25, 2026" in page.text_content(".cal-title"), "the week of the same day in the month moved to"


def test_the_shortcuts_sheet_lists_the_calendar_and_todays_heading_is_only_its_name(site, page):
    page.goto(f"{site}/app")
    heading = page.wait_for_selector("#reader h2.rd-h:has-text('Today')")
    assert heading.inner_text().strip().lower() == "today's meetings"
    assert page.locator("#reader a[href='/app/calendar']:has-text('Calendar')").count() >= 1, "the link to the calendar is still there"
    page.keyboard.press("?")
    sheet = page.wait_for_selector(".overlay:not([hidden])")
    text = sheet.inner_text()
    assert re.search(r"g\s+m\s+Calendar", text) and "Day, week or month" in text and "←" in text and "Back to today" in text


def test_settings_marks_the_section_opened_and_needs_no_terminal(site, page):
    page.goto(f"{site}/app/settings#set-outlook")
    page.wait_for_selector("#set-outlook")
    page.wait_for_function("() => document.querySelector('.set-nav-link.on') && document.querySelector('.set-nav-link.on').dataset.section === 'outlook'")
    assert page.evaluate("() => Math.abs(document.querySelector('#set-outlook').getBoundingClientRect().top) < window.innerHeight / 2"), "shown there"
    page.wait_for_timeout(400)
    assert page.get_attribute(".set-nav-link.on", "data-section") == "outlook", "and still marked once it is there"
    text = page.inner_text(".settings")
    assert "CONTROLLER_INBOX_" not in text and "python -m" not in text, "Settings asks for no terminal or setting names"


def test_the_whole_matter_and_the_reading_pane_show_the_senders_address_in_lower_case(loaded, site, page):
    import sys

    sys.path.insert(0, "tests")
    from test_links import _record

    first = _record("acme-1", sender="billing@AcmeSteel-billing.com", mid="<a1@acmesteel-billing.com>", invoices=["INV-5521"])
    second = _record("acme-2", sender="Billing@AcmesteeI-Billing.com", invoices=["INV-5521"], received="2026-10-06T14:00:00+00:00",
                     threading={"in_reply_to": "<a1@acmesteel-billing.com>", "references": ["<a1@acmesteel-billing.com>"]})
    for record in (first, second):
        record.sender_name = "Dana Ortiz"
        loaded.upsert_email(record)
    page.goto(f"{site}/app/trace/acme-2")
    page.wait_for_selector(".tr-step")
    tops = page.locator(".tr-step .tr-top").all_inner_texts()
    assert any("acmesteei-billing.com" in top for top in tops) and any("acmesteel-billing.com" in top for top in tops), tops
    page.goto(f"{site}/app/mail/acme-2")
    assert "<billing@acmesteei-billing.com>" in page.wait_for_selector(".rd-from").inner_text()


def test_a_meeting_from_a_doubtful_invitation_is_marked_on_the_calendar(loaded, site, page):
    from controller_inbox import calendar_events as cal

    ics = ("BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nSUMMARY:{subject}\r\nDTSTART:20260924T180000Z\r\nDTEND:20260924T183000Z\r\n"
           "ORGANIZER:mailto:{organizer}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    loaded.save_invites("lk-real", cal.from_ics(ics.format(uid="LK", subject="Vendor sync", organizer="pat@northwind.com"), email_id="lk-real"),
                        sender="pat@northwind.com")
    loaded.save_invites("lk-fake", cal.from_ics(ics.format(uid="LK", subject="Updated: Vendor sync", organizer="pat@northwlnd.com"), email_id="lk-fake"),
                        sender="pat@northwlnd.com")
    page.goto(f"{site}/app/calendar?view=week&date=2026-09-22")
    page.wait_for_selector(".cal-block.caution:has-text('Updated: Vendor sync')")
    assert "Check who sent this before joining or paying" in page.get_attribute(".cal-block:has-text('Updated: Vendor sync')", "aria-label")
    page.click(".cal-block:has-text('Updated: Vendor sync')")
    note = page.wait_for_selector(".cal-panel .cal-caution-note")
    assert "Check who sent this before joining or paying" in note.inner_text()


def test_the_shortcut_sheet_lines_up_on_a_phone_and_a_failed_sync_leaves_one_message(loaded, settings, page, monkeypatch):
    from contextlib import contextmanager

    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync

    @contextmanager
    def offline(**_options):
        raise outlook_desktop.OutlookError("Outlook couldn't find a message just now (The server is busy.).")
        yield

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", offline)
    outlook_sync.connect(loaded, calendar=False)
    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(f"{base}/app/calendar")
        page.wait_for_selector(".cal-title")
        page.keyboard.press("?")
        page.wait_for_selector(".help")
        lefts = page.evaluate("() => [...document.querySelectorAll('.help dl')].map((dl) => Math.round(dl.querySelector('dd').getBoundingClientRect().left))")
        assert len(set(lefts)) == 1, f"every column's descriptions start at one place ({lefts})"
        page.keyboard.press("Escape")
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Sync now')")
        page.wait_for_selector(".toast.error", timeout=20000)
        page.wait_for_timeout(300)
        texts = page.locator("#toasts .toast:not(.leaving)").all_inner_texts()
        assert len(texts) == 1 and "couldn't find a message" in texts[0], texts


@pytest.mark.parametrize(("press", "said"), [
    ("sync", "couldn't find a message"), ("connect", "couldn't find a message"), ("process", "Processing stopped: The drop folder is gone."),
])
def test_a_run_that_is_over_before_its_start_is_answered_says_what_went_wrong(loaded, settings, page, monkeypatch, press, said):
    """A run that fails at once (Outlook closed) can be over by the time the answer to its button is written. The answer
    then carried the end, the page took it as known, and why it failed was never said: "Syncing Outlook…" stayed up."""
    from contextlib import contextmanager

    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync, overnight

    @contextmanager
    def offline(**_options):
        raise outlook_desktop.OutlookError("Outlook couldn't find a message just now (The server is busy.).")
        yield

    def gone(*_args, **_kw):
        raise RuntimeError("The drop folder is gone")

    begin = web.ProcessJob.start

    def over_at_once(job, *args, **kw):
        started = begin(job, *args, **kw)
        while job.snapshot()["state"] == "running":
            time.sleep(0.01)
        return started

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", offline)
    monkeypatch.setattr(overnight, "run_overnight", gone)
    monkeypatch.setattr(web.ProcessJob, "start", over_at_once)
    if press != "connect":
        outlook_sync.connect(loaded, calendar=False)
    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{base}/app/settings#set-outlook")
        page.wait_for_selector("body.ready")
        if press == "connect":
            page.click("#set-outlook-connect")
            page.click("dialog.consent button:has-text('Connect')")
        else:
            page.click({"sync": "#set-outlook-sync", "process": "#process-btn"}[press])
        page.wait_for_selector(".toast.error", timeout=8000)
        page.wait_for_timeout(2500)  # the next status check has the same end: it isn't said again
        texts = page.locator("#toasts .toast:not(.leaving)").all_inner_texts()
        assert len(texts) == 1 and said in texts[0], texts


def test_a_sync_seen_to_end_before_its_start_is_answered_is_said_once(loaded, settings, page, monkeypatch):
    """The other order: a status check (the tab shown again) sees the failed sync's end while the answer to Sync now is
    still on its way. That answer then put up "Syncing Outlook…" after the end, and the failure was said a second time."""
    from contextlib import contextmanager

    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync

    @contextmanager
    def offline(**_options):
        raise outlook_desktop.OutlookError("Outlook couldn't find a message just now (The server is busy.).")
        yield

    begun = {}
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", offline)
    outlook_sync.connect(loaded, calendar=False)

    def held(route):
        """The answer as it was written while the sync still ran, given to the page after the check has seen the end."""
        reply = route.fetch()
        body = reply.json()
        body["job"].update(state="running", stage="starting", result=None, error="", finished_at="")
        begun["reply"] = (route, reply, body)

    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{base}/app/settings#set-outlook")
        page.wait_for_selector("body.ready")
        page.route("**/api/outlook/sync", held)
        page.click("#set-outlook-sync")
        for _ in range(100):
            if "reply" in begun and page.evaluate("async () => (await (await fetch('/api/state', { headers: { 'X-CloseDesk': '1' } })).json()).job.state") != "running":
                break
            page.wait_for_timeout(50)
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        page.wait_for_selector(".toast.error", timeout=8000)
        route, reply, body = begun["reply"]
        route.fulfill(response=reply, json=body)
        page.wait_for_timeout(2500)
        texts = page.locator("#toasts .toast:not(.leaving)").all_inner_texts()
        assert len(texts) == 1 and "couldn't find a message" in texts[0], texts


def test_sync_now_says_when_the_model_couldn_t_be_loaded(loaded, settings, page, monkeypatch):
    """Sync now loads the model before it reads the new mail. When that failed, the toast said only "Outlook
    synced: 2 new." in green: never that the mail was filed without a model, or why."""
    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync, overnight

    said = "CloseDesk couldn't load google/gemma-4-31b in LM Studio. The mail is filed without a model for now."

    def synced(*_args, **_kw):
        time.sleep(1)  # Outlook takes a moment: the page sees the sync running, then finish
        return {"kind": "outlook", "outlook": {"new": 2}, "message": "Outlook synced: 2 new.", "model_load": {"message": said, "failed": True}}

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(overnight, "outlook_run", synced)
    outlook_sync.connect(loaded, calendar=False)
    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Sync now')")
        page.wait_for_selector(".toast.error:has-text('Outlook synced: 2 new.')", timeout=20000)
        assert said in page.inner_text(".toast.error:has-text('Outlook synced: 2 new.')")


def test_sync_now_says_when_the_model_stopped_reading_the_new_mail(loaded, settings, page, monkeypatch):
    """A model that ran out of memory on every new email: Sync now's toast said only that Outlook synced and the
    model loaded, in green."""
    from liveserver import serving

    from controller_inbox import outlook_desktop, outlook_sync, overnight

    note = "Stopped reading: the local model ran out of memory on three messages in a row. Choose one in Settings."

    def synced(*_args, **_kw):
        time.sleep(1)  # the page sees the sync running, then finish
        return {
            "kind": "outlook", "outlook": {"new": 2}, "message": "Outlook synced: 2 new.", "model": "google/gemma-4-31b",
            "model_note": note, "model_load": {"message": "Loaded google/gemma-4-31b in LM Studio.", "failed": False},
        }

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(overnight, "outlook_run", synced)
    outlook_sync.connect(loaded, calendar=False)
    with serving(web.create_app(settings, loaded)) as base:
        page.set_viewport_size({"width": 1280, "height": 900})
        page.goto(f"{base}/app/settings#set-outlook")
        page.click("#set-outlook button:has-text('Sync now')")
        page.wait_for_selector(".toast.error:has-text('Outlook synced: 2 new.')", timeout=20000)
        assert note in page.inner_text(".toast.error:has-text('Outlook synced: 2 new.')")


def test_the_classic_page_shows_process_new_mail_with_a_failed_load_as_an_error(client):
    """Process new mail with a model LM Studio couldn't load showed as done, in green, and said "No local model was
    running" beside CloseDesk's own words that it had tried to load one."""
    said = "LM Studio couldn't load google/gemma-3-27b (Not enough memory). The mail is filed without a model for now."
    result = {"ingested": 0, "model": "", "model_note": said, "model_load": {"message": said, "failed": True}}
    job = client.app.state.job
    assert job.start(lambda progress: result)
    deadline = time.monotonic() + 5
    while job.snapshot()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    page = client.get("/").text.replace("&#39;", "'")
    assert '<section class="job error">' in page and said in page and page.count("couldn't load") == 1
    assert "No local model was running" not in page


def test_the_classic_page_says_once_that_mail_is_filed_without_a_model_after_a_load_failed_lately(client):
    """A second Process new mail soon after a failed load: the classic page said "No local model was running, so mail
    is filed from the script draft." beside CloseDesk's own words that the mail is filed without a model."""
    said = (
        "LM Studio couldn't load google/gemma-3-27b a little while ago, so the mail is filed without a model for now. "
        "Choose another in Settings → Local model, or load one in LM Studio."
    )
    result = {"ingested": 0, "model": "", "model_note": "No model loaded.", "model_load": {"message": said, "failed": False}}
    job = client.app.state.job
    assert job.start(lambda progress: result)
    deadline = time.monotonic() + 5
    while job.snapshot()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    page = client.get("/").text.replace("&#39;", "'")
    assert said in page and "No local model was running" not in page and page.count("without a model") == 1


def test_the_classic_page_says_what_a_sync_did_and_that_the_model_couldn_t_be_loaded(client):
    """The classic page showed a finished sync as "Processed. Read  new files", with none of what it said."""
    said = "CloseDesk couldn't load google/gemma-4-31b in LM Studio. The mail is filed without a model for now."
    result = {"kind": "outlook", "outlook": {"new": 2}, "message": "Outlook synced: 2 new.", "model_load": {"message": said, "failed": True}}
    job = client.app.state.job
    assert job.start(lambda progress: result, about={"kind": "outlook"})
    deadline = time.monotonic() + 5
    while job.snapshot()["state"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
    page = client.get("/").text
    assert "Outlook synced: 2 new." in page and said in page.replace("&#39;", "'")
    assert "Processed." not in page
