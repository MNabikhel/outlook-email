"""Kinds of ask that were lost or folded together: a conditional one, three in one sentence, a day behind "so we can",
and a chaser's new day to pay by."""

from __future__ import annotations

from controller_inbox import mail_words
from test_waited_on import tasks


def test_a_conditional_ask_is_not_filed_away(store, settings):
    assert tasks(store, settings, "Dana, if there have been any new equipment loans this year, send over copies of the agreements.")


def test_a_courtesy_with_an_if_stays_one():
    for said in ("If you have any questions, send me a note.", "If you would like copies, send us a message.", "If it rains, get the tarps."):
        assert not mail_words.asks_for_something(said), said


def test_three_asks_in_one_sentence_are_three(store, settings):
    got = tasks(store, settings, "Hi Dana, can you send me the WIP schedule, confirm the retention balance for Alder Street and chase Kestrel "
                "for their waiver by Friday?")
    assert len(got) == 3 and {day for _, day in got} == {"2026-12-18"}, got


def test_a_comma_alone_parts_nothing():
    assert len(mail_words.asks_apart("Please send the report, check the totals carefully as usual.")) == 1


def test_why_it_is_asked_keeps_the_day(store, settings):
    got = tasks(store, settings, "So we can get the VAT return reviewed in good time, could you send over the draft figures in 3 days?")
    assert [day for _, day in got] == ["2026-12-17"], got


def test_a_chaser_gives_the_new_day_to_pay_by(store, settings):
    got = tasks(store, settings, "Dear Dana,\n\nOur records show invoice PW-5016 for £738.00, due on 30 November, is still unpaid. Please arrange "
                "payment by Wednesday, or let us know today if there is a dispute.\n\nColin", subject="Overdue: invoice PW-5016",
                sender=("Colin Peake", "credit@peakewaste.example"))
    assert [day for _, day in got] == ["2026-12-16"], got


def test_christmas_eve_is_a_day(store, settings):
    got = tasks(store, settings, "Dana, please send us the updated certificate before Christmas Eve.")
    assert [day for _, day in got] == ["2026-12-23"], got
