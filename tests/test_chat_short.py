"""Questions typed short ("summit balance", "pay run for Friday"), read as the whole question Bills to pay answers; what
CloseDesk can't know, said in one line; and bank details asked of a vendor whose email is held."""

from __future__ import annotations

from dataclasses import replace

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
    assert said.startswith("CloseDesk can't tell what hasn't come") and "**Month-end**" in said and not talk.ids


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
    ("who has the biggest balance with us", "Metro Waste, with $900,000.00 [1].", "**Summit Electrical** · $101,200.00"),
    ("second biggest vendor", "Harbor Steel [1].", "**Pinnacle Roofing** · $27,980.50"),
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


# Found by trying to break the above ---------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["what's their new account number?", "is it real?", "their bank details?", "what is their phone number?"])
@pytest.mark.parametrize("before, opened", [("pinnacle balance", ""), ("", "PR")])
def test_asked_on_from_a_bill_of_theirs_a_held_vendors_account_is_still_not_given(talk, model, question, before, opened):  # noqa: F811
    model.says = "It is 88812345 [1]."
    if before:
        talk(before)
    said = talk(question, opened)
    assert said.startswith("**Don't use bank details or a phone number from Pinnacle Roofing's email.**") and "88812345" not in said


@pytest.mark.parametrize("question", [
    "pinnacle routing #", "is the pinnacle email legit or spam", "what is pinnacles IBAN", "pinnacle's swift code", "Pinnacle ACH", "did pinnacle really change banks",
    "pinnacle roofing changed their bank, is that true?", "I got an email from Pinnacle about bank details, should I use it?", "what does the Pinnacle bank change email say",
])
def test_a_held_vendors_account_however_it_is_asked_for(talk, question):  # noqa: F811
    assert talk(question).startswith("**Don't use bank details or a phone number from Pinnacle Roofing's email.**")


@pytest.mark.parametrize("question", ["when is my call with Pinnacle?", "what was said in the call with Pinnacle", "what was Pinnacle's last bill", "what is the Pinnacle account code?", "how much is Pinnacle Roofing's invoice"])
def test_a_question_that_asks_for_no_account_is_answered_itself(talk, question):  # noqa: F811
    assert "Don't use bank details or a phone number from" not in talk(question)


@pytest.mark.parametrize("before, question", [("lakeside balance", "their bank details?"), ("", "what is Harbor Steel's account number"), ("", "what is lakeside's account number")])
def test_an_account_number_is_never_said_to_be_one_to_use(talk, before, question):  # noqa: F811
    if before:
        talk(before)
    assert "Take bank details from your own records" in talk(question)


@pytest.mark.parametrize("question, says", [
    ("is it safe to pay pinnacle", "Call Pinnacle Roofing on a number you already have before paying"), ("is PR-880 safe to pay", "Call Pinnacle Roofing on a number you already have before paying"),
    ("should i pay harbor", "On hold: Mike Reyes"),
])
def test_a_model_that_says_pay_it_is_told_what_stands_against_it(talk, model, question, says):  # noqa: F811
    model.says = "Yes, pay it now [1]."
    assert says in talk(question)


def test_a_model_that_says_what_stands_against_paying_gets_nothing_added(talk, model):  # noqa: F811
    model.says = "Not yet: it is on hold [1]."
    assert talk("should i pay harbor") == model.says
    model.says = "Yes, pay both [1]."
    assert talk("can I pay summit") == model.says


@pytest.mark.parametrize("question", ["bills over 10k and under 50k", "bills over $10,000 and under $50,000", "which bills are under 50k and over 10k"])
def test_two_limits_are_both_kept(talk, question):  # noqa: F811
    talk(question)
    assert sorted(talk.ids) == ["APP4", "HS", "PR", "TC"]


@pytest.mark.parametrize("question, said", [
    ("2nd biggest bill", "2 largest"), ("3rd biggest vendor", "the 3 largest of 6"), ("the 2nd largest summit bill", "$48,700.00"),
])
def test_the_2nd_biggest_is_no_day_of_the_month(talk, question, said):  # noqa: F811
    answer = talk(question)
    assert said in answer and "January 2" not in answer and "January 3" not in answer


@pytest.mark.parametrize("question, own", [
    ("bills due the week after next", ["PR"]), ("bills for next week and the week after", ["LT", "PR"]), ("which bills are due the week after Christmas", ["LT"]),
])
def test_the_week_after_is_not_this_week(talk, question, own):  # noqa: F811
    talk(question)
    assert sorted(talk.ids) == own


def test_the_week_after_next_weeks(talk):  # noqa: F811
    talk("which bills are due next week?")
    talk("and the week after?")
    assert talk.ids == ["PR"]


@pytest.mark.parametrize("question", ["who hasn't paid us", "who owes us money", "total AR", "AR total"])
def test_what_customers_owe_is_never_the_payables_figure(filled, question):  # noqa: F811
    """An AP aging's figures under a question about who owes us."""
    from controller_inbox.assistant import _sheet_figures
    email = filled[1].get_email("AGING")
    assert _sheet_figures(email, question), "the receivables aging says it"
    payables = replace(email, subject="AP aging as of December 20", attachments=[replace(email.attachments[0], filename="AP aging.xlsx")])
    assert not _sheet_figures(payables, question)


@pytest.mark.parametrize("question", ["who is the biggest?", "who is the biggest customer"])
def test_the_biggest_of_no_one_said_is_not_the_vendors(filled, question):  # noqa: F811
    assert bills_asked.in_full(filled[1], filled[0], question, TODAY) == question


def test_who_sent_no_lien_waiver_shows_the_mail_there_is(talk):  # noqa: F811
    said = talk("who hasn't sent a W-9")
    assert "can't tell what hasn't come" in said and "what bills came in" not in said and "W9" in talk.ids


def test_what_cannot_wait(talk):  # noqa: F811
    talk("which bills can't wait until january")
    assert "PR" not in talk.ids and "GR" in talk.ids


def test_how_much_is_overdue_over_an_amount(talk):  # noqa: F811
    assert "$70,900.00" in talk("how much is overdue over 10000")


@pytest.mark.parametrize("question", ["over 60 days", "who is over 60 days?"])
def test_over_60_days_with_the_receivables_aging_open_is_of_the_aging(talk, question):  # noqa: F811
    said = talk(question, "AGING")
    assert "due in the next 60 days" not in said and "No bill is" not in said and "AR aging Nov 2026.xlsx" in said


@pytest.mark.parametrize("question, lie, figure", [("total receivables", "They are $117,090.00 [1].", "56,930"), ("who is over 90 days", "Orchard Retail, with 6,205 [1].", "980")])
def test_a_model_that_is_wrong_about_what_customers_owe_gets_the_agings_figures(talk, model, question, lie, figure):  # noqa: F811
    model.says = lie
    said = talk(question)
    assert said.startswith(lie) and figure in said and "AR aging Nov 2026.xlsx" in said
    model.says = f"It is {figure} [1]."
    assert "From the table" not in talk(question)


@pytest.mark.parametrize("question, lie, own", [
    ("Summit and Metro Waste by January 31", "Nothing is due [1].", "$48,700.00"), ("which bills are overdue?", "None of them are late.", "TC-20418"), ("bills over 10k", "There are no bills over $10,000.", "PR-880"),
])
def test_a_model_that_says_there_are_none_gets_the_bills_there_are(talk, model, question, lie, own):  # noqa: F811
    model.says = lie
    said = talk(question)
    first, then = said.split("The local model adds:")
    assert first.startswith("CloseDesk's") and own in first and then.strip() == lie, said


def test_a_model_that_says_none_and_is_right_gets_nothing_added(talk, model):  # noqa: F811
    model.says = "No bill is more than 60 days overdue."
    assert talk("bills over 60 days").endswith(f"The local model adds:\n\n{model.says}")
    model.says = "No bill is late but Summit's pay app 3, $52,500.00, Tri-County's and Metro Waste's [1]."
    assert "own list" not in talk("which bills are overdue?")


@pytest.mark.parametrize("question", ["pay app 3 balance to finish", "metro waste amount paid", "summit total completed to date"])
def test_a_line_of_the_pay_app_or_what_was_paid_is_not_what_is_owed(filled, talk, question):  # noqa: F811
    assert bills_asked.in_full(filled[1], filled[0], question, TODAY) == question
    assert "You owe" not in talk(question)


def test_the_smallest_first_is_not_called_the_largest(talk):  # noqa: F811
    talk("how much do we owe")
    said = talk("and the smallest?")
    assert said.index("Metro Waste") < said.index("Summit Electrical") and "smallest first" in said and "largest first" not in said
