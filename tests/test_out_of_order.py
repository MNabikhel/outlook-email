"""Someone who does things in any order, and takes them back: after each click the counts, the lists and the database say
the same, and z, as often as there is something to undo, goes back through exactly the states there were. The clicks are
random with a fixed seed, so a failure is the same every time."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from helpers import PAGE

DAYS = (3, 5, 9)


def _emails(store):
    """Each email as Done, Later and the bills leave it, with its tasks. The day one came back is said until it is done."""
    with store.connect() as conn:
        tasks, marks = {}, {}
        for row in conn.execute("SELECT email_id, id, status FROM action_items ORDER BY id"):
            tasks.setdefault(row["email_id"], []).append((row["id"], row["status"]))
        for row in conn.execute("SELECT email_id, bill, mark FROM bill_marks ORDER BY bill"):
            marks.setdefault(row["email_id"], []).append((row["bill"], row["mark"]))
        return {
            row["id"]: (bool(row["done_at"]), row["later_until"] or "", "" if row["done_at"] else row["later_back"] or "", tasks.get(row["id"], []), marks.get(row["id"], []))
            for row in conn.execute("SELECT id, done_at, later_until, later_back FROM emails")
        }


def _agree(client, store):
    get = lambda path: client.get(path, headers=PAGE).json()
    counts, focus, emails = get("/api/state")["counts"], get("/api/focus"), _emails(store)
    assert counts["open_actions"] == len(get("/api/tasks")["items"]) == sum(status == "open" for e in emails.values() for _id, status in e[3])
    assert counts["later"] == get("/api/later")["total"] == sum(bool(e[1]) for e in emails.values())
    for folder in ("important", "informational", "reference"):
        listed = get(f"/api/mail?folder={folder}")
        assert counts[folder] == listed["total"] == len(listed["items"]), folder
    listed = [row["email_id"] for row in focus["focus"]]
    assert focus["today"]["left"] == len(set(listed)) == len(listed)
    for email_id, (done, until, _back, tasks, _marks) in emails.items():
        statuses = {status for _id, status in tasks}
        assert not (done and until) and ("snoozed" in statuses) <= bool(until) and not (until and "open" in statuses), email_id
        assert not (email_id in listed and (done or until) and "open" not in statuses), email_id


def _click(chance, client, today, email_id, email):
    """One click on this email, and the request that takes it back (what the workspace sends); None when it can't be done."""
    done, until, _back, tasks, marks = email
    path, body, back = f"/api/mail/{email_id}/done", {}, {}
    what = chance.choice(["done", "not done", "later", "later", "back", "tick", "bill", "bill"])
    if what == "done" and not done or what == "not done" and done:
        body, back = {"done": not done}, {"done": done}
    elif what == "later" or what == "back" and until:
        path = f"/api/mail/{email_id}/later"
        day = (today + timedelta(days=chance.choice(DAYS))).isoformat() if what == "later" else ""
        body, back = {"until": day}, {"until": until, "undo": True}
    elif what == "tick" and (left := [task for task, status in tasks if status != "done"]):
        path, body, back = f"/api/tasks/{chance.choice(left)}", {"status": "done"}, {"status": "open"}
    elif what == "bill" and (bills := [b["key"] for g in client.get("/api/bills", headers=PAGE).json()["groups"] for b in g["bills"] if b["id"] == email_id]):
        path, body, back = "/api/bills/mark", {"id": email_id, "bill": bills[0], "mark": chance.choice(["done", "not_bill"])}, {"id": email_id, "bill": bills[0], "mark": ""}
    if not body or client.post(path, json=body, headers=PAGE).status_code != 200:  # refused: a held email stays in sight
        return None
    return path, back


@pytest.mark.parametrize("seed", range(4))
def test_clicks_in_any_order_agree_and_are_undone_one_by_one(client, loaded, seed):
    chance = random.Random(seed)
    today = date.fromisoformat(client.get("/api/day", headers=PAGE).json()["today"])
    client.get("/api/focus", headers=PAGE)
    ids = chance.sample(sorted(_emails(loaded)), 5)  # a few emails, so the clicks meet
    before, undo = [], []
    while len(undo) < 25:
        emails = _emails(loaded)
        email_id = chance.choice(ids)
        if taken_back := _click(chance, client, today, email_id, emails[email_id]):
            before.append(emails)
            undo.append(taken_back)
            _agree(client, loaded)
    while undo:
        path, body = undo.pop()
        assert client.post(path, json=body, headers=PAGE).status_code == 200
        now, was = _emails(loaded), before.pop()
        assert {key: now[key] for key in now if now[key] != was[key]} == {}, f"undoing {path} {body}, with {len(undo)} before it"
    _agree(client, loaded)
