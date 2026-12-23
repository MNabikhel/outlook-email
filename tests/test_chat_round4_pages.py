"""Ask CloseDesk with no model, asked for what one of the pages holds: what was put off, what was marked done, what was
filed, how Month-end stands and early-payment discounts. Also a discount's sentence wrapped over two lines. Today is
December 22, 2026."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import assistant, discounts, month_end, services, today, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import TODAY, _bill, _take

MAIL = [
    ("A1", "Acme Freight", "ap@acmefreight.example", 20, "Invoice AF-101", _bill("AF-101", "$1,200.00", "December 15, 2026")),
    ("N1", "Northwind Lumber", "billing@northwind.example", 8, "Invoice NL-550", _bill("NL-550", "$8,000.00", "January 13, 2027")),
    ("S1", "Summit Supply", "ar@summitsupply.example", 9, "Invoice SS-9", _bill("SS-9", "$6,000.00", "December 30, 2026")),
    ("FY", "Office News", "news@officenews.example", 0.2, "Holiday hours", "For your information, the lobby closes early on Friday."),
    ("BANK", "Pinnacle Roofing", "billing@pinnacleroof.example", 3, "Updated bank details for Pinnacle Roofing",
     "Our bank account has changed. Please send payment for invoice PR-880 of $7,777.00 to the new account: routing 021000021, "
     "account 88812345. Please process today and keep this confidential."),
]


@pytest.fixture
def filled(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    settings = _test_settings(tmp_path)
    store = Store(settings.db_path)
    for one, name, address, days, subject, text in sorted(MAIL, key=lambda mail: -mail[3]):
        _take(store, settings, one, name, address, days, subject, text)
    client = TestClient(web.create_app(settings, store))

    def ask(question: str):
        talk = Talk(client)
        return talk(question), talk.ids

    return store, settings, ask


@pytest.mark.parametrize("question", ["what have I put away for later?", "what's in Later?", "please list my later emails", "which emails are in later?", "what mail is snoozed?"])
def test_mail_held_after_it_was_put_away_isnt_told_with_what_is_in_later(filled, question):
    store, _settings, ask = filled
    store.set_later("S1", "2026-12-28")
    store.set_later("BANK", "2026-12-23")
    said, ids = ask(question)
    assert ids == ["S1"] and "1 email is put away" in said and "Updated bank details" not in said and "narrow" not in said, said
    if (listed := assistant._put_away(store, question, TODAY.isoformat())) is not None:
        assert [email.id for email in listed.emails] == ["S1"] and listed.total == 1


@pytest.mark.parametrize("question", ["what did I put off?", "what's been snoozed?", "show my later list"])
def test_what_was_put_off_is_the_later_page(filled, question):
    store, _settings, ask = filled
    assert ask(question) == ("Nothing is put away until later.", [])
    store.set_later("S1", "2026-12-28")
    store.set_later("N1", "2026-12-23")
    store.set_later("BANK", "2026-12-23")  # held mail can't be put away from a page; never shown if it somehow is
    said, ids = ask(question)
    assert ids == ["N1", "S1"] and said.startswith("2 emails are put away") and "Mon Dec 28" in said
    assert "Pinnacle" not in said


@pytest.mark.parametrize("question", ["what did I mark as done?", "what have we finished", "show completed emails"])
def test_what_was_marked_done(filled, question):
    store, _client, ask = filled
    for one in ("A1", "S1", "BANK"):
        store.set_done(one, True)
    said, ids = ask(question)
    assert sorted(ids) == ["A1", "S1"] and said.startswith("2 emails are marked done")
    assert "Pinnacle" not in said and "Done" in said


def test_done_on_a_day_counts_that_day_alone(filled):
    store, _client, ask = filled
    store.set_done("A1", True)
    store.set_done("S1", True)
    with store.transaction() as conn:
        conn.execute("UPDATE emails SET done_at = '2026-12-22T17:00:00+00:00' WHERE id = 'A1'")
        conn.execute("UPDATE emails SET done_at = '2026-12-15T17:00:00+00:00' WHERE id = 'S1'")
    said, ids = ask("what did I finish today?")
    assert ids == ["A1"] and "1 email was marked done today" in said
    assert ask("what did we get done yesterday")[0].startswith("Nothing was marked done yesterday")


@pytest.mark.parametrize("question", ["what was filed today?", "what did you file", "show filed emails"])
def test_what_was_filed_is_todays_list(filled, question):
    store, settings, ask = filled
    came = today.came_in(store, services.digest_now(store, settings, TODAY, whole=True))
    said, ids = ask(question)
    assert came["line"] in said and ids == [row["id"] for row in came["filed"]][:10] and ids
    assert "Pinnacle" not in said


@pytest.mark.parametrize("question", ["what's the month-end status?", "how is month end looking", "what's left for month end?"])
def test_month_end_is_the_page(filled, question):
    store, settings, ask = filled
    page = month_end.view(month_end.board(store, settings, TODAY))
    said, _ids = ask(question)
    assert page["label"] in said
    for section in page["sections"]:
        assert f"**{section['title']}**: {section['count']}" in said
        for fold in section["folds"]:
            assert f"{fold['title']}: {len(fold['rows'])}" in said
    assert "Pinnacle" not in said and "7,777" not in said and "held as possible payment fraud" in said


def test_no_discount_is_said(filled):
    assert filled[2]("any early payment discounts?") == ("No early-payment discount is open in Bills to pay.", [])


@pytest.mark.parametrize("question", [
    "what did I put off from Northwind?", "what did I mark done in November?", "what was filed last week?",
    "what's the month-end status for October?", "any discounts from Summit?", "what did I finish for Acme today",
])
def test_another_limit_is_not_given_the_whole_list(filled, question):
    store, _client, ask = filled
    store.set_later("S1", "2026-12-28")
    store.set_done("A1", True)
    said, _ids = ask(question)
    for whole in ("put away until later", "marked done, the last first", "**Today** says", "**Month-end** for", "No early-payment discount is open"):
        assert whole not in said


@pytest.mark.parametrize("text", [
    "A 2% discount of $160.00 applies if paid by December 24, 2026.",
    "A 2% discount of $160.00 applies if paid by\nDecember 24, 2026.",
    "A 2% discount of $160.00 applies if paid\nby December 24, 2026.",
    "A 2% discount of $160.00\napplies if paid by December 24, 2026.",
])
def test_a_wrapped_discount_line_is_still_read(text):
    offer = discounts.read(text, received=date(2026, 12, 16), dated=None, total=8000.0)
    assert offer is not None and offer.day == date(2026, 12, 24) and offer.saving == 160.0


@pytest.mark.parametrize("question", [
    "what did I mark done today?", "what did we finish this week", "what is put off until later", "which emails are filed today",
    "what was done yesterday", "any discounts today",
])
def test_an_answer_from_a_page_has_no_note_that_it_was_not_narrowed(filled, question):
    store, settings, _ask = filled
    said = "".join(event.get("text", "") for event in assistant.answer_stream(store, settings, question, today=TODAY.isoformat()) if event["type"] == "delta")
    assert "didn't narrow" not in said, said
