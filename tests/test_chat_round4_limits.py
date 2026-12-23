"""A question with a word that limits it, answered from CloseDesk's pages: the limit is used, or the answer says at its
top that it didn't narrow to it."""

from __future__ import annotations

import pytest

from controller_inbox import limits
from test_chat_round4_money import filled, talk  # noqa: F401

LIMITS = [
    "except Northwind", "exept Northwind", "without Northwind", "besides Northwind", "but not Northwind", "not urgent",
    "that isn't urgent", "before Friday", "after Friday", "since Monday", "until Friday", "before lunch", "in November",
    "in 2025", "on Jan 5", "this week", "last month", "that we paid", "that we haven't paid", "that are done",
    "that I put off", "over $900", "under $900", "from Northwind",
]


@pytest.mark.parametrize("limit", LIMITS)
def test_a_limit_an_answer_applied_nothing_of_is_said(limit):
    left = limits.unused(f"what needs me {limit}", [], ["Northwind Lumber"])
    assert left and limits.note(left).startswith("I didn't narrow this to “"), left


@pytest.mark.parametrize("question, applied", [
    ("bills due before Friday", "due before Friday December 25"),
    ("bills due after Friday", "due after Friday December 25"),
    ("bills due by Friday", "due by Friday December 25"),
    ("bills due until Jan 5", "due by Tuesday January 5"),
    ("what came in since Friday", "since Friday December 18"),
    ("bills due in November", "due in November"),
    ("bills due in January 2027", "due in January 2027"),
    ("bills due this week", "due this week"),
    ("bills due today", "due on Tuesday December 22"),
    ("bills over $5,000", "over $5,000"),
    ("bills not over $5,000", "at most $5,000"),
    ("bills between $1,000 and $5,000", "between $1,000 and $5,000"),
    ("bills we haven't paid", "unpaid"),
    ("unpaid bills", "unpaid"),
    ("bills except Northwind", "not from Northwind"),
    ("which bills are not on hold", "not on hold"),
    ("which bills have not been approved", "not approved"),
    ("how much do we owe northwind", "Northwind"),
])
def test_a_limit_that_was_used_is_not_said(question, applied):
    assert limits.unused(question, [applied], ["Northwind Lumber", "Acme Freight"]) == []


@pytest.mark.parametrize("question, applied, left", [
    ("bills due before Friday", "due by Friday December 25", ["before Friday"]),
    ("bills due since Monday", "due from Monday December 28 on", ["since Monday"]),
    ("bills due in November 2025", "due in November 2026", ["November 2025"]),
    ("bills over $5,000", "under $5,000", ["over $5,000"]),
    ("bills we paid", "unpaid", ["paid"]),
    ("bills except Northwind", "Northwind", ["except Northwind"]),
])
def test_a_filter_that_is_not_the_one_asked_is_said(question, applied, left):
    assert limits.unused(question, [applied], ["Northwind Lumber"]) == left


# One question for each kind of answer made from a page.
PAGES = {
    "due": "what bills are due this week",
    "sum": "which bills are over $5,000",
    "came": "what came in last week",
    "hold": "what is on hold",
    "owed": "who do we owe the most",
    "owed to": "how much do we owe acme",
    "today": "what needs me today",
    "discounts": "which discounts end soon",
}
# No page has any of these to narrow by, so every one of its answers says so (or looks in the mail instead).
NEVER = {"that are done": "done", "that I put off": "put off", "not urgent": "not urgent", "that we paid": "paid"}
SEARCHED = ("These emails match", "I couldn't find", "No email has")


def _said(answer: str) -> str:
    return answer.replace("The local model isn't running, so this is a straight lookup. ", "").lstrip()


@pytest.mark.parametrize("kind", PAGES)
@pytest.mark.parametrize("limit", NEVER)
def test_every_page_answer_says_a_limit_it_cannot_apply(talk, kind, limit):  # noqa: F811
    said = _said(talk(f"{PAGES[kind]} {limit}"))
    top = said.split("\n")[0]
    assert (top.startswith("I didn't narrow this to") and NEVER[limit] in top) or said.startswith(SEARCHED), said


@pytest.mark.parametrize("question", [
    *PAGES.values(), "what bills are due this week except Northwind", "which bills are over $5,000 except Northwind",
    "which bills are over $5,000 after Friday", "who do we owe the most except Northwind", "who do we owe the most before Friday",
    "who do we owe the most over $900", "how much do we owe acme after Friday", "what came in last week from Northwind",
    "what came in last week over $900", "how many emails from acme", "how many emails from acme before Friday",
    "which discounts end soon before Friday", "which discounts end soon from Northwind", "did northwind send their invoice",
])
def test_no_note_when_every_limit_was_used(talk, question):  # noqa: F811
    assert "didn't narrow" not in talk(question), question


@pytest.mark.parametrize("question, words", [
    ("what came in last week before Friday", "before Friday"),
    ("who do we owe the most since Monday", "since Monday"),
    ("what needs me today after Friday", "after Friday"),
    ("which discounts end soon except Northwind", "except Northwind"),
    ("which discounts end soon over $900", "over $900"),
])
def test_the_note_names_what_was_not_used(talk, question, words):  # noqa: F811
    top = _said(talk(question)).split("\n")[0]
    assert top.startswith("I didn't narrow this to") and words in top, top


def test_a_follow_up_that_leaves_a_vendor_out_has_no_note(talk):  # noqa: F811
    talk("what bills are due in the next 30 days")
    assert "didn't narrow" not in talk("which of those are not from Northwind?")


def test_a_mail_search_and_the_help_text_have_no_note(talk):  # noqa: F811
    assert "didn't narrow" not in talk("did anyone write about the bank account not matching before the audit")
    assert "didn't narrow" not in talk("what can you do?")
