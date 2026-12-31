"""Bills to pay is worked out once and kept until something it goes by changes (``bills.board``): what keeps an invoice
quick to open in a large mailbox. Counted in work done, not in seconds."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, later, pay_word, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store
from controller_inbox.web import create_app
from helpers import PAGE

TODAY = date(2026, 12, 21)
NOW = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
VENDORS = [f"{a} {b}" for a in ("Harbor", "Summit", "Lakeside", "Prairie") for b in ("Steel", "Concrete", "Rentals")]


def mail(store, settings, name, subject, body, *, sender=("Mike Reyes", "mike.reyes@horizongoods.example"), days=1.0):
    raw = RawMessage(
        id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW - timedelta(days=days), body_text=body, body_preview="",
        has_attachments=False, attachments=[], internet_message_id=f"<{name}@x>", threading={"to": ["dana.reed@horizongoods.example"]},
    )
    return process_message(raw, store, settings, now=NOW)


def bill(store, settings, n, **more):
    vendor = VENDORS[n % len(VENDORS)]
    body = f"Invoice number: TR-{1000 + n}\nAmount due: ${100 + n}.00\nDue date: December 23, 2026"
    return mail(store, settings, f"bill{n}", f"Invoice TR-{1000 + n}", body, sender=(vendor, f"ar@{vendor.replace(' ', '').lower()}.example"), days=5, **more)


@pytest.fixture
def filled(store, settings):
    settings.mailbox = "dana.reed@horizongoods.example"
    for n in range(4):
        bill(store, settings, n)
    mail(store, settings, "hold", "TR-1001", "Dana,\n\nPlease hold payment on TR-1001 until they fix the delivery.\n\nMike")
    return store


@pytest.fixture
def worked_out(monkeypatch):
    """How often the page was worked out."""
    times = []
    work = bills._board
    monkeypatch.setattr(bills, "_board", lambda *args, **more: times.append(1) or work(*args, **more))
    return times


def test_every_visit_and_every_invoice_opened_is_one_working_out(filled, settings, worked_out):
    client = TestClient(create_app(settings, filled), headers=PAGE)
    client.get("/bills")  # the first page of all notes that Outlook wasn't asked about
    client.get("/api/bills")
    before = len(worked_out)
    for _visit in range(2):
        for path in ("/api/bills", "/bills", "/bills.csv", "/", "/api/focus", "/api/tasks", "/actions", *(f"/api/mail/bill{n}" for n in range(4)), *(f"/inbox/bill{n}" for n in range(4)), "/api/mail/hold"):
            assert client.get(path).status_code == 200, path
    assert len(worked_out) == before


def test_an_invoice_that_is_done_opens_from_what_was_kept_too(filled, settings, worked_out):
    services.mark_done(filled, "bill1", True)
    for _time in range(3):
        (paid,) = bills.paying(filled, settings, filled.get_email("bill1"), TODAY)
        assert paid["hold"]["who"] == "Mike Reyes"
    assert len(worked_out) == 1


def test_the_words_of_a_vendor_are_looked_up_once_however_much_was_written(store, settings, monkeypatch):
    settings.mailbox = "dana.reed@horizongoods.example"
    for n in range(12):
        bill(store, settings, n)
        mail(store, settings, f"ok{n}", f"TR-{1000 + n}", f"Dana,\n\nOK to pay TR-{1000 + n}. Please hold payment on TR-{1000 + (n + 1) % 12}.\n\nMike")
    asked, words = [], pay_word._vendor_words
    monkeypatch.setattr(pay_word, "_vendor_words", lambda *args: asked.append(1) or words(*args))
    found = bills.board(store, settings, TODAY)
    assert found["on_hold"]["count"]
    assert len(asked) <= 5 * 12, "once for each bill, and a few for each that is named: not once for every sentence"


CHANGES = {
    "new mail": lambda store, settings: bill(store, settings, 9),
    "a colleague's word": lambda store, settings: mail(store, settings, "over", "TR-1001", "Dana,\n\nYou can release the hold on TR-1001.\n\nMike", days=0.5),
    "an email done": lambda store, settings: services.mark_done(store, "bill2", True),
    "one put away": lambda store, settings: later.put_away(store, "bill2", "2026-12-28", today=TODAY),
    "a bill that is none": lambda store, settings: services.mark_bill(store, settings, "bill2", bills.board(store, settings, TODAY)["groups"][1]["bills"][0]["key"], "not_bill", TODAY),
    "your own hold": lambda store, settings: services.mark_paying(store, settings, "bill2", "", "hold", TODAY, reason="waiting"),
    "reported as fraud": lambda store, settings: services.fraud_verdict(store, settings, "bill2", "fraud", now=NOW),
    "another category": lambda store, settings: services.correct_category(store, settings, "bill2", "newsletter", "It is a newsletter", now=NOW),
    "a cost code": lambda store, settings: store.save_cost_coding("bill2", vendor="Lakeside", codes=[{"code": "03-300"}], status="confirmed", signature="", others=[], unlisted=[]),
    "an email deleted": lambda store, settings: store.delete_emails(["bill2"]),
}


@pytest.mark.parametrize("what", CHANGES)
def test_a_change_shows_at_once(filled, settings, what):
    before = bills.board(filled, settings, TODAY)
    CHANGES[what](Store(filled.path), settings)  # by another window, or the background
    after = bills.board(filled, settings, TODAY)
    bills._BOARDS.clear(), bills._SHARED.clear()
    assert after != before and after == bills.board(filled, settings, TODAY)


def test_another_day_and_another_setting_are_another_page(filled, settings, worked_out):
    due = bills.board(filled, settings, TODAY)
    assert [bill["due_in"] for group in due["groups"] for bill in group["bills"]] != [
        bill["due_in"] for group in bills.board(filled, settings, TODAY + timedelta(days=1))["groups"] for bill in group["bills"]]
    settings.mailbox = "ap@elsewhere.example"
    settings.trusted_domains = ""
    assert len(worked_out) == 2
    bills.board(filled, settings, TODAY)
    assert len(worked_out) == 3


def test_a_mark_leaves_the_mail_unread(filled, settings, monkeypatch):
    """Done, and on to the next one: the page is made again from what the emails brought to it, which a mark doesn't change."""
    bills.board(filled, settings, TODAY)
    read, bring = [], bills._bring
    monkeypatch.setattr(bills, "_bring", lambda store, settings, ids, *rest: read.extend(ids) or bring(store, settings, ids, *rest))
    services.mark_done(filled, "bill2", True)
    services.mark_paying(filled, settings, "bill3", "", "hold", TODAY, reason="waiting")
    assert bills.board(filled, settings, TODAY)["on_hold"]["count"] == 2 and read == []
    services.mark_done(filled, "bill2", False)
    bills.board(filled, settings, TODAY)
    assert read == []
    bill(filled, settings, 9)
    bills.board(filled, settings, TODAY)
    assert len(read) == 5


def test_what_a_page_does_to_its_copy_stays_there(filled, settings):
    first = bills.board(filled, settings, TODAY)
    first["groups"][0]["bills"].clear()
    first["totals"].append("$1.00")
    assert bills.board(filled, settings, TODAY)["totals"] == ["$305.00"]
    assert bills.board(filled, settings, TODAY) != first


def test_every_table_is_watched_but_those_the_page_does_not_go_by(store):
    """A table added later counts from the start; saving a row as it was is no change."""
    with store.connect() as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        watched = {row[0] for row in conn.execute("SELECT DISTINCT tbl_name FROM sqlite_master WHERE type = 'trigger'")}
        made = conn.execute("SELECT name, rootpage, sql FROM sqlite_master WHERE type = 'trigger'").fetchall()
        assert len(made) == 3 * len(watched)
    assert {"emails", "attachments", "action_items", "bill_marks", "pay_marks", "copy_answers", "cost_codings", "corrections", "fraud_trust", "held_gone", "sync_state"} <= watched
    assert not watched & {"chats", "embeddings", "meetings"} and tables > watched
    store.set_state("profile", "finance")
    word = store.bills_word()
    store.set_state("profile", "finance")
    store.set_state("bills_on_hold", "anything")
    assert Store(store.path).bills_word() == word
    store.set_state("profile", "everyday")
    assert store.bills_word() != word


def test_new_mail_works_out_only_the_new_bills(filled, settings, monkeypatch):
    """Reading new mail lists every bill again. One that is as it was isn't worked out again, and each listing gets its
    own copy."""
    worked = []
    work = bills._work_out_bill
    monkeypatch.setattr(bills, "_work_out_bill", lambda *args: worked.append(args[1].number) or work(*args))
    first = bills.board(filled, settings, TODAY)
    assert sorted(worked) == ["TR-1000", "TR-1001", "TR-1002", "TR-1003"]
    for group in first["groups"]:
        for one in group["bills"]:
            one["vendor"] = "changed by the caller"
    bill(filled, settings, 4)
    worked.clear()
    second = bills.board(filled, settings, TODAY)
    assert worked == ["TR-1004"]
    listed = [one for group in second["groups"] for one in group["bills"]]
    assert len(listed) == 5 and all(one["vendor"] != "changed by the caller" for one in listed)


# After an update: the bills stored by the version before are read again beside the pages (teach.bills_read_again).


@pytest.fixture
def stored_before(store, settings):
    """Twelve bills with no amount, as an older version left them, and the page as it was opened."""
    from controller_inbox import teach

    settings.mailbox = "dana.reed@horizongoods.example"
    for n in range(12):
        bill(store, settings, n)
    for n in range(12):
        store.change_email(f"bill{n}", lambda email: (setattr(email.extracted, "amounts", []), setattr(email.extracted, "payable", None))[0])
    store.set_state("figures_read", "13:all")
    return SimpleNamespace(store=store, settings=settings, client=TestClient(create_app(settings, store), headers=PAGE), read=lambda **more: teach.bills_read_again(store, settings, **more),
                           amounts=lambda: [store.get_email(f"bill{n}").extracted.primary_amount for n in range(12)])


def _during(monkeypatch, at, what):
    """``what`` happens just after the ``at``-th bill was read again, before it is saved."""
    from controller_inbox import teach

    real, seen = teach.bill_read_again, []

    def read(*args):
        out = real(*args)
        seen.append(args[2].id)
        what(len(seen)) if at is None else what() if len(seen) == at else None
        return out

    monkeypatch.setattr(teach, "bill_read_again", read)
    return seen


def test_pages_stay_kept_while_old_bills_are_read_again(stored_before, worked_out, monkeypatch):
    monkeypatch.setattr(services, "local_today", lambda *_args, **_more: TODAY)  # long overdue, bills leave the totals
    it = stored_before
    for page in ("/api/bills", "/api/focus") * 2:
        it.client.get(page)
    before, notes = len(worked_out), []
    _during(monkeypatch, None, lambda _n: notes.append(it.client.get("/api/bills").json()["totals"]))
    while it.read():
        pass
    assert len(worked_out) == before and set(map(str, notes)) == {str(notes[0])}  # each look, as before any was read again
    assert it.client.get("/api/bills").json()["totals"] != notes[0] and it.amounts() == [100.0 + n for n in range(12)]
    assert len(worked_out) == before + 1


def test_a_page_goes_before_the_next_old_bill(stored_before, monkeypatch):
    from controller_inbox import pages_first

    asked = []
    monkeypatch.setattr(pages_first, "give_way", lambda: asked.append(1))
    assert stored_before.read() == 12 and len(asked) >= 12


@pytest.mark.parametrize("batch", [500, 5])
def test_what_you_do_while_old_bills_are_read_again_stays(stored_before, monkeypatch, batch):
    it = stored_before

    def click():
        services.mark_bill(it.store, it.settings, "bill1", "email", "done", TODAY)  # read, not saved yet
        it.store.set_later("bill9", "2026-12-28")
        it.store.set_trust("sender", "ar@x.example", "safe", source="you")

    _during(monkeypatch, 4, click)
    while it.read(batch=batch):
        pass
    assert it.store.is_done("bill1") and "bill9" in it.store.later_days() and it.amounts() == [100.0 + n for n in range(12)]
    assert {item.status.value for item in it.store.get_email("bill1").actions} == {"done"}


def test_closed_half_way_the_rest_is_read_at_the_next_start(stored_before, monkeypatch):
    it = stored_before
    assert it.read(batch=5) == 5
    with monkeypatch.context() as patched:
        _during(patched, 3, lambda: (_ for _ in ()).throw(KeyboardInterrupt))  # closed
        with pytest.raises(KeyboardInterrupt):
            it.read(batch=5)
    assert it.amounts()[:5] == [100.0 + n for n in range(5)] and it.amounts()[5:] == [None] * 7
    while it.read():
        pass
    assert it.amounts() == [100.0 + n for n in range(12)]


def test_a_run_with_little_time_saves_what_it_read(stored_before):
    """The start's reading of new mail gives it a few seconds (links.catch_up)."""
    it = stored_before
    assert it.read(until=time.monotonic()) == 1 and it.amounts()[:2] == [100.0, None]


def test_one_that_cant_be_saved_takes_no_other_with_it(stored_before, monkeypatch):
    it, real = stored_before, Store._file_keys
    monkeypatch.setattr(Store, "_file_keys", lambda self, conn, email: 1 / 0 if email.id == "bill3" else real(self, conn, email))
    while it.read():
        pass
    assert it.amounts() == [None if n == 3 else 100.0 + n for n in range(12)]


def test_a_click_meanwhile_doesnt_have_them_saved_one_by_one(stored_before, monkeypatch):
    from controller_inbox import teach

    it, saves, real = stored_before, [], teach._saved_together
    _during(monkeypatch, 4, lambda: it.store.set_trust("sender", "ar@x.example", "safe", source="you"))
    monkeypatch.setattr(teach, "_saved_together", lambda store, emails, said: saves.append(len(emails)) or real(store, emails, said))
    monkeypatch.setattr(it.store, "change_email", lambda *args: pytest.fail("saved alone"))
    assert it.read() == 12
    assert saves[:2] == [12, 12] and it.amounts() == [100.0 + n for n in range(12)]
