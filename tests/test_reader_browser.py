"""The workspace's reading pane in a real browser: what is typed about an email is never lost, the email and the list
beside it say the same thing, and its files' tables and pages say what they are."""

from __future__ import annotations

import io
import json
import re
import sys
import threading
import zipfile
from urllib.parse import parse_qs, urlsplit

import pytest
from openpyxl import Workbook

from controller_inbox import cost_codes, documents, ocr, services, web
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import DocumentType
from liveserver import serving
from msgfactory import PDF, XLSX, write_msg
from pdffactory import Text, build_pdf

INVOICE = "demo-inv-10482"
DRAFT = ".draft .draft-text"
MINE = "I changed this: do not pay before Friday."


def _drafted(page, site: str, email: str = INVOICE) -> str:
    """Open the email and have a reply drafted; returns the draft."""
    page.goto(f"{site}/app/mail/{email}")
    page.click(".rd-bar button:has-text('Draft reply')")
    page.wait_for_function(f"() => document.querySelector('{DRAFT}')?.value")
    return page.input_value(DRAFT)


def _mail_link(page) -> tuple[str, str, str]:
    """Where "Open in mail app" goes: the address, the subject and the words."""
    link = urlsplit(page.get_attribute(".draft a:has-text('Open in mail app')", "href"))
    # A plus is a plus in a mail link, not a space.
    query = parse_qs(link.query.replace("+", "%2B"), keep_blank_values=True)
    return link.path, query["subject"][0], query["body"][0]


# A reply being written -----------------------------------------------------------------------------------------------


def test_open_in_mail_app_opens_the_reply_as_it_was_edited(site, page):
    first = _drafted(page, site)
    address, subject, body = _mail_link(page)
    assert body.replace("\r\n", "\n") == first
    page.fill(DRAFT, f"{MINE}\nPO 55 & 56, 100% + tax?")
    assert _mail_link(page) == (address, subject, f"{MINE}\r\nPO 55 & 56, 100% + tax?")

    # Longer than a mail link can carry: cut between two characters, and said when it is opened.
    page.fill(DRAFT, "\N{SLIGHTLY SMILING FACE}" * 1600)
    assert _mail_link(page)[2] == "\N{SLIGHTLY SMILING FACE}" * 1500
    page.click(".draft a:has-text('Open in mail app')")
    assert "only the first 1,500 characters" in page.inner_text(".toast")


def test_a_reply_is_still_there_after_a_look_at_a_file_or_another_email(site, page):
    _drafted(page, site)
    page.fill(DRAFT, MINE)
    page.fill(".draft input", "yes, Friday")
    page.click(".file-more summary")
    page.click(".file a:has-text('Text')")
    page.wait_for_selector(".text-view")
    page.go_back()
    page.wait_for_selector(".draft")
    assert page.input_value(DRAFT) == MINE and page.input_value(".draft input") == "yes, Friday"

    # Another email has none of it, and it is here when this one is opened again.
    page.click('#rd-related a[href="/app/mail/demo-inv-10482-dup"]')
    page.wait_for_selector('.rd[data-email="demo-inv-10482-dup"]')
    assert page.locator(".draft").count() == 0
    page.go_back()
    page.wait_for_selector(f'.rd[data-email="{INVOICE}"] .draft')
    assert page.input_value(DRAFT) == MINE

    # Nor does loading the page again (after an update, say) lose it.
    page.reload()
    page.wait_for_selector(".draft")
    assert page.input_value(DRAFT) == MINE and _mail_link(page)[2] == MINE
    page.locator(".draft-note", has_text=re.compile(r"\w")).wait_for()


def test_draft_reply_again_goes_back_to_the_reply_already_open(site, page):
    _drafted(page, site)
    page.fill(DRAFT, MINE)
    asked = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith("/draft") else None)
    page.click(".rd-bar button:has-text('Draft reply')")
    assert page.evaluate(f"() => document.activeElement === document.querySelector('{DRAFT}')")
    page.wait_for_timeout(300)
    assert page.input_value(DRAFT) == MINE and asked == []


def test_redo_keeps_the_reply_until_the_new_one_has_come_and_can_be_undone(site, page):
    _drafted(page, site)
    page.fill(DRAFT, MINE)
    answers, waiting = [], threading.Event()

    def slowly(route):
        answers.append(route)
        waiting.set()

    page.route("**/draft", slowly)
    page.click(".draft button:has-text('Write it again')")
    page.wait_for_function("() => document.querySelector('.draft-note').textContent.startsWith('Writing')")
    # Nothing typed now could be written over: the box waits.
    assert page.input_value(DRAFT) == MINE and page.get_attribute(DRAFT, "readonly") is not None
    assert page.is_disabled(".draft button:has-text('Write it again')")
    answers.pop().fulfill(json={"mode": "model", "text": "A new draft.", "mailto": "mailto:a@b.com?subject=Re&body=A%20new%20draft.", "note": ""})
    page.wait_for_function(f"() => document.querySelector('{DRAFT}').value === 'A new draft.'")
    assert page.get_attribute(DRAFT, "readonly") is None
    page.click(".toast button:has-text('Undo')")
    assert page.input_value(DRAFT) == MINE and _mail_link(page)[2] == MINE

    # One that fails leaves it alone.
    page.click(".draft button:has-text('Write it again')")
    page.wait_for_function("() => document.querySelector('.draft-note').textContent.startsWith('Writing')")
    answers.pop().fulfill(status=500, json={"detail": "The model stopped."})
    page.wait_for_function("() => document.querySelector('.draft-note').textContent.startsWith('Couldn')")
    assert page.input_value(DRAFT) == MINE and page.is_enabled(".draft button:has-text('Write it again')")


def test_a_closed_reply_can_be_brought_back_and_does_not_come_back_by_itself(site, page):
    _drafted(page, site)
    page.fill(DRAFT, MINE)
    page.click(".draft button[aria-label='Close the draft']")
    assert page.locator(".draft").count() == 0
    page.click(".toast button:has-text('Undo')")
    assert page.input_value(DRAFT) == MINE
    page.click(".draft button[aria-label='Close the draft']")
    page.reload()
    page.wait_for_selector(".rd-subject")
    assert page.locator(".draft").count() == 0

    # Closed while a draft is being written: it stays closed when the draft comes.
    answers = []
    page.route("**/draft", lambda route: answers.append(route))
    page.click(".rd-bar button:has-text('Draft reply')")
    page.wait_for_selector(".draft")
    page.wait_for_function("() => document.querySelector('.draft .draft-text').placeholder")
    page.click(".draft button[aria-label='Close the draft']")
    answers.pop().fulfill(json={"mode": "model", "text": "Late.", "mailto": "", "note": ""})
    page.wait_for_timeout(300)
    page.reload()
    page.wait_for_selector(".rd-subject")
    assert page.locator(".draft").count() == 0


def test_a_reply_to_mail_since_held_as_fraud_waits_until_it_is_marked_safe(site, page):
    _drafted(page, site)
    page.fill(DRAFT, MINE)
    link = page.locator(".draft a", has_text="Open in mail app")
    assert link.is_visible()
    page.evaluate("document.querySelector('#rd-fraud').open = true")
    page.click("button:has-text('This is fraud')")
    alert = page.locator(".rd-alert.danger")
    alert.wait_for()
    # The reply isn't shown while the email is held, and the page says where it went.
    assert page.locator(".draft").count() == 0 and "put away" in alert.inner_text()
    page.click(".rd-bar button:has-text('Draft reply')")
    page.wait_for_selector(".draft.safety")
    assert link.is_hidden()

    # Marked safe, it is there again.
    page.click("#rd-fraud button:has-text('Not fraud')")
    page.click("dialog.sure button:has-text('OK')")
    alert.wait_for(state="detached")
    assert page.input_value(DRAFT) == MINE and link.is_visible()


# What was typed elsewhere in the email -------------------------------------------------------------------------------


@pytest.fixture
def coded(settings, loaded):
    """The sample mailbox with cost codes to choose from."""
    book = Workbook()
    book.active.append(["Description", "Cost Code"])
    for row in [("Freight and delivery", "1100.6420"), ("Warehouse supplies", "1100.6110"), ("Legal fees", "1100.7250")]:
        book.active.append(row)
    path = cost_codes.workbook_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    with serving(web.create_app(settings, loaded)) as base:
        yield base


def test_ticking_a_task_leaves_a_correction_codes_and_note_as_they_were(coded, page):
    page.goto(f"{coded}/app/mail/{INVOICE}")
    page.click("summary:has-text('Wrong category?')")
    page.select_option("select[aria-label='Correct category']", "payroll")
    page.fill("textarea[aria-label='Why was this wrong?']", "It is the payroll file.")
    page.click(".code-revise summary")
    boxes = page.locator(".code-pick input")
    for n in range(boxes.count()):
        boxes.nth(n).set_checked(True)
    page.evaluate("document.querySelector('#rd-fraud').open = true")
    page.fill("input[aria-label='Note for the fraud log']", "Called Dana.")

    def same():
        assert page.input_value("textarea[aria-label='Why was this wrong?']") == "It is the payroll file."
        assert page.input_value("select[aria-label='Correct category']") == "payroll"
        assert page.input_value("input[aria-label='Note for the fraud log']") == "Called Dana."
        assert page.locator(".code-pick input:checked").count() == boxes.count() == 3
        assert page.is_visible("textarea[aria-label='Why was this wrong?']") and page.is_visible(".code-list")

    same()
    page.click(".rd-tasks .task-check[aria-checked='false']")
    page.wait_for_selector(".rd-tasks .task-check[aria-checked='true']")
    same()
    # Nor does a look at the file lose them.
    page.click(".file-more summary")
    page.click(".file a:has-text('Text')")
    page.wait_for_selector(".text-view")
    page.go_back()
    page.wait_for_selector(".rd-tasks")
    same()

    # Saved: the form is empty and closed again.
    page.click("button:has-text('Save and learn')")
    page.wait_for_function("() => !document.querySelector('textarea[aria-label=\"Why was this wrong?\"]').value")
    assert not page.is_visible("textarea[aria-label='Why was this wrong?']")


@pytest.mark.parametrize("fold", [".file-more", ".code-revise", "#rd-fraud", "details:has(> summary:has-text('Wrong category?'))"])
def test_a_part_opened_just_as_the_email_is_drawn_again_stays_open(coded, page, fold):
    """The browser says a part was opened a moment after it was. The email drawn again in that moment closed it."""
    page.goto(f"{coded}/app/mail/{INVOICE}")
    page.wait_for_selector(fold)
    # Its word of it comes too late here, always.
    page.evaluate("window.addEventListener('toggle', (event) => event.isTrusted && event.stopImmediatePropagation(), true)")
    page.locator(f"{fold} > summary").first.click()
    page.click(".rd-tasks .task-check[aria-checked='false']")
    page.wait_for_selector(".rd-tasks .task-check[aria-checked='true']")
    assert page.locator(fold).first.evaluate("(one) => one.open")


# The email and the list beside it say the same -----------------------------------------------------------------------


def _check_now(page):
    """What the page does when its tab is shown again: ask how things are."""
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def test_the_open_email_follows_a_change_made_elsewhere(site, page, loaded, settings):
    page.goto(f"{site}/app/mail/demo-fyi?in=all")
    page.wait_for_selector(".rd-tags")
    page.click("summary:has-text('Wrong category?')")
    page.fill("textarea[aria-label='Why was this wrong?']", "Half a rea")
    services.correct_category(loaded, settings, "demo-fyi", DocumentType.PAYROLL.value, "It is payroll.")
    _check_now(page)
    page.locator(".rd-tags .rd-tag", has_text="Payroll").wait_for()
    # What was being typed is there, with the cursor where it was.
    page.keyboard.type("son")
    assert page.input_value("textarea[aria-label='Why was this wrong?']") == "Half a reason"


def test_a_warning_found_while_the_email_is_open_shows_on_it(site, page, loaded, settings):
    page.goto(f"{site}/app/mail/demo-fyi?in=all")
    page.wait_for_selector(".rd-tags")
    assert page.locator(".rd-alert").count() == 0
    services.fraud_verdict(loaded, settings, "demo-fyi", "fraud:email", "Reported from another tab")
    _check_now(page)
    page.locator(".rd-alert.danger").wait_for()


def test_the_list_follows_a_change_made_in_the_email(site, page):
    # The same folder, so no count changes. Opened by its own address, as from a Related row.
    page.goto(f"{site}/app/mail/demo-tax")
    row = page.locator('#list .item[data-key="demo-tax"]')
    row.wait_for()
    assert "Payroll" not in row.inner_text()
    page.click("summary:has-text('Wrong category?')")
    page.select_option("select[aria-label='Correct category']", "payroll")
    page.fill("textarea[aria-label='Why was this wrong?']", "It is the payroll file.")
    with page.expect_response("**/category"):
        page.click("button:has-text('Save and learn')")
    page.locator('#list .item[data-key="demo-tax"]', has_text="Payroll").wait_for(timeout=5000)


# Files ---------------------------------------------------------------------------------------------------------------


@pytest.fixture
def files(settings, store):
    """One email with a three-page invoice, a long sheet, a zip, an empty file and a program; gives the site and the
    files' numbers."""
    pages = [[Text(54, 740, f"Harbor Lines page {n}", size=16)] for n in range(1, 4)]
    pages[1] += [Text(380, 700, "Settle", size=10), Text(558, 700, "$600.00", size=10, right=True)]
    pages[1] += [Text(54, 640, "Item"), Text(300, 640, "Qty"), Text(500, 640, "Amount")]
    for n, (item, qty, amount) in enumerate([("Beams", "4", "250.00"), ("Bolts", "90", "150.00"), ("Delivery", "1", "200.00")]):
        pages[1] += [Text(54, 620 - 18 * n, item), Text(300, 620 - 18 * n, qty), Text(500, 620 - 18 * n, amount)]
    book, out = Workbook(), io.BytesIO()
    book.active.append(["Vendor", "Invoice", "Amount"])
    for n in range(documents.MAX_ROWS + 1500):
        book.active.append([f"Vendor {n}", f"INV-{n}", 10])
    book.save(out)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("inside.pdf", build_pdf([[Text(54, 740, "Came in a zip")]]))
    settings.ensure_data_dir()
    write_msg(
        settings.inbox_incoming / "files.msg", "Files for September", "Attached.", sender_name="Maya Chen", sender_email="maya@taz.com",
        attachments=[("invoice.pdf", build_pdf(pages), PDF), ("GL.xlsx", out.getvalue(), XLSX), ("pack.zip", packed.getvalue(), "application/zip"),
                     ("empty.pdf", b"", PDF), ("setup.exe", b"MZ" + bytes(4000), "application/octet-stream")],
    )
    [email] = ingest_folder(store, settings)
    with serving(web.create_app(settings, store)) as base:
        yield f"{base}/app/mail/{email.id}", {att.filename.split(":")[-1].split("/")[-1]: n for n, att in enumerate(email.attachments, 1)}


def test_a_long_sheet_says_how_much_of_it_was_read(files, page):
    address, n = files
    page.goto(f"{address}/file/{n['GL.xlsx']}?tab=tables")
    card = page.locator(".tbl")
    card.wait_for()
    said = card.inner_text()
    left = int(re.search(r"([\d,]+) more rows of this table were not read", said).group(1).replace(",", ""))
    assert left >= 1500 and said.count("were not read") == 2, "above the rows and after the last one"
    assert "Only part was read" in said and "No printed totals" not in said and re.search(r"first \d+ rows", said)
    top = page.inner_text(".tbls-sum")
    assert "Only part of 1 table was read" in top and "exactly as read" not in top and "printed totals" not in top


def test_the_page_tab_comes_back_to_the_page_it_was_on(files, page):
    address, n = files
    page.goto(f"{address}/file/{n['invoice.pdf']}?tab=page")
    page.locator(".pv-where", has_text="Page 1 of 3").wait_for()
    page.click("button[aria-label='Next page']")
    where = page.locator(".pv-where", has_text="Page 2 of 3")
    where.wait_for()
    page.click(".tab:has-text('Text')")
    page.wait_for_selector(".text-view")
    page.click(".tab:has-text('Page')")
    where.wait_for()
    page.reload()
    where.wait_for()


def test_an_opened_tables_buttons_sit_side_by_side_at_the_right(files, page):
    address, n = files
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(f"{address}/file/{n['invoice.pdf']}?tab=page")
    page.locator(".pv-where", has_text="Page 1 of 3").wait_for()
    page.click("button[aria-label='Next page']")
    page.click(".pv-chip")
    acts = page.locator(".pv-panel-acts button")
    assert acts.count() == 2
    first, last, panel = acts.nth(0).bounding_box(), acts.nth(1).bounding_box(), page.locator(".pv-panel").bounding_box()
    assert first["x"] + first["width"] <= last["x"] and abs((first["y"] + first["height"] / 2) - (last["y"] + last["height"] / 2)) < 3
    assert panel["x"] + panel["width"] - (last["x"] + last["width"]) < 16


def test_a_field_taught_on_the_page_is_marked_in_its_key_details(files, page):
    address, n = files
    page.goto(f"{address}/file/{n['invoice.pdf']}?tab=page")
    page.locator(".pv-where", has_text="Page 1 of 3").wait_for()
    page.click("button[aria-label='Next page']")
    page.locator(".pv-where", has_text="Page 2 of 3").wait_for()
    page.locator(".pv-box[aria-label='$600.00']").wait_for()
    reply = page.evaluate(
        """async (url) => {
          const box = document.querySelector(".pv-box[aria-label='$600.00']").style;
          const part = (name) => parseFloat(box[name]) / 100;
          const body = { kind: "field", field: "total", box: { x: part("left"), y: part("top"), w: part("width"), h: part("height") } };
          const answer = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-CloseDesk": "1" }, body: JSON.stringify(body) });
          return answer.text();
        }""",
        f"/api/mail/{address.rsplit('/', 1)[1]}/files/{n['invoice.pdf']}/pages/2/fixes",
    )
    assert "$600.00" in json.loads(reply)["message"]
    page.reload()
    total = page.locator(".pv-field[data-label='Total due']")
    total.wait_for()
    assert "$600.00" in total.inner_text() and "taught" in total.inner_text()


def test_a_zipped_file_opens_and_an_empty_one_says_so(files, page):
    address, _n = files
    page.goto(address)
    card = page.locator(".file")
    zipped = card.filter(has_text="inside.pdf")
    zipped.wait_for()
    assert "Came in pack.zip" in zipped.inner_text()
    for name in ("Preview", "Page", "Download"):
        assert zipped.locator(f".file-actions a:has-text('{name}')").count() == 1, name
    empty = card.filter(has_text="empty.pdf").inner_text()
    assert "This file is empty (0 bytes)" in empty and "scan" not in empty.lower() and "Preview" not in empty
    assert "scan" not in card.filter(has_text="setup.exe").inner_text().lower()
    zipped.locator(".file-more summary").click()
    zipped.locator("a:has-text('Page')").click()
    page.locator(".pv-where", has_text="Page 1 of 1").wait_for()
    # So short a PDF is read as a scan is. The OCR reader isn't built for Python 3.13 and up (pyproject.toml leaves it
    # out there), and the page then says why it shows no boxes. Everywhere else they must be there.
    if sys.version_info >= (3, 13) and not ocr.engine_name():
        page.locator(".pv", has_text="isn't built for this version of Python").first.wait_for()
    else:
        page.locator(".pv-box[aria-label='Came in a zip']").wait_for()


def test_what_the_keyboard_reaches_going_back_up_is_not_under_the_bar(site, page):
    """A small laptop at 200%: the bar stays at the top of the pane, and Shift+Tab went to controls hidden under it."""
    page.set_viewport_size({"width": 683, "height": 384})
    _drafted(page, site)
    # The reply box glides into view: a slow computer is still gliding, and would carry the pane on past the key press.
    page.locator(".reader-pane").evaluate(
        """pane => new Promise(done => { let was = -1, still = 0; const look = () => {
          still = pane.scrollTop === was ? still + 1 : 0; was = pane.scrollTop; still < 10 ? requestAnimationFrame(look) : done(); }; look(); })"""
    )
    page.focus("#reader .rd-tasks button, #reader .rd-tasks a, #reader summary >> nth=0")
    page.locator(".reader-pane").evaluate("pane => pane.scrollTop = 420")
    hidden = []
    for _ in range(14):
        page.keyboard.press("Shift+Tab")
        covered = page.evaluate(
            """() => {
              const at = document.activeElement, bar = document.querySelector('.reader-pane .rd-bar');
              if (!at.closest('.reader-pane') || bar.contains(at)) return null;
              const top = at.getBoundingClientRect().top;
              return top < bar.getBoundingClientRect().bottom ? (at.getAttribute('aria-label') || at.textContent || at.tagName) : null;
            }"""
        )
        if covered:
            hidden.append(covered)
    assert hidden == []


def test_in_a_low_window_the_message_starts_on_the_first_screen(site, page):
    """A 1366x768 laptop at 200%: the buttons and "4 of 13" are one row, and a bill's message starts under its task."""
    page.set_viewport_size({"width": 683, "height": 384})
    page.goto(f"{site}/app/mail/{INVOICE}")
    page.wait_for_selector(".rd-pos:not([hidden]) .rd-pos-text:text-matches('of')")
    rows = page.evaluate("[...document.querySelectorAll('.rd-bar > :not([hidden], .rd-bar-gap)')].map(one => { const box = one.getBoundingClientRect(); return Math.round(box.top + box.height / 2); })")
    assert max(rows) - min(rows) <= 2, rows
    page.get_by_role("button", name="Open in Outlook").wait_for()  # a sign to look at, words to hear
    first = page.evaluate("(() => { const all = document.createRange(); all.selectNodeContents(document.querySelector('.rd-body')); return all.getClientRects()[0].bottom; })()")
    assert first < 384, first
    # A held email's warning is whole on that screen too.
    page.goto(f"{site}/app/mail/demo-bec-wire")
    warning = page.locator(".rd-alert.danger")
    warning.wait_for()
    assert warning.evaluate("one => one.getBoundingClientRect().bottom") < 384
