"""A later email changes an earlier task only when it can be read one way; and only once."""

from __future__ import annotations

from datetime import timedelta

import pytest
from test_mornings_c import ASKED, RAJ, mail, open_tasks, two


@pytest.mark.parametrize("then", [
    "Please don't disregard my request.",
    "Please do not ignore my email from Monday.",
    "Did you disregard my request?",
    "Never mind the typo in my note.",
    "Never mind, send it to Lena instead.",
    "You can ignore the appendix.",
    "You can drop the balance sheet, the P&L is enough.",
    "No need to send the hard copy.",
    "No need to do the balance sheet, just the P&L.",
    "No need to reply today.",
    "Nothing else is needed from Lena, just your part.",
    "You can ignore it if the auditors already have it.",
    "If you received this in error, disregard the email.",
    "Sounds good.\n\n-- \nRaj Patel\nPlease disregard the email if received in error.",
    "Out of office: no need to reply.",
    "It's not that you can skip it.",
    "Got the P&L, thank you.",
    "Got the P&L, thank you. Balance sheet is missing.",
    "Got the P&L, thank you. Waiting on the balance sheet.",
    "Thanks for your reply, but that is not what I was after.",
    "We haven't received the file, thank you for checking.",
    "Got your message, thank you. Will look at the timing.",
    "Has the PO been cancelled?",
    "Use the March figures instead. Talk Monday.",
    "We moved the standup to Friday.",
    "The meeting is pushed to Friday, numbers are still due Thursday.",
    "I'm out Friday, Sam will cover instead.",
    "Let's do it together on Monday.",
    "Change of plan for the offsite: we meet Friday.",
    "Not Thursday's report, the Friday one.",
    "Cancel the meeting but still send the accrual.",
])
def test_what_can_be_read_two_ways_leaves_the_task_as_it_was(store, settings, then):
    assert "2027-02-25" in two(store, settings, then)


LENA = ("Lena Ortiz", "lena@northbeam.example")


def test_a_colleague_taking_back_their_own_leaves_the_others_ask(store, settings):
    mail(store, settings, "a", "Dana, please send me the P&L by Thursday.", subject="P&L")
    mail(store, settings, "b", "Never mind my question, I found it.", subject="RE: P&L", reply="a", when=ASKED + timedelta(days=1), sender=LENA)
    assert open_tasks(store)


@pytest.mark.parametrize("who,reply,said", [(RAJ, "a", True), (LENA, "a", True), (LENA, "other", False)])
def test_who_may_say_drop_it(store, settings, who, reply, said):
    mail(store, settings, "a", "Dana, please send me the P&L by Thursday.", subject="P&L")
    mail(store, settings, "b", "Dana, you can ignore it.", subject="RE: P&L", reply=reply, when=ASKED + timedelta(days=1), sender=who)
    [task] = store.get_email("a").actions
    assert task.status.value == "open" and ("may be settled" in task.detail) is said


@pytest.mark.parametrize("then", ["Never mind, I found it. No need to reply.", "Take until Friday on this."])
def test_a_task_opened_again_stays_open(store, settings, then):
    two(store, settings, then)
    [task] = [task for task, email in store.list_actions(status=None) if email.id == "a"]
    store.reopen_task(task.id)
    store.set_task_day(task.id, "2027-03-05", task.detail)
    mail(store, settings, "b", then, subject="RE: Board deck numbers", when=ASKED + timedelta(days=1), reply="a")
    mail(store, settings, "c", "Thanks all.", subject="RE: Board deck numbers", when=ASKED + timedelta(days=2), reply="a")
    assert [day for _title, day in open_tasks(store)] == ["2027-03-05"]


def test_a_moved_day_outlasts_reading_the_first_email_again(store, settings):
    two(store, settings, "Actually I need it by Wednesday noon.")
    for _ in range(2):
        mail(store, settings, "a", "Dana, please send me the P&L and balance sheet by Thursday.", subject="Board deck numbers")
    [(title, day)] = open_tasks(store)
    assert day == "2027-02-24" and title.count("(now ") == 1


@pytest.mark.parametrize("then", ["Never mind, I found it. No need to reply.", "Take until Friday on this."])
def test_sorting_the_mail_again_changes_nothing_more(store, settings, then):
    from controller_inbox import sort_again

    two(store, settings, then)
    before = [(task.title, task.due_date, task.status, task.source) for task, _email in store.list_actions(status=None)]
    with store.connect() as conn:
        conn.execute("UPDATE emails SET read_version = 0")
    sort_again.run(store, settings, now=ASKED + timedelta(days=3))
    assert [(task.title, task.due_date, task.status, task.source) for task, _email in store.list_actions(status=None)] == before


def test_a_tick_on_one_line_of_a_close_calendar_is_that_lines_alone(store, settings):
    from controller_inbox import month_end

    mail(store, settings, "cal", "Close calendar:\n- Bank recs: Wed 3/3 (Dana)\n- Flux commentary: Fri 3/5 (Dana)\n", subject="Close calendar", sender=LENA)
    today = (ASKED + timedelta(days=8)).date()
    february = ASKED.date().replace(day=1)
    page = month_end.board(store, settings, today, february)
    rows = [row for _section, row in month_end.rows_of(page)]
    month_end.mark(store, settings, today, page["month"], rows[0]["item"], ticked=True)
    after = [row for _section, row in month_end.rows_of(month_end.board(store, settings, today, february))]
    assert [row["ticked"] for row in after] == [True, False]


TABLE = "Description | Due date\nINV 100 | 2027-02-01\nINV 101 | 2027-03-05"
OLD = "Item | Due date\nBank recs | 2026-02-01\nAR aging | 2026-02-05"


@pytest.mark.parametrize("body,files", [
    ("Invoices are due on the dates shown.", [TABLE]),
    ("See the attached list of items and pricing.", [TABLE]),
    ("Here is last year's PBC schedule for reference.", [OLD]),
    ("Close status:\n- Bank recs: done (Dana)\n- Accruals: complete (Dana)\n", []),
    ("Budget:\n- Rent: $4,000 (Dana)\n- Power: $900 (Dana)\n", []),
    ("Thanks, noted.\n\nFrom: Lena\nSent: Monday\nTo: Dana\nSubject: Close calendar\n\n- Bank recs: Wed 3/3 (Dana)\n- Flux: Fri 3/5 (Dana)\n", []),
])
def test_what_is_no_list_of_asks_makes_none(body, files):
    from controller_inbox import asked_lists

    assert asked_lists.asked(body, files, mailbox="dana@northbeam.example", sent=ASKED.date()) == []


def test_a_long_calendar_in_the_email_is_one_task():
    from controller_inbox import asked_lists

    body = "Close calendar:\n" + "".join(f"- Step {n}: Wed 3/3 (Dana)\n" for n in range(60))
    [(what, day, line)] = asked_lists.asked(body, [], mailbox="dana@northbeam.example", sent=ASKED.date())
    assert what.startswith("60 items") and day == "2027-03-03" and "email" in line


def test_a_held_emails_list_makes_nothing(store, settings):
    mail(store, settings, "x", "Please note our new bank account number for all future payments. Wire today, keep this confidential.\n"
         "Close calendar:\n- Bank recs: Wed 3/3 (Dana)\n- Flux: Fri 3/5 (Dana)\n", subject="Updated bank details", sender=("Raj Patel", "raj@northbeam-mail.example"))
    assert not [task for task, _email in store.list_actions(status=None) if task.source == "list"]
