"""Payment runs in a real browser: ticking, "due by", the sum, the page to print, marking paid and its undo, the keyboard
and a phone's width."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox import services
from controller_inbox.extract import extract_fields
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.web import create_app
from liveserver import chromium_path, serving

pytestmark = [pytest.mark.browser, pytest.mark.skipif(chromium_path() is None, reason="no Chromium on this machine")]
NOW = datetime.now(timezone.utc).replace(hour=12)


def _add(store, settings, number, amount, days, name="Harbor Packaging", sender="ap@harbor.example", mail=""):
    due = services.board_day(store, settings) + timedelta(days=days)
    return process_message(RawMessage(
        id=mail or f"m-{number}", subject=f"Invoice {number}", sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=1),
        body_text=f"Invoice number: {number}\nAmount due: {amount}\nDue date: {due:%B %d, %Y}\n", body_preview="",
        has_attachments=False, internet_message_id=f"<{number}@x>"), store, settings, now=NOW)


@pytest.fixture
def filled(store, settings):
    def add(*bill):
        return _add(store, settings, *bill)

    add("HP-1", "$1,100.10", 0)
    add("HP-2", "$200.20", 1)
    add("GB-7", "£80.00", 2, "Thames Paper", "ar@thames.example")
    add("LATE-9", "$5.00", 40, "Summit Tools", "ar@summit.example")
    bad = add("BAD-1", "$9,000.00", 0, "Mallory Supply", "pay@mallory.example")
    store.change_email(bad.id, lambda one: one.flags.append("fraud_risk"))
    return store


@pytest.fixture
def url(filled, settings):
    with serving(create_app(settings, filled)) as address:
        yield address


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path(), args=["--no-sandbox"])
        opened = browser.new_page(viewport={"width": 1366, "height": 768})
        opened.set_default_timeout(10_000)
        opened.wrong = []
        opened.on("pageerror", lambda error: opened.wrong.append(str(error)))
        yield opened
        assert opened.wrong == []
        browser.close()


def _choose(page, url):
    page.goto(url + "/app/pay-run")
    page.wait_for_selector(".pr-row")


def _by(page, days):
    page.locator("#pr-day").fill((datetime.fromisoformat(page.evaluate("fetch('/api/pay-runs', {headers: {'X-CloseDesk': '1'}}).then(r => r.json()).then(d => d.today)")) + timedelta(days=days)).date().isoformat())
    page.get_by_role("button", name="Tick these").click()


def test_from_bills_to_pay_to_paid_and_undone(page, url, filled):
    page.goto(url + "/app/bills")
    page.get_by_role("link", name="Make a payment run").first.click()
    page.wait_for_selector(".pr-row")
    assert "BAD-1" not in page.locator(".pay-run").inner_text() and "1 bill held as possible payment fraud" in page.locator(".pay-run").inner_text()
    _by(page, 2)
    assert page.locator(".pr-total").inner_text() == "$1,300.30 + £80.00 in 3 bills" and "3 bills due by then are ticked" in page.locator(".pr-status").inner_text()
    page.get_by_role("checkbox", name="Thames Paper").uncheck()
    assert page.locator(".pr-total").inner_text() == "$1,300.30 in 2 bills"
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    assert page.locator(".pay-run h1").inner_text() == "$1,300.30 in 2 bills"
    page.get_by_role("button", name="Mark these 2 bills paid").click()
    page.get_by_role("button", name="Undo: put its bills back to pay").wait_for()
    assert filled.is_done("m-HP-1") and filled.is_done("m-HP-2") and not filled.is_done("m-GB-7")
    page.locator("#toasts").get_by_role("button", name="Undo").click()
    page.get_by_role("button", name="Mark these 2 bills paid").wait_for()
    assert not filled.is_done("m-HP-1") and not filled.is_done("m-HP-2")
    page.goto(url + "/app/bills")
    page.wait_for_selector(".kind-bill")
    assert page.get_by_text("In payment run 1").count() == 2
    page.goto(url + "/app/pay-run")
    page.locator(".pr-runs a").click()
    page.wait_for_selector(".pr-file")


def test_with_the_keys_alone(page, url, filled):
    _choose(page, url)
    page.get_by_role("checkbox", name="HP-1").focus()
    page.keyboard.press("Space")
    assert page.locator(".pr-total").inner_text() == "$1,100.10 in 1 bill"
    page.get_by_role("button", name="Make the page to approve").focus()
    page.keyboard.press("Enter")
    page.wait_for_selector(".pr-file")
    page.get_by_role("button", name="Mark this bill paid").focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Undo: put its bills back to pay").wait_for()
    page.keyboard.press("z")
    page.get_by_role("button", name="Mark this bill paid").wait_for()
    assert not filled.is_done("m-HP-1")


def test_the_ticks_stay_through_a_reload_and_a_look_at_a_bill(page, url):
    _choose(page, url)
    page.get_by_role("checkbox", name="HP-2").check()
    page.reload()
    page.wait_for_selector(".pr-row")
    assert page.locator(".pr-total").inner_text() == "$200.20 in 1 bill"
    page.locator(".pr-row a", has_text="Harbor Packaging").first.click()
    page.wait_for_selector(".rd[data-email]")
    page.keyboard.press("Escape")
    page.wait_for_selector(".pr-row")
    assert page.locator(".pr-total").inner_text() == "$200.20 in 1 bill"


def test_nothing_ticked_makes_no_run(page, url, filled):
    _choose(page, url)
    page.get_by_role("button", name="Make the page to approve").click(force=True)
    page.wait_for_timeout(200)
    assert filled.pay_runs() == []


def test_a_change_elsewhere_stops_the_marking_and_shows_it(page, url, filled, settings):
    _choose(page, url)
    _by(page, 2)
    page.get_by_role("button", name="Make the page to approve").click()
    button = page.get_by_role("button", name="Mark these 3 bills paid")
    button.wait_for()
    filled.change_email("m-HP-2", lambda one: one.flags.append("fraud_risk"))
    button.evaluate("button => button.click()")  # at once, before the page hears of it by itself
    page.wait_for_selector(".pr-out")
    assert "Now held as possible payment fraud" in page.locator(".pr-out").inner_text() and not filled.is_done("m-HP-1")
    assert page.locator(".pay-run h1").inner_text() == "$1,100.10 + £80.00 in 2 bills"


@pytest.mark.parametrize("width", [360, 900])
def test_a_narrow_window_cuts_nothing_off(page, url, width):
    page.set_viewport_size({"width": width, "height": 700})
    _choose(page, url)
    _by(page, 60)
    wide = "() => [document.documentElement, ...document.querySelectorAll('.page, .pr-row, .pr-foot')].some(el => el.scrollWidth > el.clientWidth + 1)"
    assert not page.evaluate(wide)
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    assert not page.evaluate(wide)
    page.goto(url + "/pay-run/1")
    assert not page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")


def test_the_printed_page_has_all_of_it(page, url):
    _choose(page, url)
    _by(page, 60)
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    page.goto(url + "/pay-run/1")
    page.emulate_media(media="print")
    text = page.locator("body").inner_text()
    assert "To print this page" not in text and "Approved by" in text and "$1,305.30 + £80.00 in 4 bills" in text and "BAD-1" not in text
    assert len(page.pdf(format="A4")) > 1000


def _new_mail(page, store, settings, *bill):
    """A bill comes in, and the page hears of it as it does by itself every few seconds."""
    _add(store, settings, *bill)
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.locator(".pr-row", has_text=bill[0]).wait_for()


def _run_of(page, days=2):
    _by(page, days)
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")


def test_a_bill_that_comes_in_moves_neither_the_keys_nor_the_row_nor_the_day(page, url, filled, settings):
    for i in range(12):
        _add(filled, settings, f"ZZ-{i}", "$10.00", 50 + i)
    page.set_viewport_size({"width": 1100, "height": 500})
    _choose(page, url)
    page.locator("#pr-day").fill("2031-03-01")
    box = page.get_by_role("checkbox", name="ZZ-5")
    box.focus()
    page.wait_for_function("!document.querySelector('.pay-run.enter')")  # the page has come to rest
    was = box.bounding_box()["y"]
    _new_mail(page, filled, settings, "NEW-1", "$7.00", 0, "Avery Freight", "ar@avery.example")
    assert "ZZ-5" in page.evaluate("document.activeElement.getAttribute('aria-label')")
    assert abs(page.get_by_role("checkbox", name="ZZ-5").bounding_box()["y"] - was) < 2
    assert page.locator("#pr-day").input_value() == "2031-03-01"
    page.keyboard.press("Space")
    assert page.locator(".pr-total").inner_text() == "$10.00 in 1 bill"


@pytest.mark.parametrize("width", [700, 1280])
def test_a_double_click_marks_the_bills_paid_and_leaves_them_so(page, url, filled, width):
    page.set_viewport_size({"width": width, "height": 800})
    _choose(page, url)
    _run_of(page)
    # The second click falls on the Undo as soon as it is drawn there, however slow the computer is.
    page.evaluate("""() => {
        window.again = 0;
        new MutationObserver((_, looks) => {
            const undo = [...document.querySelectorAll("button")].find((button) => button.textContent.includes("Undo: put its bills back"));
            if (!undo) return;
            looks.disconnect();
            setTimeout(() => { undo.dispatchEvent(new MouseEvent("click", {bubbles: true, detail: 1})); window.again += 1; }, 0);
        }).observe(document.body, {childList: true, subtree: true});
    }""")
    page.get_by_role("button", name="Mark these 3 bills paid").click()
    undo = page.get_by_role("button", name="Undo: put its bills back to pay")
    page.wait_for_function("window.again === 1")
    page.wait_for_timeout(900)
    assert filled.pay_run(1)["state"] == "paid" and filled.is_done("m-HP-1")
    undo.click()
    page.get_by_role("button", name="Mark these 3 bills paid").wait_for()


def test_ticks_not_saved_say_so_and_never_replace_a_run_changed_since(page, url, filled):
    _choose(page, url)
    _run_of(page)
    page.get_by_role("link", name="Change its bills").click()
    page.get_by_role("checkbox", name="HP-1").uncheck()
    page.get_by_role("link", name="← Payment run 1").click()
    page.wait_for_selector(".pr-file")
    page.get_by_role("link", name="Change its bills").click()
    page.wait_for_selector(".pr-foot")
    assert "Not saved yet" in page.locator(".pr-foot").inner_text() and not page.get_by_role("checkbox", name="HP-1").is_checked()
    page.get_by_role("button", name="Tick the run's own bills again").click()
    assert page.get_by_role("checkbox", name="HP-1").is_checked() and "Not saved yet" not in page.locator(".pr-foot").inner_text()
    page.get_by_role("checkbox", name="HP-1").uncheck()
    # Another window gives the run one more bill.
    changed = page.evaluate("""async () => {
        const head = {"X-CloseDesk": "1", "Content-Type": "application/json"};
        const data = await (await fetch("/api/pay-runs?run=1", {headers: head})).json();
        const bills = data.groups.flatMap((group) => group.bills);
        return (await fetch("/api/pay-runs", {method: "POST", headers: head, body: JSON.stringify({run: 1, bills})})).status;
    }""")
    assert changed == 200
    page.get_by_role("button", name="Save this run").click()
    page.locator(".toast.error", has_text="changed in another window").wait_for()
    page.wait_for_function("document.querySelectorAll('.pr-tick input:checked').length === 4")
    assert len(filled.pay_run(1)["bills"]) == 4


def test_a_bill_no_longer_ticked_is_named_until_it_is_ticked_again(page, url, filled, settings):
    _choose(page, url)
    page.get_by_role("checkbox", name="HP-2").check()
    _add(filled, settings, "HP-2", "$999.00", 1)
    _new_mail(page, filled, settings, "NEW-1", "$7.00", 30)
    _new_mail(page, filled, settings, "NEW-2", "$7.00", 31)
    note = page.locator(".pr-note", has_text="No longer ticked")
    assert "Harbor Packaging HP-2" in note.inner_text()
    page.get_by_role("checkbox", name="HP-2").first.check()
    _new_mail(page, filled, settings, "NEW-3", "$7.00", 32)
    assert note.count() == 0


def test_cleared_ticks_come_back(page, url):
    _choose(page, url)
    _by(page, 2)
    page.get_by_role("button", name="Clear all ticks").click()
    assert page.locator(".pr-total").inner_text() == "No bill ticked yet"
    page.locator("#toasts").get_by_role("button", name="Undo").click()
    page.wait_for_function("document.querySelector('.pr-total').innerText === '$1,300.30 + £80.00 in 3 bills'")


def test_back_from_a_bill_is_where_the_list_was(page, url, filled, settings):
    for i in range(20):
        _add(filled, settings, f"ZZ-{i}", "$10.00", 50 + i, f"Vendor {i}", f"ar@v{i}.example")
    _choose(page, url)
    link = page.locator(".pr-row a", has_text="Vendor 15")
    link.scroll_into_view_if_needed()
    was = page.evaluate("document.querySelector('.pay-run').parentElement.scrollTop")
    assert was > 200
    link.click()
    page.wait_for_selector(".rd[data-email]")
    page.go_back()
    page.wait_for_selector(".pr-row")
    page.wait_for_function("was => Math.abs(document.querySelector('.pay-run').parentElement.scrollTop - was) < 3", arg=was)


def test_yen_read_the_same_where_they_are_chosen_and_in_the_run(page, url, filled, settings):
    _add(filled, settings, "TK-1", "JPY 120,000", 1, "Kanda Paper", "ar@kanda.example")
    _choose(page, url)
    page.get_by_role("checkbox", name="TK-1").check()
    said = page.locator(".pr-total").inner_text()
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    assert page.locator(".pay-run h1").inner_text() == said and "120,000 in 1 bill" in said


def test_on_a_phone_the_keys_are_never_behind_the_sum_and_the_page_to_print_can_be_read(page, url, filled, settings):
    for i in range(12):
        _add(filled, settings, f"ZZ-{i}", "$10.00", 50 + i, f"Vendor {i}", f"ar@v{i}.example")
    page.set_viewport_size({"width": 360, "height": 700})
    _choose(page, url)
    page.get_by_role("checkbox").first.focus()
    for _ in range(20):
        page.keyboard.press("Tab")
        assert page.evaluate("""() => {
            const at = document.activeElement, foot = document.querySelector('.pr-foot');
            return foot.contains(at) || at.getBoundingClientRect().bottom <= foot.getBoundingClientRect().top + 1;
        }"""), page.evaluate("document.activeElement.outerHTML.slice(0, 200)")
    _run_of(page, 100)
    page.goto(url + "/pay-run/1")
    assert page.locator("tbody td b").first.bounding_box()["height"] < 45 and not page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
    # Each amount is in sight without a move sideways, beside its own vendor.
    for row in page.locator("tbody tr").all():
        vendor, amount = row.locator("td b").first.bounding_box(), row.locator("td.num").bounding_box()
        assert amount["x"] >= vendor["x"] + vendor["width"] and amount["x"] + amount["width"] <= 360 and abs(amount["y"] - row.bounding_box()["y"]) < 8


@pytest.mark.parametrize("answer", ["saved", "refused"])
def test_a_slow_save_does_not_take_over_the_page_opened_meanwhile(page, url, answer):
    _choose(page, url)
    _by(page, 2)
    waiting = []
    page.route("**/api/pay-runs", lambda route: waiting.append(route) if route.request.method == "POST" else route.continue_())
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_function("document.querySelector('.pr-tick input').disabled")
    page.locator(".pr-row a", has_text="Thames Paper").click()
    page.wait_for_selector(".rd[data-email]")
    if answer == "saved":
        waiting[0].continue_()
    else:
        waiting[0].fulfill(status=400, json={"detail": "Look again."})
    page.locator("#toasts .toast", has_text="Payment run 1 is saved" if answer == "saved" else "Look again").wait_for()
    page.wait_for_timeout(300)
    assert page.locator(".rd[data-email]").count() == 1 and "/mail/" in page.url


def test_back_after_changing_a_run_leaves_it_at_once(page, url):
    _choose(page, url)
    _run_of(page)
    page.goto(url + "/app/pay-run")
    page.locator(".pr-runs a").click()
    page.get_by_role("link", name="Change its bills").click()
    page.get_by_role("checkbox", name="GB-7").uncheck()
    page.get_by_role("button", name="Save this run").click()
    page.wait_for_selector(".pr-file")
    assert page.locator(".pay-run h1").inner_text() == "$1,300.30 in 2 bills" and page.url.endswith("/app/pay-run?run=1")
    page.go_back()
    page.wait_for_selector(".pr-runs")
    assert page.url.endswith("/app/pay-run")


def test_the_search_box_finds_the_payment_runs(page, url):
    page.goto(url + "/app")
    page.wait_for_selector(".rail")
    page.keyboard.press("Control+k")
    page.keyboard.type("payment run")
    page.get_by_role("option", name="Payment runs").click()
    page.wait_for_selector(".pay-run .pr-row")


def test_the_mark_beside_the_held_note_stands_in_its_line(page, url):
    _choose(page, url)
    note = page.locator(".pr-note", has_text="possible payment fraud")
    assert note.locator(".ic").evaluate("el => getComputedStyle(el).display") == "inline-block" and note.bounding_box()["height"] < 30


def test_terms_are_said_beside_the_day_and_the_bill_is_ticked(page, url, filled, settings):
    email = _add(filled, settings, "NT-1", "$10.00", 1, "Avery Freight", "ar@avery.example")

    def terms(one):
        one.body_text = f"Invoice number: NT-1\nAmount due: $10.00\nTerms: Net 30\nInvoice date: {NOW - timedelta(days=29):%m/%d/%Y}\n"
        one.extracted = extract_fields(one.body_text, as_of=NOW.date())

    filled.change_email(email.id, terms)
    _choose(page, url)
    _by(page, 2)
    assert page.get_by_role("checkbox", name="NT-1").is_checked() and "something to check" not in page.locator(".pr-status").inner_text()
    assert "Net 30" in page.locator(".pr-row", has_text="NT-1").locator(".pr-due").inner_text()


def test_none_ticked_by_a_day_counts_no_more(page, url, filled):
    filled.change_email("m-HP-1", lambda one: one.flags.append("bank_change_caution"))
    _choose(page, url)
    _by(page, 0)
    assert page.locator(".pr-status").inner_text() == "No bill due by then was ticked. 1 has something to check first: tick it yourself."


def test_a_bill_that_reads_otherwise_is_not_ticked_when_the_run_is_changed(page, url, filled):
    _choose(page, url)
    _run_of(page)

    def dearer(one):
        one.body_text = one.body_text.replace("$200.20", "$900.00")
        one.extracted = extract_fields(one.body_text, as_of=NOW.date())

    filled.change_email("m-HP-2", dearer)
    page.goto(url + "/app/pay-run?run=1&change=1")
    page.wait_for_selector(".pr-row")
    assert not page.get_by_role("checkbox", name="HP-2").is_checked()
    assert "Harbor Packaging HP-2" in page.locator(".pr-note", has_text="No longer ticked").inner_text()


def test_a_run_with_nothing_left_does_not_ask_to_be_paid(page, url, filled, settings):
    _choose(page, url)
    page.get_by_role("checkbox", name="HP-1").check()
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    services.mark_bill(filled, settings, "m-HP-1", "", "done", services.board_day(filled, settings))
    page.reload()
    page.wait_for_selector(".pr-out")
    text = page.locator(".pay-run").inner_text()
    assert "Nothing in this run can be paid now" in text and "pay in your bank" not in text and "on file" not in text


def test_a_saving_does_not_squeeze_the_printed_table(page, url, filled, settings):
    _choose(page, url)
    _run_of(page, 60)
    page.goto(url + "/pay-run/1")
    wide = "document.querySelector('td.num').offsetWidth"
    was = page.evaluate(wide)
    email = filled.get_email("m-HP-1")
    last = services.board_day(filled, settings) + timedelta(days=9)
    filled.change_email(email.id, lambda one: setattr(one, "body_text", f"{one.body_text}Pay by {last:%m/%d/%Y} and take $24.00 off\n"))
    page.reload()
    assert "$24.00 off if paid by" in page.locator("tbody").inner_text()
    assert page.evaluate(wide) < was + 20


def test_each_printed_sheet_says_which_run_it_is(page, url):
    _choose(page, url)
    _run_of(page)
    page.goto(url + "/pay-run/1")
    assert not page.locator(".again").first.is_visible()
    page.emulate_media(media="print")
    assert page.locator("thead .again").first.inner_text().startswith("Payment run 1, made ")
    assert "Payment run 1: $1,300.30 + £80.00 in 3 bills" in page.locator(".approve").inner_text()


def test_the_email_of_a_bill_in_a_run_leads_to_the_run(page, url):
    _choose(page, url)
    _run_of(page)
    page.goto(url + "/app/mail/m-HP-1")
    page.get_by_role("link", name="In payment run 1, not paid yet").click()
    page.wait_for_selector(".pr-file")


def test_done_with_a_key_goes_back_to_the_run_and_its_new_sum(page, url, filled):
    """Not on to the next email of a list that was never opened."""
    page.goto(url + "/app/folder/important")
    page.wait_for_selector(".item")
    _choose(page, url)
    _run_of(page)
    page.goto(url + "/app/pay-run?run=1")
    page.locator(".pr-row a", has_text="Harbor Packaging").first.click()
    page.wait_for_selector(".rd[data-email='m-HP-1']")
    page.wait_for_function("document.querySelectorAll('.item').length > 1")
    page.locator(".rd-subject").first.focus()
    page.keyboard.press("e")

    page.wait_for_function("document.querySelector('.pay-run h1')?.innerText === '$200.20 + £80.00 in 2 bills'")
    assert page.url.endswith("/app/pay-run?run=1") and filled.is_done("m-HP-1")
    page.keyboard.press("z")
    page.wait_for_function("document.querySelector('.pay-run h1')?.innerText === '$1,300.30 + £80.00 in 3 bills'")


def test_dinars_read_the_same_where_they_are_chosen_and_in_the_run(page, url, filled, settings):
    _add(filled, settings, "KW-1", "KWD 1,250.125", 1, "Gulf Paper", "ar@gulf.example")
    _add(filled, settings, "KW-2", "KWD 0.380", 1, "Gulf Paper", "ar@gulf.example")
    _choose(page, url)
    page.get_by_role("checkbox", name="KW-1").check()
    page.get_by_role("checkbox", name="KW-2").check()
    assert page.locator(".pr-total").inner_text() == "KWD 1,250.505 in 2 bills"
    page.get_by_role("button", name="Make the page to approve").click()
    page.wait_for_selector(".pr-file")
    assert page.locator(".pay-run h1").inner_text() == "KWD 1,250.505 in 2 bills"


def test_a_bill_kept_to_pay_from_its_run_is_in_the_sum_again(page, url, filled):
    _choose(page, url)
    _run_of(page)
    page.goto(url + "/app/pay-run?run=1")
    page.locator(".pr-row a", has_text="Harbor Packaging").first.click()
    page.wait_for_selector(".rd[data-email='m-HP-1']")
    page.locator("#reader").get_by_role("button", name="Done", exact=True).click()
    page.get_by_role("button", name="Keep it to pay").wait_for()
    if not page.url.endswith("/app/pay-run?run=1"):
        page.go_back()
    page.wait_for_function("document.querySelector('.pay-run h1')?.innerText === '$200.20 + £80.00 in 2 bills'")
    page.get_by_role("button", name="Keep it to pay").click()
    page.wait_for_function("document.querySelector('.pay-run h1')?.innerText === '$1,300.30 + £80.00 in 3 bills'")


def test_the_search_box_gives_the_keys_to_the_page(page, url):
    page.goto(url + "/app/bills")
    page.wait_for_selector(".kind-bill")
    page.keyboard.press("Control+k")
    page.keyboard.type("payment run")
    page.keyboard.press("Enter")
    page.wait_for_selector(".pr-row")
    page.wait_for_function("document.activeElement?.closest('.pay-run h1')")


def test_a_run_another_window_closed_shows_the_way_to_it(page, url, filled):
    """"Try again" could never work: the bills of a run that isn't open can't be changed."""
    _choose(page, url)
    _run_of(page)
    page.get_by_role("link", name="Change its bills").click()
    page.get_by_role("checkbox", name="HP-1").uncheck()
    assert page.evaluate("fetch('/api/pay-runs/1/aside', {method: 'POST', headers: {'X-CloseDesk': '1', 'Content-Type': 'application/json'}, body: '{}'}).then(r => r.status)") == 200
    page.get_by_role("button", name="Save this run").click()
    see = page.get_by_role("button", name="See payment run 1")
    see.wait_for()
    assert "This run isn't open any more" in page.locator("#reader").inner_text() and page.get_by_role("button", name="Try again").count() == 0
    see.click()
    page.wait_for_selector(".pr-file, .pay-run h1")
    assert page.url.endswith("/app/pay-run?run=1") and "set aside" in page.locator(".pay-run").inner_text().lower()
    page.goto(url + "/app/pay-run?run=1&change=1")  # an address kept from before
    page.get_by_role("button", name="See payment run 1").wait_for()


@pytest.mark.parametrize("how", ["paid", "aside"])
def test_undone_on_the_page_the_message_and_the_z_key_no_longer_offer_it(page, url, filled, how):
    _choose(page, url)
    _run_of(page)
    act, back = {"paid": ("Mark these 3 bills paid", "Undo: put its bills back to pay"), "aside": ("Set this run aside", "Take it up again")}[how]
    page.get_by_role("button", name=act).click()
    message = page.locator("#toasts").get_by_role("button", name="Undo")
    message.wait_for()
    page.wait_for_timeout(900)  # a second click at once is taken for a double click
    page.get_by_role("button", name=back).click()
    page.get_by_role("button", name="Mark these 3 bills paid").wait_for()
    page.wait_for_function("!document.querySelector('#toasts .toast-action')")
    page.keyboard.press("z")
    page.locator(".toast", has_text="Nothing to undo").wait_for()
    assert page.locator(".toast.error").count() == 0 and filled.pay_run(1)["state"] == "open" and not filled.is_done("m-HP-1")
