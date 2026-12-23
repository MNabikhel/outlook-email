"""With no model: "is anything missing this month", "why" after a list, "the one before", and "who do I owe most and
when"."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import MAIL, TODAY, _bill, _take

COBALT = [(f"C{month}", "Cobalt Cleaning", "billing@cobaltclean.example", days, f"Invoice CC-{month}", _bill(f"CC-{month}", "$300.00", due))
          for month, days, due in (("9", 103, "September 30, 2026"), ("10", 73, "October 30, 2026"), ("11", 42, "November 30, 2026"))]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    root = tmp_path_factory.mktemp("why")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for one, name, address, days, subject, text in sorted(MAIL + COBALT, key=lambda mail: -mail[3]):
            _take(store, settings, one, name, address, days, subject, text)
    return settings, store


@pytest.fixture
def talk(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(TestClient(web.create_app(*filled)))


def _no_held(said: str) -> None:
    assert "88812345" not in said and "021000021" not in said and "PR-880" not in said, said


@pytest.mark.parametrize("question", ["is anything missing this month", "Is anything missing this month?", "anything missing this month?", "are we missing anything this month", "what's missing this month?"])
def test_what_is_missing_is_the_month_end_list(talk, question):
    said = talk(question)
    assert "Expected but not here" in said and "Cobalt Cleaning" in said, said
    assert "emails arrived" not in said, said
    _no_held(said)


@pytest.mark.parametrize("question", ["is anything missing from the Harbor invoice?", "is anything missing a due date?", "is anything missing from the total?"])
def test_something_else_missing_is_not_the_month_end_list(talk, question):
    assert "Expected but not here" not in talk(question), question


@pytest.mark.parametrize("question", ["why", "why?", "and why is it overdue?", "why are they overdue?"])
def test_why_after_the_overdue_bills_says_how_late(talk, question):
    talk("which bills are overdue?")
    said = talk(question)
    assert "2 days ago" in said and "22 days ago" in said and "isn't marked done" in said, said
    _no_held(said)


@pytest.mark.parametrize("question", ["why", "why is it on hold?", "why is it held?", "why is it not in the total?", "why isn't it counted?"])
def test_why_after_a_bill_on_hold_gives_who_said_so(talk, question):
    talk("how much do we owe Harbor?")
    said = talk(question)
    assert "HS-7731" in said and "Mike Reyes" in said and "damaged beams" in said, said
    assert "didn't narrow" not in said and "emails of the last answer" not in said, said


def test_why_not_in_the_total_names_each_one_left_out(talk):
    talk("how much do we owe?")
    said = talk("why is it not in the total?")
    assert "damaged beams" in said and "CC-9" in said and "CC-10" in said and "more than 30 days ago" in said, said
    assert "SE-2201" not in said and "didn't narrow" not in said, said
    _no_held(said)
    said = talk("why is Harbor not in the total?")
    assert "damaged beams" in said and "CC-9" not in said, said


def test_a_bill_that_is_not_overdue_is_said_so(talk):
    talk("how much do we owe Harbor?")
    said = talk("why is it overdue?")
    assert "isn't overdue" in said and "Mon Dec 28" in said, said


def test_why_held_on_held_mail_is_still_the_fraud_answer(talk):
    talk("anything from Pinnacle?")
    said = talk("why is it held?")
    assert "held as possible payment fraud" in said, said
    _no_held(said)


def test_why_with_nothing_before_is_not_a_bill(talk):
    assert "isn't marked done" not in talk("why")


@pytest.mark.parametrize("first", ["when is SE-2230 due?", "how much do we owe on SE-2230?"])
def test_the_one_before_is_that_vendors_earlier_bill(talk, first):
    talk(first)
    said = talk("the one before")
    assert "SE-2201" in said and "$52,500.00" in said and talk.ids == ["S1"], said
    said = talk("and the one before?")
    assert "no earlier" in said.lower() and talk.ids == ["S1"], said


def test_the_one_before_after_two_vendors_asks_which(talk):
    talk("which bills are overdue?")
    said = talk("the one before")
    assert said.startswith("Which") and "Hi!" not in said, said


def test_the_day_before_is_still_the_day_before(talk):
    talk("what is due on December 28?")
    assert "Sunday December 27" in talk("the one before")


@pytest.mark.parametrize("question", ["who do I owe most and when", "who do we owe the most, and when is it due?"])
def test_who_is_owed_and_when_gives_the_days(talk, question):
    said = talk(question)
    top = next(line for line in said.splitlines() if line.startswith("- **Summit"))
    assert "$101,200.00" in top and "Sun Dec 20 (overdue)" in top and "Tue Jan 19" in top, said
    assert "no due date" in next(line for line in said.splitlines() if line.startswith("- **Pine")), said
    _no_held(said)


def test_who_is_owed_without_when_is_as_before(talk):
    assert "Sun Dec 20" not in talk("who do I owe the most?").split("They add up")[0]


def test_the_one_before_does_not_count_from_an_older_questions_day(talk):
    talk("what is due on December 28?")
    talk("how much do we owe Lakeside?")
    said = talk("the one before")
    assert "December 27" not in said and "no earlier bill from Lakeside" in said, said
