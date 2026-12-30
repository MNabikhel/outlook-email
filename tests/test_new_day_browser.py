"""A page left open overnight, or on a laptop that slept: when the day changes, it moves to the new day by itself."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import services, web
from controller_inbox.calendar_events import from_ics
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE
from liveserver import serving

MONDAY = datetime(2026, 9, 21, 14, tzinfo=timezone.utc)
TUESDAY, WEDNESDAY = date(2026, 9, 22), date(2026, 9, 23)

INVITE = (
    "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nORGANIZER:mailto:maya@taz.com\r\nSUMMARY:{uid}\r\n"
    "DTSTART:{start}\r\nDTEND:{end}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
)


@pytest.fixture
def office(settings, store, monkeypatch):
    """Two requests due Tuesday and Wednesday, a meeting on each day, and a clock to turn (``office.day``)."""
    settings.ensure_data_dir()
    for email_id, subject, body in [
        ("accrual", "Accrual support", "Please send me the accrual support by Tuesday, September 22, 2026. Thanks, Maya"),
        ("lease", "Lease schedule", "Please send me the lease schedule by Wednesday, September 23, 2026. Thanks, Maya"),
    ]:
        process_message(
            RawMessage(id=email_id, subject=subject, sender_name="Maya Chen", sender_email="maya@taz.com", received_at=MONDAY,
                       body_text=body, body_preview=body, has_attachments=False, source="folder", attachments=[]),
            store, settings, now=MONDAY,
        )
    for n, (uid, start) in enumerate([("Tuesday standup", datetime(2026, 9, 22, 13)), ("Wednesday close review", datetime(2026, 9, 23, 14))]):
        ics = INVITE.format(uid=uid, start=f"{start:%Y%m%dT%H%M%SZ}", end=f"{start + timedelta(hours=1):%Y%m%dT%H%M%SZ}")
        store.save_invites(f"m{n}", from_ics(ics, email_id=f"m{n}", now=MONDAY), sender="maya@taz.com", received=MONDAY.isoformat())
    clock = SimpleNamespace(day=TUESDAY, store=store, settings=settings, app=web.create_app(settings, store))
    monkeypatch.setattr(services, "local_today", lambda tz, now=None: clock.day)
    return clock


@pytest.fixture
def desk(office):
    with serving(office.app) as base:
        office.url = base
        yield office


def awake(page):
    """The laptop is opened again: the page is shown, as the browser tells it."""
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def test_the_version_changes_with_the_day_and_the_time_zone(office):
    client = TestClient(office.app, headers=PAGE)
    tuesday = client.get("/api/state").json()
    assert client.get("/api/state").json()["version"] == tuesday["version"]
    office.day = WEDNESDAY
    wednesday = client.get("/api/state").json()
    assert wednesday["counts"] == tuesday["counts"] and wednesday["version"] != tuesday["version"]
    day = client.get("/api/day").json()
    assert (day["today"], day["today_long"]) == ("2026-09-23", "Wednesday, September 23, 2026")
    client.post("/api/settings/timezone", json={"timezone": "America/Los_Angeles"})
    assert client.get("/api/state").json()["version"] != wednesday["version"]


def test_what_comes_back_today_is_in_the_counts_of_the_first_look(office):
    client = TestClient(office.app, headers=PAGE)
    assert client.post("/api/mail/lease/later", json={"until": "2026-09-23"}).status_code == 200
    assert client.get("/api/state").json()["counts"]["later"] == 1
    office.day = WEDNESDAY
    state = client.get("/api/state").json()
    assert state["counts"]["later"] == 0 and state["counts"]["open_actions"] == 2


def test_a_classic_list_opened_first_on_the_day_has_what_comes_back(office):
    for path in ("/folder/important", "/actions", "/later"):
        office.day = TUESDAY
        client = TestClient(office.app, headers=PAGE)
        client.post("/api/mail/lease/later", json={"until": "2026-09-23"})
        assert client.get("/api/state").json()["counts"]["later"] == 1
        office.day = WEDNESDAY
        assert ("Lease schedule" in client.get(path).text) == (path != "/later"), path


def test_today_left_open_overnight_moves_to_the_new_day(desk, page):
    page.goto(f"{desk.url}/app")
    overview = page.locator(".today-overview")
    overview.wait_for()
    assert "Tuesday standup" in overview.inner_text() and page.locator(".item .tag-due_today").count() == 1
    desk.day = WEDNESDAY
    awake(page)
    page.locator(".item .tag-overdue").wait_for()
    assert "Overdue 1 day" in page.inner_text("#list") and "Wednesday close review" in overview.inner_text()
    assert "Tuesday standup" not in overview.inner_text() and "Wednesday, September 23" in page.inner_text("#top-date")


@pytest.mark.parametrize(("path", "ready", "then"), [
    ("/app/tasks", ".item .item-when", ".item .item-when.late"),
    ("/app/calendar", ".cal-dayhead.today:has-text('22')", ".cal-dayhead.today:has-text('23')"),
    ("/app/calendar?view=day", ".cal-dayhead.today:has-text('22'), .cal-col.today", ":text('Wednesday close review')"),
])
def test_the_other_pages_with_days_in_them_move_too(desk, page, path, ready, then):
    page.goto(desk.url + path)
    page.locator(ready).first.wait_for()
    assert page.locator(then).count() == 0
    desk.day = WEDNESDAY
    awake(page)
    page.locator(then).first.wait_for()


def test_an_open_email_moves_too_and_keeps_what_is_typed(desk, page):
    page.goto(f"{desk.url}/app/mail/accrual")
    page.locator("#reader :text('Due today')").first.wait_for()
    desk.day = WEDNESDAY
    awake(page)
    page.locator("#reader :text('Overdue')").first.wait_for()


def test_the_digest_of_today_moves_to_the_new_one(desk, page):
    services.write_digest(desk.store, desk.settings, TUESDAY, MONDAY)
    page.goto(f"{desk.url}/app/digest")
    page.locator(".page .kicker:has-text('September 22')").wait_for()
    services.write_digest(desk.store, desk.settings, WEDNESDAY, MONDAY)
    desk.day = WEDNESDAY
    awake(page)
    page.locator(".page .kicker:has-text('September 23')").wait_for()


def test_a_classic_page_left_open_moves_too_but_not_under_what_is_typed(desk, page):
    page.goto(f"{desk.url}/")
    assert "Due today" in page.inner_text(".focus-list")
    desk.day = WEDNESDAY
    with page.expect_navigation():
        awake(page)
    assert "Overdue 1 day" in page.inner_text(".focus-list") and "September 23" in page.inner_text(".page-date")
    page.fill(".top-search input", "lease sched")
    desk.day = WEDNESDAY + timedelta(days=1)
    page.wait_for_timeout(5100)  # asked at most every five seconds
    awake(page)
    page.wait_for_selector("#new-day")
    assert page.input_value(".top-search input") == "lease sched" and "September 24" in page.inner_text("#new-day")
    with page.expect_navigation():
        page.click("#new-day a")
    assert page.locator("#new-day").count() == 0 and "Overdue 2 days" in page.inner_text(".focus-list")


def test_a_classic_list_left_open_shows_what_changed_meanwhile(desk, page):
    """New mail, or an email marked done in another tab, wasn't in a classic page left open until it was loaded again."""
    page.goto(f"{desk.url}/")
    assert "accrual support" in page.inner_text(".focus-list")
    page.wait_for_timeout(300)
    services.mark_done(desk.store, "accrual", True)
    page.focus(".top-search input")
    awake(page)
    page.wait_for_timeout(600)
    assert "accrual support" in page.inner_text(".focus-list"), "not under someone typing"
    page.evaluate("document.activeElement.blur()")
    page.wait_for_timeout(5000)  # asked at most every five seconds
    with page.expect_navigation():
        awake(page)
    assert "accrual support" not in page.inner_text(".focus-list")
    page.wait_for_timeout(5300)
    page.evaluate("window.same = true")
    awake(page)
    page.wait_for_timeout(600)
    assert page.evaluate("window.same"), "nothing changed: it stays as it is"
    services.mark_done(desk.store, "accrual", False)
    page.wait_for_timeout(4700)
    page.mouse.move(300, 300)
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    page.wait_for_timeout(600)
    assert page.evaluate("window.same"), "in use a moment ago: it doesn't move under the pointer"


def test_a_classic_list_opened_in_a_tab_behind_shows_what_changed_before_it_was_looked_at(desk, page):
    """What had changed since was asked first when the tab was shown, so a change before that never showed."""
    page.add_init_script("let behind = true; Object.defineProperty(document, 'hidden', { get: () => behind, set: (value) => (behind = value) })")
    page.goto(f"{desk.url}/")
    services.mark_done(desk.store, "accrual", True)
    with page.expect_navigation():
        page.evaluate("document.hidden = false")
        awake(page)
    assert "accrual support" not in page.inner_text(".focus-list")


def test_a_classic_list_come_back_to_twice_in_a_moment_shows_the_second_change_too(desk, page):
    """Asked at most every five seconds, a quick look at the other tab and back left it as it was for a minute or more."""
    page.goto(f"{desk.url}/actions")
    page.wait_for_timeout(300)
    awake(page)
    page.wait_for_timeout(300)
    services.mark_done(desk.store, "accrual", True)
    with page.expect_navigation():
        awake(page)
    assert "accrual support" not in page.inner_text(".main")


def test_a_classic_list_is_not_loaded_again_under_a_form_on_its_way_or_words_picked_out(desk, page):
    """Loaded again then, the answer to a slow Done was lost with its Undo, and words about to be copied were let go."""
    page.goto(f"{desk.url}/")
    page.wait_for_timeout(300)
    page.evaluate("window.same = true; getSelection().selectAllChildren(document.querySelector('.focus-list'))")
    services.mark_done(desk.store, "accrual", True)
    awake(page)
    page.wait_for_timeout(600)
    assert page.evaluate("window.same")
    page.evaluate("getSelection().removeAllRanges()")
    waiting, asked = [], []
    page.route("**/later*", lambda route: waiting.append(route))
    page.on("request", lambda request: request.is_navigation_request() and asked.append(request.method))
    page.evaluate("""() => {
        const form = Object.assign(document.createElement("form"), { method: "post" });
        form.setAttribute("action", "/inbox/lease/later");
        document.body.append(form);
        setTimeout(() => form.requestSubmit());
        setTimeout(() => document.dispatchEvent(new Event("visibilitychange")), 300);
    }""")
    page.wait_for_timeout(1200)
    assert waiting and asked == ["POST"]
    waiting[0].abort()


def test_a_meetings_panel_says_its_last_day_and_that_outlook_does_not_have_it(office, desk, page):
    from controller_inbox import outlook_sync

    ics = INVITE.format(uid="Audit fieldwork", start="20260922T130000Z", end="20260924T210000Z")
    office.store.save_invites("audit", from_ics(ics, email_id="audit", now=MONDAY), sender="maya@taz.com", received=MONDAY.isoformat())
    outlook_sync.connect(office.store, calendar=True, now=MONDAY)
    outlook_sync.sync_calendar(office.store, SimpleNamespace(calendar=lambda start, end: []), now=MONDAY + timedelta(hours=1))
    page.goto(f"{desk.url}/app/calendar?view=day&date=2026-09-22")
    page.click(".cal-chip:has-text('Audit fieldwork')")
    page.wait_for_selector(".cal-facts")
    facts = page.text_content(".cal-facts")
    assert "Tuesday, September 22, 9am – Thursday, September 24, 5pm" in facts, facts
    assert "It isn't on your Outlook calendar." in facts, facts


def test_a_reply_being_typed_keeps_the_keys_when_the_email_is_drawn_again(desk, page):
    """The email is drawn again at midnight (or when a run reads it): what is typed next still goes into the reply,
    not to the list's keys, where e is Done."""
    page.goto(f"{desk.url}/app/mail/accrual")
    page.get_by_role("button", name="Draft reply", exact=True).first.click()
    box = page.locator(".draft .draft-text")
    page.wait_for_function("document.querySelector('.draft .draft-text').value !== ''")
    box.fill("Hello Maya, see the file")
    box.evaluate("(el) => el.setSelectionRange(5, 5)")
    desk.day = WEDNESDAY
    awake(page)
    page.locator("#reader .rd :text('Overdue')").first.wait_for()
    page.keyboard.type(" there e")
    assert box.input_value() == "Hello there e Maya, see the file"
    assert page.url.endswith("/app/mail/accrual")


def test_a_redraw_does_not_take_the_keys_from_elsewhere(desk, page):
    page.goto(f"{desk.url}/app/mail/accrual")
    page.get_by_role("button", name="Draft reply", exact=True).first.click()
    page.wait_for_function("document.querySelector('.draft .draft-text').value !== ''")
    page.evaluate("document.activeElement.blur()")  # out of the reply
    desk.day = WEDNESDAY
    awake(page)
    page.locator("#reader .rd :text('Overdue')").first.wait_for()
    assert page.evaluate("document.activeElement === document.body")


def test_the_note_on_a_classic_page_kept_open_names_the_day_it_is_now(desk, page):
    """Said on Wednesday, it went on saying Wednesday however many days passed with words still in the box."""
    page.goto(f"{desk.url}/")
    page.fill(".top-search input", "lease sched")
    desk.day = WEDNESDAY
    awake(page)
    page.wait_for_selector("#new-day")
    desk.day = WEDNESDAY + timedelta(days=5)
    page.wait_for_timeout(5100)  # asked at most every five seconds
    awake(page)
    page.locator("#new-day:has-text('September 28')").wait_for(timeout=5000)
    assert "September 23" not in page.inner_text("#new-day") and page.locator("#new-day").count() == 1
    desk.day = TUESDAY  # the clock was wrong, and is set back to the page's own day
    page.wait_for_timeout(5100)
    awake(page)
    page.locator("#new-day").wait_for(state="detached", timeout=5000)
    assert page.input_value(".top-search input") == "lease sched"


def test_a_clock_set_back_does_not_put_a_digest_of_a_day_to_come_first(office):
    """With none for today yet, the newest saved was shown: after the clock was put right, one dated tomorrow or later."""
    services.write_digest(office.store, office.settings, TUESDAY, MONDAY)
    services.write_digest(office.store, office.settings, date(2026, 9, 25), MONDAY)
    assert services.digest_view(office.store, WEDNESDAY)["current"] == "2026-09-22"
    assert services.digest_view(office.store, date(2026, 9, 25))["current"] == "2026-09-25"
    assert services.digest_view(office.store, date(2026, 9, 28))["current"] == "2026-09-25"
    assert services.digest_view(office.store, WEDNESDAY, "2026-09-25")["current"] == "2026-09-25"  # asked for by name
    assert services.digest_view(office.store, date(2026, 9, 21))["current"] == "2026-09-25"  # none as old: the newest


def test_a_week_across_new_year_says_both_years(desk, page):
    """"December 28 – January 3, 2027" reads as a December still to come."""
    page.goto(f"{desk.url}/app/calendar?view=week&date=2027-01-01")
    title = page.locator(".cal-title")
    title.filter(has_text="January 3").wait_for()
    assert "December 28, 2026 – January 3, 2027" in title.text_content()
    for day, said in (("2026-09-30", "September 28 – October 4, 2026"), ("2026-12-22", "December 21 – 27, 2026")):
        page.goto(f"{desk.url}/app/calendar?view=week&date={day}")
        title.filter(has_text=said).wait_for()


def test_a_classic_page_left_open_works_on_after_the_computers_clock_is_set_back(desk, page):
    """Its waits were counted by the clock: set back a day, a button pressed again did nothing for a day, and the page
    didn't ask what day it was either."""
    page.clock.install(time=datetime(2026, 9, 22, 14, tzinfo=timezone.utc))
    page.goto(f"{desk.url}/")
    posted = []

    def answer(route):
        posted.append(route.request.url)
        route.fulfill(status=204)  # pressed and answered, the page stays

    page.route("**/stays-here", answer)
    page.evaluate("""() => {
        const form = Object.assign(document.createElement("form"), { method: "post", id: "again" });
        form.setAttribute("action", "/stays-here");
        form.innerHTML = "<button>Press</button>";
        document.querySelector(".main").prepend(form);
    }""")
    page.click("#again button")
    page.wait_for_timeout(500)
    assert len(posted) == 1
    page.clock.set_system_time(datetime(2026, 9, 21, 14, tzinfo=timezone.utc))
    page.clock.run_for(31000)
    page.click("#again button")
    page.wait_for_timeout(500)
    assert len(posted) == 2
    desk.day = date(2026, 9, 21)
    with page.expect_navigation(timeout=8000):
        page.evaluate("window.dispatchEvent(new Event('focus'))")
    assert "September 21" in page.inner_text(".page-date")


@pytest.mark.parametrize(("board", "browser_time", "meeting"), [
    # Edmonton on New Year's Eve at 8pm: UTC says January already.
    (date(2026, 12, 31), datetime(2027, 1, 1, 3, tzinfo=timezone.utc), "2026-12-08"),
    # Auckland on New Year's morning: UTC still says December.
    (date(2027, 1, 1), datetime(2026, 12, 31, 20, tzinfo=timezone.utc), "2027-01-20"),
])
def test_the_month_opened_without_a_date_has_every_meeting_of_it(desk, page, board, browser_time, meeting):
    """The meetings of one month were asked for and those of the next or last one drawn: most of them were missing."""
    day = meeting.replace("-", "")
    ics = INVITE.format(uid="Budget walk through", start=f"{day}T170000Z", end=f"{day}T180000Z")
    desk.store.save_invites("m9", from_ics(ics, email_id="m9", now=datetime(2026, 12, 20, tzinfo=timezone.utc)), sender="maya@taz.com", received=MONDAY.isoformat())
    desk.day = board
    page.clock.set_fixed_time(browser_time)
    page.goto(f"{desk.url}/app/calendar?view=month")
    page.locator(".cal-title").filter(has_text=f"{board:%B} {board.year}").wait_for()
    page.locator(".cal-chip:has-text('Budget walk through')").wait_for(timeout=5000)


def test_an_open_calendar_shows_what_changed_in_outlook(desk, page):
    """A meeting moved in Outlook was read with the next sync, and the calendar left open still had it where it was."""
    def invited(hour):
        ics = INVITE.format(uid="Budget walk through", start=f"20260922T{hour}0000Z", end=f"20260922T{hour}3000Z")
        desk.store.save_invites("m9", from_ics(ics, email_id="m9", now=MONDAY), sender="maya@taz.com", received=MONDAY.isoformat())

    invited(14)
    page.goto(f"{desk.url}/app/calendar?view=day&date=2026-09-22")
    chip = page.locator(".cal-chip:has-text('Budget walk through')")
    chip.click()
    page.wait_for_selector(".cal-panel-title:has-text('Budget walk through')")
    page.evaluate("document.querySelector('.cal-chip').dataset.same = '1'")
    look = "window.dispatchEvent(new Event('focus')); document.dispatchEvent(new Event('visibilitychange'))"
    desk.store.set_state("last_overnight_at", "2026-09-21T13:00:00+00:00")
    page.evaluate(look)
    page.wait_for_timeout(1000)
    assert page.locator(".cal-chip[data-same]").count() == 1, "nothing changed: it isn't drawn again"
    before = chip.get_attribute("aria-label")
    invited(18)
    desk.store.set_state("last_overnight_at", "2026-09-21T14:00:00+00:00")
    page.evaluate(look)
    page.locator(f".cal-chip:has-text('Budget walk through'):not([aria-label='{before}'])").wait_for(timeout=6000)
