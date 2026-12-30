"""A folder or a message Outlook won't hand over while much mail is read: the checks for payment fraud aren't called
finished without it, it isn't waited for without end, and what came with it is checked again once it is here."""

from __future__ import annotations

import html
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, folder_mail, fraud, outlook_desktop, outlook_found, outlook_state, outlook_sync, page_asks, services, sort_again, web
from controller_inbox.outlook_desktop import FolderInfo, OutlookError
from controller_inbox.outlook_found import Found
from helpers import PAGE
from msgfactory import write_msg
from outlook_standin import NOW, Mailbox, bill
from test_outlook_desktop import ComError, Folder, Namespace
from test_outlook_desktop import Store as OutlookStore
from test_outlook_keeps_up import _a_lookalikes_letter_first, _file_pages, _letter, _outlook_closes_early, _run, _to_pay

VENDORS = "Inbox/Vendors"


@pytest.fixture
def computer(store, monkeypatch):
    here = {"windows": True, "classic": True, "new": False, "uses_new": False, "running": True, "set_up": True, "blocked": ""}
    monkeypatch.setattr(outlook_found, "look", lambda: Found(**here))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "")
    outlook_sync.connect(store, calendar=False, now=NOW)
    return here


@pytest.fixture
def outlook(computer):
    """The lookalike's letter is in the Inbox; the mail of the vendor it copies is in a folder of its own."""
    mailbox = Mailbox()
    _a_lookalikes_letter_first(mailbox)
    for message in mailbox.messages.values():
        if message["sender"] == "ap@harborpoint.com":
            message["folder"] = VENDORS
    mailbox.refused = set()
    copy = mailbox.save_copy

    def save_copy(entry_id, store_id, dest):
        if mailbox.messages[entry_id]["sender"] in mailbox.refused:
            raise OutlookError("Outlook has only the start of this message so far. It is copied once Outlook has all of it.")
        copy(entry_id, store_id, dest)

    mailbox.save_copy = save_copy
    return mailbox


@pytest.fixture
def client(store, settings):
    return TestClient(web.create_app(settings, store), headers=PAGE)


@pytest.fixture
def run(store, settings, outlook, monkeypatch):
    return lambda minutes=0: _run(store, settings, outlook, monkeypatch, now=NOW + timedelta(minutes=minutes))


def opens(client, store) -> list[int]:
    return [client.get(path).status_code for path in _file_pages(_letter(store))]


def shut(client, store) -> bool:
    """Whether the letter waits: not held, but its files are shut and the model isn't asked anything."""
    assert not fraud.attachments_locked(_letter(store))
    waits = fraud.model_waits(store)
    assert opens(client, store) == ([403] * 4 if waits else [200] * 4)
    return waits


@pytest.mark.parametrize("at_once", [5, 25], ids=["much mail", "a small mailbox"])
@pytest.mark.parametrize("what", ["folder", "messages"])
def test_the_checks_arent_finished_while_a_folder_or_message_is_still_to_come(store, outlook, client, run, monkeypatch, what, at_once):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", at_once)
    outlook.broken = {VENDORS} if what == "folder" else set()
    outlook.refused = set() if what == "folder" else {"ap@harborpoint.com"}
    run()
    assert shut(client, store)
    outlook.broken, outlook.refused = set(), set()
    run(15)
    assert fraud.attachments_locked(_letter(store)), "held as it is when everything can be read at once"
    assert opens(client, store) == [403] * 4 and not fraud.model_waits(store) and outlook_sync._Reading.of(store) is None


def test_a_folder_that_never_opens_is_named_and_not_waited_for_for_ever(store, settings, outlook, client, run):
    outlook.mail("lookbill", "Invoice HP-105", "Invoice HP-105 is attached.", days=0.2, sender="ap@harborpolnt.com", name="Harborpoint AP",
                 attachments=[bill("HP-105", "3,300.00", "Harborpoint Supply", "November 9, 2026")])
    outlook.mail("good", "Invoice CT-9001", "Invoice attached.", days=0.3, sender="billing@contoso.com", attachments=[bill("CT-9001", "980.00", "Contoso Ltd", "November 4, 2026")])
    outlook.broken = {VENDORS}
    run()
    for minutes in (15, 30, 45):
        run(minutes)
        assert shut(client, store), minutes
    (shown,) = services.not_read(store, settings)
    card = client.get("/api/settings").json()["outlook"]["now"]
    assert shown["title"] == f"The folder {VENDORS} in Outlook couldn't be read" and shown["items"] == [{"title": VENDORS, "text": "Outlook is busy"}]
    for said in (shown["text"], card):
        assert VENDORS in said and "files stay shut" in said and "CloseDesk tries again by itself" in said and "Settings → Sync inbox → Advanced" in said
    # An hour on it still doesn't open: the rest is of use, and nothing says that all of it was checked.
    run(60)
    assert not shut(client, store)
    (shown,) = services.not_read(store, settings)
    card = client.get("/api/settings").json()["outlook"]["now"]
    for said in (shown["text"], card):
        assert VENDORS in said and "went on without it" in said and "by phone" in said and "files stay shut" not in said
    assert VENDORS in client.get("/").text
    assert {one["unchecked"] for one in _to_pay(client).values()} == {bills.PART_READ_GAPS} and "disconnected" not in bills.PART_READ_GAPS
    good = next(email for email in store.list_emails(limit=-1) if email.subject == "Invoice CT-9001")
    assert client.get(f"/api/mail/{good.id}").json()["fraud"]["not_checked"] == fraud.PART_CHECKED
    page = client.get(f"/inbox/{good.id}").text
    assert "not compared with all your mail" in page and "nothing suspicious" not in page
    # Days later it opens after all: what came with it is checked again.
    run(75)
    assert not shut(client, store), "it isn't waited for again"
    outlook.broken = set()
    run(3 * 24 * 60)
    assert fraud.attachments_locked(_letter(store)) and opens(client, store) == [403] * 4
    assert not fraud.model_waits(store) and services.not_read(store, settings) == [] and VENDORS not in client.get("/api/settings").json()["outlook"]["now"]
    assert not any(one["unchecked"] for one in _to_pay(client).values())


def test_messages_that_never_come_say_what_that_means_beside_their_names(store, settings, outlook, client, run):
    outlook.refused = {"ap@harborpoint.com"}
    run()
    (shown,) = services.not_read(store, settings)
    assert len(shown["items"]) == 4 and "4 emails" in shown["text"] and "files stay shut" in shown["text"]
    run(61)
    assert not shut(client, store)
    (shown,) = services.not_read(store, settings)
    assert len(shown["items"]) == 4 and "went on without them" in shown["text"]


def test_a_folder_that_opens_with_messages_still_refused_is_still_waited_for(store, outlook, client, run):
    outlook.broken, outlook.refused = {VENDORS}, {"ap@harborpoint.com"}
    run()
    outlook.broken = set()
    run(50)
    assert shut(client, store)
    outlook.broken = {VENDORS}  # busy again, with those messages in it
    run(70)
    assert shut(client, store), "not an hour since the messages were refused"
    outlook.broken, outlook.refused = set(), set()
    run(75)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_gone_on_without_a_folder_new_mail_comes_in_as_on_any_day(store, outlook, client, run, monkeypatch):
    outlook.broken = {VENDORS}
    run()
    run(60)
    for n, minutes in enumerate((90, 105)):
        outlook.mail(f"new{n}", f"New {n}", "Hello.", days=0, sender="sam@taz.com")
        outlook.arrives(f"new{n}", NOW + timedelta(minutes=minutes - 1))
        outlook.broken = {VENDORS, "Inbox"} if n else {VENDORS}  # the Inbox busy for once: it was read before
        run(minutes)
        assert not shut(client, store)
    outlook.broken = {VENDORS}
    run(120)
    came = {email.subject: datetime.fromisoformat(email.created_at) for email in store.list_emails(limit=-1)}
    assert came["New 0"] == NOW + timedelta(minutes=90) and came["New 1"] == NOW + timedelta(minutes=120), "stored when they came"
    # A whole folder is missing that was never read, so new mail isn't compared with all of it either, and says so.
    new = {email.id for email in store.list_emails(limit=-1) if email.subject.startswith("New")}
    assert bills.said_unchecked(store, new) == dict.fromkeys(new, bills.PART_READ_GAPS)
    # Back from a holiday: a long reading of its own. The folder opens after it, and the first letter is still checked again.
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    week = 7 * 24 * 60
    for n in range(12):
        outlook.mail(f"later{n}", f"Later {n}", "Hello.", days=0, sender="sam@taz.com")
        outlook.arrives(f"later{n}", NOW + timedelta(minutes=week - 60 * n - 1))
    run(week)
    assert not shut(client, store)
    came = {email.subject: datetime.fromisoformat(email.created_at) for email in store.list_emails(limit=-1)}
    assert min(at for subject, at in came.items() if subject.startswith("Later")) >= NOW + timedelta(minutes=week)
    outlook.broken = set()
    run(week + 15)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_outlook_closing_while_a_late_folder_comes_in_keeps_the_files_shut(store, outlook, client, run):
    outlook.broken = {VENDORS}
    run()
    run(60)
    assert not shut(client, store)
    outlook.broken, outlook.closes_after = set(), 1
    run(75)
    assert fraud.attachments_locked(_letter(store)) or shut(client, store)
    assert fraud.model_waits(store)
    outlook.closes_after = None
    run(90)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_a_folder_renamed_before_it_opened_is_still_what_was_lacking(store, outlook, client, run):
    outlook.broken = {VENDORS}
    run()
    run(60)
    outlook.infos = [type(f)(f.path.replace(VENDORS, "Inbox/Suppliers"), *(getattr(f, name) for name in list(f.__dataclass_fields__)[1:])) for f in outlook.infos]
    for message in outlook.messages.values():
        message["folder"] = message["folder"].replace(VENDORS, "Inbox/Suppliers")
    run(75)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_subfolders_outlook_wont_list_are_a_part_that_wasnt_read(store, settings, outlook, client, run):
    whole, outlook.infos = outlook.infos, [f for f in outlook.infos if f.path != VENDORS]
    outlook.unlisted = ["Inbox"]
    run()
    assert shut(client, store) and "folders inside Inbox" in services.not_read(store, settings)[0]["items"][0]["text"]
    outlook.infos, outlook.unlisted = whole, []
    run(15)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_a_folder_whose_subfolders_wont_open_is_named_by_the_session():
    class Shut(Folder):
        @property
        def Folders(self):
            raise ComError(-2147221233)

        @Folders.setter
        def Folders(self, _value):
            pass

    inbox = Shut("Inbox", "inbox")
    session = outlook_desktop.OutlookSession(Namespace([OutlookStore("S1", "maya@taz.com", Folder("Root", "root", children=[inbox]))], {6: inbox}, {}))
    session.folders()
    assert session.unlisted == ["Inbox"]


def test_a_cut_off_reading_whose_folder_never_opens_again_ends_too(store, settings, outlook, client, run, monkeypatch):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    outlook.closes_after = 8
    run()
    outlook.closes_after, outlook.broken = None, {VENDORS, "Inbox"}
    run(15)
    assert shut(client, store) and services.not_read(store, settings)
    run(80)
    assert not shut(client, store) and outlook_sync.part_read(store)
    outlook.broken = set()
    run(95)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)
    assert sorted(outlook.copied) == sorted(outlook.messages)


def test_with_automatic_sync_off_nothing_is_said_to_come_by_itself(store, settings, outlook, computer, run):
    outlook.broken = {VENDORS}
    run()
    store.set_state(outlook_sync.AUTO_KEY, "0")
    said = [outlook_state.now(store, settings, {})["said"]]
    computer["running"] = False
    said.append(outlook_state.now(store, settings, {})["said"])
    outlook_sync.note_failure(store, outlook_desktop.GONE, kind="gone")
    computer["running"] = True
    said.append(outlook_state.now(store, settings, {})["said"])
    assert "Outlook is closed" in said[1] and "Outlook is open again" in said[2]
    for one in said:
        assert "click Sync now" in one and "by itself" not in one and "within a minute" not in one, one
    store.set_state(outlook_sync.AUTO_KEY, "1")
    assert "New mail is read within a minute or two" in outlook_state.now(store, settings, {})["said"]


def test_a_message_never_handed_over_isnt_taken_for_one_that_came_once_it_is_old(store, settings, outlook, client, run):
    for message in outlook.messages.values():
        if message["sender"] == "ap@harborpoint.com":
            message["received"] = NOW - timedelta(days=29, hours=23, minutes=50)  # the days to copy leave it behind within minutes
    outlook.refused = {"ap@harborpoint.com"}
    for minutes in (0, 15, 30, 45):
        run(minutes)
        assert shut(client, store), minutes
    run(60)
    assert not shut(client, store)
    outlook.mail("new", "Invoice CT-9002", "Invoice attached.", days=0, sender="billing@contoso.com", attachments=[bill("CT-9002", "81.00", "Contoso Ltd")])
    outlook.arrives("new", NOW + timedelta(days=19))
    run(20 * 24 * 60)
    letter = _letter(store)
    assert client.get(f"/api/mail/{letter.id}").json()["fraud"]["not_checked"] == fraud.PART_CHECKED
    (shown,) = services.not_read(store, settings)
    assert len(shown["items"]) == 4 and "move them to a folder that isn't copied" in shown["text"]
    assert _to_pay(client)["CT-9002"]["unchecked"] == "", "a few old emails: new bills don't say it for ever"
    outlook.refused = set()
    run(21 * 24 * 60)
    assert fraud.attachments_locked(_letter(store)) and services.not_read(store, settings) == []


SHARED = "Shared AP/Inbox"


@pytest.mark.parametrize("how", ["not listed", "its parent busy", "its mailbox not open"])
def test_a_folder_that_isnt_even_shown_the_next_time_is_still_missing(store, outlook, client, run, how):
    if how == "its mailbox not open":
        outlook.infos = outlook.infos + [FolderInfo(SHARED, "s2", "shared", 2, False, False, "Shared AP"), FolderInfo(f"{SHARED}/Bills", "s2", "bills", 3, False, False, "Shared AP")]
        store.set_state(outlook_sync.FOLDERS_KEY, json.dumps(["Inbox", SHARED]))
    late = f"{SHARED}/Bills" if how == "its mailbox not open" else VENDORS
    for message in outlook.messages.values():
        message["folder"] = message["folder"].replace(VENDORS, late)
    whole, outlook.broken = outlook.infos, {late}
    run()
    assert shut(client, store)
    outlook.infos = [f for f in whole if f.path != VENDORS] if how != "its mailbox not open" else [f for f in whole if not f.mailbox]
    outlook.unlisted, outlook.left_out = [VENDORS] if how == "not listed" else ["Inbox"] if how == "its parent busy" else [], how == "its mailbox not open"
    run(15)
    assert shut(client, store), "it wasn't read"
    run(60)
    assert not shut(client, store) and [gap["name"] for gap in outlook_sync.gaps(store)][0] == late
    outlook.infos, outlook.broken, outlook.unlisted, outlook.left_out = whole, set(), [], False
    run(75)
    assert fraud.attachments_locked(_letter(store)) and not outlook_sync.gaps(store)


def test_a_folder_shown_late_brings_only_mail_from_after_the_reading(store, outlook, client, run):
    whole, outlook.infos, outlook.unlisted = outlook.infos, [f for f in outlook.infos if f.path != VENDORS], ["Inbox"]
    vendor = [entry for entry, message in outlook.messages.items() if message["sender"] == "ap@harborpoint.com"]
    for n, entry in enumerate(vendor):
        outlook.arrives(entry, NOW + timedelta(days=1, hours=n))
    outlook.arrives("look", NOW + timedelta(days=2))
    run()
    run(60)
    run(2 * 24 * 60 + 5)
    assert not shut(client, store)
    outlook.infos, outlook.unlisted = whole, []
    run(3 * 24 * 60)
    assert fraud.attachments_locked(_letter(store)) and not outlook_sync.gaps(store)


def test_a_first_reading_that_found_an_empty_folder_and_a_shut_one_isnt_over(store, outlook, client, run):
    """The Inbox and the vendors' folder are busy at first, and a folder without mail opens."""
    outlook.infos = outlook.infos + [FolderInfo("Inbox/Empty", outlook.store_id, "empty", 2)]
    outlook.broken = {"Inbox", VENDORS}
    run()
    outlook.broken = {VENDORS}
    run(15)
    assert shut(client, store)
    run(60)
    assert not shut(client, store) and outlook_sync.part_read(store)
    outlook.broken = set()
    run(75)
    assert fraud.attachments_locked(_letter(store)) and not outlook_sync.gaps(store)


def test_a_mailbox_that_opens_without_the_folders_inside_its_inbox_is_still_missing_those(store, outlook, client, run):
    whole = outlook.infos + [FolderInfo(path, "s2", path, depth, False, False, "Shared AP") for path, depth in ((SHARED, 2), (f"{SHARED}/Bills", 3))]
    store.set_state(outlook_sync.FOLDERS_KEY, json.dumps(["Inbox", SHARED]))
    for message in outlook.messages.values():
        message["folder"] = message["folder"].replace(VENDORS, f"{SHARED}/Bills")
    outlook.left_out = True
    run()
    outlook.infos, outlook.left_out, outlook.unlisted = whole[:-1], False, [SHARED]
    run(15)
    assert shut(client, store)
    run(60)
    assert not shut(client, store), "an hour since that mailbox wasn't there"
    outlook.infos, outlook.unlisted = whole, []
    run(75)
    assert fraud.attachments_locked(_letter(store)) and not outlook_sync.gaps(store)


def test_a_folder_you_dont_want_copied_any_more_isnt_missing(store, outlook, client, run):
    outlook.broken = {VENDORS}
    run()
    store.set_state(outlook_sync.SUBFOLDERS_KEY, "0")
    outlook.unlisted = ["Inbox"]
    run(15)
    assert not shut(client, store) and not outlook_sync.gaps(store) and outlook_sync.part_read(store) is None


def test_mail_that_comes_while_a_folder_is_missing_isnt_called_checked(store, outlook, client, run):
    outlook.broken = {VENDORS}
    run()
    run(60)
    outlook.mail("look2", "Harborpoint letter, second copy", "Please see the attached letter from our finance team before your next payment.", days=0,
                 sender="ap@harborpolnt.com", name="Harborpoint AP", attachments=outlook.messages["look"]["attachments"])
    outlook.arrives("look2", NOW + timedelta(days=2))
    run(2 * 24 * 60 + 5)
    second = next(email.id for email in store.list_emails(limit=-1) if email.subject.endswith("second copy"))
    said = client.get(f"/api/mail/{second}").json()["fraud"]
    assert not said["held"] and said["not_checked"] == fraud.PART_CHECKED
    assert "nothing suspicious" not in client.get(f"/inbox/{second}").text.lower()
    # Nor do the places that say what is flagged say that all of it was looked through.
    assert client.get("/api/fraud").json()["checking"] == fraud.NOT_WITH_ALL and fraud.NOT_WITH_ALL in html.unescape(client.get("/fraud").text)
    assert fraud.NOT_WITH_ALL in page_asks._held(store).text
    outlook.broken = set()
    run(3 * 24 * 60)
    assert client.get(f"/api/mail/{second}").json()["fraud"]["held"] and client.get("/api/fraud").json()["checking"] == ""


def test_a_long_reading_with_a_folder_still_missing_goes_through_the_new_mail_alone(store, outlook, client, run, monkeypatch):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    outlook.broken = {VENDORS}
    run()
    run(60)
    was = {email.id for email in store.list_emails(limit=-1)}
    for n in range(8):
        outlook.mail(f"later{n}", f"Later {n}", "Hello.", days=0, sender="sam@taz.com")
        outlook.arrives(f"later{n}", NOW + timedelta(days=3, minutes=-n - 1))
    looked, one, seen = [], sort_again._one, []
    monkeypatch.setattr(sort_again, "_one", lambda store, settings, email_id, *args, **more: (looked.append(email_id), one(store, settings, email_id, *args, **more))[1])
    copy = outlook.save_copy

    def look(*args):
        seen.append((opens(client, store), client.get(f"/api/mail/{_letter(store).id}").json()["fraud"]["not_checked"], fraud.model_waits(store)))
        copy(*args)

    outlook.save_copy = look
    run(3 * 24 * 60)
    assert looked and not was & set(looked), "every mail there is, each Monday, would take minutes in a large mailbox"
    assert seen[-1] == ([200] * 4, fraud.PART_CHECKED, True), "what was opened stays open, and says what it lacks"
    outlook.broken = set()
    run(3 * 24 * 60 + 15)
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)


def test_a_reading_that_goes_on_days_later_reads_as_far_back_as_it_was_to(store, outlook, client, run, monkeypatch):
    monkeypatch.setattr(outlook_sync, "AT_ONCE", 5)
    outlook.closes_after = 8
    run()
    assert shut(client, store)
    outlook.closes_after = None
    run(12 * 24 * 60)  # the vendor's bills are 36 days old and more by now
    assert fraud.attachments_locked(_letter(store)) and not fraud.model_waits(store)
    assert sorted(outlook.copied) == sorted(outlook.messages)


# Outlook gone for good, or disconnected, with a reading cut off --------------------------------------------------------


def _drop(store, settings, number: str, now: datetime):
    settings.inbox_incoming.mkdir(parents=True, exist_ok=True)
    write_msg(settings.inbox_incoming / f"{number}.msg", f"Acme bill {number}", "Invoice attached.", sender_email="billing@acmeoffice.com", sender_name="Acme Office",
              sent=now, message_id=f"<{number}@acmeoffice.com>", attachments=[bill(number, "512.00", "Acme Office")])
    folder_mail.ingest_folder(store, settings, now=now)
    return next(email for email in store.list_emails(limit=-1) if email.subject == f"Acme bill {number}")


@pytest.mark.parametrize("gone", [{"classic": False}, {"classic": False, "new": True}, {"windows": False, "classic": False}], ids=["none", "new one", "another computer"])
def test_classic_outlook_gone_half_way_says_how_to_go_on(store, settings, computer, client, monkeypatch, gone):
    _outlook_closes_early(store, settings, Mailbox(), monkeypatch)
    computer.update({"windows": True, "running": False} | gone)
    monkeypatch.setattr(outlook_found, "look", lambda: Found(**computer))
    monkeypatch.setattr(outlook_desktop, "available", lambda: "Classic Outlook isn't on this computer.")
    good = next(email for email in store.list_emails(limit=-1) if email.subject == "Invoice CT-9001")
    answer = client.get(_file_pages(good)[0])
    card = client.get("/api/settings").json()["outlook"]
    assert answer.status_code == 403
    for said in (answer.json()["detail"], fraud.MODEL_WAITS, card["why"]):
        assert "press Disconnect" in said and "Sync inbox" in said, said
    assert card["available"], "Disconnect is on the card"
    client.post("/api/settings/outlook/disconnect")
    assert client.get(_file_pages(good)[0]).status_code == 200 and not fraud.model_waits(store)
    assert "press Disconnect" not in client.get("/api/settings").json()["outlook"]["why"]


def test_only_the_bills_from_before_you_disconnected_say_so(store, settings, computer, client, monkeypatch):
    _outlook_closes_early(store, settings, Mailbox(), monkeypatch)
    outlook_sync.disconnect(store)
    later = _drop(store, settings, "AC-2002", datetime.now(timezone.utc) + timedelta(days=1))
    said = {number: one["unchecked"] for number, one in _to_pay(client).items()}
    assert said == {"HP-105": bills.PART_READ, "CT-9001": bills.PART_READ, "AC-2002": ""}
    assert client.get(f"/api/mail/{later.id}").json()["fraud"]["not_checked"] == ""
    outlook_sync.connect(store, calendar=False)
    assert fraud.model_waits(store), "connected again, the rest is on its way"


def test_disconnected_half_way_by_an_older_version_new_bills_stop_saying_so_after_the_update(store, settings, computer, monkeypatch):
    _outlook_closes_early(store, settings, Mailbox(), monkeypatch)
    outlook_sync.disconnect(store)
    kept = json.loads(store.get_state(outlook_sync.READING_KEY))
    store.set_state(outlook_sync.READING_KEY, json.dumps({key: kept[key] for key in ("began", "unsorted", "total", "rest")}))
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    _drop(store, settings, "AC-2002", datetime.now(timezone.utc) + timedelta(days=1))
    assert {number: one["unchecked"] for number, one in _to_pay(client).items()} == {"HP-105": bills.PART_READ, "CT-9001": bills.PART_READ, "AC-2002": ""}
