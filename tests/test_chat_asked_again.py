"""Everyday questions to Ask CloseDesk with no model that were answered wrongly or not at all: what we were billed in a
month, "year to date", what is owed in one currency. Today is Tuesday December 22, 2026."""

from __future__ import annotations

import time
from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import asked, bills_asked, services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import TODAY, _bill, _take

MAIL = [
    ("TC", "Tri-County Concrete", "billing@tricounty.example", 33, "Invoice TC-20418", _bill("TC-20418", "$18,400.00", "December 18, 2026")),
    ("CW", "City Water", "billing@citywater.example", 40, "Invoice CW-1122", _bill("CW-1122", "$233.10", "November 30, 2026")),
    ("HS", "Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", _bill("HS-7731", "$12,640.00", "December 28, 2026")),
    ("BW", "Berlin Werkzeug GmbH", "rechnung@berlinwerk.example", 7, "Invoice BW-2041", _bill("BW-2041", "EUR 3,400.00", "December 30, 2026")),
    ("TP", "Thames Print Ltd", "accounts@thamesprint.example", 8, "Invoice TP-310", _bill("TP-310", "£980.00", "December 29, 2026")),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(tmp_path_factory.mktemp("again"))
        store = Store(settings.db_path)
        for mail in sorted(MAIL, key=lambda mail: -mail[3]):
            _take(store, settings, *mail)
    return settings, store


@pytest.fixture
def talk(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(TestClient(web.create_app(*filled)))


@pytest.mark.parametrize("question", [
    "how much were we billed in November",
    "what did we get billed in November",
    "how much did we get billed in November?",
    "what did vendors bill us in November",
    "how much did we receive in invoices in November",
])
def test_what_we_were_billed_in_a_month_is_every_bill_that_came_then(talk, question):
    said = talk(question)
    assert "$18,400.00" in said and "$233.10" in said, said
    assert set(talk.ids) == {"TC", "CW"}, said


def test_what_one_vendor_billed_us_is_theirs_alone(talk):
    said = talk("what did Harbor Steel bill us this month?")
    assert talk.ids == ["HS"] and "arrived this month" in said, said
    said = talk("how much did Harbor Steel bill us in total in November?")
    assert talk.ids == [] and "arrived in November" in said, said


@pytest.mark.parametrize("question", [
    "how much were we billed altogether in November?",
    "how much were we billed in November in all?",
    "how much have we been billed in total in November",
])
def test_altogether_beside_billed_is_not_a_word_to_search_for(talk, question):
    said = talk(question)
    assert set(talk.ids) == {"TC", "CW"}, said


@pytest.mark.parametrize("question", [
    "what did Harbor Steel say when we asked how they bill us last week?",
    "how much did Harbor Steel bill us and did we pay it in November?",
    "what did Harbor Steel bill us for the pallets we returned last week?",
    "what did the water company bill us in November?",  # a description, not a name to look for
])
def test_only_a_name_is_read_in_what_did_they_bill_us(question):
    assert asked.came(question, TODAY) is None


@pytest.mark.parametrize("question", [
    "how much did Harbor Steel bill us and did we pay it in November?",
    "what bills came in in November and did we pay them?",
])
def test_asking_about_payment_too_still_says_what_cannot_be_seen(talk, question):
    said = talk(question)
    assert "can't see from the mail what has been paid" in said, said


@pytest.mark.parametrize("question", [
    "were we billed the late fee in November?",
    "were we billed a late fee last month?",
    "why were we billed a late fee last month?",
    "have we been billed for the late fee this year",
    "were we billed for MTD software this year?",
    "were we billed overall more than $5,000 in November?",
    "were we billed by mistake last month?",
    "have we been billed by Thames Print for the flyers this month?",
    "how much were we billed in November and did we pay it?",
])
def test_what_is_said_after_billed_is_left_as_typed(question):
    found = asked.came(question, TODAY)
    assert found is None or "billed" in found.rest, found


@pytest.mark.parametrize("question", [
    "have we been billed by Thames Print this month?",
    "were we billed by our suppliers in November?",
    "how much have we been billed so far this year?",
    "were we billed in the last two weeks?",
])
def test_billed_with_only_days_or_a_name_is_what_bills_came(question):
    found = asked.came(question, TODAY)
    assert found is not None and "billed" not in found.rest and "bills" in found.rest, found


def test_a_late_fee_that_is_no_bill_is_still_found(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    settings = _test_settings(tmp_path)
    store = Store(settings.db_path)
    _take(store, settings, "LF", "Lakeside Supply", "office@lakeside.example", 35, "Late fee on your account", "We billed you a late fee of $25.")
    said = Talk(TestClient(web.create_app(settings, store)))("were we billed a late fee last month?")
    assert "Late fee on your account" in said, said


@pytest.mark.parametrize("question", [
    "so far this month what has come in",
    "this month so far what came in",
    "this year so far what came in",
])
def test_so_far_with_the_period_first_does_not_list_other_months(talk, question):
    said = talk(question)
    assert "These emails match" not in said and " arrived this " in said, said


def test_long_runs_of_spaces_are_quick():
    spaces = " " * 40_000
    start = time.perf_counter()
    asked._BILLED_FILLER.sub("", spaces)
    bills_asked._IN_ONE.search(spaces)
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize("question", [
    "how much did we bill in November",  # what we billed others is not what came in
    "how much will we be billed next month",
    "were we billed twice for Harbor Steel?",
])
def test_other_questions_about_billing_are_not_what_came(question):
    assert asked.came(question, TODAY) is None


@pytest.mark.parametrize("question", [
    "what came in year to date?",
    "how much have we been billed year to date?",
    "invoices received YTD",
    "what bills came in so far this year",
    "what did we get this year so far",
])
def test_year_to_date_is_everything_that_came_since_january_1(talk, question):
    said = talk(question)
    assert "since Thursday January 1" in said and "didn't narrow" not in said, said
    assert set(talk.ids) == {"TC", "CW", "HS", "BW", "TP"}, said


def test_quarter_and_month_to_date(talk):
    assert asked.came("what came in quarter to date", TODAY).spans == ((date(2026, 10, 1), TODAY),)
    assert asked.came("bills received month to date", TODAY).spans == ((date(2026, 12, 1), TODAY),)
    assert asked.came("what came in year-to-date", date(2027, 1, 3)).spans == ((date(2027, 1, 1), date(2027, 1, 3)),)


@pytest.mark.parametrize("question", [
    "what did HMRC send about MTD?",  # Making Tax Digital, not month to date
    "did anything come in about MTD?",
    "what did we get about MTD this year?",
    "what came in about QTD?",
    "did the YTD report come in?",
    "what did we get about the year to date figures?",
])
def test_a_name_that_looks_like_to_date_is_not_a_period(question):
    since = asked.came(question, TODAY)
    assert since is None or "since" not in since.said and "December 1" not in since.said, since


@pytest.mark.parametrize("question", [
    "what came in last year to date?",
    "what did we get from Harbor Steel prior year to date?",
    "what came in previous quarter to date?",
    "what came in fiscal year to date?",
    "what bills came in for the financial year to date?",
    "what came in year to date 2025?",
    "what came in YTD last year?",
    "what came in last YTD?",
])
def test_another_year_to_date_is_not_read_as_this_one(question):
    found = asked.came(question, TODAY)
    assert found is None or not found.said.startswith("since "), found


def test_last_year_to_date_shows_last_year(filled, talk):
    said = talk("what came in last year to date?")
    assert "last year" in said and "since Thursday January 1" not in said, said


@pytest.mark.parametrize("question, amount, ids", [
    ("what do I owe in euros?", "€3,400.00", ["BW"]),
    ("how much do we owe in EUR", "€3,400.00", ["BW"]),
    ("which bills are in pounds?", "£980.00", ["TP"]),
    ("show me the euro bills", "€3,400.00", ["BW"]),
])
def test_what_is_owed_in_one_currency_is_that_currency_alone(talk, question, amount, ids):
    said = talk(question)
    assert f"You owe {amount} in " in said and talk.ids == ids, said
    assert "other currencies" in said and "converts none" in said and "[1]" in said and "[[" not in said, said


def test_a_currency_follow_up_and_one_with_nothing_owed(talk):
    talk("what do I owe in euros?")
    said = talk("and in pounds?")
    assert "You owe £980.00 in pounds" in said and talk.ids == ["TP"], said
    said = talk("what about dollars?")
    assert "$31,273.10 in US dollars" in said, said
    assert "nothing as owed in yen" in talk("and yen?")


@pytest.mark.parametrize("question", ["what do we owe in Berlin Werkzeug euros by Friday", "how much do we owe in euros this week?", "did we pay any bills in euros?", "which invoices came in euros last week"])
def test_a_currency_question_that_says_more_is_not_this_one(question):
    from controller_inbox import bills_asked

    assert bills_asked.currency_asked(question) is None


def test_an_answer_that_kept_to_the_days_asked_does_not_say_it_did_not(filled, talk):
    from controller_inbox.calendar_events import Meeting

    filled[1].replace_meetings("demo", [Meeting(uid="m1", start="2026-11-18T15:00:00+00:00", end="2026-11-18T16:00:00+00:00", subject="Budget kickoff", source="demo")],
                               start="2026-11-01", end="2026-12-31")
    said = talk("what meetings did I have last month?")
    assert "Budget kickoff" in said and "didn't narrow" not in said, said
    said = talk("what's due before year end?")
    assert "HS-7731" in said and "didn't narrow" not in said, said


@pytest.mark.parametrize("question, applied, left", [
    ("what is due before year end", ["due by Thursday December 31"], []),
    ("what is due before the end of the month", ["due by Thursday December 31"], []),
    ("what is due before Friday", ["due by Friday December 25"], ["before Friday"]),  # Friday itself is not before Friday
])
def test_by_the_end_of_a_period_is_what_before_it_asks(question, applied, left):
    from controller_inbox import limits

    assert limits.unused(question, applied) == left


def test_meetings_asked_with_someone_say_which_of_those_listed_name_them(filled, talk):
    from controller_inbox.calendar_events import Meeting

    meetings = [Meeting(uid="a", start="2026-12-22T15:00:00+00:00", end="2026-12-22T16:00:00+00:00", subject="Cash flow standup", source="demo"),
                Meeting(uid="b", start="2026-12-23T15:00:00+00:00", end="2026-12-23T16:00:00+00:00", subject="AP run review", source="demo",
                        organizer="Sara Kim <sara.kim@auditco.example>")]
    filled[1].replace_meetings("demo", meetings, start="2026-11-01", end="2026-12-31")
    said = talk("any meetings with Sara?")
    assert "Sara is named on 1 of them" in said and "Cash flow standup" in said, said
    said = talk("any meetings with Priya this week?")
    assert "Priya is named on none of these" in said and "AP run review" in said, said
    assert "named on" not in talk("any meetings with the bank this week?")
    assert "named on" not in talk("any meetings this week with my team?")


@pytest.mark.parametrize("question, name", [
    ("any meetings with Mr. Patel this month?", "Patel"), ("meetings with Dr Shah", "Shah"), ("any calls with Mrs. O'Brien?", "O'Brien"),
    ("any meetings with St. Mary's this month?", "St. Mary"), ("any meetings with Van der Berg this week?", "Van der Berg"),
    ("any meetings with Dr.?", None),
    ("any meetings with Mary?", "Mary"), ("any meetings with March?", None),
    ("any meetings with Sara?", "Sara"), ("meetings with Harbor Steel next week", "Harbor Steel"), ("am I booked with Sara Friday?", "Sara"),
    ("what's on my calendar with Sara's team", "Sara"), ("meetings with May O'Brien", None), ("any calls with The Board", None), ("meetings with AP", None),
])
def test_who_a_meeting_question_names(question, name):
    from controller_inbox import assistant

    found = assistant._MEETING_WITH.search(question)
    assert (found["name"] if found else None) == name


def test_a_bill_left_out_of_a_currency_sum_says_why(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    settings = _test_settings(tmp_path)
    store = Store(settings.db_path)
    _take(store, settings, "HO", "Harbor Steel", "ar@harborsteel.example", 400, "Invoice HS-6000", _bill("HS-6000", "$77.00", "December 1, 2025"))
    talk = Talk(TestClient(web.create_app(settings, store)))
    said = talk("what do we owe in dollars?")
    assert "HS-6000 $77.00 (due long ago, most likely paid already)" in said, said
