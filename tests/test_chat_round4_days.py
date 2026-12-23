"""What is due, asked in the chat: mail put away until later is said and marked as put away, mail marked done is not,
and an email with two tasks on two days says both. The sample's today is Tuesday September 22, 2026."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import asked, assistant, later, services
from controller_inbox.models import ActionStatus, Importance

TODAY = "2026-09-22"


def _ask(store, settings, question, **more):
    focus = services.digest_now(store, settings, date.fromisoformat(TODAY))["focus"]
    events = list(assistant.answer_stream(store, settings, question, focus=focus, today=TODAY, **more))
    return "".join(e.get("text", "") for e in events if e["type"] == "delta")


def _email(store, part):
    return next(e for e in store.list_emails(limit=-1) if part in e.subject)


def _lines(text, part):
    return [line for line in text.splitlines() if part in line and line.startswith("- ")]


def test_an_email_put_away_and_due_this_week_is_said_as_put_away(loaded, settings):
    pbc = _email(loaded, "PBC list")
    later.put_away(loaded, pbc.id, "2026-09-29", date.fromisoformat(TODAY))
    for question in ("What is due this week?", "What is due this month?"):
        text = _ask(loaded, settings, question)
        assert _lines(text, "PBC list"), (question, text)
        assert all("put away until Tue Sep 29" in line for line in _lines(text, "PBC list")), text
    other = _lines(_ask(loaded, settings, "What is due this week?"), "Please wire")
    assert other and "put away" not in other[0]


def test_an_email_put_away_and_overdue_is_said_as_put_away(loaded, settings):
    pbc = _email(loaded, "PBC list")
    day = date.fromisoformat(TODAY)
    later.put_away(loaded, pbc.id, "2026-10-09", day)
    events = list(assistant.answer_stream(loaded, settings, "What's overdue?", today="2026-10-01"))
    text = "".join(e.get("text", "") for e in events if e["type"] == "delta")
    assert _lines(text, "PBC list") and "put away until Fri Oct 9" in _lines(text, "PBC list")[0], text


def test_an_email_marked_done_is_not_listed_as_still_to_do(loaded, settings):
    pbc = _email(loaded, "PBC list")
    later.put_away(loaded, pbc.id, "2026-09-29", date.fromisoformat(TODAY))
    services.mark_done(loaded, pbc.id, True)
    assert "PBC list" not in _ask(loaded, settings, "What is due this week?")


def test_both_tasks_of_an_email_are_said_with_their_days(loaded, settings):
    pbc = _email(loaded, "PBC list")
    with loaded.transaction() as conn:
        for number, (title, day) in enumerate((("Send the bank letter", "2026-09-23"), ("Send the asset roll", "2026-09-26"), ("Send the lease file", "2026-09-26"))):
            conn.execute(
                "INSERT INTO action_items (id, email_id, title, detail, due_date, priority, status, source, created_at) VALUES (?, ?, ?, '', ?, ?, ?, 'body', '')",
                (f"extra-{number}", pbc.id, title, day, Importance.HIGH.value, ActionStatus.OPEN.value),
            )
    text = _ask(loaded, settings, "What is due this week?")
    lines = _lines(text, "PBC list")
    assert any(line.startswith("- Wed Sep 23") and "Send the bank letter" in line for line in lines), text
    assert any(line.startswith("- Sat Sep 26") and "Send the asset roll" in line and "Send the lease file" in line for line in lines), text
    days = [line.split(" · ")[0] for line in text.splitlines() if line.startswith("- ") and " · " in line]
    assert days == sorted(days, key=lambda said: int(said.split()[-1])), text  # soonest first, whichever email


def test_what_is_not_put_away_reads_as_before(loaded, settings):
    """One line per email where it has one day, and nothing said of putting away; brought back, it is as it was."""
    before = _ask(loaded, settings, "What is due this week?")
    assert "put away" not in before
    pbc = _email(loaded, "PBC list")
    later.put_away(loaded, pbc.id, "2026-09-29", date.fromisoformat(TODAY))
    later.put_away(loaded, pbc.id, "", date.fromisoformat(TODAY))
    assert _ask(loaded, settings, "What is due this week?") == before
    assert len(_lines(before, "PBC list")) == 1


def test_an_email_put_away_that_matches_by_name_says_so(loaded, settings):
    pbc = _email(loaded, "PBC list")
    later.put_away(loaded, pbc.id, "2026-09-29", date.fromisoformat(TODAY))
    text = _ask(loaded, settings, "Anything from Tina?")
    assert _lines(text, "PBC list") and "put away until Tue Sep 29" in _lines(text, "PBC list")[0], text


def test_next_typed_short_is_next_week_and_a_name_stays(loaded, settings):
    assert "due next week" in _ask(loaded, settings, "whats due nxt wk")
    assert asked.spelled_out("anything from NXT Logistics?") == "anything from NXT Logistics?"


@pytest.mark.parametrize("question", ["due eow", "what's due end of week?", "what is due at the end of this week?"])
def test_due_by_the_end_of_the_week_is_everything_up_to_it(loaded, settings, question):
    text = _ask(loaded, settings, question)
    assert "PBC list" in text and "Approval needed" in text and "Close calendar" not in text, text


def test_the_end_of_other_times_reads_as_before(loaded, settings):
    day = date.fromisoformat(TODAY)
    assert asked.due("what is due at month end?", day).spans == ((date(2026, 9, 30), date(2026, 9, 30)),)
    assert asked.due("what is due next week end of day friday?", day) is not None
    assert asked.due("what was due at the end of the week?", day).spans[0][0] == asked.due("what was due at the end of the week?", day).spans[0][1]


@pytest.mark.parametrize("question", ["what are my tasks for thursday", "any to-dos on thursday?", "what's on my plate thursday"])
def test_tasks_for_a_day_are_all_that_is_due_then(loaded, settings, question):
    text = _ask(loaded, settings, question)
    assert "Approval needed" in text and "Q4 headcount" in text and "PBC list" not in text, text


def test_a_task_that_only_names_mail_is_still_searched(loaded, settings):
    assert asked.due("what are my tasks from the close calendar?", date.fromisoformat(TODAY)) is None


def test_upcoming_deadlines_are_the_next_seven_days(loaded, settings):
    for question in ("what deadlines are coming up", "any upcoming deadlines?"):
        text = _ask(loaded, settings, question)
        assert "PBC list" in text and "Close calendar" in text, (question, text)


def test_and_yesterday_goes_on_from_who_it_was_from(loaded, settings):
    first = _ask(loaded, settings, "anything from Jordan?")
    assert "Expense report" in first
    said = _ask(loaded, settings, "and yesterday?", earlier=[("anything from Jordan?", [])])
    assert "from Jordan arrived yesterday" in said and "Expense report" in said, said
    said = _ask(loaded, settings, "and today?", earlier=[("anything from Maya?", [])])
    assert "from Maya arrived today" in said and "headcount" in said, said
    said = _ask(loaded, settings, "and yesterday?", earlier=[("anything from Maya?", [])])
    assert "No email from Maya arrived yesterday" in said, said


def test_a_day_after_another_question_is_not_read_as_mail_from_someone(loaded, settings):
    said = _ask(loaded, settings, "and tomorrow?", earlier=[("anything from Maya?", [])])
    assert "arrived" not in said, said
