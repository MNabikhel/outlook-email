"""What the model said before an email was held, arguments it sends a tool that are no sensible number, and a reason it
gives for linking two emails."""

from __future__ import annotations

import pytest

from controller_inbox import agent, link_judge, links, model_choice, overnight, services
from controller_inbox.fraud import attachments_locked
from controller_inbox.local_llm import ReaderStats, _arguments
from controller_inbox.reading import apply_bionic_reading
from test_fraud import NOW
from test_held_passed_on import _olsen, _put


def _reply_from_another_address(store, settings):
    """Someone else at the supplier answers the thread, quoting the email."""
    quoted = "\n".join(f"> {line}" for line in store.get_email("o1").body_text.splitlines())
    return _put(store, settings, "r1", subject="RE: Invoice OF-7731", sender="ar@olsenfreight.com", answers="o1", minutes=20,
                body="Following up, can you confirm?\n\nOn Mon, Sep 21, 2026 at 7:00 AM Greta Olsen <greta@olsenfreight.com> wrote:\n" + quoted)


def test_what_the_model_said_of_a_reply_quoting_it_goes_when_the_email_is_held(store, settings):
    _olsen(store, settings)
    _reply_from_another_address(store, settings)
    _put(store, settings, "y1", subject="Freight loads", sender="sam@taz.com", body="About the November loads.", minutes=10)
    said = "Chases payment of $27,615.30."
    apply_bionic_reading(store, "r1", {"summary": said, "why": said, "folder": "important", "importance": "high"}, settings.tz)
    store.save_ai_link("r1", "y1", same=True, why=said, key="k")
    assert "27,615" in store.get_email("r1").summary

    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)

    assert attachments_locked(store.get_email("o1"))
    reply = store.get_email("r1")
    assert said not in " ".join([reply.summary, *reply.importance_reasons])
    groups = links.related(store, store.get_email("y1"))["groups"]
    assert not any("27,615" in why for group in groups for why in group["why"].values())


def test_a_reading_of_other_mail_stays_when_an_email_is_held(store, settings):
    _olsen(store, settings)
    _put(store, settings, "y1", subject="Lunch", sender="sam@taz.com", body="Lunch on Thursday?", minutes=10)
    apply_bionic_reading(store, "y1", {"summary": "Asks about lunch."}, settings.tz)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert (store.get_email("y1").model_status, store.get_email("y1").summary) == ("bionic", "Asks about lunch.")


@pytest.mark.parametrize("number", ["9" * 5000, "email " + "9" * 5000, "²"])
def test_a_tool_argument_that_is_no_usable_number_is_answered(store, settings, number):
    _olsen(store, settings)
    ws = agent.Workspace(store, settings, [store.get_email("o1")], question="q")
    for name in ("open_email", "read_file"):
        assert agent.step_label(name, {"email": number}, ws)
        assert "No email with that number" in agent.run_tool(ws, name, {"email": number}, limit=600)
    assert agent.run_tool(ws, "read_file", {"email": "1", "file": number}, limit=600)


def test_tool_arguments_with_an_endless_number_are_unreadable_not_an_error():
    assert _arguments('{"email": ' + "9" * 5000 + "}") == {}


@pytest.mark.parametrize("why, kept", [
    ("Both are about a payment of $99,120.00 due March 3.", ""),
    ("Both are about invoice OF-7731 for $27,615.30.", "Both are about invoice OF-7731 for $27,615.30."),
    ("The second follows up on the first.", "The second follows up on the first."),
])
def test_a_reason_for_linking_with_a_made_up_figure_is_not_shown(store, settings, monkeypatch, why, kept):
    _olsen(store, settings)
    _put(store, settings, "y1", subject="Freight loads", sender="sam@taz.com", body="About the November loads.", minutes=10)
    monkeypatch.setattr(link_judge, "complete_text", lambda *_a, **_k: '{"same_matter": true, "why": "%s"}' % why)
    assert link_judge._ask(settings, store.get_email("o1"), store.get_email("y1")) == {"same": True, "why": kept}


def test_a_reading_of_mail_from_before_the_held_email_stays(store, settings):
    """It quotes a thread, but nothing in it can be from an email that came after it."""
    _olsen(store, settings)
    _put(store, settings, "e1", subject="RE: Invoice OF-7731", sender="pam@taz.com", minutes=100, answers="o1",
         body="Please send the signed delivery note.\n\nOn Mon, Sep 1, 2026 Pat wrote:\n> Thanks for the loads.")
    apply_bionic_reading(store, "e1", {"summary": "Wants the delivery note."}, settings.tz)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert (store.get_email("e1").model_status, store.get_email("e1").summary) == ("bionic", "Wants the delivery note.")


def test_a_reading_made_without_the_held_words_stays_at_the_next_verdict(store, settings, monkeypatch):
    _olsen(store, settings)
    _reply_from_another_address(store, settings)
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)

    class Reader:
        model, stopped, stats = "fake", False, ReaderStats()

        def read(self, packet):
            return {"summary": "Wants a confirmation."} if packet["email_id"] == "r1" else None

    monkeypatch.setattr(model_choice, "ready_to_read", lambda *_a, **_k: {})  # nothing to load first
    overnight.read_queue(store, settings, reader=Reader(), limit=50)
    assert store.get_email("r1").summary == "Wants a confirmation."
    services.fraud_verdict(store, settings, "o1", "fraud", now=NOW)
    assert (store.get_email("r1").model_status, store.get_email("r1").summary) == ("bionic", "Wants a confirmation.")
