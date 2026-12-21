"""A deadline named any of the ways people name one ("by Friday", "Monday", "next month", "in the next 7 days", "by
September 30", "tomorrow or Thursday"): the chat lists what falls due then. The sample's today is Tuesday September 22,
2026."""

from __future__ import annotations

from datetime import date

import pytest

from controller_inbox import asked, assistant, services

TODAY = "2026-09-22"
DAY = date(2026, 9, 22)

HEADCOUNT, OFFER, PBC, CLOSE = "demo-question", "demo-approval", "demo-pbc", "demo-close"
STATEMENT, HARBOR, NORTHWIND, IRS = "demo-chase-stmt", "demo-missing-att", "demo-inv-10482", "demo-tax"


def _events(store, settings, question, email_id=None):
    focus = services.digest_now(store, settings, DAY)["focus"]
    return list(assistant.answer_stream(store, settings, question, email_id=email_id, focus=focus, today=TODAY))


def _said(events):
    return "".join(e.get("text", "") for e in events if e["type"] == "delta")


def _listed(events):
    """The emails the answer cites, in its order."""
    import re

    cards = {card["n"]: card["id"] for card in next(e for e in events if e["type"] == "sources")["sources"]}
    return [cards[int(n)] for n in re.findall(r"\[(\d+)\]", _said(events))]


@pytest.mark.parametrize("question", [
    "what's due by Friday?", "By Friday, what is due?", "what do I have due by Fri?", "What is due on or before Friday?",
    "what needs to be paid or is due before Saturday?", "What's due by the end of the day Friday?", "anything due no later than Sept 25?",
])
def test_by_friday_is_everything_from_today_through_friday(loaded, settings, question):
    events = _events(loaded, settings, question)
    listed = _listed(events)
    assert {HEADCOUNT, OFFER, PBC} <= set(listed), (question, _said(events))
    assert "demo-payroll" in listed, "what is due today is due by Friday"
    assert not {CLOSE, STATEMENT, NORTHWIND, IRS, "demo-newsletter", "demo-fyi"} & set(listed), (question, _said(events))
    assert "Parking garage" not in _said(events)


@pytest.mark.parametrize("question, due, not_due", [
    ("anything due Monday?", {CLOSE}, {STATEMENT, OFFER, "demo-payroll"}),
    ("what is due next month?", {HARBOR, NORTHWIND, IRS}, {CLOSE, STATEMENT, PBC}),
    ("what is due in October?", {HARBOR, NORTHWIND, IRS}, {CLOSE, STATEMENT, PBC}),
    ("what is due in the next 7 days?", {OFFER, HEADCOUNT, PBC, CLOSE, "demo-payroll"}, {STATEMENT, NORTHWIND, "demo-notification"}),
    ("what's due within ten days?", {OFFER, PBC, CLOSE, STATEMENT, HARBOR}, {NORTHWIND, IRS}),
    ("what is due by September 30?", {OFFER, PBC, CLOSE, STATEMENT}, {NORTHWIND, IRS}),
    ("what is due by the end of the month?", {OFFER, PBC, CLOSE, STATEMENT}, {NORTHWIND, IRS}),
    ("is anything due tomorrow or Thursday?", {OFFER, HEADCOUNT}, {PBC, CLOSE, "demo-payroll"}),
    ("What falls due between Thursday and Monday?", {OFFER, HEADCOUNT, PBC, CLOSE}, {STATEMENT, "demo-payroll"}),
    ("what's due Sep 24-28?", {OFFER, HEADCOUNT, PBC, CLOSE}, {STATEMENT, "demo-payroll"}),
    ("anything due after October 1?", {NORTHWIND, IRS}, {STATEMENT, CLOSE, OFFER}),
    ("what deadlines do I have this week?", {OFFER, HEADCOUNT, PBC}, {CLOSE, STATEMENT}),
])
def test_a_deadline_lists_what_falls_due_then(loaded, settings, question, due, not_due):
    events = _events(loaded, settings, question)
    listed = set(_listed(events))
    assert due <= listed, (question, _said(events))
    assert not not_due & listed, (question, _said(events))


def test_an_answer_says_the_days_it_covers(loaded, settings):
    assert "due by Friday September 25" in _said(_events(loaded, settings, "what's due by Friday?"))
    assert "due in the next 7 days, through Tuesday September 29" in _said(_events(loaded, settings, "what is due in the next 7 days?"))
    assert "due next month" in _said(_events(loaded, settings, "what is due next month?"))
    assert "Nothing is due on Saturday September 26" in _said(_events(loaded, settings, "what's due Saturday?"))


def test_what_is_overdue_already_is_said_beside_what_is_due_by_a_day(loaded, settings):
    with loaded.connect() as conn:
        conn.execute("UPDATE action_items SET due_date = '2026-09-18' WHERE email_id = 'demo-question'")
    said = _said(_events(loaded, settings, "what's due by Friday?"))
    assert "1 more is already overdue" in said, said
    assert "overdue" not in _said(_events(loaded, settings, "what's due Friday?")), "asked about that day alone"


def test_words_beside_a_deadline_still_pick_the_mail(loaded, settings):
    maya = _listed(_events(loaded, settings, "anything due by Friday from Maya?"))
    assert maya == [HEADCOUNT], maya
    approvals = _listed(_events(loaded, settings, "which approvals are due by Friday?"))
    assert approvals == [OFFER], approvals
    none = _said(_events(loaded, settings, "is anything due to the IRS by Friday?"))
    assert "None of the emails that match is due by Friday September 25" in none, none


@pytest.mark.parametrize("question", ["when is the Northwind invoice due?", "What is the due date on the Northwind invoice?"])
def test_asking_when_something_is_due_names_no_period(loaded, settings, question):
    assert asked.due(question, DAY) is None
    assert NORTHWIND in _listed(_events(loaded, settings, question))


def test_with_an_email_open_a_deadline_still_asks_about_the_whole_inbox(loaded, settings):
    listed = set(_listed(_events(loaded, settings, "what's due by Friday?", email_id="demo-newsletter")))
    assert {OFFER, HEADCOUNT, PBC} <= listed, listed


@pytest.mark.parametrize("question, first, last, said", [
    ("what's due by Friday?", DAY, date(2026, 9, 25), "due by Friday September 25"),
    ("due today", DAY, DAY, "due today"),
    ("due tomorrow", date(2026, 9, 23), date(2026, 9, 23), "due tomorrow"),
    ("due this week", DAY, date(2026, 9, 27), "due this week"),
    ("due next week", date(2026, 9, 28), date(2026, 10, 4), "due next week"),
    ("due this month", DAY, date(2026, 9, 30), "due this month"),
    ("due next month", date(2026, 10, 1), date(2026, 10, 31), "due next month"),
    ("due in November", date(2026, 11, 1), date(2026, 11, 30), "due in November"),
    ("due by the end of next month", DAY, date(2026, 10, 31), "due by Saturday October 31"),
    ("due by EOM", DAY, date(2026, 9, 30), "due by Wednesday September 30"),
    ("due in two weeks", DAY, date(2026, 10, 6), "due in the next 2 weeks, through Tuesday October 6"),
    ("due in the next 5 business days", DAY, date(2026, 9, 29), "due in the next 5 business days, through Tuesday September 29"),
    ("due before October 1", DAY, date(2026, 9, 30), "due before Thursday October 1"),
    ("due by December 31, 2026", DAY, date(2026, 12, 31), "due by Thursday December 31"),
    ("due by 10/15", DAY, date(2026, 10, 15), "due by Thursday October 15"),
    ("due by the 15th", DAY, date(2026, 10, 15), "due by Thursday October 15"),
    ("due by September 10", date.min, date(2026, 9, 10), "due by Thursday September 10"),
    ("due this quarter", DAY, date(2026, 9, 30), "due this quarter"),
    ("due by the end of the year", DAY, date(2026, 12, 31), "due by Thursday December 31"),
    ("due after Friday", date(2026, 9, 26), date.max, "due after Friday September 25"),
    ("what was due Friday?", date(2026, 9, 18), date(2026, 9, 18), "due on Friday September 18"),
    ("what is overdue?", date.min, date(2026, 9, 21), "overdue"),
    ("anything past due?", date.min, date(2026, 9, 21), "overdue"),
])
def test_the_days_a_deadline_names(question, first, last, said):
    found = asked.due(question, DAY)
    assert found is not None, question
    assert (found.spans, found.said) == (((first, last),), said)


def test_two_days_named_are_those_days_and_not_the_days_between():
    found = asked.due("is anything due Wednesday or Friday?", DAY)
    assert [found.holds(date(2026, 9, day)) for day in (22, 23, 24, 25, 26)] == [False, True, False, True, False]
    assert found.said == "due on Wednesday September 23 or on Friday September 25"
    both = asked.due("what is overdue or due today?", DAY)
    assert both.holds(DAY) and both.holds(date(2026, 9, 1)) and not both.holds(date(2026, 9, 23)) and both.said == "overdue or due today"


@pytest.mark.parametrize("question", [
    "what is the late fee on the Harbor invoice?", "What did Maya send by Friday?", "who emailed me on Friday?", "what's due?",
    "what is due on the invoice Maya sent on Friday?", "when is the invoice from October 3 due?", "is there more than one late notice?", "",
])
def test_no_deadline_is_read_where_none_is_asked(question):
    assert asked.due(question, DAY) is None, question


def test_the_model_is_given_the_mail_due_by_friday_and_the_list(loaded, settings, monkeypatch):
    seen = {}

    class Told(Exception):
        pass

    def workspace(_store, _settings, emails, **kwargs):
        seen.update(kwargs, emails=[email.id for email in emails])
        raise Told

    monkeypatch.setattr(assistant, "llm_active", lambda settings: True)
    monkeypatch.setattr(assistant.agent, "Workspace", workspace)
    with pytest.raises(Told):
        _events(loaded, settings, "what's due by Friday?")
    assert {OFFER, HEADCOUNT, PBC} <= set(seen["emails"])
    assert "due by Friday September 25" in seen["past"] and "Thu Sep 24" in seen["past"] and "Fri Sep 25" in seen["past"], seen["past"]
    assert "48,500" not in seen["past"] and "wiring" not in seen["past"].split("Apex Vendor")[-1], "nothing the held email says"
