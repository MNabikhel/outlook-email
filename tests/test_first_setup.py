"""The first set-up (first_setup.py, /api/setup): what is asked, what is remembered, and whom it leaves alone."""

from __future__ import annotations

import io
import threading
import time
import zipfile
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from controller_inbox import first_setup, folder_mail, local_llm, mail_drop, outlook_desktop, outlook_found, outlook_sync, web, web_api
from controller_inbox.cli import load_sample
from controller_inbox.overnight import run_overnight
from helpers import PAGE
from test_first_screen import MAIL, _drop
from test_outlook_sync import FakeOutlook


@pytest.fixture
def api(store, settings):
    settings.ensure_data_dir()
    return TestClient(web.create_app(settings, store), headers=PAGE)


@pytest.fixture(autouse=True)
def not_a_windows_computer(monkeypatch):
    """Whatever computer the tests run on: one with Windows and no Outlook says something else."""
    nothing = outlook_found.Found(windows=False, classic=False, new=False, uses_new=False, running=False, set_up=None, blocked="")
    monkeypatch.setattr(outlook_found, "look", lambda: nothing)
    monkeypatch.setattr(outlook_desktop, "available", lambda: "Reading Outlook directly works on Windows with classic Outlook.")


@pytest.fixture
def outlook_here(monkeypatch):
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")


@pytest.fixture
def a_model_could(monkeypatch, settings):
    """The local model isn't turned off, and none runs."""
    monkeypatch.setattr(type(settings), "llm_mode", property(lambda self: "auto"))
    monkeypatch.setattr(settings.__class__, "llm_base_url", "http://127.0.0.1:9", raising=False)


def test_a_new_person_is_asked_for_mail_and_what_this_computer_can_do(api, a_model_could):
    now = api.get("/api/setup").json()
    assert now["whose"] == "new" and now["left"] == ["mail", "model"]  # no classic Outlook here: no calendar step
    assert now["outlook"]["state"] == "not_windows" and now["outlook"]["action"]["id"] == "drop"
    assert now["model"]["state"] == "closed"


def test_with_outlook_here_the_calendar_is_a_question_of_its_own(api, store, outlook_here):
    now = api.get("/api/setup").json()
    assert now["left"] == ["mail", "calendar"] and now["outlook"]["state"] == "needs_yes"
    assert now["copies"] == "your Inbox and the folders in it, the last 30 days"
    outlook_sync.connect(store, calendar=False)
    assert "calendar" in api.get("/api/setup").json()["left"]  # agreeing to the mail isn't agreeing to the calendar
    outlook_sync.set_calendar(store, True)
    assert "calendar" not in api.get("/api/setup").json()["left"]


def test_the_page_is_told_which_addresses_are_here(store, settings):
    app = web.create_app(settings, store)
    api = TestClient(app, headers=PAGE)
    there = {name for name in ("outlook", "model") if api.get(f"/api/setup/{name}").status_code != 404}
    assert set(api.get("/api/setup").json()["has"]) == there
    app.get("/api/setup/outlook")(lambda: {})
    assert "outlook" in api.get("/api/setup").json()["has"]


def test_whose_it_is_is_kept_as_closedesk_opens(store, settings):
    _drop(settings)
    run_overnight(store, settings)
    assert first_setup.whose(store, settings) == "before" and not store.get_state(first_setup.KEY)  # asked, not written
    first_setup.decide(store, settings)
    assert first_setup.state(store)["whose"] == "before"


def test_not_now_is_remembered_and_can_be_taken_back(api, store, a_model_could):
    assert api.post("/api/setup", json={"step": "model", "answer": "later"}).json()["left"] == ["mail"]
    again = TestClient(api.app, headers=PAGE)  # another window
    assert again.get("/api/setup").json()["answers"]["model"] == "later"
    assert api.post("/api/setup", json={"step": "model", "answer": ""}).json()["left"] == ["mail", "model"]


@pytest.mark.parametrize("sent", [{"step": "mail", "answer": "later"}, {"step": "model", "answer": "perhaps"}, {}])
def test_an_answer_that_isnt_one_is_refused(api, sent):
    assert api.post("/api/setup", json=sent).status_code == 400


def test_someone_who_already_uses_closedesk_is_left_alone(store, settings, a_model_could):
    _drop(settings)
    run_overnight(store, settings)
    api = TestClient(web.create_app(settings, store), headers=PAGE)
    assert api.get("/api/setup").json()["whose"] == "before"
    assert api.get("/api/state").json()["setup"] is None


def test_someone_with_outlook_connected_is_left_alone_with_no_mail_yet(store, settings, outlook_here):
    outlook_sync.connect(store, calendar=False)
    assert first_setup.whose(store, settings) == "before"


def test_today_says_quietly_what_is_left_until_told_not_to(api, store, settings, a_model_could):
    load_sample(store, settings)
    said = api.get("/api/state").json()["setup"]
    assert said == {"left": ["mail", "model"], "said": "This is invented sample mail, on the sample's own day. Still to set up, when it suits you: your own mail and the local AI model."}
    before = api.get("/api/state").json()["version"]
    api.post("/api/setup", json={"step": "model", "answer": "later"})
    after = api.get("/api/state").json()
    assert after["setup"]["said"].endswith(": your own mail.") and after["version"] != before
    api.post("/api/setup", json={"close": True})
    assert api.get("/api/state").json()["setup"] is None


def test_the_first_today_says_more_is_coming_and_never_again(store, settings):
    first_setup.whose(store, settings)
    first_setup.close(store, settings)  # not a reminder: said to someone who wants none, too
    said = lambda working: first_setup.reminder(store, settings, model_ready=True, working=working)  # noqa: E731
    assert said(True) is None  # nothing of theirs is in yet: the set-up shows how far it is
    _drop(settings)
    run_overnight(store, settings)
    assert said(True) == {"left": [], "said": first_setup.READING}
    assert said(False) is None and said(True) is None  # read once to its end: not said each morning


def test_the_classic_today_on_the_sample_leads_to_your_own_mail(api, store, settings):
    load_sample(store, settings)
    page = api.get("/").text
    assert "invented sample mail" in page and 'href="/app/setup"' in page
    _drop(settings)
    run_overnight(store, settings)
    assert "invented sample mail" not in api.get("/").text


def test_the_classic_today_has_the_quiet_line_and_puts_it_away(api, store, settings, a_model_could):
    api.get("/api/setup")
    _drop(settings)
    run_overnight(store, settings)
    page = api.get("/").text
    assert "Still to set up, when it suits you: the local AI model." in page and 'href="/app/setup"' in page
    assert "Still to set up" not in api.post("/setup/close").text
    assert 'href="/app/setup"' in api.get("/settings").text


def test_with_everything_answered_today_says_nothing(api, store, settings):
    api.get("/api/setup")
    _drop(settings)
    run_overnight(store, settings)
    assert first_setup.whose(store, settings) == "new" and api.get("/api/state").json()["setup"] is None


def test_an_email_dropped_on_the_page_is_read_like_one_in_the_folder(api, store, settings):
    reply = api.post("/api/setup/mail", params={"name": "Re: June accrual.eml"}, content=MAIL.encode())
    assert reply.status_code == 200 and api.get("/api/setup").json()["waiting"] == 1
    run_overnight(store, settings)
    now = api.get("/api/setup").json()
    assert now["own"] == 1 and now["waiting"] == 0


def test_the_set_up_takes_and_counts_what_add_mail_files_does(api, store, settings):
    """A zip of saved emails went into the drop folder and wasn't counted: with a run under way, nothing read it after."""
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as file:
        file.writestr("June accrual.eml", MAIL)
    assert api.post("/api/setup/mail", params={"name": "mail.zip"}, content=packed.getvalue()).status_code == 200
    now, state = api.get("/api/setup").json(), api.get("/api/state").json()
    assert now["waiting"] == 1 == state["files_waiting"] and store.real_mail_count() == 0
    run_overnight(store, settings)
    assert api.get("/api/setup").json()["waiting"] == 0 and store.real_mail_count() == 1


def test_two_emails_of_one_name_are_both_kept(api, settings):
    for text in ("one", "two"):
        api.post("/api/setup/mail", params={"name": "Invoice.eml"}, content=text.encode())
    assert {path.read_text() for path in settings.inbox_incoming.glob("*.eml")} == {"one", "two"}


@pytest.mark.parametrize("name", ["../../outside.eml", "..\\..\\outside.eml", "/etc/outside.eml", "C:\\outside.eml"])
def test_a_dropped_email_goes_nowhere_but_the_drop_folder(api, settings, name):
    kept = api.post("/api/setup/mail", params={"name": name}, content=b"x").json()["file"]
    assert (settings.inbox_incoming / kept).is_file() and kept == "outside.eml"


@pytest.mark.parametrize("name, data, said", [("Old mail.pst", b"x", "wasn't added"), ("invoice.url", b"x", "only a link"), ("a.msg", b"", "is empty")])
def test_what_brings_no_mail_is_refused_in_words(api, settings, name, data, said):
    reply = api.post("/api/setup/mail", params={"name": name}, content=data)
    assert reply.status_code == 400 and said in reply.json()["detail"]
    assert not [path for path in settings.inbox_incoming.iterdir() if path.name != ".gitkeep"]


@pytest.mark.parametrize("subject", ["Re: Q3 accrual " * 20, "\u8acb\u6c42\u66f8" * 60])
def test_an_email_with_a_very_long_name_is_still_an_email(api, store, settings, subject):
    for _ in range(2):
        assert api.post("/api/setup/mail", params={"name": f"{subject}.eml"}, content=MAIL.encode()).status_code == 200
    kept = list(settings.inbox_incoming.glob("*.eml"))
    assert len(kept) == 2 and api.get("/api/setup").json()["waiting"] == 2


def test_two_answers_at_once_are_both_kept(store, settings):
    first_setup.whose(store, settings)
    for _ in range(40):
        first_setup.answer(store, settings, "calendar", "")
        first_setup.answer(store, settings, "model", "")
        both = [threading.Thread(target=first_setup.answer, args=(store, settings, step, "later")) for step in ("calendar", "model")]
        for one in both:
            one.start()
        for one in both:
            one.join()
        kept = first_setup.state(store)
        assert (kept["calendar"], kept["model"]) == ("later", "later")


def test_a_file_that_grows_in_the_drop_folder_is_told_apart(api, settings):
    mark = lambda: api.get("/api/setup").json()["waiting_mark"]  # noqa: E731
    empty = mark()
    file = settings.inbox_incoming / "big.eml"
    file.write_text("half")
    half = mark()
    file.write_text("half and the rest")
    assert len({empty, half, mark()}) == 3 and mark() == mark()


def test_an_email_too_large_is_refused(api, settings, monkeypatch):
    monkeypatch.setattr(mail_drop, "MAX_ONE", 10)
    assert api.post("/api/setup/mail", params={"name": "a.eml"}, content=b"x" * 11).status_code == 400


def test_another_website_cant_add_mail(store, settings):
    settings.ensure_data_dir()
    other = TestClient(web.create_app(settings, store))
    assert other.post("/api/setup/mail", params={"name": "a.eml"}, content=b"x").status_code == 403
    assert other.post("/api/setup/mail", params={"name": "a.eml"}, content=b"x", headers={**PAGE, "Origin": "http://elsewhere.example"}).status_code == 403


def test_the_classic_first_page_has_the_same_set_up(api):
    page = api.get("/").text
    assert "/static/ui/setup.js" in page and 'action="/demo/reload"' in page  # and what works without scripts


def test_someone_who_adds_saved_emails_isnt_asked_for_outlooks_calendar(api, store, settings, outlook_here):
    """"Show my meetings" could only be answered with "Connect Outlook first"."""
    assert "calendar" in api.get("/api/setup").json()["left"]
    _drop(settings)
    run_overnight(store, settings)
    assert "calendar" not in api.get("/api/setup").json()["left"]
    outlook_sync.connect(store, calendar=False)
    assert "calendar" in api.get("/api/setup").json()["left"]


def test_a_step_seen_done_is_never_asked_again(store, settings, outlook_here, a_model_could):
    first_setup.whose(store, settings)
    _drop(settings)
    run_overnight(store, settings)
    outlook_sync.connect(store, calendar=True)  # in Settings, not in the set-up
    assert first_setup.reminder(store, settings, model_ready=True) is None
    outlook_sync.set_calendar(store, False)
    assert first_setup.reminder(store, settings, model_ready=False) is None, "LM Studio is closed the next morning"
    assert first_setup.state(store)["calendar"] == first_setup.state(store)["model"] == "yes"


def test_a_yes_that_leads_to_the_question_of_the_download_still_has_it_to_answer(store, settings, a_model_could):
    """Open LM Studio is a yes too, and LM Studio then has no model in it: Today says so, until it is answered."""
    first_setup.whose(store, settings)
    _drop(settings)
    run_overnight(store, settings)
    first_setup.answer(store, settings, "model", "yes")
    asks = {"state": "no_model", "action": {"id": "download", "label": "Download 2.5 GB"}, "suggested": {"name": "Small One", "gb": 2.5}}
    assert first_setup.reminder(store, settings, model_ready=False, model=asks)["left"] == ["model"]
    closed = {"state": "closed", "action": {"id": "start", "label": "Start LM Studio"}, "suggested": None}
    assert first_setup.reminder(store, settings, model_ready=False, model=closed) is None
    first_setup.answer(store, settings, "model", "later")
    assert first_setup.reminder(store, settings, model_ready=False, model=asks) is None


def test_what_is_seen_done_is_kept_for_no_one_who_used_closedesk_before(store, settings):
    _drop(settings)
    run_overnight(store, settings)
    first_setup.left(store, settings, model_ready=True)
    assert not store.get_state(first_setup.KEY)


def test_while_the_first_mail_is_read_what_is_left_is_named_with_the_way_back(store, settings, a_model_could):
    first_setup.whose(store, settings)
    _drop(settings)
    run_overnight(store, settings)
    said = first_setup.reminder(store, settings, model_ready=False, working=True)
    assert said["left"] == ["model"] and said["said"].startswith(first_setup.READING) and "the local AI model" in said["said"]


@pytest.mark.parametrize(("about", "reads"), [(None, True), ({"kind": "startup"}, True), ({"kind": "outlook"}, True), ({"kind": "folder", "auto": True}, True), ({"kind": "index"}, False), ({"kind": "vision"}, False)])
def test_only_a_run_that_brings_mail_reads_the_first_mail(about, reads):
    assert first_setup.first_reading({"state": "running", "about": about}) is reads
    assert not first_setup.first_reading({"state": "done", "about": about})


def _outlook(monkeypatch):
    class Counting(FakeOutlook):
        reads = 0

        def calendar(self, start, end):
            Counting.reads += 1
            return outlook_desktop.CalendarRead([])

    @contextmanager
    def connect(**_how):
        yield Counting()

    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    monkeypatch.setattr(outlook_desktop, "connect", connect)
    return Counting


def _until(true, seconds: float = 20) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.05)
    return False


def test_a_yes_to_the_calendar_during_a_run_is_read_after_it(store, settings, monkeypatch):
    """The run was past the calendar's turn (the model was reading): nothing was read, and the set-up said Done."""
    settings.ensure_data_dir()
    app = web.create_app(settings, store)
    api = TestClient(app, headers=PAGE)
    outlook = _outlook(monkeypatch)
    outlook_sync.connect(store, calendar=False)
    over = threading.Event()
    assert app.state.job.start(lambda progress: over.wait(20) and None)
    assert api.post("/api/settings/outlook/calendar", json={"on": True, "now": True}).status_code == 200
    shown = api.get("/api/setup").json()["outlook"]["calendar"]
    assert shown["on"] and shown["read"] is False and shown["said"] == "Your calendar is read with the next mail." and outlook.reads == 0
    over.set()
    assert _until(lambda: api.get("/api/setup").json()["outlook"]["calendar"]["read"])
    assert outlook.reads == 1 and api.get("/api/setup").json()["outlook"]["calendar"]["said"].startswith("Your calendar was read ")


def test_a_yes_to_the_calendar_from_the_steps_own_address_is_read_after_the_run_too(store, settings, monkeypatch):
    """The set-up's steps press /api/setup/outlook: during a run its yes started nothing, and nothing came after it."""
    settings.ensure_data_dir()
    app = web.create_app(settings, store)
    api = TestClient(app, headers=PAGE)
    outlook = _outlook(monkeypatch)
    outlook_sync.connect(store, calendar=False)
    over = threading.Event()
    assert app.state.job.start(lambda progress: over.wait(20) and None)
    said = api.post("/api/setup/outlook", json={"do": "calendar_on"}).json()["calendar"]
    assert said["on"] and said["read"] is False and outlook.reads == 0
    over.set()
    assert _until(lambda: api.get("/api/setup/outlook").json()["calendar"]["read"] is True)
    assert outlook.reads == 1
    assert api.post("/api/setup/outlook", json={"do": "calendar_off"}).json()["calendar"]["read"] is False


def test_connect_with_the_calendar_during_a_run_reads_both_after_it(store, settings, monkeypatch):
    settings.ensure_data_dir()
    app = web.create_app(settings, store)
    api = TestClient(app, headers=PAGE)
    outlook = _outlook(monkeypatch)
    over = threading.Event()
    assert app.state.job.start(lambda progress: over.wait(20) and None)
    assert api.post("/api/setup/outlook", json={"do": "connect", "calendar": True}).json()["calendar"]["read"] is False
    over.set()
    assert _until(lambda: api.get("/api/setup/outlook").json()["calendar"]["read"] is True) and outlook.reads == 1


def test_the_calendar_isnt_left_to_do_where_classic_outlook_isnt_here(store, settings, monkeypatch):
    """Only the new Outlook is on the computer: the set-up has no step for the calendar, so Today can't ask for it."""
    _outlook(monkeypatch)
    here = {"windows": True, "classic": False, "new": True, "uses_new": True, "running": False, "set_up": None, "blocked": ""}
    monkeypatch.setattr(outlook_found, "look", lambda: outlook_found.Found(**here))
    assert first_setup.left(store, settings, model_ready=True) == ["mail"]
    here["classic"] = True
    assert first_setup.left(store, settings, model_ready=True) == ["mail", "calendar"]


def test_the_calendar_is_read_for_nobody_who_didnt_connect_outlook(store, settings, monkeypatch):
    settings.ensure_data_dir()
    api = TestClient(web.create_app(settings, store), headers=PAGE)
    outlook = _outlook(monkeypatch)
    assert api.post("/api/settings/outlook/calendar", json={"on": True, "now": True}).status_code == 409
    assert outlook.reads == 0 and not outlook_sync.calendar_on(store)


def test_the_classic_first_page_is_not_loaded_again_by_the_mails_mark(api, store, settings):
    """A list left open loads itself again when the mail or the drop folder changes. The set-up looks for itself, and what
    it just said (which file wasn't added) would go with the page."""
    assert "data-mail=" not in api.get("/").text and "data-mail=" in api.get("/inbox").text
    _drop(settings)
    run_overnight(store, settings)
    assert "data-mail=" in api.get("/").text


def test_what_was_answered_is_kept_when_the_sample_is_loaded(store, settings, a_model_could):
    """Loading the sample mailbox clears what was kept of the mail, and took the answers with it: asked again."""
    first_setup.answer(store, settings, "model", "later")
    load_sample(store, settings)
    assert first_setup.state(store)["model"] == "later" and first_setup.left(store, settings) == ["mail"]


def test_an_answer_to_the_set_up_works_out_no_page_again(store, settings):
    """What pages keep in memory goes with any change they could go by; the set-up's own notes are none."""
    first_setup.whose(store, settings)  # looks whether Outlook was agreed to, which is noted the first time
    word = store.bills_word()
    first_setup.answer(store, settings, "model", "later")
    first_setup.close(store, settings)
    assert store.bills_word() == word


def test_a_model_on_another_computer_is_not_asked_for(api, monkeypatch, a_model_could):
    model = local_llm.ModelStatus(mode="auto", reachable=True, base_url="http://10.0.0.5:1234/v1", model="small-one", models=["small-one"])
    monkeypatch.setattr(web_api, "check_model", lambda _settings: model)
    now = api.get("/api/setup").json()
    assert now["left"] == ["mail"] and now["model"]["state"] == "elsewhere" and "10.0.0.5" in now["model"]["said"]


def test_an_email_read_and_stuck_in_the_drop_folder_does_not_wait_to_be_read(api, store, settings):
    """Today counts it no more (folder_mail.waiting_files), and the set-up went on waiting for it."""
    _drop(settings)
    assert api.get("/api/setup").json()["waiting"] == 1 == api.get("/api/state").json()["files_waiting"]
    folder_mail._keep_stayed(store, list(settings.inbox_incoming.glob("*.eml")))
    assert api.get("/api/setup").json()["waiting"] == 0 == api.get("/api/state").json()["files_waiting"]
