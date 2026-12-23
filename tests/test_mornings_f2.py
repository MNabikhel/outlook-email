"""A request list in a file, and a close calendar in an email: what is still owed keeps a task."""

from __future__ import annotations


import pytest

from controller_inbox import asked_lists
from controller_inbox.actions import extract_actions
from controller_inbox.models import DocumentType, ExtractedFields, Importance
from test_mornings_c import ASKED, ME, mail, open_tasks

BODY = "Hi Dana,\n\nAttached is our request list for the audit. Please upload each item by the date shown.\n\nHelen"


def tasks(body, files=()):
    return extract_actions(email_id="x", subject="Year-end audit: request list", body=body, category=DocumentType.AUDIT_REQUEST,
                           importance=Importance.MEDIUM, fields=ExtractedFields(), flags=[], as_of=ASKED.date(),
                           files=list(files), mailbox=ME, sender="Helen Ward <helen@brightline.example>")


def sheet(*rows):
    heads = ("Request", "Due date", "Status")
    return "\n".join(" | ".join(f"{'ABC'[c]}{n} ({heads[c]}): {value}" for c, value in enumerate(row) if value) for n, row in enumerate(rows, 2))


def general(found):
    return [item for item in found if item.source != "list"]


FIRST = ("Bank statements", "2027-03-01", "")


@pytest.mark.parametrize("row", [
    ("Lease agreements", "ASAP", ""),
    ("Lease agreements", "TBD", ""),
    ("Lease agreements", "", "Open"),
    ("Lease agreements", "", ""),
])
def test_an_owed_row_with_no_day_keeps_the_general_task(row):
    assert general(tasks(BODY))
    found = tasks(BODY, [sheet(FIRST, row)])
    assert general(found)
    assert [item for item in found if item.source == "list"]


@pytest.mark.parametrize("status", ["Received partial", "Received - partially", "Sent back", "Uploaded, returned", "Received - incomplete"])
def test_what_came_back_or_in_part_is_still_owed(status):
    found = tasks(BODY, [sheet(FIRST, ("Lease agreements", "2027-03-02", status))])
    assert any("Lease agreements" in item.title for item in found)


def test_a_list_with_every_owed_row_dated_still_replaces_the_general_task():
    found = tasks(BODY, [sheet(FIRST, ("Lease agreements", "", "Received"), ("Board minutes", "2027-03-02", ""))])
    assert not general(found)
    assert len(found) == 2


CALENDAR = "Close calendar:\n- Bank recs: Wed 3/3 (Dana)\n- Flux commentary: Fri 3/5 (Dana)\n\n"


@pytest.mark.parametrize("ask,word", [
    ("Dana, also post the accrual JE by Tuesday, ahead of the close calendar.", "accrual"),
    ("Dana, please confirm the close calendar below by Friday.", "confirm"),
])
def test_another_ask_beside_the_calendar_keeps_its_task(store, settings, ask, word):
    mail(store, settings, "cal", f"{ask}\n\n{CALENDAR}", subject="March close")
    titles = [title for title, _due in open_tasks(store)]
    assert any("Bank recs" in title for title in titles)
    kept = [task for task, _email in store.list_actions(status="open") if word in f"{task.title} {task.detail}"]
    assert kept, titles


@pytest.mark.parametrize("who", ["Dana/Lena", "Dana & Raj", "Raj and Dana", "Lena, Dana"])
def test_a_line_shared_with_you_is_yours(who):
    body = f"Close calendar:\n- Bank recs: Wed 3/3 (Dana)\n- Flux commentary: Fri 3/5 ({who})\n- AP cutoff: Mon 3/1 (Lena/Raj)\n"
    found = asked_lists.asked(body, [], mailbox=ME, sent=ASKED.date())
    assert [what for what, _day, _line in found] == ["Bank recs", "Flux commentary"]
