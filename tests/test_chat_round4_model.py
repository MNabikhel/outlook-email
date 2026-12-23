"""A model that answers a question about what falls due with the wrong thing: the list CloseDesk has stands above it."""

from __future__ import annotations

import pytest

from test_chat_owed import filled, model, talk  # noqa: F401 - fixtures

OWN = "CloseDesk's"
THEN = "The local model adds:"


@pytest.mark.parametrize("question", ["whats due this week", "what is overdue", "what bills are due this week?"])
@pytest.mark.parametrize("says", [
    "Nothing is due this week, and nothing is overdue.",
    "You don't owe anything. There are no open bills.",
    "You owe Globex Partners $4,200.00 on invoice GP-1.",
    "blorp ??? zzz",
])
def test_a_wrong_answer_about_what_is_due_has_the_list_above_it(talk, model, question, says):  # noqa: F811
    model.says = says
    said = talk(question)
    first, then = said.split(THEN)
    assert first.startswith(OWN) and then.strip() == says, said
    assert ("SE-2201" if "overdue" in question else "20,710" if "bills" in question else "TC-20418") in first, said
    assert "88812345" not in said and not any("88812345" in prompt or "021000021" in prompt for prompt in model.prompts)


@pytest.mark.parametrize("says", [
    "SE-2201 from Summit Electrical is overdue [1].",
    "Summit is overdue: $52,500.00.",
    "Pay Invoice SE-2201 first.",
])
def test_an_answer_that_names_what_is_due_is_still_under_the_list(talk, model, says):  # noqa: F811
    model.says = says
    said = talk("what is overdue")
    assert said.startswith(OWN) and said.endswith(f"{THEN}\n\n{says}"), said


@pytest.mark.parametrize("says", ["You owe $20,710.00 this week.", "It is $20,710 in all."])
def test_the_right_total_is_still_under_the_list(talk, model, says):  # noqa: F811
    model.says = says
    said = talk("how much do we owe this week?")
    assert said.startswith(OWN) and "$20,710.00" in said.split(THEN)[0] and said.endswith(f"{THEN}\n\n{says}"), said


def test_other_questions_are_not_given_a_list(talk, model):  # noqa: F811
    model.says = "Priya asked for the accrual list."
    assert OWN not in talk("what did Priya ask for?")
