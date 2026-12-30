"""A bill that is well away from what its vendor billed before (usual.py): said rarely, as figures, and only a note."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from controller_inbox import bills, services, usual, vendor_page
from controller_inbox.usual import Charge
from test_vendors import TODAY, mail, ours, rows  # noqa: F401 (a fixture)

SUMMIT = "summitelectric.com"


def history(*amounts, every=30, last=30, **more):
    """Earlier bills, the last one ``last`` days ago, a month apart."""
    count = len(amounts)
    return [bill(amount, last + (count - 1 - n) * every, id=f"e{n}", number=f"A-{n}", **more) for n, amount in enumerate(amounts)]


def bill(amount, days=0, *, text="", currency="USD", id="new", number="A-99", **more):
    day = TODAY - timedelta(days=days)
    words = {"sorts": usual.sorts_of(text), "words": usual.words_of(text), "parts": usual.parts_of(text, amount), "numbers": usual.numbers_of(text), "counts": usual.counts_of(text)}
    return Charge(id=id, key="", day=day, received_at=day.isoformat(), amount=amount, currency=currency, amount_label=f"${amount:,.2f}", number=number, **{**words, **more})


def noted(one, earlier):
    return bool(usual.compared(one, [*earlier, one]))


def test_a_steady_fee_that_jumps_is_said_with_the_range_and_the_bills():
    earlier = history(1190.0, 1210.0, 1260.0, 1225.0)
    found = usual.said(bill(1840.0), earlier, TODAY)
    assert found["line"] == "$1,840.00. The last four were between $1,190.00 and $1,260.00."
    assert found["above"] and [one["amount_label"] for one in found["earlier"]] == ["$1,225.00", "$1,260.00", "$1,210.00", "$1,190.00"]


def test_all_the_same_and_far_below():
    found = usual.said(bill(64.20), history(*[642.0] * 13), TODAY)
    assert found["line"] == "$64.20. The last 13 were all $642.00." and not found["above"] and found["more"] == 13 - usual.SHOWN


@pytest.mark.parametrize("amount, earlier", [
    (4900.0, history(1200.0, 1200.0, 1200.0)),  # too few
    (1340.0, history(*[1200.0] * 12)),  # a yearly rise
    (60.0, history(*[25.0] * 12)),  # small money
    (9000.0, history(300.0, 2400.0, 4100.0, 700.0, 3900.0)),  # an order is never like the last
    (900.0, history(150.0, 160.0, 210.0, 330.0)),  # the first winter
    (4900.0, history(*[1200.0] * 8, last=200)),  # after a long gap
    (4900.0, history(*[1200.0] * 8, currency="EUR")),
    (4900.0, history(*[1200.0] * 8, customer="Harbor Dental LLC")),
])
def test_ordinary_bills_get_no_note(amount, earlier):
    more = {"customer": "Pinecrest Tower LLC"} if earlier[0].customer else {}
    assert not noted(bill(amount, **more), earlier)


@pytest.mark.parametrize("text", [
    "Deposit for the new panel", "Annual premium", "This invoice covers two months, August and September", "Rate increase from September 1",
    "Installation of the new controller", "Late fee included", "Final bill", "Quarterly maintenance",
])
def test_a_bill_that_says_why_gets_none(text):
    earlier = history(*[1200.0] * 8, sorts=frozenset(), words=usual.words_of("Monthly service"))
    assert noted(bill(4900.0, text="Monthly service"), earlier), "the same bill without the words"
    assert not noted(bill(4900.0, text=f"Monthly service. {text}"), earlier)


def test_words_that_stand_on_every_bill_explain_nothing():
    foot = "Monthly service. A late fee of 1.5% applies. Deposits are not refundable."
    earlier = [bill(1200.0, 30 * n, id=f"e{n}", number=f"A-{n}", text=foot) for n in range(1, 9)]
    assert noted(bill(4900.0, text=foot), earlier)


def test_the_usual_amount_among_its_sums_explains_the_rest():
    earlier = history(*[95.0] * 6)
    assert not noted(bill(235.0, text="Monthly service $95.00, wasp nest removal $140.00."), earlier)
    assert noted(bill(235.0, text="Payment of $95.00 received. Thank you."), earlier)


@pytest.mark.parametrize("amount, usually, text, words", [
    (990.0, 660.0, "Monthly parking, 9 permits at $110", "Monthly parking, 6 permits at $110"),
    (280.0, 560.0, "4 sessions, $70 per session", "8 sessions, $70 per session"),
    (65.0, 325.0, "1 tests @ $65.00", "5 tests @ $65.00"),
    (1100.0, 550.0, "2 private offices", "1 private office"),
    (1700.0, 850.0, "Photographs, the 2-day shoot", "Photographs"),
    (290.0, 145.0, "Office plant care: January and February", "Office plant care: December"),
    (3391.5, 380.8, "Jahresabschluss 2024", "Buchhaltung"),
    (489.44, 1689.44, "Brackets $1,689.44. Less payment received 1,200.00", "Brackets"),
])
def test_a_bill_for_more_or_fewer_of_the_usual_thing_says_so_itself(amount, usually, text, words):
    earlier = [bill(usually, 30 * n, id=f"e{n}", number=f"A-{n}", text=words) for n in range(1, 10)]
    assert not noted(bill(amount, text=text), earlier) and noted(bill(amount * (10 if amount > usually else 0.9), text=words), earlier)


def test_three_times_the_hours_of_a_steady_vendor_is_said_though_the_bill_counts_them():
    earlier = [bill(22.0 * hours, 30 * n, id=f"e{n}", number=f"A-{n}", text=f"{hours} hours at $22.00") for n, hours in enumerate((30, 32, 28, 31, 30, 33), 1)]
    assert noted(bill(2200.0, text="100 hours at $22.00"), earlier) and not noted(bill(1100.0, text="50 hours at $22.00"), earlier)


def test_another_currency_between_them_is_told_by_like_it():
    euros = [bill(700.0, 30 * n + 5, id=f"u{n}", number=f"E-{n}", currency="EUR") for n in range(1, 6)]
    assert usual.said(bill(5000.0), [*history(*[500.0] * 5), *euros], TODAY)["line"] == "$5,000.00. The last five like it were all $500.00."


def test_once_a_year_is_known_only_what_is_beyond_every_season_is_said():
    year = [900.0, 880.0, 600.0, 300.0, 150.0, 120.0, 110.0, 115.0, 160.0, 400.0, 700.0, 860.0, 930.0]
    assert not noted(bill(1500.0), history(*year)) and noted(bill(4400.0), history(*year))


def test_a_slip_doesnt_make_the_next_slip_usual_and_is_not_hidden():
    earlier = history(*[320.0] * 6, 3200.0, *[320.0] * 3)
    assert usual.said(bill(150.0), earlier, TODAY)["line"] == "$150.00. Nine of the last ten were $320.00; the other was $3,200.00."


def test_a_new_level_is_said_and_then_is_usual():
    earlier = history(*[265.0] * 10)
    assert noted(bill(371.0), earlier)
    assert not noted(bill(371.0), history(*[265.0] * 9, 371.0))


def test_a_corrected_bill_and_one_sent_again_count_once():
    earlier = [*history(*[1200.0] * 3), bill(1200.0, 25, id="again", number="A-2")]
    assert len(usual.before(bill(4900.0), earlier)) == 3 and not noted(bill(4900.0), earlier)
    wrong = bill(12000.0, 6, id="wrong", number="A-50")
    right = bill(1200.0, 2, number="A-51", replaces=frozenset({usual.invoice_key("A-50")}))
    assert not noted(right, [*history(*[1200.0] * 6), wrong])


# Through the real mail ----------------------------------------------------------------------------------------------


def months(store, settings, count=8, amount="1,200.00", **more):
    for n in range(count):
        email = mail(store, settings, f"SE-{1000 + n}", amount, days=30 * (count - n), due="", **more)
        store.set_done(email.id, True)


def notes(store, settings):
    found = rows(store, settings)
    usual.attach(store, settings, found, TODAY)
    return {one["invoice"]: one["unusual"] and one["unusual"]["line"] for one in found}


def test_bills_marked_done_are_what_is_usual_and_the_page_is_otherwise_the_same(store, ours):  # noqa: F811
    months(store, ours)
    mail(store, ours, "SE-2240", "4,900.00")
    mail(store, ours, "SE-2241", "1,250.00")
    was = bills.board(store, ours, TODAY)
    assert notes(store, ours) == {"SE-2240": "$4,900.00. The last eight were all $1,200.00.", "SE-2241": None}
    assert bills.board(store, ours, TODAY) == was, "a note changes nothing about what is listed, added up or in what order"
    found = vendor_page.page(store, ours, SUMMIT, TODAY)
    assert found["charged"]["line"] == "10 bills, Jan 25 to Sep 21: from $1,200.00 to $4,900.00."
    assert [point["amount_label"] for point in found["charged"]["points"] if point["unusual"]] == ["$4,900.00"]


def test_held_mail_is_neither_usual_nor_noted(store, ours):  # noqa: F811
    months(store, ours, 3)
    trick = "Our bank details have changed. Please pay invoice SE-{} for $1,200.00 to the new account 5566773322, routing 021000021, today."
    for n in range(5):
        held = mail(store, ours, f"SE-{3000 + n}", days=6 + n, body=trick.format(3000 + n))
        assert bills.fraud.attachments_locked(held)
    mail(store, ours, "SE-2240", "4,900.00")
    assert notes(store, ours)["SE-2240"] is None, "three bills of theirs, whatever the held ones say"
    months(store, ours)
    held = mail(store, ours, "SE-3009", days=1, body=trick.format(3009).replace("1,200.00", "9,900.00"))
    board = bills.board(store, ours, TODAY)
    assert held.id in {one["id"] for one in board["held"]} and all(not one.get("unusual") for one in board["held"])
    assert held.id not in {one.id for one in usual.charged(store, ours, SUMMIT)}
    assert bills.paying(store, ours, held, TODAY) == []


def test_not_a_bill_is_no_ground_to_compare_by(store, ours):  # noqa: F811
    months(store, ours, 4)
    mail(store, ours, "SE-2240", "4,900.00")
    assert notes(store, ours)["SE-2240"]
    first = store.get_email(usual.charged(store, ours, SUMMIT)[-1].id if usual.charged(store, ours, SUMMIT)[-1].number != "SE-2240" else usual.charged(store, ours, SUMMIT)[0].id)
    store.set_done(first.id, False)
    services.mark_bill(store, ours, first.id, bills.of_one(store, ours, first, TODAY)[0]["key"], "not_bill", TODAY)
    assert notes(store, ours)["SE-2240"] is None


def test_a_lookalikes_bill_is_not_compared_with_the_real_vendors(store, ours):  # noqa: F811
    months(store, ours)
    mail(store, ours, "SE-2240", "4,900.00", sender="ar@summitelectrlc.com", name="Summit Electric")
    assert notes(store, ours).get("SE-2240") is None


def test_the_open_email_says_the_same(store, ours):  # noqa: F811
    months(store, ours)
    email = mail(store, ours, "SE-2240", "4,900.00")
    paying = bills.paying(store, ours, email, TODAY)
    usual.attach(store, ours, paying, TODAY)
    assert paying[0]["unusual"]["line"] == notes(store, ours)["SE-2240"]
    store.set_done(email.id, True)
    paying = bills.paying(store, ours, store.get_email(email.id), TODAY)
    usual.attach(store, ours, paying, TODAY)
    assert paying[0]["unusual"] is None, "dealt with: nothing to ask before paying"


def test_long_text_is_read_quickly():
    import time

    began = time.perf_counter()
    for text in ("1,200.00 " * 20_000, "balance " * 20_000, "a" * 200_000, "two " * 50_000):
        usual.sorts_of(text[: usual.MOST_TEXT]), usual.words_of(text), usual.parts_of(text, 99.0)
    assert time.perf_counter() - began < 2


def test_a_date_far_back_is_no_ground():
    old = [bill(1200.0, usual.LONG_AGO + 30 * n, id=f"e{n}", number=f"A-{n}") for n in range(1, 9)]
    assert not noted(bill(4900.0), old) and isinstance(old[0].day, date)
