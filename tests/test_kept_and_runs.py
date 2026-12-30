"""What is kept of the pages (bills.py, month_end.py, usual.py, vendor_page.py) beside what changes with no change of the
mail: how far a reading of Outlook is, whether Outlook is connected, and a payment run made, changed, paid, taken back or
set aside. After each, every page, spreadsheet and answer is what it would be with nothing kept, and they agree."""

from __future__ import annotations

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, memo, month_end, outlook_sync, pay_run, services, usual
from controller_inbox.store import Store
from controller_inbox.web import create_app
from helpers import PAGE
from test_usual import SUMMIT, months
from test_usual_asked import ask
from test_vendors import TODAY, mail, ours  # noqa: F401 (a fixture)

CEDAR = {"sender": "ar@cedarpaper.example", "name": "Cedar Paper Co"}
LINE = "$4,900.00. The last six were all $1,200.00."
UNCHECKED, PART = "Not checked for payment fraud yet", "when you disconnected Outlook"
PAGES = ["/api/bills", "/bills.csv", "/api/month-end", "/month-end.csv", f"/api/vendor/{SUMMIT}", "/api/vendor/cedarpaper.example", "/bills", "/month-end", "/api/pay-runs"]


@pytest.fixture
def desk(store, ours, monkeypatch):  # noqa: F811
    """Six bills of Summit as always, one far above them, two of Cedar's to pay, one of those with no due day, and a late one."""
    monkeypatch.setattr(services, "board_day", lambda *_a, **_k: TODAY)
    months(store, ours, 6)
    store.far = mail(store, ours, "SE-2240", "4,900.00", days=2)
    store.cedar = mail(store, ours, "CP-41", "310.00", days=3, **CEDAR)
    store.no_day = mail(store, ours, "CP-42", "95.00", days=4, due="", **CEDAR)
    store.client = TestClient(create_app(ours, store), headers=PAGE)
    return store


def reading(store, *, unsorted=True, rest=True, only_new=True):
    """A reading of Outlook begun before the bills to pay came (or, not ``only_new``, before all the mail)."""
    began = "2026-09-20T08:00:00+00:00"
    with store.connect() as conn:
        conn.execute("UPDATE emails SET created_at = '2026-01-05T12:00:00+00:00'")
        new = [store.far.id, store.cedar.id, store.no_day.id] if only_new else store.done_ids()
        conn.executemany("UPDATE emails SET created_at = '2026-09-20T08:00:00.500000+00:00' WHERE id = ?", [(one,) for one in new])
    store.set_state(outlook_sync.READING_KEY, json.dumps({"began": began, "unsorted": unsorted, "total": 40, "rest": rest}))


def shown(client, store, settings, *more):
    said = {}
    for address in [*PAGES, f"/api/mail/{store.far.id}", *more]:
        answer = client.get(address)
        assert answer.status_code == 200, address
        said[address] = answer.json() if "json" in answer.headers["content-type"] else answer.text
    for question in ("is any bill higher than usual?", "what bills are due?", "is Summit's bill higher than usual?", "can I close September?", "what is in the last payment run?"):
        said[question] = ask(store, settings, question)[0]
    return said


def same_as_new(store, settings, *more):
    """What everything says now, which has to be what it says with nothing kept (another program of it, on the same mail)."""
    now = shown(store.client, store, settings, *more)
    memo.clear_all()
    fresh = Store(store.path)
    fresh.far = store.far
    assert now == shown(TestClient(create_app(settings, fresh), headers=PAGE), fresh, settings, *more)
    return now


def rows(said, key="/api/bills"):
    return {bill["invoice"]: bill for group in said[key]["groups"] for bill in group["bills"]}


def sheet(said, address):
    return {row["invoice"]: row for row in csv.DictReader(io.StringIO(said[address].lstrip("\ufeff")))}


def version(store):
    return store.client.get("/api/state").json()["version"]


def test_every_page_follows_the_reading_of_outlook(desk, ours):  # noqa: F811
    outlook_sync.connect(desk, calendar=False)
    seen, marks = same_as_new(desk, ours), [version(desk)]
    assert rows(seen)["SE-2240"]["unusual"]["line"] == LINE and UNCHECKED not in json.dumps(seen)
    for unsorted, rest, words in ((True, True, UNCHECKED), (False, True, UNCHECKED), (True, False, UNCHECKED)):
        reading(desk, unsorted=unsorted, rest=rest)
        seen = same_as_new(desk, ours)
        marks.append(version(desk))
        assert all(words in rows(seen)[one]["unchecked"] for one in ("SE-2240", "CP-41", "CP-42"))
        assert all(words in sheet(seen, "/bills.csv")[one]["note"] for one in ("SE-2240", "CP-41", "CP-42"))
        assert words in sheet(seen, "/month-end.csv")["CP-42"]["why"]
        for address in ("/month-end", "/bills", "/api/vendor/cedarpaper.example", f"/api/vendor/{SUMMIT}"):
            assert words in (seen[address] if isinstance(seen[address], str) else json.dumps(seen[address])), address
        assert month_end.CHECKING in seen["/api/month-end"]["notes"] and month_end.CHECKING in seen["can I close September?"]
        assert "2 of them are not checked" in json.dumps(seen["/api/month-end"])
        assert words in seen["what bills are due?"] and "isn't compared with mail that isn't checked yet" in seen["is any bill higher than usual?"]
        # The earlier bills were here and checked before: what is said of the amount stays.
        assert rows(seen)["SE-2240"]["unusual"]["line"] == LINE
    assert marks[0] != marks[1]
    desk.set_state(outlook_sync.READING_KEY, "")
    assert version(desk) != marks[-1]
    seen = same_as_new(desk, ours)
    assert UNCHECKED not in json.dumps(seen) and month_end.CHECKING not in json.dumps(seen)


def test_disconnected_half_way_and_connected_again(desk, ours):  # noqa: F811
    outlook_sync.connect(desk, calendar=False)
    reading(desk, unsorted=False)
    assert UNCHECKED in rows(same_as_new(desk, ours))["CP-41"]["unchecked"]
    was = version(desk)
    outlook_sync.disconnect(desk)
    seen = same_as_new(desk, ours)
    assert version(desk) != was
    assert PART in rows(seen)["CP-41"]["unchecked"] and PART in sheet(seen, "/month-end.csv")["CP-42"]["why"] and UNCHECKED not in json.dumps(seen)
    was = version(desk)
    outlook_sync.connect(desk, calendar=False)
    assert version(desk) != was
    seen = same_as_new(desk, ours)
    assert UNCHECKED in rows(seen)["CP-41"]["unchecked"] and PART not in json.dumps(seen)


@pytest.mark.parametrize("unsorted, connected", [(True, True), (False, True), (False, False)])
def test_mail_not_checked_yet_says_nothing_of_what_is_usual(desk, ours, unsorted, connected):  # noqa: F811
    """The six earlier bills came with a reading that isn't through: one of them may turn out to be no bill of Summit's."""
    outlook_sync.connect(desk, calendar=False)
    assert rows(same_as_new(desk, ours))["SE-2240"]["unusual"]
    if not connected:
        outlook_sync.disconnect(desk)
    reading(desk, unsorted=unsorted, only_new=False)
    seen = same_as_new(desk, ours)
    assert rows(seen)["SE-2240"]["unusual"] is None and LINE.split(". ")[1] not in json.dumps(seen)
    assert usual.picture(desk, ours, SUMMIT, TODAY) is None
    desk.set_state(outlook_sync.READING_KEY, "")
    assert rows(same_as_new(desk, ours))["SE-2240"]["unusual"]["line"] == LINE
    assert len(usual.picture(desk, ours, SUMMIT, TODAY)["points"]) == 7


def test_a_picture_says_what_it_leaves_out(desk, ours):  # noqa: F811
    reading(desk)
    outlook_sync.connect(desk, calendar=False)
    found = usual.picture(desk, ours, SUMMIT, TODAY)
    assert len(found["points"]) == 6 and "One more is not drawn: it isn't checked for payment fraud against all your mail." in found["line"]


def test_every_page_follows_a_payment_run(desk, ours):  # noqa: F811
    def in_run(said):
        return {name: bill["in_run"] for name, bill in rows(said).items()}

    same_as_new(desk, ours)
    there = rows({"/api/bills": bills.board(desk, ours, TODAY)})
    which = {name: {"id": bill["id"], "bill": bill["key"]} for name, bill in there.items()}
    marks = [version(desk)]
    choices = {row["invoice"]: row for group in pay_run.choices(desk, ours, TODAY)["groups"] for row in group["bills"]}

    def save(names, n=None, was=None):
        return pay_run.save(desk, ours, TODAY, [choices[name] for name in names], n, was)

    n = save(["CP-41", "CP-42"])
    marks.append(version(desk))
    run = f"/api/pay-runs/{n}"
    seen = same_as_new(desk, ours, run)
    said = f"In payment run {n}, not paid yet"
    assert in_run(seen) == {"SE-2240": 0, "CP-41": n, "CP-42": n}
    assert {name: row["payment_run"] for name, row in sheet(seen, "/bills.csv").items()} == {"SE-2240": "", "CP-41": str(n), "CP-42": str(n)}
    assert said in sheet(seen, "/month-end.csv")["CP-42"]["why"] and said in seen["/month-end"]
    assert "1 of them is in a payment run that isn't marked paid." in json.dumps(seen["/api/month-end"])
    assert json.dumps(seen["/api/vendor/cedarpaper.example"]).count(said) == 2 and said in seen["what bills are due?"] and said in seen["can I close September?"]
    assert "$405.00" in seen["what is in the last payment run?"]

    assert save(["CP-41", "SE-2240"], n, pay_run.choices(desk, ours, TODAY, n)["made_of"]) == n
    marks.append(version(desk))
    seen = same_as_new(desk, ours, run)
    assert in_run(seen) == {"SE-2240": n, "CP-41": n, "CP-42": 0} and seen[f"/api/mail/{desk.far.id}"]["paying"][0]["in_run"] == n

    # Mail that isn't checked is in no sum of the run, on every page at once.
    outlook_sync.connect(desk, calendar=False)
    reading(desk)
    seen = same_as_new(desk, ours, run)
    assert not seen[run]["bills"] and UNCHECKED in rows(seen)["CP-41"]["unchecked"] and f"{said}" in seen["what bills are due?"]
    desk.set_state(outlook_sync.READING_KEY, "")
    assert len(same_as_new(desk, ours, run)[run]["bills"]) == 2

    pay_run.mark_paid(desk, ours, TODAY, n, pay_run.view(desk, ours, TODAY, n)["seen"])
    marks.append(version(desk))
    seen = same_as_new(desk, ours, run)
    assert in_run(seen) == {"CP-42": 0} and said not in json.dumps(seen)
    pay_run.undo_paid(desk, ours, TODAY, n)
    marks.append(version(desk))
    seen = same_as_new(desk, ours, run)
    assert in_run(seen) == {"SE-2240": n, "CP-41": n, "CP-42": 0} and rows(seen)["SE-2240"]["unusual"]["line"] == LINE
    pay_run.set_aside(desk, n)
    marks.append(version(desk))
    seen = same_as_new(desk, ours, run)
    assert not any(in_run(seen).values()) and said not in json.dumps(seen)
    pay_run.set_aside(desk, n, undo=True)
    marks.append(version(desk))
    assert in_run(same_as_new(desk, ours, run))["CP-41"] == n
    assert len(set(marks)) == len(marks), "a page left open is told of each"
    assert which.keys() == {"SE-2240", "CP-41", "CP-42"}


def test_the_page_to_sign_says_what_bills_to_pay_says_of_an_unusual_amount(desk, ours):  # noqa: F811
    """Whoever approves the run sees only its page: an amount far from the vendor's others is among what to check first."""
    said = f"{pay_run.NOT_USUAL}: {LINE.rstrip('.')}"
    here = {row["invoice"]: row for group in same_as_new(desk, ours)["/api/pay-runs"]["groups"] for row in group["bills"]}
    assert here["SE-2240"]["checks"] == [said] and here["SE-2240"]["look"] and not here["SE-2240"]["cant"], "ticked by hand, not with what is due by a day"
    assert not here["CP-41"]["checks"] and not here["CP-41"]["look"]
    n = pay_run.save(desk, ours, TODAY, [here["SE-2240"], here["CP-41"]])
    page, listed = f"/pay-run/{n}", f"/pay-run/{n}/list.csv"
    seen = same_as_new(desk, ours, f"/api/pay-runs/{n}", page, listed)
    assert seen[f"/api/pay-runs/{n}"]["bills"][0]["checks"] == [said] and said in seen[page]
    assert said in sheet(seen, listed)["SE-2240"]["check_first"] and not sheet(seen, listed)["CP-41"]["check_first"]
    # Compared with nothing for certain any more: every page stops saying it at once, and the run is still paid as seen.
    outlook_sync.connect(desk, calendar=False)
    reading(desk, only_new=False)
    desk.set_state(outlook_sync.READING_KEY, "")
    pay_run.mark_paid(desk, ours, TODAY, n, pay_run.view(desk, ours, TODAY, n)["seen"])
    assert said in same_as_new(desk, ours, page)[page], "what was signed"
