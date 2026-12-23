"""Replies that change or take back what a controller was asked, and other things found at a month end."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

ASKED = datetime(2027, 2, 22, 9, 0, tzinfo=timezone.utc)  # a Monday
ME = "dana@northbeam.example"
RAJ = ("Raj Patel", "raj@northbeam.example")


def mail(store, settings, key, body, *, subject, when=ASKED, sender=RAJ, reply=""):
    settings.mailbox = ME
    threading = {"to": [ME], **({"in_reply_to": f"<{reply}@x>", "references": [f"<{reply}@x>"]} if reply else {})}
    raw = RawMessage(
        id=key, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=when, body_text=body,
        body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{key}@x>", threading=threading,
    )
    return process_message(raw, store, settings, now=when + timedelta(hours=1))


def open_tasks(store):
    return [(task.title, task.due_date) for task, _email in store.list_actions(status="open")]


def two(store, settings, then):
    mail(store, settings, "a", "Dana, please send me the P&L and balance sheet by Thursday.", subject="Board deck numbers")
    assert len(open_tasks(store)) == 1
    mail(store, settings, "b", then, subject="RE: Board deck numbers", when=ASKED + timedelta(days=1), reply="a")
    return [due for _title, due in open_tasks(store)]


@pytest.mark.parametrize("then,day", [
    ("Change of plan: I need the P&L and balance sheet by Wednesday, not Thursday.", "2027-02-24"),
    ("Actually I need it by Wednesday noon.", "2027-02-24"),
    ("Take until Friday on this, the pre-read moved.", "2027-02-26"),
    ("Dana, can you get it to me by Monday March 1 instead? Thursday is fine to skip.", "2027-03-01"),
    ("No need for Thursday on this, let's do it Friday.", "2027-02-26"),
])
def test_a_new_day_is_said_on_the_task_which_keeps_its_own(store, settings, then, day):
    """No reply moves a task: "actually, I need the October one by Monday" is another ask."""
    assert "2027-02-25" in two(store, settings, then)
    [task] = store.get_email("a").actions
    said = datetime.fromisoformat(day)
    assert f"of another day, {said:%a %b} {said.day}: check if it is for this." in task.detail


@pytest.mark.parametrize("ask,then", [
    ("Could you send me the September trial balance by Thursday?", "Actually, I need the October trial balance by Monday."),
    ("Please send me the bank reconciliation by Thursday.", "Actually, we need the bank fee listing by Monday as well."),
    ("Please send me the March accruals schedule by Thursday.", "Send me the April accruals schedule instead, by Monday."),
])
def test_a_new_ask_that_shares_a_word_with_the_old_one_keeps_its_task(store, settings, ask, then):
    mail(store, settings, "a", ask, subject="Month end")
    mail(store, settings, "b", then, subject="RE: Month end", when=ASKED + timedelta(days=1), reply="a")
    assert sorted(day for _title, day in open_tasks(store)) == ["2027-02-25", "2027-03-01"]


@pytest.mark.parametrize("then", [
    "Never mind, I found it. No need to reply.",
    "Please disregard the approval, we're cancelling the order.",
    "Dana, ignore my question, Lena answered it.",
    "All sorted, you can ignore.",
    "Got the figures, thank you! All set.",
    "Signed copy received by the bank - you're all set, nothing more needed.",
])
def test_what_is_taken_back_or_had_says_so_and_stays(store, settings, then):
    """No reply closes a task: it can always be about something else."""
    assert len(two(store, settings, then)) == 1
    assert any("may be settled" in task.detail for task, _email in store.list_actions(status=None))


@pytest.mark.parametrize("then", [
    "Got the first file, thank you. Can you also send the cash flow by Friday?",
    "No need to reply today, but I still need it by Thursday.",
    "Thanks for Monday, Dana.",
])
def test_an_ask_that_stands_stays(store, settings, then):
    assert "2027-02-25" in two(store, settings, then)


def test_a_stranger_cannot_drop_a_task(store, settings):
    mail(store, settings, "a", "Dana, please send me the P&L by Thursday.", subject="P&L")
    mail(store, settings, "b", "Never mind, please disregard my request.", subject="RE: P&L", reply="a", when=ASKED + timedelta(days=1),
         sender=("Raj Patel", "raj@northbeam-mail.example"))
    assert open_tasks(store)


def test_read_the_other_way_round_it_is_the_same(store, settings):
    mail(store, settings, "b", "Never mind, no need to reply.", subject="RE: P&L", reply="a", when=ASKED + timedelta(days=1))
    mail(store, settings, "a", "Dana, please send me the P&L by Thursday.", subject="P&L")
    [task] = store.get_email("a").actions
    assert task.status.value == "open" and "may be settled" in task.detail


def test_a_close_calendar_gives_you_your_lines_only(store, settings):
    mail(store, settings, "cal", "Reminder of the close calendar:\n- AP cutoff: Mon 3/1 (Lena)\n- Bank recs: Wed 3/3 (Dana)\n"
         "- Flux commentary: Fri 3/5 (Dana)\n", subject="Close calendar", sender=("Lena Ortiz", "lena@northbeam.example"))
    got = open_tasks(store)
    assert sorted(day for _title, day in got) == ["2027-03-03", "2027-03-05"], got
    assert all("Bank recs" in title or "Flux" in title for title, _day in got)


@pytest.mark.parametrize("name,table", [
    ("list.xlsx", [["#", "Request", "Owner", "Due date", "Status"], [1, "Bank reconciliations", "Dana Whitcomb", "2027-02-26", "Open"],
                   [2, "Fixed asset rollforward", "", "2027-03-03", "Open"], [3, "AP aging", "Lena Ortiz", "2027-02-24", "Open"],
                   [4, "Lease agreements", "Dana Whitcomb", "2027-02-25", "Received"]]),
    ("list.docx", [["Item", "Due"], ["Bank reconciliations", "February 26, 2027"], ["Fixed asset rollforward", "March 3, 2027"]]),
])
def test_a_request_list_is_a_task_for_each_of_your_items(store, settings, name, table):
    import io

    from controller_inbox.models import RawAttachment

    out = io.BytesIO()
    if name.endswith("xlsx"):
        openpyxl = pytest.importorskip("openpyxl")
        book = openpyxl.Workbook()
        for row in table:
            book.active.append(row)
        book.save(out)
    else:
        docx = pytest.importorskip("docx")
        paper = docx.Document()
        sheet = paper.add_table(rows=len(table), cols=2)
        for i, row in enumerate(table):
            for j, value in enumerate(row):
                sheet.cell(i, j).text = value
        paper.save(out)
    settings.mailbox = ME
    raw = RawMessage(
        id="pbc", subject="Year-end audit: request list", sender_name="Helen Ward", sender_email="helen@brightline-audit.example", received_at=ASKED,
        body_text="Hi Dana,\n\nAttached is our request list for the audit. Please send each item by the date shown.\n\nHelen", body_preview="",
        has_attachments=True, attachments=[RawAttachment(id="f", filename=name, content_type="application/octet-stream", size_bytes=len(out.getvalue()), content=out.getvalue())],
        internet_message_id="<pbc@x>", threading={"to": [ME]},
    )
    process_message(raw, store, settings, now=ASKED + timedelta(hours=1))
    assert sorted(open_tasks(store), key=lambda one: one[1]) == [
        ("Bank reconciliations (from Helen Ward)", "2027-02-26"), ("Fixed asset rollforward (from Helen Ward)", "2027-03-03")]


def test_a_new_day_for_one_item_of_a_list_is_said_on_that_one(store, settings):
    mail(store, settings, "a", "Dana, two things from the close calendar:\n- Board minutes: Thu 2/25 (Dana)\n- Lease agreements: Fri 2/26 (Dana)\n",
         subject="Audit items")
    mail(store, settings, "b", "Dana, the board minutes can wait until March 9. Lease agreements are still due Friday.", subject="RE: Audit items",
         when=ASKED + timedelta(days=1), reply="a")
    tasks = store.get_email("a").actions
    assert sorted((task.title.split(" (")[0], task.due_date, "Tue Mar 9" in task.detail) for task in tasks) == [("Board minutes", "2027-02-25", True), ("Lease agreements", "2027-02-26", False)]


def test_month_end_lists_what_is_left_of_a_close_calendar(store, settings):
    from controller_inbox import month_end

    mail(store, settings, "cal", "Close calendar:\n- Bank recs: Wed 3/3 (Dana)\n- Flux commentary: Fri 3/5 (Dana)\n", subject="Close calendar",
         sender=("Lena Ortiz", "lena@northbeam.example"))
    today = datetime(2027, 3, 2).date()
    page = month_end.view(month_end.board(store, settings, today, datetime(2027, 2, 1).date()))
    said = str(page)
    assert "Bank recs (from Lena Ortiz), due" in said and "Flux commentary (from Lena Ortiz), due" in said
