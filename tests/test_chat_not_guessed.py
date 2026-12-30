"""Questions Ask CloseDesk took for others, and answered for certain: "accrued vacation" as the unpaid bills, "what's
next?" as a bill, a word put right that was right, an approval not given yet, "Try again" under an earlier follow-up."""

# ruff: noqa: F811  (a test names the fixtures it was given)
from __future__ import annotations

import json
from datetime import date

import pytest

from controller_inbox import bills_asked, quick_asks, services
from helpers import PAGE, ndjson_events
from test_chat_holds import ask as ask_bills
from test_chat_quick_asks import TODAY, ask, fernhill, on_hold, talk  # noqa: F401  (fixtures)
from test_chat_waiting_attack import FULL, _ask, _mail, _none_waits, _ready, _turns, _waits, app, client as waiting_client, server  # noqa: F401  (fixtures)
from test_pay_word import _bill
from test_pay_word import _mail as _note


# Accruals ------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("question", [
    "what is the accrued interest on the Summit loan", "any accrued vacation?", "what did we accrue for bonuses", "show me the accrued payroll",
    "how much interest should we accrue on the loan", "what vacation do I accrue each month", "which invoices mention accrued interest", "what should we accrue for vacation",
])
def test_what_is_accrued_already_or_is_no_bill_is_not_the_unpaid_bills(ask, question):
    assert "To look at for accruals" not in ask(question)


@pytest.mark.parametrize("question", [
    "what should i accrue for september", "what do we need to accrue this month?", "which bills need to be accrued", "anything to accrue?", "what accruals do we need",
    "suggest accruals for september", "which bills should be accrued for month end", "what should i accrue for september, give me your thoughts",
])
def test_what_to_accrue_is_still_the_bills_that_came(ask, question):
    assert "To look at for accruals" in ask(question)


# "Summarize today's emails" while the model loads --------------------------------------------------------------------------

@pytest.mark.parametrize("question", ["Summarize today's emails", "recap yesterday's mail", "please summarize my emails from this week"])
def test_a_summary_of_some_days_waits_for_the_model(app, waiting_client, server, monkeypatch, question):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    chat_id, events = _ask(waiting_client, question)
    assert _waits(events), events
    _ready(app, server)
    assert _none_waits(app) and _turns(waiting_client, chat_id)[-1]["text"].startswith(FULL)


def test_a_list_of_what_came_does_not_wait(app, waiting_client, server, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    assert not _waits(_ask(waiting_client, "what emails came in today?")[1])


# What is next -------------------------------------------------------------------------------------------------------------

NEXT = ["what's next?", "what is due next?", "what comes next?", "what is next", "what is the earliest due date", "which are due next"]


@pytest.mark.parametrize("question", NEXT)
def test_what_is_next_is_not_a_bill_unless_it_says_so(ask, question):
    said = ask(question)
    assert not said.startswith("**Harbor Packaging**") and "After that:" not in said, said


@pytest.mark.parametrize("question", ["what's next?", "what is due next?", "which is due first?"])
def test_after_bills_listed_the_next_is_one_of_them(ask, question):
    ask("what bills do we have to pay")
    assert ask(question).startswith("**Harbor Packaging**")


def test_the_next_after_the_first_is_the_one_after_it(ask):
    ask("which bill is due first")
    assert ask("what's next?").startswith("**Northwind Supplies**")


@pytest.mark.parametrize("question", ["what is due next?", "whats due next", "what comes next?"])
def test_what_is_due_next_has_what_is_due_before_the_bills(ask, loaded, question):
    said = ask(question)
    sooner = {email.id for task, email in loaded.list_actions(due_from=TODAY.isoformat(), due_to="2026-09-30") if "fraud_risk" not in email.flags}
    assert sooner & set(ask.ids) and not said.startswith("Next due:"), said


def test_after_a_list_with_more_than_bills_the_first_is_not_a_bill_due_later(ask, loaded, settings):
    """The tax notice of the list falls due before any bill in it."""
    ask("what bills do we have to pay")
    bill = ask.ids[0]
    sooner = next(email.id for task, email in loaded.list_actions(due_from=TODAY.isoformat(), due_to="2026-09-30") if email.id not in ask.ids and "fraud_risk" not in email.flags)
    for before, found in (([bill], True), ([sooner, bill], False)):
        told = quick_asks.answer(quick_asks.Asked(loaded, settings, TODAY, "which one is due first?", None, before, []))
        assert (told is not None) is found


# An approval not given ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words", [
    "SE-2204 is not approved yet, sorry.", "SE-2204 isn't approved.", "SE-2204 is approved once their waiver is in.", "I approve SE-2204 only if the waiver came.", "SE-2204 needs to be approved by Jess.",
    "SE-2204 can't be approved until we have the waiver.", "Nobody signed off on SE-2204.", "SE-2204 is good to go unless Jess objects.", "SE-2204 has to be approved before Friday.",
    "SE-2204 isn’t signed off.", "SE-2204 will be approved when the waiver is in.", "SE-2204 is approved pending the waiver.", "There is no approved change order for SE-2204.",
])
def test_an_approval_not_given_is_not_quoted_as_one(store, settings, words):
    _bill(store, settings, "SE-2204", "77.00")
    _note(store, settings, "word", "SE-2204", words)
    said, _events = ask_bills(store, settings, "who approved SE-2204?")
    assert "Reyes wrote, " not in said and ("didn't find an OK" in said or "On hold: Mike Reyes" in said), said


def test_an_approval_taken_back_since_is_not_quoted_alone(store, settings):
    _bill(store, settings, "SE-2204", "77.00")
    _note(store, settings, "word", "SE-2204", "SE-2204 is approved, my fault for sitting on it.")
    _note(store, settings, "back", "SE-2204", "SE-2204 is not approved after all, sorry.")
    said, _events = ask_bills(store, settings, "who approved SE-2204?")
    assert "my fault for sitting on it" not in said, said


# Try again under an earlier answer ----------------------------------------------------------------------------------------

def _again(client, chat_id, place):
    """ "Try again" under the answer to the question at ``place`` of the conversation."""
    turn = _turns(client, chat_id)[place]
    events = ndjson_events(client.post("/chat", headers=PAGE, json={"message": turn["text"], "chat_id": chat_id, "email_id": turn["email_id"] or None, "again": place}))
    return next(event for event in events if event["type"] == "sources")["sources"], events


@pytest.fixture
def two(loaded):
    for n, (name, address) in enumerate([("Quillfeather Aquatics", "ana@quillfeather.example"), ("Osterfield Pumps", "mia@osterfield.example")]):
        _mail(loaded, f"two-{n}", subject=f"{name.split()[0]} service", sender_name=name, sender_email=address, body_text=f"{name} would like an answer about the service.")
    return loaded


def _followed(client):
    chat_id, _events = _ask(client, "what did Quillfeather write?")
    _ask(client, "who sent it?", chat_id)
    _ask(client, "what did Osterfield write?", chat_id)
    return chat_id


def test_a_follow_up_asked_again_is_about_what_it_was_about(app, waiting_client, two):
    app.state.said = {"state": "off"}
    chat_id = _followed(waiting_client)
    assert [card["id"] for card in _turns(waiting_client, chat_id)[3]["sources"]] == ["two-0"]
    cards, _events = _again(waiting_client, chat_id, 2)
    assert [card["id"] for card in cards] == ["two-0"]
    # Asked again under that answer too, now the last: still about the first.
    _ask(waiting_client, "what did Osterfield write?", chat_id)
    place = len(_turns(waiting_client, chat_id)) - 4
    cards, _events = _again(waiting_client, chat_id, place)
    assert [card["id"] for card in cards] == ["two-0"]


def test_a_follow_up_asked_again_that_waits_is_about_what_it_was_about(app, waiting_client, server, two):
    chat_id = _followed(waiting_client)
    _cards, events = _again(waiting_client, chat_id, 2)
    for turn in _turns(waiting_client, chat_id):
        if turn.get("waiting") and turn["waiting"]["id"] != _waits(events):
            waiting_client.post("/chat/waiting/stop", headers=PAGE, json={"id": turn["waiting"]["id"]})
    asked = len(server.asked)
    _ready(app, server)
    assert _none_waits(app)
    if _waits(events):
        prompt = json.loads(server.asked[asked])["messages"]
        assert not any("Osterfield" in str(message["content"]) for message in prompt), prompt


@pytest.mark.parametrize("again", ["2", -1, 99, 1, True, None, 4])
def test_a_place_that_is_not_that_question_is_not_taken_for_it(app, waiting_client, two, again):
    """Another window added to the conversation, say: the question is looked for by its words."""
    app.state.said = {"state": "off"}
    chat_id = _followed(waiting_client)
    events = ndjson_events(waiting_client.post("/chat", headers=PAGE, json={"message": "who sent it?", "chat_id": chat_id, "email_id": None, "again": again}))
    cards = next(event for event in events if event["type"] == "sources")["sources"]
    assert [card["id"] for card in cards] == (["two-1"] if again is None else ["two-0"])


@pytest.mark.parametrize("model", [False, True])
def test_try_again_about_an_email_removed_since_says_so(app, waiting_client, server, two, model):
    chat_id, _events = _ask(waiting_client, "what is the service about?", email_id="two-0")
    two.delete_emails(["two-0"])
    if model:
        _ready(app, server)
        assert _none_waits(app)
    before = len(server.asked)
    cards, events = _again(waiting_client, chat_id, 0)
    said = "".join(event.get("text", "") for event in events if event["type"] == "delta")
    assert not cards and "isn't in CloseDesk any more" in said and not _waits(events) and len(server.asked) == before, said


# A payment run sent long ago ----------------------------------------------------------------------------------------------

TUESDAY = date(2026, 12, 22)


@pytest.mark.parametrize(("subject", "came", "question", "found"), [
    ("Payment run 09-12", "2026-09-10", "pay run for Friday", False),
    ("Friday payment run", "2026-10-07", "pay run for Friday", False),
    ("Friday payment run", "2026-12-15", "pay run for Friday", False),  # last Friday's
    ("Payment run 12-18", "2026-12-16", "pay run for Friday", False),
    ("Friday payment run", "2026-12-21", "pay run for Friday", True),
    ("Payment run 12-25", "2026-12-21", "pay run for Friday", True),
    ("Payment run 25/12/2026", "2026-12-21", "pay run for Friday", True),
    ("Payment run", "2026-12-21", "pay run for Friday", True),
    ("Payment run 09-12", "2026-09-10", "what is on the payment run", False),
    ("Payment run 12-23", "2026-12-21", "what is on the payment run", True),
    ("Payment run 09-12", "2026-09-10", "what was on the 09-12 payment run", True),
    ("Thursday payment run", "2026-12-21", "pay run for Friday", False),
])
def test_only_a_run_of_these_days_or_the_day_asked_is_the_one_meant(loaded, settings, subject, came, question, found):
    _mail(loaded, "run-1", subject=subject, body_text="The run is attached.", received_at=f"{came}T15:00:00+00:00")
    if question == "pay run for Friday":  # not this one: the bills due by then
        assert (bills_asked.in_full(loaded, settings, question, TUESDAY) == question) is found
    assert bool(bills_asked.runs_sent(loaded, settings, question, TUESDAY)) is found


# "The last email from Maya" -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("model", [False, True])
@pytest.mark.parametrize("question", [
    "What does the last email from Osterfield say?", "what does the last email from osterfield say", "summarize the last email about the pumps", "what does the email from last month say",
    "who sent the last invoice from Osterfield?", "what is the last email I got today?",
])
def test_the_last_email_of_somebody_else_is_no_removed_one(app, waiting_client, server, two, question, model):
    _mail(two, "two-2", subject="Quillfeather service", sender_name="Quillfeather Aquatics", body_text="Quillfeather Aquatics would like an answer about the service.")
    app.state.said = {"state": "off"}
    chat_id, _events = _ask(waiting_client, "find the emails from Quillfeather")
    shown = _turns(waiting_client, chat_id)[1]
    ids = [card["id"] for card in shown["sources"]]
    assert len(ids) > 1, shown["text"]
    two.delete_emails([ids[-1]])
    if model:
        _ready(app, server)
    _ask(waiting_client, question, chat_id)
    assert _turns(waiting_client, chat_id)[-1]["text"] != quick_asks.GONE
    _ask(waiting_client, "what does the last email say?", chat_id) if not model else None


@pytest.mark.parametrize("question", ["who sent the last one?", "what does the last email say?", "what does the last email from Quillfeather say?", "summarize the last one please"])
def test_the_last_one_that_was_removed_is_still_said(app, waiting_client, two, question):
    _mail(two, "two-2", subject="Quillfeather service", sender_name="Quillfeather Aquatics", body_text="Quillfeather Aquatics would like an answer about the service.")
    app.state.said = {"state": "off"}
    chat_id, _events = _ask(waiting_client, "find the emails from Quillfeather")
    ids = [card["id"] for card in _turns(waiting_client, chat_id)[1]["sources"]]
    two.delete_emails([ids[-1]])
    _ask(waiting_client, question, chat_id)
    assert _turns(waiting_client, chat_id)[-1]["text"] == quick_asks.GONE


# Words that are right ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("typed", ["resort", "remainder", "conform", "changer", "decrease", "attache", "minuet", "balanced", "vender", "through", "depot", "replay", "meting", "moaning", "massage", "sand", "statements"])
def test_a_word_that_is_right_stays(loaded, typed):
    assert quick_asks.spelled(loaded, f"what about the {typed} in there") == f"what about the {typed} in there"


@pytest.mark.parametrize(("typed", "meant"), [("statment", "statement"), ("anyting", "anything"), ("aprove", "approve"), ("recieve", "receive"), ("invocie", "invoice"), ("tommorow", "tomorrow"), ("reciept", "receipt"), ("paymnet", "payment")])
def test_a_known_slip_is_still_put_right(loaded, typed, meant):
    assert quick_asks.spelled(loaded, f"show me the {typed}") == f"show me the {meant}"
