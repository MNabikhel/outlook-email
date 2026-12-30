"""The first questions Ask CloseDesk offers (starters.py): they fit the page and the mailbox, are only asked when there is
something to answer, and each is answered well with no model."""

from __future__ import annotations

import re
from datetime import date

import pytest

from controller_inbox import services
from controller_inbox.assistant import answer_stream
from controller_inbox.digest import more_said
from controller_inbox.starters import MOST, starters
from test_chat_everyday import TODAY, filled  # noqa: F401

PAGE = {"X-CloseDesk": "1"}
VIEWS = ["", "today", "tasks", "bills", "later", "calendar", "folder", "all", "fraud", "coding", "month-end", "digest", "settings", "vendor", "nonsense"]
NOTHING = re.compile(r"couldn't find|\bNo (?:bill|email|task|meeting)|\bNothing\b|not on hold|None of|have no meetings|I can find mail", re.I)


@pytest.fixture
def today(as_of_now):
    return as_of_now.date()


@pytest.fixture
def said(settings, loaded, today):
    """What each question is answered with, as the chat asks it (web.py), with no model."""

    def ask(question, email_id=None, on=today):
        now = services.digest_now(loaded, settings, on)
        events = answer_stream(loaded, settings, question, email_id=email_id, focus=now["focus"], more=more_said(now), today=on.isoformat())
        events = list(events)
        ask.cited = next((event["sources"] for event in events if event["type"] == "sources"), [])
        return "".join(event["text"] for event in events if event["type"] == "delta")

    return ask


def _questions(store, settings, today, **where):
    return [each["question"] for each in starters(store, settings, today, **where)]


@pytest.mark.parametrize("view", VIEWS)
def test_every_question_of_a_page_is_answered(settings, loaded, today, said, view):
    offered = starters(loaded, settings, today, view=view)
    assert 1 <= len(offered) <= MOST
    assert len({each["label"] for each in offered}) == len({each["question"] for each in offered}) == len(offered)
    for each in offered:
        assert set(each) == {"label", "question"} and len(each["label"]) <= 32
        answer = said(each["question"])
        assert answer and not NOTHING.search(answer), (each, answer)


def test_every_question_about_an_email_is_answered_about_it(settings, loaded, today, said):
    for email in loaded.list_emails(limit=-1):
        offered = _questions(loaded, settings, today, email_id=email.id)
        assert 1 <= len(offered) <= MOST
        for question in offered:
            answer = said(question, email.id)
            assert "[1]" in answer and not NOTHING.search(answer), (email.id, question, answer)
            if question == "When is it due?":
                assert "Oct" in answer, (email.id, answer)
            if question != "Why is this held?":
                assert said.cited[0]["id"] == email.id, (email.id, question, answer)  # [1] is this email


def test_the_questions_fit_the_page(settings, loaded, today, said):
    bills = _questions(loaded, settings, today, view="bills")
    assert bills[:2] == ["Which bills are due next week?", "What do we owe?"]  # none is overdue, due this week or on hold
    assert "$1,980.00" in said(bills[0]) and "$14,830.00" in said(bills[1])
    assert _questions(loaded, settings, today, view="tasks")[0] == "What is due today?"
    assert _questions(loaded, settings, today, view="calendar")[0] == "What meetings do I have today?"
    assert _questions(loaded, settings, today, view="fraud")[0] == "What is held as possible payment fraud, and why?"
    assert _questions(loaded, settings, today, view="month-end")[0] == "What's left for month-end?"
    assert _questions(loaded, settings, today, view="digest")[0] == "What came in today?"
    assert _questions(loaded, settings, today, view="settings")[0] == "How do I set up CloseDesk?"
    assert _questions(loaded, settings, today) == [
        "What's urgent today?", "What is held as possible payment fraud, and why?", "Anything waiting for my approval?", "What needs a reply from me?"]


def test_a_question_goes_once_there_is_nothing_to_answer(settings, loaded, today):
    assert "What did I put off?" not in _questions(loaded, settings, today, view="later")
    for email in loaded.list_emails(limit=-1):
        loaded.set_done(email.id, True)
    left = _questions(loaded, settings, today)
    assert "Anything waiting for my approval?" not in left and "What needs a reply from me?" not in left
    assert "What do we owe?" not in _questions(loaded, settings, today, view="bills")


def test_what_is_put_off_is_offered_and_answered(settings, loaded, today, said):
    loaded.set_later("demo-tax", "2026-09-25")
    assert _questions(loaded, settings, today, view="later")[0] == "What did I put off?"
    assert "Notice CP2000" in said("What did I put off?")


def test_a_held_email_gets_only_a_safe_question(settings, loaded, today, said):
    assert starters(loaded, settings, today, view="bills", email_id="demo-bec-wire") == [{"label": "Why is this held?", "question": "Why is this held?"}]
    answer = said("Why is this held?", "demo-bec-wire")
    assert "It was held because: Asks to change bank or payment details" in answer and "Call the sender" in answer


def test_what_is_held_and_why_is_answered_from_the_fraud_check(said):
    """It was read as the bills on hold: "This bill is not on hold: Northwind Supplies"."""
    for question in ("What is held as possible payment fraud, and why?", "which emails are held as possible payment fraud?", "what's held for fraud", "what emails are held as fraud?", "are any emails held as fraud?"):
        answer = said(question)
        assert "1 email is held as possible payment fraud" in answer and "Updated wiring instructions" in answer
        assert "Held because: Asks to change bank or payment details" in answer and "a number you already have" in answer
        assert "on hold" not in answer


def test_an_empty_mailbox_offers_only_the_set_up(settings, store, today):
    for view in VIEWS:
        offered = starters(store, settings, today, view=view)
        assert offered == [{"label": "How do I set up CloseDesk?", "question": "How do I set up CloseDesk?"}]
    events = answer_stream(store, settings, offered[0]["question"], today=today.isoformat(), focus=[])
    assert "".join(event["text"] for event in events if event["type"] == "delta").startswith("Quick help:")


def test_the_page_asks_for_them(client, settings):
    assert client.get("/api/chat/starters?view=bills", headers=PAGE).json()[0]["label"] == "Which bills are due next week?"
    about = client.get("/api/chat/starters?view=mail&email_id=demo-question", headers=PAGE).json()
    assert [each["label"] for each in about] == ["Summarize this email", "What does it need from me?"]
    assert client.get("/api/chat/starters?email_id=gone", headers=PAGE).json()[0]["label"] == "What's urgent today?"
    assert client.get("/api/chat/starters").status_code == 403


def test_a_question_is_kept_with_the_email_it_was_about(client):
    """"Try again" on an answer of a conversation opened again asks about the same email."""
    for email_id in ("demo-question", None):
        reply = client.post("/chat", headers=PAGE, json={"message": "What does this email need from me?", "email_id": email_id}).text
        chat_id = re.search(r'"id": ?"([0-9a-f]+)"', reply)[1]
        assert client.get(f"/chats/{chat_id}").json()["turns"][0]["email_id"] == (email_id or "")


@pytest.mark.parametrize("on", [date(2026, 9, 30), date(2026, 10, 2), date(2026, 12, 31)])
def test_every_question_is_answered_on_other_days_and_half_way_through(settings, loaded, on, said):
    """The bills come due and go overdue, and half of the mail is marked done or put away."""
    for some in (["demo-approval"], ["demo-question", "demo-inv-10482"]):
        for one in some:
            loaded.set_done(one, True)
        for view in ("today", "tasks", "bills", "later", "month-end", "digest", "calendar"):
            for each in starters(loaded, settings, on, view=view):
                answer = said(each["question"], on=on)
                assert not NOTHING.search(answer), (on, some, each, answer)
    assert "offer letter" not in said("Anything waiting for my approval?", on=on)


def test_the_bills_of_a_week_and_those_overdue_are_offered_when_there_are_any(settings, loaded, said):
    week, late = date(2026, 9, 30), date(2026, 10, 13)
    assert _questions(loaded, settings, week, view="bills")[0] == "Which bills are due this week?"
    assert "Harbor Packaging" in said("Which bills are due this week?", on=week)
    assert _questions(loaded, settings, late, view="bills")[0] == "Which bills are overdue?"
    assert "Northwind Supplies" in said("Which bills are overdue?", on=late)
    services.mark_paying(loaded, settings, "demo-missing-att", "", "hold", week, reason="Wrong quantity")
    assert "Which bills are on hold?" in _questions(loaded, settings, week, view="bills")
    assert "Harbor Packaging" in said("Which bills are on hold?", on=week)


def test_every_question_is_answered_on_a_busier_mailbox(filled):  # noqa: F811
    settings, store = filled
    for where in [*({"view": view} for view in VIEWS), *({"email_id": email.id} for email in store.list_emails(limit=-1))]:
        for each in starters(store, settings, TODAY, **where):
            now = services.digest_now(store, settings, TODAY)
            events = list(answer_stream(store, settings, each["question"], email_id=where.get("email_id"), focus=now["focus"], more=more_said(now), today=TODAY.isoformat()))
            answer = "".join(event["text"] for event in events if event["type"] == "delta")
            assert answer and not NOTHING.search(answer), (where, each, answer)


@pytest.mark.parametrize("question", ["What does the held email say?", "which emails are held", "what emails are held?", "any emails held?", "show me the held email", "what's in the held email?"])
def test_the_held_email_asked_of_as_such_is_not_taken_for_a_bill_on_hold(said, question):
    answer = said(question)
    assert "1 email is held as possible payment fraud" in answer and "No bill is on hold" not in answer
    assert "48,500" not in answer
