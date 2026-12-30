"""Bills to pay in the workspace: what is owed to each vendor, the groups of the list, and what a row's edge says."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from controller_inbox import bills, web
from controller_inbox.pipeline import process_message
from controller_inbox.models import RawMessage
from liveserver import serving
from test_vendors import TODAY, mail, ours  # noqa: F401 (a fixture)


def test_owed_to_each_vendor_adds_up_to_the_total(store, ours):  # noqa: F811
    mail(store, ours, "SE-1", "1,200.00")
    mail(store, ours, "SE-2", "300.50", due="09/20/2026", days=9)
    mail(store, ours, "SE-1", "1,200.00", days=0)  # another copy
    mail(store, ours, "LT-1", "4,000.00", sender="ar@lakeside.example", name="Lakeside Tooling")
    mail(store, ours, "TW-1", "70.00", sender="ar@summitelectrlc.com", name="Summit Electric LLC")  # a lookalike, on its own
    mail(store, ours, "OLD-1", "9,999.00", sender="ar@oak.example", name="Oak Works", due="05/01/2026", days=150)
    found = bills.board(store, ours, TODAY)
    owed = bills.owed_to(found)
    assert [(one["name"], one["totals"], one["count"], one["late"]) for one in owed] == [
        ("Lakeside Tooling", ["$4,000.00"], 1, False),
        ("Summit Electric LLC (summitelectric.com)", ["$1,500.50"], 2, True),
        ("Summit Electric LLC (summitelectrlc.com)", ["$70.00"], 1, False),
    ]
    assert found["totals"] == ["$5,570.50"] and sum(one["count"] for one in owed) == found["count"] - found["uncounted"]


ROWS = """() => [...document.querySelectorAll('#list .item')].map((li) => {
  const head = getComputedStyle(li, '::after').content;
  return { text: li.innerText, head: ['none', 'normal'].includes(head) ? '' : head.replaceAll('"', ''), edge: getComputedStyle(li, '::before').backgroundColor };
})"""


CLASSIC_EDGES = "() => [...document.querySelectorAll('table.bills tbody tr')].map((row) => getComputedStyle(row).boxShadow !== 'none')"


@pytest.mark.browser
def test_the_edge_follows_the_day_and_each_group_has_a_heading(store, ours, page):  # noqa: F811
    now = datetime.now(ours.tz)
    for number, days in (("LATE-1", -3), ("LATE-2", -2), ("FAR-1", 25)):
        due = f"{now + timedelta(days=days):%m/%d/%Y}"
        process_message(
            RawMessage(id=number, subject=f"URGENT invoice {number}", sender_name=f"Vendor {number}", sender_email=f"ar@{number.lower()}.example", received_at=now - timedelta(days=5),
                       body_text=f"Invoice number: {number}\nTotal due: $100.00\nDue date: {due}", body_preview="", has_attachments=False, internet_message_id=f"<{number}@x>"),
            store, ours, now=now,
        )
    with serving(web.create_app(ours, store)) as base:
        page.goto(f"{base}/app/bills")
        page.wait_for_selector("#list .item")
        first, second, far = page.evaluate(ROWS)
        assert (first["head"], second["head"], far["head"]) == ("Overdue · $200.00", "", "After that · $100.00")
        assert first["edge"] == second["edge"] != far["edge"] == "rgba(0, 0, 0, 0)" and "late" in first["text"]
        # Narrowed to the second: the heading stands over the first row there is.
        page.locator("#list .list-search").fill("LATE-2")
        assert [row["head"] for row in page.evaluate(ROWS)] == ["Overdue · $200.00"]
        page.locator("#list .list-search").fill("")
        page.locator(".owed-to a", has_text="FAR-1").click()
        page.wait_for_url("**/app/vendor/**")
        # The classic page's edges say the same.
        page.goto(f"{base}/bills")
        assert page.evaluate(CLASSIC_EDGES) == [True, True, False]


@pytest.mark.browser
def test_both_views_say_the_same_of_what_each_vendor_is_owed(store, ours, page):  # noqa: F811
    """The names, sums, days and the count of those left out, word for word; nothing where one vendor is all there is."""
    said = """() => { const box = document.querySelector('.owed-to')?.closest('section'); return box && {
      rows: [...box.querySelectorAll('li')].map((li) => li.textContent.replace(/\\s+/g, ' ').replaceAll(' ', '')),
      links: [...box.querySelectorAll('li a')].map((a) => a.getAttribute('href').replace(/^[/]app/, '')),
      rest: [...box.querySelectorAll('p')].map((p) => p.textContent.trim()) }; }"""
    day = datetime.now(ours.tz)

    def bill(number, amount, due, vendor):
        process_message(
            RawMessage(id=number, subject=f"Invoice {number}", sender_name=vendor, sender_email=f"ar@{vendor.split()[0].lower()}.example", received_at=day - timedelta(days=2),
                       body_text=f"Invoice number: {number}\nTotal due: {amount}\nDue date: {day + timedelta(days=due):%m/%d/%Y}", body_preview="", has_attachments=False, internet_message_id=f"<{number}@x>"),
            store, ours, now=day,
        )

    def both(base):
        page.goto(f"{base}/app/bills")
        page.wait_for_selector("#list .item")
        new = page.evaluate(said)
        page.goto(f"{base}/bills")
        return new, page.evaluate(said)

    bill("ONE-1", "$100.00", 5, "Alder Works")
    with serving(web.create_app(ours, store)) as base:
        assert both(base) == (None, None)
        bill("ONE-2", "$250.00", -1, "Alder Works")
        for number, name in enumerate(("Birch", "Cedar", "Dogwood", "Elm", "Fir", "Ginkgo", "Hazel", "Ivy", "Juniper"), 1):
            bill(f"TREE-{number}", f"${number * 1000}.00", number, f"{name} Works")
        new, classic = both(base)
    assert new == classic and len(classic["rows"]) == 8 and classic["rest"] == ["2 more vendors in the list."], (new, classic)
    assert "$9,000.00" in classic["rows"][0]


@pytest.mark.browser
def test_mail_rows_are_of_one_height_with_their_sums_in_one_column(site, page):
    page.goto(f"{site}/app/folder/important")
    page.wait_for_selector("#list .item")
    found = page.evaluate("""() => ({
      heights: [...new Set([...document.querySelectorAll('#list .item')].map((li) => Math.round(li.getBoundingClientRect().height)))],
      ends: [...new Set([...document.querySelectorAll('#list .item-amount')].map((el) => Math.round(el.getBoundingClientRect().right)))] })""")
    assert len(found["ends"]) == 1 and max(found["heights"]) - min(found["heights"]) <= 1, found


@pytest.mark.browser
def test_a_large_bill_due_in_two_weeks_has_no_edge_on_the_classic_page_either(site, page):
    """It had a red one, for the importance of its email, where the workspace had none: red means stop."""
    page.goto(f"{site}/bills")
    assert page.evaluate(CLASSIC_EDGES) == [False, False, False]
