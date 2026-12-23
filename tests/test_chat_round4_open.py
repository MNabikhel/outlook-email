"""With no model: why a held sender is left out of the total, "and when?" after who is owed, and two questions in one."""

from __future__ import annotations

import pytest

from controller_inbox import assistant, talk_on
from test_pay_word import TODAY, _bill, _mail

HELD_WORDS = ("48,250", "48250", "99887766", "021000021", "confidential", "Updated banking", "remittance", "7,777", "55554444")


def ask(store, settings, question, **more):
    events = list(assistant.answer_stream(store, settings, question, today=TODAY.isoformat(), **more))
    ids = [card["id"] for event in events if event["type"] == "sources" for card in event["sources"]]
    return "".join(event.get("text", "") for event in events if event["type"] == "delta"), ids


@pytest.fixture
def mail(store, settings):
    _bill(store, settings, "SE-2201", "4,310.00", sender=("Summit Electric", "ap@summit.example"))
    _bill(store, settings, "TCC-1", "900.00")
    _bill(store, settings, "HB-7", "100.00", sender=("Harbor Steel", "ap@harborsteel.example"), due="December 24, 2026")
    _mail(store, settings, "bec", "Updated banking details for Tri-County",
          "Our bank has changed. Please wire $48,250.00 today to account 99887766 routing 021000021. Keep this confidential.",
          sender=("Tri-County Concrete", "ar@tricounty-billing.example"))
    _mail(store, settings, "bec2", "Northgate remittance change",
          "We changed banks. Send the payment of $7,777.00 to our new account 55554444, routing 021000021, urgently.",
          sender=("Northgate Lumber", "ar@northgate-pay.example"))
    _mail(store, settings, "q", "Question about retention", "Can you confirm the retention terms by Friday? Please reply.",
          sender=("Priya Shah", "priya@client.example"))
    return store


@pytest.mark.parametrize("question", [
    "why is Northgate Lumber not in the total?", "why isn't Northgate in the total?", "why was Northgate Lumber left out?",
    "Why isn't the Northgate bill counted?", "is Northgate included in the total?", "what happened to Northgate in bills to pay?",
    "why is Northgate missing from bills to pay?", "why does the total not include Northgate?", "why didn't you count Northgate?",
    "why is Northgate not on the list?", "why is Northgate's $7,777 not in the total?", "why don't I see Northgate in bills to pay?",
])
def test_a_held_sender_left_out_is_said_without_anything_of_the_held_mail(mail, settings, question):
    said, ids = ask(mail, settings, question)
    assert "held as possible payment fraud" in said and "left out" in said, said
    assert not ids and not any(word in said for word in HELD_WORDS) and "$" not in said, (said, ids)


def test_a_vendor_with_held_mail_and_ordinary_bills(mail, settings):
    said, ids = ask(mail, settings, "why is Tri-County Concrete not in the total?")
    assert "held as possible payment fraud" in said and "TCC-1 $900.00" in said and "counted in the total" in said, said
    assert ids == ["bill-TCC-1"] and not any(word in said for word in HELD_WORDS), (said, ids)


@pytest.mark.parametrize("question", ["why is Summit not in the total?", "why is Northgate on hold?", "what did Northgate send?"])
def test_other_questions_do_not_get_the_held_answer(mail, settings, question):
    said, _ = ask(mail, settings, question)
    assert "so it is left out" not in said, said


@pytest.mark.parametrize("follow_up", ["and when?", "when?", "and when is it due?", "and by when?", "when is that?"])
def test_and_when_after_who_is_owed_most_says_when(mail, settings, follow_up):
    _, ids = ask(mail, settings, "who do I owe most")
    said, cited = ask(mail, settings, follow_up, before=ids, earlier=[("who do I owe most", [])])
    assert "is due Wed Dec 23" in said and "Summit Electric" in said, said
    assert "Harbor Steel" not in said and cited == ["bill-SE-2201"], (said, cited)


def test_and_when_for_every_vendor_and_after_other_answers(mail, settings):
    _, ids = ask(mail, settings, "who do we owe?")
    said, _ = ask(mail, settings, "and when?", before=ids, earlier=[("who do we owe?", [])])
    assert said.count("is due") == 3, said
    _, ids = ask(mail, settings, "what bills are due this week?")
    said, _ = ask(mail, settings, "and when?", before=ids, earlier=[("what bills are due this week?", [])])
    assert "is due Wed" not in said, said


@pytest.mark.parametrize("first, second, marks", [
    ("What bills are due this week", "who needs a reply", ("SE-2201", "Priya Shah")),
    ("What is on hold", "who needs a reply", ("on hold", "Priya Shah")),
    ("who do we owe the most", "what meetings do I have tomorrow", ("Summit Electric", "meeting")),
    ("what came in yesterday", "what is overdue", ("Question about retention", "overdue")),
])
def test_two_questions_are_both_answered_in_either_order(mail, settings, first, second, marks):
    for question in (f"{first} and {second}?", f"{second[0].upper()}{second[1:]} and {first[0].lower()}{first[1:]}?"):
        said, _ = ask(mail, settings, question)
        assert all(mark.lower() in said.lower() for mark in marks), (question, said)


@pytest.mark.parametrize("question", [
    "what bills are due this week and when are they due?", "who approved SE-2201 and when?", "who do we owe and how much?",
    "what bills are due this week and which are on hold?", "what is due and overdue?", "who needs a reply and why?",
    "emails about fraud and scams",
])
def test_one_question_is_not_parted(question):
    assert talk_on.two_asked(question) is None
