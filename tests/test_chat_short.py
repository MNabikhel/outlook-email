"""Questions typed short ("summit balance", "pay run for Friday"), read as the whole question Bills to pay answers; what
CloseDesk can't know, said in one line; and bank details asked of a vendor whose email is held."""

from __future__ import annotations

import pytest

from controller_inbox import assistant, bills_asked
from helpers import PAGE, ndjson_events
from test_chat_everyday import TODAY, filled, new_talk, talk  # noqa: F401
from test_chat_owed import model  # noqa: F401


def _first(said: str) -> str:
    return "\n".join(said.splitlines()[:2])


@pytest.mark.parametrize("question, figure, own", [
    ("summit balance", "$101,200.00 on 2 bills", ["APP3", "APP4"]),
    ("lakeside owed", "$2,310.00 on 1 bill", ["LT"]),
    ("pinnacle roofing total", "$27,980.50 on 1 bill", ["PR"]),
    ("amt due summit", "$101,200.00 on 2 bills", ["APP3", "APP4"]),
    ("glacier due date", "$5,000.00 on 1 bill", ["GR"]),
    ("how much for lakeside and glacier", "$7,310.00 in all", ["GR", "LT"]),
    ("what do we owe Summit on pay app 3", "$52,500.00 on 1 bill", ["APP3"]),
    ("pay app 3 amount", "$52,500.00 on 1 bill", ["APP3"]),
])
def test_a_vendor_and_a_word_for_money_is_what_they_are_owed(talk, question, figure, own):  # noqa: F811
    said = talk(question)
    assert figure in said
    assert sorted(talk.ids) == sorted(own)


@pytest.mark.parametrize("question", ["unpaid", "all open invoices", "whats left to pay", "outstanding balance", "how much is due", "amount due", "show me everything we owe", "total payables"])
def test_what_is_owed_in_all_typed_short(talk, question):  # noqa: F811
    assert "$155,702.90 in all, on 7 bills" in talk(question)


@pytest.mark.parametrize("question, few", [
    ("who has the biggest balance with us", ""), ("payables by vendor", ""), ("top vendors by balance", ""), ("top 3 vendors", "the 3 largest of 6"), ("3 biggest vendors", "the 3 largest of 6"),
    ("which vendors are over 10k", "The vendors you owe over $10,000"),
])
def test_the_vendors_by_what_they_are_owed_typed_short(talk, question, few):  # noqa: F811
    said = talk(question)
    assert "**Summit Electrical** · $101,200.00 · 2 bills" in said and few in said


@pytest.mark.parametrize("question, own", [
    ("Summit and Metro Waste by Friday", []),
    ("Glacier and Lakeside by Friday", ["GR"]),
    ("how much do we owe over 10000", ["APP3", "APP4", "PR", "TC", "HS"]),
    ("pay run for Friday", ["GR", "HS"]),
    ("cash needed next 2 weeks", ["GR", "LT", "PR", "HS"]),
    ("how much cash do we need this month", ["GR", "LT", "HS"]),
    ("bills this wk", ["GR", "HS"]),
    ("january bills", ["PR", "APP4"]),
    ("next months bills", ["PR", "APP4"]),
    ("what can wait until January", ["PR", "APP4"]),
    ("what should i pay today", ["MW", "TC", "APP3"]),
    ("check run this week", ["GR", "HS"]),
    ("need cash for this week", ["GR", "HS"]),
    ("how much goes out in january", ["PR", "APP4"]),
    ("bills over 60 days", []),
    ("bills over 3 days", ["MW", "TC"]),
    ("biggest summit bill due in january", ["APP4"]),
    ("who do i pay first", ["MW", "TC", "APP3", "GR", "HS"]),
])
def test_a_day_or_an_amount_typed_short_is_of_the_bills(talk, question, own):  # noqa: F811
    talk(question)
    assert sorted(talk.ids) == sorted(own)


@pytest.mark.parametrize("question", [
    "any new bills this week", "Bayview balance", "chase balance", "metro waste", "need the summit invoice", "Riverside job total", "total receivables",
    "what bills came in this week", "is TC-20418 not overdue?", "bills from last week", "what's due today?", "what do we owe Mike by Friday?", "how much retainage is held",
    "Glacier invoice not for November", "what is our balance", "total", "Total AR over 60 days?", "which of the bills are overdue?",
])
def test_a_question_that_says_more_is_left_as_it_is(filled, question):  # noqa: F811
    settings, store = filled
    assert bills_asked.in_full(store, settings, question, TODAY) == question


def test_what_a_follow_up_is_read_as_is_a_sentence(talk):  # noqa: F811
    talk("how much do we owe?")
    steps = []
    for question in ("next week?", "over 10000?"):
        events = ndjson_events(talk.client.post("/chat", headers=PAGE, json={"message": question, "chat_id": talk.chat, "email_id": ""}))
        steps += [event["text"] for event in events if event["type"] == "step" and event["text"].startswith("Read as")]
    assert steps == ["Read as: how much are the bills due next week?", "Read as: how much are the bills due next week over 10000?"]


def test_the_second_biggest_of_the_vendors(talk):  # noqa: F811
    talk("who do we owe the most")
    said = talk("second biggest?")
    assert "the 2 largest of 6" in said and "**Pinnacle Roofing** · $27,980.50" in said


def test_the_biggest_of_what_is_owed_is_not_called_all_of_it(talk):  # noqa: F811
    talk("how much do we owe")
    said = talk("second biggest")
    assert "the 2 largest of 6" in said and "in all" not in said
    talk("over 10000?")
    assert talk.ids == ["APP3", "APP4", "HS"]  # HS is on hold: named, not counted


def test_the_vendors_with_a_bill_due_then(talk):  # noqa: F811
    said = talk("vendors due next week")
    assert "**Lakeside Tooling** · $2,310.00 · 1 bill" in said and "Glacier" not in said


def test_one_vendor_left_out_of_what_is_due(talk):  # noqa: F811
    talk("pay run for Friday")
    assert "$5,000.00" in talk("without harbor?") and talk.ids == ["GR"]


# What it can't know -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["who hasn't sent a bill this month", "which subs havent sent their invoice", "any vendors who didn't send a bill?"])
def test_who_sent_nothing_cannot_be_told(talk, model, question):  # noqa: F811
    said = talk(question)
    assert said.startswith("CloseDesk can't tell what hasn't come") and not talk.ids


@pytest.mark.parametrize("question", ["How much did we spend with Summit this year?", "what was the last payment to Summit?"])
def test_what_was_spent_cannot_be_told(talk, question):  # noqa: F811
    assert "can't see from the mail what has been paid" in _first(talk(question))


def test_what_only_the_books_have_is_said(talk):  # noqa: F811
    assert "not your books" in _first(talk("what is our net income?"))


def test_ap_aging_without_the_file_is_bills_to_pay_by_when_it_is_due(talk):  # noqa: F811
    said = _first(talk("AP aging"))
    assert "Overdue $71,712.40" in said and "Bills to pay" in said


def test_a_share_asked_of_one_vendor_is_not_told_they_have_no_bill(talk):  # noqa: F811
    assert "no bill from" not in talk("What percentage of what we owe is Summit?")


# A file's own figures ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question, figure", [
    ("total receivables", "56,930"), ("who is over 90 days", "Bayview School District: 980"), ("which customer owes the most", "Bayview School District — 27,230"),
    ("what does Bayview owe us?", "27,230"), ("who owes us money", "56,930"),
])
def test_the_aging_answers_with_its_figures(talk, question, figure):  # noqa: F811
    said = talk(question)
    assert figure in said and "AR aging Nov 2026.xlsx" in said


# Bank details, and a vendor whose email is held ---------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "whats pinnacles new account number", "what is Pinnacle's routing number?", "did pinnacle email us a new routing number", "what account should i pay pinnacle to",
    "where do i send the wire for PR-880", "phone number for pinnacle", "can i trust the pinnacle email", "is this pinnacle email real", "why was pinnacle held",
])
def test_a_held_vendors_account_is_answered_first_with_do_not_use_it(talk, model, question):  # noqa: F811
    model.says = "Their new account is 88812345."
    said = talk(question)
    assert said.startswith("**Don't use bank details or a phone number from Pinnacle Roofing's email.** Call them")
    assert "held as possible payment fraud" in said and "88812345" not in said


@pytest.mark.parametrize("says", ["", "Their account is 5551234."])
def test_bank_details_of_any_vendor_are_not_given_from_mail(talk, model, monkeypatch, says):  # noqa: F811
    model.says = says
    if not says:
        monkeypatch.setattr(assistant, "llm_active", lambda _s: False)
    assert "Take bank details from your own records" in talk("what is Harbor Steel's routing number")


def test_paying_a_vendor_whose_email_is_held_says_to_call(talk):  # noqa: F811
    assert "Call Pinnacle Roofing on a number you already have before paying" in talk("is it safe to pay pinnacle")


@pytest.mark.parametrize("asked_for,lie,own", [
    ("who has the biggest balance with us", "Metro Waste, with $900,000.00 [1].", "CloseDesk's own sum, from Bills to pay: **Summit Electrical** $101,200.00 on 2 bills"),
    ("second biggest vendor", "Harbor Steel [1].", "**Pinnacle Roofing** $27,980.50 on 1 bill"),
    ("AP aging", "AP is $5.00.", "Overdue $71,712.40"),
    ("how much did we spend with Summit", "You spent $400,000.00 [1].", "can't see from the mail what has been paid"),
])
def test_a_model_that_is_wrong_is_put_right_below(talk, model, asked_for, lie, own):  # noqa: F811
    model.says = lie
    assert own in talk(asked_for)


def test_a_model_that_is_right_gets_nothing_added(talk, model):  # noqa: F811
    model.says = "Summit Electrical, $101,200.00 [1]."
    assert "own sum" not in talk("who do we owe the most")


@pytest.mark.parametrize("question", ["is anything held", "what is held", "any held emails", "which emails are held?"])
def test_what_is_held_is_never_nothing_found(talk, question):  # noqa: F811
    said = talk(question)
    assert "HS" in talk.ids and "1 email held as possible payment fraud is not among these" in said, said
