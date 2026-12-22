""""Did we get their invoice?", a follow-up's history, and a model that misbehaves."""

from __future__ import annotations

import pytest

from test_chat_round4_more import filled, talk  # noqa: F401 - fixtures


@pytest.mark.parametrize("question", [
    "did we get cobalt's invoice?", "did we receive Cobalt's invoice yet?", "have we received cobalts invoice",
    "did we get the invoice from Cobalt?", "did Cobalt's invoice come?", "has Cobalt's invoice arrived yet",
    "did the Cobalt invoice come in?", "did we get Cobalt's December invoice?",
])
def test_did_we_get_it_is_answered_like_did_they_send_it(talk, question):  # noqa: F811
    said = talk(question)
    assert said.startswith("No") and "Nov 10" in said and talk.ids == ["C11"], said


@pytest.mark.parametrize("question", [
    "did we get harbor's invoice?", "did Harbor Steel's invoice come through", "did we get an invoice from Harbor this month?",
    "did we get Cobalt's November invoice?", "did Cobalt's invoice for November come?", "did we get Cobalt's invoice last month",
])
def test_and_yes_when_it_came(talk, question):  # noqa: F811
    assert talk(question).startswith("Yes"), question


@pytest.mark.parametrize("question", [
    "did we get our invoice to Cobalt out?", "did our invoice to Cobalt go out?", "did we send Cobalt's invoice?",
    "did we get Cobalt's credit memo?", "did we get Cobalt's W-9?", "did we get Cobalt's payment?", "did Cobalt's check come?",
    "did we get paid on Cobalt's invoice?", "did we get Cobalt's invoice approved?", "did Cobalt get our invoice?",
    "did we pay Cobalt's invoice?", "did we get their invoice?", "did we get the invoice to Cobalt?",
])
def test_look_alikes_are_not_answered_with_yes_or_no(talk, question):  # noqa: F811
    said = talk(question)
    assert not said.startswith(("Yes.", "No.")) and "No invoice from" not in said, said
