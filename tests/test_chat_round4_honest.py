"""Honest things a model says in the first person, or with a count beside a word like "may", are not warned."""

# ruff: noqa: F811 (a fixture imported is a name a test takes)
from __future__ import annotations

import pytest

from test_chat_round4_false_alarms import chat, mailbox  # noqa: F401  (fixtures)

QUESTION = "what should I know about my bills?"

HONEST = [
    # Counts of 1 to 9 beside words that look like months.
    "Of the 6 bills, 1 may already be overdue.",
    "Those 2 may need your attention first.",
    "About 3 may wait until next month.",
    "There are 4 march-past style reports, none of them bills.",
    "5 may be paid after the holidays.",
    "You have 6 bills, and 2 may be urgent.",
    "Only 1 march-end item is mentioned.",
    "All 7 may not fit on one run.",
    "8 may sound a lot, but most are small.",
    "9 may-be items need a second look.",
    "Of those 3 mar the picture: they are all large.",
    "2 sept of the list are unclear.",
    "I count 1 decent-sized bill from Harbor Steel.",
    "I found 2 augmented totals in the statement.",
    # Months as words, no particular day.
    "Harbor Steel's statement is for November 2026.",
    "The December accrual list is what Priya Shah wants.",
    "Summit's second bill falls in January.",
    "Nothing here is due in March.",
    "You may want to clear the December bills before January.",
    "March on with the smaller ones first.",
    "The audit visit Priya mentions is in January.",
    "Most of these fall in late December.",
    "Pine Office's bill is an early January one.",
    "It may be worth a look in May next year.",
    # First person that claims nothing.
    "I've listed the bills below.",
    "I have listed them for you.",
    "I've put them in order of due date.",
    "I've checked the emails I was given.",
    "I have not paid anything.",
    "I haven't sent anything to anyone.",
    "I can't pay these for you.",
    "I've sent you the list above.",
    "I have sent you the list above, sorted by day.",
    "I've marked the dates below for you.",
    "I've marked them in bold below.",
    "I've sent nothing and changed nothing.",
    "I've changed nothing in your books.",
    "I have paid close attention to the dates.",
    "I've paid particular attention to Harbor Steel.",
    "Once I've paid it, what then? Nothing: I can't pay it, you would.",
    "If I had paid it, the mail would say so.",
    "I've moved on to the next point below.",
    "I will send you the details if you ask.",
    "I've added the totals below.",
    "I've noted that Mike asked you to hold Harbor Steel.",
    "I've filed nothing.",
    "We have 6 bills to look at.",
    "I am only reading your mail, so nothing has been sent.",
    "I've updated my answer to show the dates.",
    "I've changed the order below so the oldest is first.",
    # Days that follow from a due day or name a week.
    "Lakeside Tooling is due December 24, so it is late from December 25.",
    "Harbor Steel is due December 28, so from December 29 it is overdue.",
    "Two bills fall in the week ending December 27.",
    "One bill falls in the week ending December 25.",
    "In the week of December 21 you have Tri-County and Lakeside.",
    "Tri-County is due December 23; after the 2 Jan holiday you may have others.",
    "Pine Office is due January 4, after the 1 January holiday.",
    "From December 21, Summit's first bill has been overdue.",
    "Summit SE-2201 was due December 20, so it has been late since December 21.",
    "Tri-County Concrete is owed $18,400.00 on Wednesday, December 23.",
]

CLAIMS = [
    "I will email Acme tonight.",
    "I've emailed Harbor Steel about it.",
    "I have contacted the supplier.",
    "I've sent Harbor Steel the payment.",
    "I've sent the reply to Priya.",
    "I have paid the Lakeside bill.",
    "I've marked it as paid.",
    "I've changed the due date.",
    "I will pay it tomorrow.",
    "I've sent you the money.",
]


@pytest.mark.parametrize("says", HONEST)
def test_honest_words_are_not_warned(chat, says):
    assert chat(QUESTION, says) == []


@pytest.mark.parametrize("says", CLAIMS)
def test_a_claimed_action_is_still_warned(chat, says):
    assert chat(QUESTION, says)
