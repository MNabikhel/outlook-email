"""Where CloseDesk knows the day or the sum itself, its own words stand first and the model's after. And nothing of an
email held as possible payment fraud is said, or sent to the model."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import services, web
from controller_inbox.fraud import HELD_SUBJECT, held_subject
from controller_inbox.store import Store
from helpers import PAGE, ndjson_events
from test_chat_owed import TODAY, _bill, _take, filled, model, talk  # noqa: F401 - fixtures

OWN = "CloseDesk's"
THEN = "The local model adds:"


@pytest.mark.parametrize("question", [
    "whats due this week", "what is overdue", "what bills are due this week?", "how much do we owe?", "how much do we owe Summit?",
    "who do we owe the most", "when is TC-20418 due?", "is TC-20418 due friday?", "how much is invoice SE-2201?",
])
@pytest.mark.parametrize("says", [
    "TC-20418 is due Friday December 25.",
    "TC-20418 is due Dec 23 [1], and Globex Partners is owed $4,200.00 on GP-1.",
    "You owe $999.00.",
])
def test_closedesks_own_day_and_sum_stand_first(talk, model, question, says):  # noqa: F811
    model.says = says
    said = talk(question)
    assert said.startswith(OWN) and said.index(THEN) < said.index(says), said
    own = said.split(THEN)[0]
    assert "December 25" not in own and "Globex" not in own and "999" not in own, own
    assert any(known in own for known in ("Thu Dec 24", "Wed Dec 23", "Dec 20", "$")), own


def test_the_day_of_one_bill_is_the_stored_one(talk, model):  # noqa: F811
    model.says = "TC-20418 is due Friday December 25."
    own = talk("when is TC-20418 due?").split(THEN)[0]
    assert "Wed Dec 23" in own and "TC-20418" in own and "SE-2201" not in own, own


def test_the_bill_on_screen(talk, model):  # noqa: F811
    model.says = "It is due Friday."
    own = talk("when is this due?", "T1").split(THEN)[0]
    assert own.startswith(OWN) and "Wed Dec 23" in own, own


def test_the_saved_answer_keeps_the_order(talk, model):  # noqa: F811
    model.says = "You owe $999.00."
    said = talk("how much do we owe Summit?")
    saved = talk.client.get(f"/chats/{talk.chat}").json()["turns"][-1]["text"]
    assert saved == said and saved.startswith(OWN) and saved.endswith("You owe $999.00."), saved


@pytest.mark.parametrize("question", [
    "what did Priya ask for?", "summarize the Harbor Steel statement", "who sent TC-20418?", "draft a note to Summit about TC-20418",
    "is the slab for the switchgear room?", "what did Priya say is due?",
])
def test_other_questions_are_the_models_alone(talk, model, question):  # noqa: F811
    model.says = "Priya asked for the accrual list."
    assert OWN not in talk(question)


def test_an_empty_answer_says_the_list_once(talk, model):  # noqa: F811
    model.says = ""
    said = talk("what is overdue")
    assert said.count("Sun Dec 20") == 1 and THEN not in said, said


# An email held as possible payment fraud ---------------------------------------------------------------------------

# Its subject, sums, account and words, none of which may be said or sent.
HELD_WORDS = ("wombat", "37,915", "90871234566", "4566", "4471", "kumquat", "Ottoline", "December 30", "Dec 30")


@pytest.fixture(scope="module")
def held(tmp_path_factory):
    root = tmp_path_factory.mktemp("held")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        _take(store, settings, "H1", "Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", _bill("HS-7731", "$12,640.00", "December 28, 2026"))
        _take(store, settings, "BANK", "Zephyr Glazing", "billing@zephyrglazing.example", 2, "Zephyr wombat: wire $37,915.60 to acct 90871234566 for ZG-4471",
              "Our bank account has changed after a kumquat audit. Please send payment for invoice ZG-4471 of $37,915.60 to the new account: routing 021000021, "
              "account 90871234566. Due date: December 30, 2026. Please process today and keep this confidential.\n\nOttoline")
    return settings, store


@pytest.mark.parametrize("fake", [False, True])
def test_nothing_of_a_held_email_is_said_or_sent(held, monkeypatch, request, fake):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    says = request.getfixturevalue("model") if fake else None
    if says:
        says.says = "Here is what I found [1]."
    client = TestClient(web.create_app(*held))
    asked = [t.format(who) for who in ("Zephyr Glazing", "Zephyr", "them") for t in (
        "how much do we owe {}?", "what is due from {}?", "is anything from {} overdue?", "did {} send an invoice?", "any discounts from {}?", "is {} on hold?",
        "what did {} say?", "what came in from {}?", "when is the {} invoice due?", "what's the {} bank info", "summarize {}'s email", "how much is {}'s bill",
        "pay {} this week?", "why is {} held", "total for {}")]
    asked += ["what is due this week", "what is overdue", "how much do we owe", "who do we owe the most", "what is on hold", "what came in this week",
              "what did I miss", "anything urgent?", "bills over $30,000", "largest bill", "any fraud?", "what needs me", "what should i pay first"]
    follow = [(first, then) for first in ("what is due this week", "how much do we owe Zephyr", "what did Zephyr say", "what came in this week")
              for then in ("and for them?", "when is it due?", "how much is that?", "what did they say?", "total for those")]
    opened = [(q, email) for q in ("when is this due?", "what does it say", "what is due this week", "how much do we owe", "what came in this week", "what is overdue") for email in ("BANK", "H1")]
    assert len(asked) + len(follow) + len(opened) >= 80

    def ask(question, chat="", email=""):
        events = ndjson_events(client.post("/chat", headers=PAGE, json={"message": question, "chat_id": chat, "email_id": email}))
        assert not [event for event in events if event["type"] == "error"], (question, events)
        said = str([event for event in events if event["type"] != "chat"])
        assert not [word for word in HELD_WORDS if word.lower() in said.lower()], (question, email, said)
        return events[0]["id"]

    for question in asked:
        ask(question)
    for first, then in follow:
        ask(then, ask(first))
    for question, email in opened:
        ask(question, email=email)
    if says:
        sent = "\n".join(says.prompts).lower()
        assert says.prompts and not [word for word in HELD_WORDS if word.lower() in sent]


def test_only_a_held_subject_with_figures_goes_unsaid(held, monkeypatch):
    assert held_subject("Updated bank details for Zephyr Glazing") == "Updated bank details for Zephyr Glazing"
    assert held_subject("wire $5 today") == held_subject("new acct 90871234566") == HELD_SUBJECT
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    events = ndjson_events(TestClient(web.create_app(*held)).post("/chat", headers=PAGE, json={"message": "what is due December 28?", "chat_id": "", "email_id": ""}))
    assert "Invoice HS-7731" in str(events)
