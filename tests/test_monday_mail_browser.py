"""A busy morning worked with the mouse in a real browser: the list stays with the email being read, a bill that is only
entered stays to pay, and mail with nothing left to do is cleared together."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta

import pytest

from controller_inbox import fraud, later, services
from controller_inbox.models import ActionStatus, DocumentType
from helpers import PAGE
from test_workspace_lists_browser import _many, _ready


def _open_email(page):
    return page.locator(".rd[data-email]").get_attribute("data-email")


def _next(page):
    """Next email, and wait until another one is open."""
    before = _open_email(page)
    page.get_by_role("button", name="Next email").click()
    page.wait_for_function("(was) => { const rd = document.querySelector('.rd[data-email]'); return rd && rd.dataset.email !== was; }", arg=before)


IN_SIGHT = """() => {
    const row = document.querySelector('#list .item.is-open:not(.leaving)');
    if (!row || row.dataset.key !== document.querySelector('.rd[data-email]').dataset.email) return false;
    const list = document.querySelector('.list-body').getBoundingClientRect(), at = row.getBoundingClientRect();
    return at.top >= list.top - 1 && at.bottom <= list.bottom + 1;
}"""


def test_the_list_follows_the_open_email_with_the_mouse(site, page, loaded):
    _many(loaded, 30)
    page.set_viewport_size({"width": 1366, "height": 768})
    _ready(page, f"{site}/app/folder/informational")
    page.locator("#list .item").first.click()
    page.locator(".rd[data-email]").wait_for()
    for _ in range(9):
        _next(page)
        page.wait_for_function(IN_SIGHT)
    # Looked further up the list meanwhile: Done brings it back to the email that opens.
    page.evaluate("document.querySelector('.list-body').scrollTop = 0")
    was = _open_email(page)
    page.locator("#reader").get_by_role("button", name="Done", exact=True).click()
    page.wait_for_function("(was) => { const rd = document.querySelector('.rd[data-email]'); return rd && rd.dataset.email !== was; }", arg=was)
    page.wait_for_function(IN_SIGHT)
    assert loaded.is_done(was)


# ---------- Entered, and still to pay ----------

BILL = "demo-missing-att"  # an invoice, with two tasks


def _to_pay(store, settings, today):
    return services.bills_to_pay(store, settings, BILL, today)


def _as_is(store):
    return store.is_done(BILL), sorted((task.id, task.status.value) for task in store.get_email(BILL).actions), store.later_day(BILL)


@pytest.mark.parametrize("path", ["/app", "/app/folder/important", "/app/tasks"])
@pytest.mark.parametrize("how", ["button", "z"])
def test_a_bill_only_entered_is_kept_to_pay_and_undo_takes_back_the_whole_step(site, page, loaded, settings, as_of_now, path, how):
    today = as_of_now.date()
    before = _as_is(loaded)
    assert _to_pay(loaded, settings, today) == 1 and not before[0]
    _ready(page, f"{site}{path}")
    page.locator(f'#list .item:has(a[href*="/mail/{BILL}"])').first.click()
    page.wait_for_selector(f'.rd[data-email="{BILL}"]')
    page.locator("#reader").get_by_role("button", name="Done", exact=True).click()
    page.locator(".toast", has_text="Its bill is off Bills to pay too.").wait_for()
    assert loaded.is_done(BILL) and not _to_pay(loaded, settings, today)
    page.get_by_role("button", name="Keep it to pay").click()
    page.locator(".toast", has_text="Its bill is on Bills to pay again, and the tasks stay done").wait_for()
    assert not loaded.is_done(BILL) and _to_pay(loaded, settings, today) == 1
    assert {task.status.value for task in loaded.get_email(BILL).actions} == {"done"}
    if how == "z":
        page.keyboard.press("z")
    else:
        page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.locator(f'#list .item:not(.leaving):has(a[href*="/mail/{BILL}"])').first.wait_for()
    page.wait_for_function("() => !document.querySelector('.toast-action')") if how == "button" else page.locator(".toast", has_text="Undone").wait_for()
    assert _as_is(loaded) == before and _to_pay(loaded, settings, today) == 1
    page.keyboard.press("z")
    page.locator(".toast", has_text="Nothing to undo.").wait_for()


def test_keep_it_to_pay_is_not_offered_where_no_bill_went_or_for_held_mail(client, loaded):
    done = lambda one: client.post(f"/api/mail/{one}/done", json={"done": True}, headers=PAGE).json()  # noqa: E731
    keep = lambda one: client.post(f"/api/mail/{one}/keep-to-pay", headers=PAGE)  # noqa: E731
    assert keep(BILL).status_code == 400  # it isn't done
    assert done(BILL)["keep"] and not done("demo-tax")["keep"] and keep("demo-tax").status_code == 400
    held = next(email.id for email in loaded.list_emails() if fraud.attachments_locked(email))
    assert not done(held)["keep"]
    assert keep(held).status_code == 400 and loaded.is_done(held)
    assert keep("nothing").status_code == 404


def test_an_email_put_away_before_it_was_done_is_put_away_again_when_its_bill_is_kept(client, loaded, as_of_now):
    today = as_of_now.date()
    later.put_away(loaded, BILL, (today + timedelta(days=9)).isoformat(), today)
    before = _as_is(loaded)
    services.mark_done(loaded, BILL, True)
    tasks = client.post(f"/api/mail/{BILL}/keep-to-pay", headers=PAGE).json()["tasks"]
    assert tasks and not loaded.is_done(BILL) and loaded.later_day(BILL) == before[2]
    for task in tasks:
        client.post(f"/api/tasks/{task}", json={"status": "open"}, headers=PAGE)
    assert _as_is(loaded) == before


# ---------- Done in Search ----------


def test_done_in_search_goes_on_to_the_next_result_not_done_and_undo_comes_back(site, page, loaded):
    _many(loaded, 5)
    for one in ("copy-001", "copy-002", "copy-003", "copy-004"):
        loaded.set_done(one, one == "copy-002")
    _ready(page, f"{site}/app/all?q=packing+note")
    keys = [row.get_attribute("data-key") for row in page.locator("#list .item").all()]
    assert len(keys) == 5
    first, *rest = [key for key in keys if key != "copy-002"]
    page.locator(f'#list .item[data-key="{first}"]').click()
    page.wait_for_selector(f'.rd[data-email="{first}"]')
    done = page.locator("#reader").get_by_role("button", name="Done", exact=True)
    done.click()
    page.wait_for_selector(f'.rd[data-email="{rest[0]}"]')
    assert loaded.is_done(first)
    page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.wait_for_selector(f'.rd[data-email="{first}"]')
    page.locator("#reader").get_by_role("button", name="Done", exact=True).wait_for()
    page.wait_for_timeout(300)
    assert not loaded.is_done(first)
    for key, then in zip([first, *rest], [*rest, None]):
        page.wait_for_selector(f'.rd[data-email="{key}"]')
        page.wait_for_timeout(950)  # sooner on the same spot it would be a double click
        done.click()
        page.wait_for_selector(f'.rd[data-email="{then}"]') if then else page.get_by_role("button", name="Undo done").wait_for()
    page.wait_for_timeout(400)
    assert loaded.done_ids() >= set(keys)


def test_done_on_the_last_result_stays_there_and_e_again_undoes_it(site, page, loaded):
    _many(loaded, 3)
    _ready(page, f"{site}/app/all?q=packing+note")
    keys = [row.get_attribute("data-key") for row in page.locator("#list .item").all()]
    page.locator(f'#list .item[data-key="{keys[-1]}"]').click()
    page.wait_for_selector(f'.rd[data-email="{keys[-1]}"]')
    page.keyboard.press("e")
    page.get_by_role("button", name="Undo done").wait_for()
    assert loaded.is_done(keys[-1]) and page.locator(f'.rd[data-email="{keys[-1]}"]').count()
    page.wait_for_timeout(400)
    page.keyboard.press("e")
    page.locator("#reader").get_by_role("button", name="Done", exact=True).wait_for()
    page.wait_for_timeout(300)
    assert not {*keys} & loaded.done_ids()


def test_a_bill_put_back_is_said_and_undo_takes_it_off_again(site, page, loaded):
    loaded.set_done("demo-inv-10482", True)
    page.set_viewport_size({"width": 1366, "height": 768})
    _ready(page, f"{site}/app/bills")
    lately = page.locator("#reader .done-lately")
    lately.locator("summary").click()
    lately.get_by_role("button", name="Put back").first.click()
    page.locator(".toast", has_text="is back on Bills to pay").wait_for()
    assert not loaded.is_done("demo-inv-10482")
    page.locator(".toast").get_by_role("button", name="Undo", exact=True).click()
    page.wait_for_timeout(500)
    assert loaded.is_done("demo-inv-10482")


@pytest.mark.parametrize("path", ["/app/all?q=packing+note", "/app/folder/informational"])
@pytest.mark.parametrize("gap", [120, 450])
def test_a_double_click_on_done_leaves_the_email_that_opens(site, page, loaded, path, gap):
    """The next email's Done stands under the pointer: the second click marked it done, unread."""
    _many(loaded, 4)
    _ready(page, f"{site}{path}")
    page.locator('#list .item[data-key^="copy-"]').first.click()
    page.wait_for_selector(".rd[data-email]")
    box = page.locator("#reader").get_by_role("button", name="Done", exact=True).bounding_box()
    at = (box["x"] + 20, box["y"] + 10)
    page.mouse.click(*at)
    page.wait_for_timeout(gap)
    page.mouse.click(*at)
    page.wait_for_timeout(800)
    assert len(loaded.done_ids()) == 1
    # Meant, a moment later.
    page.mouse.click(*at)
    page.wait_for_timeout(500)
    assert len(loaded.done_ids()) == 2


@pytest.mark.parametrize("path", ["/app/all", "/app/all?q=packing+note"])
def test_a_second_click_where_done_was_does_not_undo_it(site, page, loaded, path):
    _many(loaded, 1)
    page.set_viewport_size({"width": 1366, "height": 768})
    _ready(page, f"{site}{path}")
    page.locator('#list .item[data-key="copy-000"]').click()
    page.wait_for_selector('.rd[data-email="copy-000"]')
    box = page.locator("#reader").get_by_role("button", name="Done", exact=True).bounding_box()
    spot = (box["x"] + 20, box["y"] + box["height"] / 2)
    page.mouse.click(*spot)
    undo = page.get_by_role("button", name="Undo done")
    undo.wait_for()
    page.wait_for_timeout(500)
    page.mouse.click(*spot)  # not a double-click: the second of two slow ones
    page.wait_for_timeout(700)
    assert loaded.is_done("copy-000")
    assert page.locator(".rd-bar").bounding_box()["height"] < 60  # one row: the arrows stay where they were
    undo.click()  # meant: elsewhere on the button
    page.locator("#reader").get_by_role("button", name="Done", exact=True).wait_for()
    page.wait_for_timeout(300)
    assert not loaded.is_done("copy-000")


# ---------- The last task ticked while a reply is being written ----------


@pytest.mark.parametrize("which", ["Next email", "Previous email"])
def test_with_a_reply_open_the_email_stays_and_the_arrows_go_on_from_its_place(site, page, loaded, which):
    _ready(page, f"{site}/app")
    rows = [row.get_attribute("href").split("/mail/")[1].split("?")[0] for row in page.locator("#list .item .item-main").all()]
    one = next(n for n, email in enumerate(rows) if 0 < n < len(rows) - 1 and len(loaded.get_email(email).actions) == 1 and not loaded.bringing_invoices([email])
               and not fraud.attachments_locked(loaded.get_email(email)))
    page.locator("#list .item").nth(one).click()
    page.wait_for_selector(f'.rd[data-email="{rows[one]}"]')
    page.locator("#reader").get_by_role("button", name="Draft reply").click()
    page.locator(".draft-text").wait_for()
    page.locator("#reader .task-check").click()
    page.locator(".toast", has_text="so the email is done too").wait_for()
    page.wait_for_function("(gone) => ![...document.querySelectorAll('#list .item-main')].some((a) => a.href.includes(gone))", arg=rows[one])
    assert _open_email(page) == rows[one] and page.locator(".draft-text").is_visible()
    assert page.locator(".rd-pos-text").inner_text().endswith(" more")
    page.get_by_role("button", name=which).click()
    then = rows[one + 1] if which == "Next email" else rows[one - 1]
    page.wait_for_selector(f'.rd[data-email="{then}"]')


def test_after_the_last_row_goes_previous_opens_the_one_just_above(site, page, loaded):
    """It passed over that one, and Next was on with nothing below."""
    _ready(page, f"{site}/app/tasks")
    rows = [row.get_attribute("href").split("/mail/")[1].split("?")[0] for row in page.locator("#list .item .item-main").all()]
    last, above = rows[-1], rows[-2]
    assert last != above and rows.count(last) == 1 and len(loaded.get_email(last).actions) == 1
    page.locator("#list .item").last.click()
    page.wait_for_selector(f'.rd[data-email="{last}"]')
    page.keyboard.press("r")
    page.locator(".draft-text").wait_for()
    page.locator("#reader .task-check").click()
    page.wait_for_function("(gone) => ![...document.querySelectorAll('#list .item-main')].some((a) => a.href.includes(gone))", arg=last)
    assert _open_email(page) == last and page.get_by_role("button", name="Next email").is_disabled()
    page.get_by_role("button", name="Previous email").click()
    page.wait_for_selector(f'.rd[data-email="{above}"]')


# ---------- A folder cleared at once ----------


def _in_folder(store):
    """Six plain emails in Informational with nothing to do, and one of each that has to stay."""
    plain = next(email for email in store.list_emails(folder="informational") if not email.actions and not email.due_day and not email.attachments and not store.bringing_invoices([email.id]))
    some = next(email for email in store.list_emails() if email.actions and not fraud.attachments_locked(email)).actions[0]
    old = "2026-01-05T09:00:00+00:00"  # long before the mail Today speaks of

    def add(one, **what):
        store.upsert_email(replace(plain, id=one, internet_message_id=f"<{one}@x>", subject=f"Note {one}", received_at=old, folder="informational", **{"actions": [], "flags": [], **what}))

    for n in range(6):
        add(f"plain-{n}")
    add("has-task", actions=[replace(some, id="task-of-its-own", email_id="has-task", status=ActionStatus.OPEN, due_date=None)])
    add("has-bill", category=DocumentType.AP_INVOICE)
    add("has-caution", flags=["payment_caution"])
    add("is-held", flags=["fraud_risk"])
    add("asked-for")
    store.set_asked("asked-for", "2026-09-22")
    return {f"plain-{n}" for n in range(6)}, {"has-task", "has-bill", "has-caution", "is-held", "asked-for"}


def test_the_folder_button_leaves_held_mail_cautions_tasks_and_bills(client, loaded, settings, as_of_now):
    plain, stay = _in_folder(loaded)
    items = client.get("/api/mail?folder=informational", headers=PAGE).json()["items"]
    said = {item["id"]: item["closable"] for item in items}
    assert plain <= {one for one, may in said.items() if may} and not any(said[one] for one in stay)
    assert "closable" not in client.get("/api/mail?folder=important", headers=PAGE).json()["items"][0]
    # Asked for by name all the same, and of Important too: they stay.
    important = [email.id for email in loaded.list_emails(folder="important")]
    send = lambda **what: client.post("/api/today/filed/done", json=what, headers=PAGE).json()  # noqa: E731
    done = send(ids=[*said, *stay, *important, "nothing"], folder=True)["ids"]
    assert set(done) == {one for one, may in said.items() if may} and loaded.done_ids() == set(done)
    send(undo=done)
    assert not loaded.done_ids()


def test_a_folder_is_cleared_with_one_button_and_one_undo(site, page, loaded):
    plain, stay = _in_folder(loaded)
    _ready(page, f"{site}/app/folder/informational")
    before = page.locator("#list .item").count()
    button = page.locator("#list").get_by_role("button", name=re.compile(r"^Mark the other \d+ done$"))
    many = int(re.search(r"\d+", button.inner_text())[0])
    assert f"{before - many} stay here" in page.locator(".list-clear").inner_text()
    button.click()
    page.locator(".toast", has_text=f"{many} emails marked done. {before - many} stay here").wait_for()
    page.wait_for_function("(left) => document.querySelectorAll('#list .item').length === left", arg=before - many)
    assert button.count() == 0
    assert plain <= loaded.done_ids() and not stay & loaded.done_ids()
    page.keyboard.press("z")
    page.wait_for_function("(left) => document.querySelectorAll('#list .item').length === left", arg=before)
    assert not loaded.done_ids()
    for path in ("folder/important", "folder/informational?done=1"):
        page.goto(f"{site}/app/{path}")
        page.wait_for_selector("#list .item, #list .list-empty")
        assert page.locator(".list-clear").count() == 0


# ---------- A capital I that looks like an l ----------


def test_the_fraud_check_and_its_trust_button_write_the_address_in_lower_case(site, page, loaded):
    held = next(email for email in loaded.list_emails() if fraud.attachments_locked(email))
    loaded.upsert_email(replace(held, id="look-alike", internet_message_id="<look@x>", sender_email="ar@acmesteeI-billing.com"))
    _ready(page, f"{site}/app/fraud")
    row = page.locator('#list .item:has(a[href*="/mail/look-alike"])')
    assert row.locator(".item-snip").first.inner_text() == "ar@acmesteei-billing.com"
    row.click()
    page.wait_for_selector('.rd[data-email="look-alike"]')
    button = page.locator("#reader button", has_text="Trust ar@")
    assert button.inner_text() == "Trust ar@acmesteei-billing.com"
    button.click()
    page.get_by_text("Trust ar@acmesteei-billing.com?").wait_for()
    assert "steeI" not in page.locator("body").inner_text()
    assert loaded.get_email("look-alike").sender_email == "ar@acmesteeI-billing.com"
