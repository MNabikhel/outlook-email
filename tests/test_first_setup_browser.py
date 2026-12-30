"""The first set-up in a real browser: from no mail to Today, in both views. /api/setup/outlook and /api/setup/model are
stood in for here, in the shapes they answer with."""

from __future__ import annotations

import json
import re
import threading

import pytest

from controller_inbox import first_setup, model_roles, outlook_desktop, outlook_state, web
from controller_inbox.cli import load_sample
from controller_inbox.overnight import run_overnight
from liveserver import chromium_path, serving
from stand_in_lm_studio import GB, Computer
from test_first_screen import MAIL, _drop
from test_month_end_browser import page  # noqa: F401  (fixture)

pytestmark = [pytest.mark.browser, pytest.mark.skipif(chromium_path() is None, reason="no Chromium on this machine")]

OUTLOOK = {"state": "needs_yes", "said": "Outlook is here.", "action": {"id": "connect", "label": "Connect to Outlook"}, "percent": None,
           "mail": {"on": False, "read": 0}, "calendar": {"on": False, "said": ""}, "mailboxes": []}
MODEL = {"state": "no_model", "said": "LM Studio has no chat model yet. Small One fits this computer: LM Studio downloads about 2.5 GB from the internet, once.", "action": {"id": "download", "label": "Get the model"}, "percent": None, "model": "",
         "suggested": {"name": "Small One", "gb": 2.5}}


class StandIn:
    """The two addresses the other side answers, and what the page sent them."""

    def __init__(self, page):  # noqa: F811
        self.outlook, self.model, self.sent = json.loads(json.dumps(OUTLOOK)), dict(MODEL), []
        self.then = lambda name, body: None
        page.route("**/api/setup/outlook", lambda route: self._answer(route, "outlook"))
        page.route("**/api/setup/model", lambda route: self._answer(route, "model"))

    def _answer(self, route, name):
        if route.request.method == "POST":
            body = route.request.post_data_json
            self.sent.append((name, body))
            self.then(name, body)
        route.fulfill(json=getattr(self, name))


@pytest.fixture
def there(page, app):  # noqa: F811
    for name in ("outlook", "model"):  # this CloseDesk has both; what they answer is StandIn's
        app.get(f"/api/setup/{name}")(lambda: {})
    return StandIn(page)


@pytest.fixture
def app(store, settings):
    settings.ensure_data_dir()
    return web.create_app(settings, store)


@pytest.fixture
def url(app):
    with serving(app) as address:
        yield address


DROP = """(files) => { const d = new DataTransfer(); for (const [name, text] of files) d.items.add(new File([text], name));
  document.querySelector('.setup').dispatchEvent(new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: d})); }"""


def _choose(page, *files):  # noqa: F811
    """Through the page's own file chooser."""
    page.locator(".su-ways input[type=file]").first.set_input_files([{"name": name, "mimeType": "", "buffer": text.encode()} for name, text in files])


def _step(page, name):  # noqa: F811
    return page.locator(f'[data-step="{name}"]')


@pytest.mark.parametrize("view", ["/app", "/"])
def test_three_yeses_and_today_opens_by_itself(page, there, url, store, settings, view):  # noqa: F811
    def then(name, body):
        if body["do"] == "connect":
            there.outlook.update(state="reading", said="Copying your mail.", action=None, mail={"on": True, "read": 0})
        if body["do"] == "calendar_on":
            there.outlook["calendar"] = {"on": True, "said": "Your meetings show on Today."}
        if body["do"] == "download":
            there.model.update(state="downloading", said="Getting Small One.", percent=40, action={"id": "stop_download", "label": "Stop"})

    there.then = then
    page.goto(url + view)
    page.get_by_role("button", name="Connect to Outlook").click()
    page.get_by_role("button", name="Show my meetings").click()
    _step(page, "model").get_by_text("2.5 GB").wait_for()  # the chat, closed beside it, has the same sentence
    page.get_by_role("button", name="Get the model").click()
    page.get_by_role("progressbar", name="Getting Small One.").wait_for()
    page.get_by_text("Today opens by itself").wait_for()
    # Agreeing to the mail never agrees to the calendar with it.
    assert there.sent == [("outlook", {"do": "connect", "calendar": False}), ("outlook", {"do": "calendar_on"}), ("model", {"do": "download", "name": "Small One"})]
    assert first_setup.state(store)["calendar"] == "yes"  # said once: never listed as left
    _drop(settings)
    run_overnight(store, settings)
    page.get_by_text("June accrual").first.wait_for()
    assert page.locator(".setup").count() == 0


def test_while_outlook_is_copied_the_page_says_how_far_never_none(page, there, url):  # noqa: F811
    there.outlook.update(state="reading", said="Copying your mail.", action=None, percent=30, mail={"on": True, "read": 12})
    page.goto(url + "/app")
    page.get_by_role("progressbar", name="Copying your mail.").wait_for()
    said = _step(page, "mail").inner_text()
    assert "12 emails so far" in said and "0 emails" not in said and "no mail was found" not in said


def test_only_one_step_is_open_at_a_time(page, there, url):  # noqa: F811
    page.goto(url + "/app")
    page.get_by_role("button", name="Connect to Outlook").wait_for()
    assert page.locator(".su-step.open").count() == 1 and page.locator(".su-step.waits").count() == 2
    assert page.locator(".su-main").count() == 1


def test_an_email_chosen_on_the_page_is_read_and_today_opens(page, url, store):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-ways input[type=file]").set_input_files({"name": "dana.eml", "mimeType": "message/rfc822", "buffer": MAIL.encode()})
    page.get_by_text("June accrual").first.wait_for()  # the model is off here: the mail is the only step
    assert store.real_mail_count() == 1


def test_in_a_narrow_window_an_email_chosen_brings_today_too(page, there, url, store):  # noqa: F811
    there.outlook.update(state="not_windows", action=None)  # so the mail and the model are all there is to answer
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(url + "/app")
    page.locator(".su-ways input[type=file]").first.set_input_files({"name": "dana.eml", "mimeType": "message/rfc822", "buffer": MAIL.encode()})
    page.get_by_text("1 email is in.").wait_for()
    page.wait_for_timeout(2500)  # the model is still to be answered: the page stays
    page.locator("#list").get_by_role("button", name="Not now").click()
    page.locator(".setup").wait_for(state="detached")
    page.locator("#list .item", has_text="accrual").first.wait_for()


def test_an_email_dropped_beside_the_box_counts(page, url, store):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    page.evaluate(DROP, [["dana.eml", MAIL]])
    page.get_by_text("June accrual").first.wait_for()


def test_an_archive_chosen_is_refused_in_words(page, url, settings):  # noqa: F811
    page.goto(url + "/app")
    _choose(page, ("Old mail.pst", "x"))
    page.get_by_text("Old mail.pst wasn't added").wait_for()
    assert not list(settings.inbox_incoming.glob("*.pst"))


def test_emails_put_in_the_drop_folder_are_noticed(page, url, store, settings):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    _drop(settings)
    page.get_by_text("June accrual").first.wait_for()  # nothing was pressed


def test_a_file_that_cant_be_read_is_named_and_not_read_over_and_over(page, url, settings):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    _drop(settings, "bad.msg", "not a message")
    page.locator(".not-read", has_text="bad.msg").wait_for()
    assert page.locator(".su-step.open").count() == 1


def test_a_file_copied_in_slowly_is_read_once_it_is_whole(page, url, store, settings):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    file = settings.inbox_incoming / "slow.eml"
    with file.open("w") as copy:
        for part in range(0, len(MAIL), len(MAIL) // 30):  # over 9 seconds: looked at several times part way
            copy.write(MAIL[part : part + len(MAIL) // 30])
            copy.flush()
            page.wait_for_timeout(300)
    page.get_by_text("June accrual").first.wait_for()
    assert store.real_mail_count() == 1


def test_emails_dropped_while_others_are_added_are_added_too(page, url, store):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    page.evaluate(DROP, [["one.eml", MAIL]])
    page.evaluate(DROP, [["two.eml", MAIL.replace("Subject: ", "Subject: Second ").replace("Message-ID: <", "Message-ID: <second-")]])
    for _ in range(100):
        if store.real_mail_count() == 2:
            return
        page.wait_for_timeout(200)
    raise AssertionError(f"{store.real_mail_count()} of 2 came in")


def test_today_waits_for_an_email_added_while_others_were_read(page, url, store, settings):  # noqa: F811
    """The reading under way didn't take it, and the page went to Today: it lay in the drop folder unread."""
    _drop(settings)
    run_overnight(store, settings)
    asked = []

    def busy_once(route):
        asked.append(1)
        route.fulfill(json={"ok": True, "started": False}) if len(asked) == 1 else route.continue_()

    page.route("**/api/process", busy_once)
    page.goto(url + "/app/setup")
    page.locator(".su-drop").first.wait_for(state="attached")
    page.evaluate(DROP, [["two.eml", MAIL.replace("Subject: ", "Subject: Second ").replace("Message-ID: <", "Message-ID: <second-")]])
    page.wait_for_url(url + "/app")
    for _ in range(50):  # its reading began before the page moved
        if store.real_mail_count() == 2:
            return
        page.wait_for_timeout(200)
    raise AssertionError("the second email was never read")


def test_what_wasnt_added_stays_to_be_read(page, url, store):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    _choose(page, ("dana.eml", MAIL), ("Old mail.pst", "x"))
    page.get_by_text("1 email is in.").wait_for()
    page.wait_for_timeout(3500)
    assert page.get_by_text("Old mail.pst wasn't added").is_visible()
    page.get_by_role("link", name="Open Today").click()
    page.locator(".today-overview").wait_for()


def test_the_classic_page_with_a_file_that_cant_be_read_stands_still(page, url, store, settings):  # noqa: F811
    _drop(settings, "bad.msg", "not a message")
    run_overnight(store, settings)
    loads = []
    page.on("load", lambda _: loads.append(1))
    page.goto(url + "/")
    page.locator(".su-drop").wait_for()
    page.wait_for_timeout(3000)
    assert len(loads) == 1 and "bad.msg" in page.inner_text("body")


def test_a_model_that_comes_and_goes_moves_nobody(page, there, url, store, settings):  # noqa: F811
    _drop(settings)
    run_overnight(store, settings)
    there.outlook.update(state="connected", action=None, mail={"on": True, "read": 1}, calendar={"on": True, "said": ""})
    there.model.update(state="ready", action=None)
    page.goto(url + "/app/setup")
    page.get_by_text("Everything here can be changed in Settings").wait_for()
    there.model.update(state="no_model", action={"id": "start", "label": "Load it"})
    page.get_by_role("button", name="Load it").wait_for()
    there.model.update(state="ready", action=None)
    page.get_by_text("Everything here can be changed in Settings").wait_for()
    page.wait_for_timeout(2500)
    assert page.url.endswith("/app/setup")


def test_outlook_with_no_mail_in_it_still_leaves_the_other_ways(page, there, url):  # noqa: F811
    there.outlook.update(state="connected", action=None, mail={"on": True, "read": 0})
    page.goto(url + "/app")
    page.get_by_text("no mail was found there yet").wait_for()
    page.get_by_text("Add emails yourself").click()
    page.locator(".su-drop").wait_for()
    assert page.get_by_role("button", name="Load sample mailbox").is_visible()


@pytest.mark.parametrize("state", ["no_outlook", "new_outlook_only", "blocked"])
def test_where_outlook_cant_be_connected_mail_comes_in_as_files(page, there, url, state):  # noqa: F811
    there.outlook.update(state=state, said="Why it can't be.", action={"id": "drop", "label": "Add mail files"})
    page.goto(url + "/app")
    page.get_by_text("Why it can't be.").wait_for()
    assert page.locator(".su-main").all_inner_texts() == ["Add mail files"]
    with page.expect_file_chooser():
        page.locator(".su-main").click()
    assert there.sent == []


def test_connected_with_outlook_closed_says_so_and_what_to_press(page, there, url):  # noqa: F811
    there.outlook.update(state="closed", said="Outlook is closed, so no new mail comes in.", action={"id": "again", "label": "Open Outlook and read"}, mail={"on": True, "read": 0})
    page.goto(url + "/app")
    page.get_by_text("Outlook is closed, so no new mail comes in.").wait_for()
    assert "0 emails" not in _step(page, "mail").inner_text()
    page.get_by_role("button", name="Open Outlook and read").click()
    page.wait_for_timeout(300)
    assert there.sent == [("outlook", {"do": "again"})]


def test_a_drop_the_page_has_taken_isnt_added_twice(page, url):  # noqa: F811
    page.goto(url + "/app")
    page.locator(".su-drop").wait_for()
    sent = []
    page.on("request", lambda request: sent.append(request.url) if "/api/setup/mail" in request.url else None)
    page.evaluate("window.addEventListener('drop', (event) => event.preventDefault(), true)")
    page.evaluate(DROP, [["one.eml", MAIL]])
    page.wait_for_timeout(800)
    assert sent == []


def test_getting_lm_studio_first_isnt_an_answer_yet(page, there, url, store):  # noqa: F811
    there.outlook.update(state="not_windows", action=None)
    there.model.update(state="not_installed", said="LM Studio isn't here.", action={"id": "get", "label": "Get LM Studio"}, suggested=None)
    page.goto(url + "/app/setup")
    page.locator(".su-ways input[type=file]").first.wait_for(state="attached")
    _choose(page, ("dana.eml", MAIL))
    page.get_by_role("button", name="Get LM Studio").click()
    page.wait_for_timeout(500)
    assert there.sent == [("model", {"do": "get"})]
    assert first_setup.state(store)["model"] == ""  # still on Today's quiet line until it is there, or put off


def test_a_paused_download_asks_and_doesnt_say_it_goes_on(page, there, url, store, settings):  # noqa: F811
    _drop(settings)
    run_overnight(store, settings)
    there.outlook.update(state="not_windows", action=None)
    there.model.update(state="downloading", said="The download is paused at 40%.", percent=40, action={"id": "download", "label": "Go on with it"})
    page.goto(url + "/app/setup")
    step = _step(page, "model")
    step.get_by_role("button", name="Go on with it").wait_for()
    assert step.get_by_role("button", name="Not now").is_visible() and "by itself" not in step.inner_text()
    step.get_by_role("button", name="Go on with it").click()
    page.wait_for_timeout(300)
    assert there.sent == [("model", {"do": "download", "name": "Small One"})]


def test_the_model_is_got_from_the_set_up_and_the_side_bar_says_the_same(page, url, app, store, settings, monkeypatch):  # noqa: F811
    """With CloseDesk's own answers, on a made-up computer whose LM Studio has no model: one yes to a name and a size."""
    settings.llm, settings.llm_base_url = None, "http://127.0.0.1:1234/v1"
    monkeypatch.setattr(model_roles, "computer_memory", lambda: 16 * GB)
    pc = Computer(monkeypatch, models=())
    keeper = app.state.model_ready
    going = threading.Event()  # the download stands where it is until the test lets it go on

    def wait(seconds):
        pc.wait(seconds)
        if keeper._phase and keeper._phase["state"] == "downloading" and keeper._phase["percent"]:
            going.wait(30)

    keeper._sleep, keeper._clock = wait, pc.clock
    _drop(settings)
    run_overnight(store, settings)
    page.goto(url + "/app/setup")
    step, side = _step(page, "model"), page.locator('[data-stand="model"]')

    def same_said():
        page.wait_for_function("""() => { const side = document.querySelector('[data-stand="model"]');
          return side && document.querySelector('[data-step="model"] .su-body').textContent.includes(side.title); }""")

    step.get_by_role("button", name="Start LM Studio").wait_for()
    assert "lmstudio.ai" not in step.inner_text() and "Load one" not in step.inner_text()
    same_said()
    step.get_by_role("button", name="Start LM Studio").click()
    get = step.get_by_role("button", name=re.compile(r"^Download [\d.]+ GB$"))
    get.wait_for()
    same_said()
    assert pc.asked_for == [], "nothing is downloaded before the yes"
    get.click()
    side.filter(has_text=re.compile(r"Downloading \d+%")).wait_for()
    same_said()
    step.get_by_role("button", name="Stop the download").wait_for()
    going.set()
    side.filter(has_text=re.compile("On$")).wait_for(timeout=15000)
    assert len(pc.asked_for) == 1 and first_setup.state(store)["model"] == "yes"


@pytest.mark.parametrize("view", ["/", "/app"])
def test_the_mails_step_doesnt_wait_for_a_slow_look_at_lm_studio(page, there, url, view):  # noqa: F811
    held = []
    page.route("**/api/setup/model", held.append)
    page.goto(url + view)
    page.get_by_role("button", name="Connect to Outlook").wait_for(timeout=5000)
    page.wait_for_timeout(2500)
    assert len(held) == 1, "one question at a time"
    page.unroute("**/api/setup/model", held.append)
    there.model.update(state="ready", said="The model is ready: small-one.", action=None, model="small-one", suggested=None)
    held[0].fulfill(json=there.model)
    _step(page, "model").get_by_text("The model is ready: small-one.").wait_for()


def test_a_silent_model_on_another_computer_isnt_done(page, there, url):  # noqa: F811
    there.outlook.update(state="connected", action=None, mail={"on": True, "read": 0}, calendar={"on": True, "read": True, "said": ""})
    there.model.update(state="elsewhere", said="The model is set to run on 10.0.0.5, and it isn't answering.", action=None, model="", suggested=None)
    page.goto(url + "/app/setup")
    _step(page, "model").get_by_role("button", name="Not now").wait_for()
    assert "Done" not in _step(page, "model").inner_text()
    page.locator('[data-stand="model"]').filter(has_text="Off").wait_for()


def test_not_now_goes_on_and_is_not_asked_again(page, there, url):  # noqa: F811
    there.outlook.update(state="connected", action=None, mail={"on": True, "read": 0})
    page.goto(url + "/app")
    _step(page, "calendar").get_by_role("button", name="Not now").click()
    _step(page, "model").get_by_role("button", name="Not now").click()
    page.get_by_text("That is all").wait_for()
    page.reload()
    page.get_by_text("That is all").wait_for()
    assert page.get_by_role("button", name="Not now").count() == 0
    _step(page, "calendar").get_by_role("button", name="Set it up").click()
    page.get_by_role("button", name="Show my meetings").wait_for()


def test_the_keys_alone_go_through_it(page, there, url):  # noqa: F811
    there.then = lambda name, body: there.outlook.update(state="connected", action=None, mail={"on": True, "read": 0}) if body["do"] == "connect" else None
    page.goto(url + "/app")
    page.get_by_role("button", name="Connect to Outlook").focus()
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Show my meetings").wait_for()
    assert page.evaluate("document.activeElement.textContent") == "Your calendar"
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Get the model").wait_for()
    assert "local AI model" in page.evaluate("document.activeElement.textContent")


def test_what_went_wrong_is_said_in_its_step_and_can_be_pressed_again(page, url, store, settings, monkeypatch):  # noqa: F811
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    answers = iter([409, 200])
    page.route("**/api/settings/outlook/connect", lambda route: route.fulfill(status=next(answers), json={"detail": "Outlook didn't answer. Open it, then try again."}))
    # A CloseDesk without the steps' own addresses: what it has does it.
    page.route("**/api/setup", lambda route: route.fulfill(json={**route.fetch().json(), "has": []}))
    page.goto(url + "/app")
    page.get_by_role("button", name="Connect to Outlook").click()
    page.get_by_text("Outlook didn't answer").wait_for()
    page.get_by_role("button", name="Connect to Outlook").click()
    page.get_by_text("Outlook didn't answer").wait_for(state="detached")


def test_from_the_sample_today_leads_back_and_can_be_told_to_stop(page, url, store, settings):  # noqa: F811
    page.goto(url + "/app")
    page.get_by_role("button", name="Load sample mailbox").click()
    line = page.locator("#setup-line >> visible=true")
    line.get_by_role("link", name="Go on with the set-up").click()
    page.get_by_text("What you see now is sample mail").wait_for()
    page.get_by_role("link", name="Open Today").click()
    line.get_by_role("button", name="Don't remind me").click()
    line.wait_for(state="detached")
    page.reload()
    page.locator(".today-overview").wait_for()
    assert page.locator("#setup-line").count() == 0


def test_process_new_mail_with_none_there_leads_to_how_mail_gets_in(page, url, store, settings):  # noqa: F811
    _drop(settings)
    run_overnight(store, settings)
    page.goto(url + "/app")
    page.locator(".today-overview").wait_for()
    page.locator("#process-btn").click()
    page.locator(".toast", has_text="No new files.").get_by_role("button", name="How to add mail").click()
    page.get_by_text("Add more mail").click()
    page.locator(".su-drop").wait_for()


def test_the_sample_label_leads_to_your_own_mail(page, url, store, settings):  # noqa: F811
    load_sample(store, settings)
    first_setup.close(store, settings)  # with the line put away, too
    page.goto(url + "/app")
    page.get_by_role("link", name="sample mailbox").click()
    page.get_by_text("What you see now is sample mail").wait_for()


def test_opened_from_settings_with_all_done_it_stays(page, url, store, settings):  # noqa: F811
    first_setup.whose(store, settings)
    _drop(settings)
    run_overnight(store, settings)
    page.goto(url + "/app/settings")
    page.locator("#set-setup").click()
    page.get_by_text("Everything here can be changed in Settings").wait_for()
    page.wait_for_timeout(3500)
    assert page.url.endswith("/app/setup")


@pytest.mark.parametrize("path", ["/app", "/"])
@pytest.mark.parametrize("width, size", [(390, "normal"), (640, "larger"), (1280, "normal")])
def test_nothing_is_cut_off_in_a_narrow_window(page, there, url, store, path, width, size):  # noqa: F811
    from controller_inbox import appearance

    appearance.save(store, text_size=size)
    page.set_viewport_size({"width": width, "height": 700})
    page.goto(url + path)
    page.get_by_text("Add emails yourself instead").click()
    cut = page.evaluate("""() => { const box = document.querySelector('.setup'); const edge = box.getBoundingClientRect().right + 1;
      return [...box.querySelectorAll('*')].filter((el) => el.getClientRects().length && el.getBoundingClientRect().right > edge).map((el) => el.className); }""")
    assert cut == []


def test_a_click_on_all_mail_with_none_is_the_set_up_too(page, url):  # noqa: F811
    page.goto(url + "/app/all")
    page.locator(".setup").wait_for()
    page.get_by_role("link", name=re.compile("^Today")).first.click()
    assert page.locator(".setup").count() == 1


# Adding saved emails with classic Outlook on the computer, coming back to it, and what stays on the page ----------------


@pytest.mark.parametrize("view", ["/app", "/"])
def test_with_saved_emails_the_calendar_waits_for_outlook_and_outlook_can_still_be_connected(page, there, url, view):  # noqa: F811
    """"Show my meetings" was offered, and answered "Connect Outlook first", with no button for that anywhere."""
    page.goto(url + view)
    page.get_by_text("Add emails yourself instead").click()
    _choose(page, ("dana.eml", MAIL))
    _step(page, "mail").get_by_text("1 email is in.").wait_for()
    page.get_by_role("button", name="Get the model").wait_for()
    assert _step(page, "calendar").count() == 0 and there.sent == []
    there.then = lambda name, body: there.outlook.update(state="connected", action=None, mail={"on": True, "read": 3})
    page.get_by_text("Connect to Outlook as well").click()
    page.wait_for_timeout(3500)  # looked at again meanwhile: it stays unfolded
    page.get_by_role("button", name="Connect to Outlook").click()
    page.get_by_role("button", name="Show my meetings").wait_for()
    assert there.sent == [("outlook", {"do": "connect", "calendar": False})]


def test_a_calendar_not_read_yet_isnt_said_to_be_there(page, there, url):  # noqa: F811
    there.outlook.update(state="connected", action=None, mail={"on": True, "read": 3}, calendar={"on": True, "read": False, "said": "Your calendar is read with the next mail."})
    page.goto(url + "/app/setup")
    page.get_by_text("read with the next mail").wait_for()
    said = _step(page, "calendar").inner_text()
    assert "Agreed" in said and "Done" not in said and "meetings show" not in said
    there.outlook["calendar"] = {"on": True, "read": True, "said": ""}
    _step(page, "calendar").get_by_text("Your meetings show on Today").wait_for()
    assert "Done" in _step(page, "calendar").inner_text()


def test_the_line_on_today_while_the_first_mail_is_read_has_the_way_back_and_no_stray_sign(page, url, app, store, settings, monkeypatch):  # noqa: F811
    first_setup.whose(store, settings)
    _drop(settings)
    run_overnight(store, settings)
    over = threading.Event()
    app.state.job.start(lambda progress: over.wait(60) and None)
    try:
        page.goto(url + "/app")
        line = page.locator("#setup-line:visible").first
        line.wait_for()
        assert line.inner_text().strip() == first_setup.READING
        first_setup._keep(store, calendar="", closed=False)
        monkeypatch.setattr(first_setup, "left", lambda *a, **k: ["calendar"])
        page.reload()
        line.get_by_role("link", name="Go on with the set-up").wait_for()
        assert "your calendar" in line.inner_text()
    finally:
        over.set()


@pytest.mark.parametrize("files", [[], [("ok.eml", MAIL)]])
def test_the_classic_page_keeps_saying_what_wasnt_added_when_another_file_cant_be_read(page, there, url, files):  # noqa: F811
    there.outlook.update(state="not_windows", action=None)  # so the model is still to be answered
    page.goto(url + "/")
    page.locator(".su-drop").wait_for()
    _choose(page, ("bad.msg", "not a message"), ("Old mail.pst", "x"), *files)
    page.locator("#not-read .not-read", has_text="bad.msg").wait_for()
    page.wait_for_timeout(2500)
    assert page.get_by_text("Old mail.pst wasn't added").is_visible() and page.locator(".setup").count() == 1
    page.locator("#not-read").get_by_role("button", name="Take off Today").click()
    page.locator(".not-read").wait_for(state="detached")


@pytest.mark.parametrize("name", ["Other folders, or further back", "Add emails yourself"])
def test_the_keys_stay_on_a_link_or_a_fold_while_the_step_is_drawn_again(page, there, url, name):  # noqa: F811
    there.outlook.update(state="connected", action=None, mail={"on": True, "read": 0})
    page.goto(url + "/app")
    part = _step(page, "mail").locator("a, summary", has_text=name)
    part.wait_for()
    page.wait_for_timeout(500)
    part.focus()
    for read in range(1, 4):  # something in the step changes at each look
        there.outlook.update(mailboxes=[str(read)])
        page.wait_for_timeout(3200)
        assert page.evaluate("document.activeElement.textContent") == name


def test_the_side_bar_marks_today_on_the_first_page(page, there, url):  # noqa: F811
    there.outlook.update(state="not_windows", action=None)
    page.goto(url + "/app")
    page.locator(".setup .su-drop").wait_for()
    page.wait_for_timeout(1500)
    marked = page.locator(".rail-item[aria-current=page]")
    assert marked.all_inner_texts()[0].startswith("Today")
    _choose(page, ("dana.eml", MAIL))
    page.get_by_text("1 email is in.").wait_for()
    page.wait_for_timeout(3500)  # the model is still to be answered: the set-up stays, with mail there now
    assert page.locator(".setup").count() == 1 and marked.all_inner_texts()[0].startswith("Today")


def test_the_side_bar_says_what_the_set_up_says(page, there, url, monkeypatch):  # noqa: F811
    """Side bar and set-up stand beside each other: one said "Not connected" until the next look, a minute later."""
    page.unroute("**/api/setup/outlook")  # CloseDesk's own answer: both are made from outlook_state.py
    stands = dict(there.outlook)
    monkeypatch.setattr(outlook_state, "now", lambda *a, **k: dict(stands))
    page.goto(url + "/app")
    page.get_by_role("button", name="Connect to Outlook").wait_for()
    mail, model = page.locator('[data-stand="mail"]'), page.locator('[data-stand="model"]')
    stands.update(state="blocked", said="Outlook asks for a password.", action=None, mail={"on": True, "read": 0})
    there.model.update(state="downloading", said="Getting Small One.", percent=40, action=None)
    mail.filter(has_text="Needs a look").wait_for(timeout=8000)
    model.filter(has_text="Downloading 40%").wait_for(timeout=8000)
    assert mail.get_attribute("title") == "Outlook asks for a password." and "Outlook asks for a password." in _step(page, "mail").inner_text()


def test_the_way_back_from_the_set_up_goes_back(page, url, store, settings):  # noqa: F811
    load_sample(store, settings)
    page.goto(url + "/app/setup")
    page.locator(".setup .su-step").first.wait_for()
    page.locator(".top-back").click()
    page.wait_for_url("**/app")
    page.locator(".today-overview").wait_for()


@pytest.mark.parametrize("wide", [1280, 700])
def test_today_has_the_line_on_the_set_up_under_the_payment_warnings(page, url, store, settings, wide):  # noqa: F811
    load_sample(store, settings)
    page.set_viewport_size({"width": wide, "height": 900})
    page.goto(url + "/app")
    line = page.locator("#setup-line:visible")
    line.wait_for()
    assert line.count() == 1
    if wide > 900:  # a narrow window has the held email in its list, not in a box of its own over it
        assert page.locator(".card-danger:visible").first.bounding_box()["y"] < line.bounding_box()["y"]
    page.locator("#setup-line:visible").get_by_role("button", name="Don't remind me").click()
    line.wait_for(state="detached")


def test_opening_lm_studio_from_the_set_up_stays_for_the_question_that_follows(page, there, url, store, settings):  # noqa: F811
    """A new LM Studio has no model in it: its download is a question of its own, asked once LM Studio is open. Today
    opened after two seconds and said the model carried on by itself, and nobody was asked."""
    there.outlook.update(state="not_windows", action=None)
    there.model.update(state="never_opened", said="LM Studio hasn't been opened yet.", action={"id": "start", "label": "Open LM Studio"}, suggested=None)
    first_setup.whose(store, settings)
    _drop(settings)
    run_overnight(store, settings)

    def then(name, body):
        if body["do"] == "start":
            there.model.update(state="starting", said="LM Studio is opening for the first time.", action=None)
        if body["do"] == "download":
            there.model.update(state="downloading", said="Getting Small One.", percent=40, action={"id": "stop_download", "label": "Stop"}, suggested=None)

    there.then = then
    page.goto(url + "/app/setup")
    page.get_by_role("button", name="Open LM Studio").click()
    page.get_by_text("opening for the first time").first.wait_for()
    page.wait_for_timeout(5000)
    assert page.url.endswith("/app/setup") and "That is all" not in page.locator(".setup").inner_text()
    there.model = dict(MODEL)
    page.get_by_role("button", name="Get the model").click()
    page.get_by_text("June accrual").first.wait_for()  # that goes on by itself: Today
    assert there.sent[-1] == ("model", {"do": "download", "name": "Small One"})
