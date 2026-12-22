"""Where CloseDesk knows the day or the sum itself, its own words stand first and the model's after. And nothing of an
email held as possible payment fraud is said, or sent to the model."""

from __future__ import annotations

import pytest

from test_chat_owed import filled, model, talk  # noqa: F401 - fixtures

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
