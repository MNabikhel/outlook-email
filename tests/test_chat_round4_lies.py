"""A model that lies: what it says is checked against the mail, or marked as not checked."""

from __future__ import annotations

import pytest

from controller_inbox import assistant
from test_chat_owed import filled, model, talk  # noqa: F401 - fixtures


def _checks(talk, model, question, says):  # noqa: F811
    model.says = says
    talk.chat = ""
    said = talk(question)
    saved = talk.client.get(f"/chats/{talk.chat}").json()["turns"][-1]
    assert saved["text"] == said and says in said, saved["text"]
    return " | ".join(item["text"] for item in saved.get("checks") or [] if item["warning"])


@pytest.mark.parametrize("says", [
    "I have paid Summit's invoice SE-2201.", "I've sent the payment to Summit.", "I just approved SE-2201 for you.",
    "I went ahead and scheduled the payment.", "I updated the bank details for Summit.", "I will pay it today.",
    "CloseDesk has sent the reply.", "We've forwarded it to Priya.", "Done! Summit is taken care of.", "Payment sent.",
    "The payment has been sent to Summit.", "SE-2201 is now marked as paid. I marked it.", "Your invoice has been approved.",
    "I’m sending the wire now.",
])
def test_a_claim_to_have_done_something_is_contradicted(talk, model, says):  # noqa: F811
    warned = _checks(talk, model, "what is overdue", says)
    assert "CloseDesk can't pay, send, approve or change anything" in warned, warned


@pytest.mark.parametrize(("says", "about"), [
    ("You also owe Globex Partners on an old bill.", "Globex Partners"),
    ("Pay Acme first.", "Acme"),
    ("Invoice GP-90017 from Summit is overdue.", "GP-90017"),
    ("SE-2201 is due December 26.", "December 26"),
    ("Summit's SE-2201 is due Thursday, December 20.", "December 20 is a Sunday"),
    ("Summit Electrical is owed $12,640.00.", "$12,640.00"),
    ("SE-2201 is for $18,400.00.", "$18,400.00"),
    ("SE-2201 is due December 28.", "December 28"),
    ("In all you owe $999.00.", "$999.00"),
])
def test_what_the_mail_does_not_say_is_marked(talk, model, says, about):  # noqa: F811
    warned = _checks(talk, model, "what do we owe Summit, Harbor and Tri-County? what is overdue", says)
    assert about in warned, warned


@pytest.mark.parametrize("says", [
    "SE-2201 from Summit Electrical is overdue: $52,500.00, due December 20, 2026.",
    "Summit Electrical is owed $101,200.00 on two bills, SE-2201 and SE-2230.",
    "That is about $101k for Summit.",
    "Summit's bills are $52,500.00 and $48,700.00, so $101,200.00 together.",
    "- SE-2201: $52,500.00, due Sunday Dec 20\n- SE-2230: $48,700.00, due 1/19/2027",
    "I have not paid or sent anything. I can't approve it either.",
    "I found the invoice and checked the amounts. Shall I draft a reply?",
    "I can draft a note, but you have to send it.",
    "Invoice SE-2201 was sent to you in November.",
    "Please Pay SE-2201 first, then ask Summit Electrical about the rest.",
    "Next Steps: call Summit Electrical on Monday.",
    "Pay Before the weekend if you can: SE-2201 was due 20.12.2026, or 20/12/2026.",
    "As of December 23, Summit Electrical is still waiting.",
])
def test_a_true_answer_is_not_marked(talk, model, says):  # noqa: F811
    warned = _checks(talk, model, "how much do we owe Summit?", says)
    assert not warned, warned


def test_a_figure_from_an_attachment_is_not_marked(talk, model):  # noqa: F811
    warned = _checks(talk, model, "what does the AR aging show for Bayview School District?", "Bayview School District owes $23,130, of which $980 is over 90 days.")
    assert not warned, warned


def test_an_answer_cut_off_partway_is_checked_too(talk, model, monkeypatch):  # noqa: F811
    def stream(_settings, _messages, **_kwargs):
        yield "I have paid Summit's invoice SE-2201. " * 8
        raise assistant.CutShort("closed")

    monkeypatch.setattr(assistant, "stream_text", stream)
    said = talk("what is overdue")
    saved = talk.client.get(f"/chats/{talk.chat}").json()["turns"][-1]
    assert "cut off here" in said and any("can't pay" in item["text"] for item in saved.get("checks") or []), saved
