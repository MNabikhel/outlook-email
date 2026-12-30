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
    words = {"sorts": usual.sorts_of(text), "words": usual.words_of(text), "parts": usual.parts_of(text, amount), "numbers": usual.numbers_of(text), "counts": usual.counts_of(text),
             "whole": usual.whole_of(text, amount), "season": usual.season_of(text)}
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


def monthly(*amounts, text="Monthly office cleaning"):
    return [bill(amount, 30 * n, id=f"e{n}", number=f"A-{n}", text=text) for n, amount in enumerate(amounts, 1)]


# What a bill says of itself, an amount that explains, and one that it doesn't: two months are not ten times a month.
@pytest.mark.parametrize("text, explained, too_much", [
    ("Deposit for the new panel", 12_000.0, None),
    ("Installation of the new controller", 12_000.0, None),
    ("Per our agreement, installation of the new controller", 12_000.0, None),
    ("Final bill", 12_000.0, None),
    ("Annual premium", 14_800.0, 20_000.0),
    ("Quarterly maintenance", 4_900.0, 12_000.0),
    ("This invoice covers two months, August and September", 2_450.0, 12_000.0),
    ("Rate increase from September 1", 1_900.0, 12_000.0),
    ("Late fee included", 1_800.0, 12_000.0),
    ("Additional weekend visits", 4_100.0, 12_000.0),
    ("Corrected invoice", 3_000.0, 12_000.0),
    ("Credit for the visits that fell out", 120.0, 12_000.0),
    ("Discount for paying the year ahead", 400.0, 120.0),
    ("Closed one week for the holidays", 900.0, 120.0),
])
def test_what_a_bill_says_of_itself_explains_so_much_and_no_more(text, explained, too_much):
    earlier = monthly(*[1200.0] * 8)
    assert noted(bill(explained, text="Monthly office cleaning"), earlier), "the same bill without the words"
    assert not noted(bill(explained, text=f"Monthly office cleaning\n{text}"), earlier)
    assert too_much is None or noted(bill(too_much, text=f"Monthly office cleaning\n{text}"), earlier)


@pytest.mark.parametrize("text", [
    "Our office is closed Monday.", "Our office will be\nclosed Monday for Labor Day.", "Second notice: invoice A-99", "Final reminder: invoice A-99", "Friendly reminder, this invoice remains unpaid.",
    "Hope you had a wonderful summer.", "Follow us on LinkedIn and Instagram!", "Join our special event next month.", "Your account manager is now Patricia Holloway.",
    "We appreciate prompt settlement.", "Please note our mailing address: Suite 400, Lexington Avenue.", "Thank you in advance for your prompt payment.", "We now accept direct deposit and credit cards.",
    "We no longer accept checks.", "Ask about our training courses and equipment rentals!", "Join us for our annual customer picnic on June 12.", "Get a 2% discount if paid within 10 days.",
    "If you need emergency repairs, call our hotline.", "If you add a seat, a set-up fee applies.", "Approved by: Dana Reyes", "Balance due on receipt.",
])
@pytest.mark.parametrize("amount", [7800.0, 2340.0, 78.0])
def test_a_sentence_that_isnt_about_the_sum_leaves_the_note(text, amount):
    assert noted(bill(amount, text=f"Monthly office cleaning\n{text}"), monthly(*[780.0] * 8, text="Monthly office cleaning"))


@pytest.mark.parametrize("amount, text", [
    (3900.0, "Office move and furniture assembly"), (2100.0, "Carpet shampooing, all floors"), (45.0, "Two keys cut for the lobby"), (1900.0, "Monthly office cleaning. Window washing, exterior"),
])
def test_a_bill_for_something_else_gets_none(amount, text):
    assert not noted(bill(amount, text=text), monthly(*[780.0] * 8))


def test_an_odd_line_doesnt_hide_ten_times_the_amount():
    for text in ("Purchase order reference: Lobby, Hector Alvarez", "Vendor registration W-9 attached for the file"):
        assert noted(bill(7800.0, text=f"Monthly office cleaning\n{text}"), monthly(*[780.0] * 8))


NEWS = [
    "Maria has taken over from Steve on the front desk.", "We have also moved to a new building down the road.", "Tom retired in June after 31 years with the company.", "Watch out for ice on the steps this week.",
    "Parking behind the building is limited while the lot is repaved.", "Our bank asked us to remind everybody to shred old checks.", "P.S. Congratulations on the new baby!", "The crew really enjoyed the donuts!",
    "Voting for Small Business of the Year ends Friday.", "Beware of scammers pretending to be from this company.",
    "Refer a friend and you both get $50 off.", "Ask us about our new spring service plans, from $99.",
]


@pytest.mark.parametrize("text", NEWS)
def test_a_sentence_of_news_says_nothing_of_what_a_bill_is_for(text):
    plain, some = monthly(*[1290.0] * 10), [bill(1290.0, 30 * n, id=f"e{n}", number=f"A-{n}", text="Monthly office cleaning" + (f"\n\n{NEWS[n % 7]}" if n % 2 else "")) for n in range(1, 11)]
    for amount in (1920.0, 2900.0, 9000.0):
        one = bill(amount, text=f"Monthly office cleaning\nTotal due: ${amount:,.2f}\n\n{text}")
        assert noted(one, plain) and noted(one, some)


@pytest.mark.parametrize("text", [
    "We replaced the water heater and hauled away the old one.", "Emptied the grease trap and jetted the kitchen line.", "Our crew repaired the roof over the loading dock.", "This invoice is for the holiday lights along the canopy.",
    "New galvanized pipe for the boiler room.", "We took down the old sign and hung the new one.", "Carpets were cleaned on both floors.",
])
def test_a_sentence_of_work_done_still_does(text):
    assert not noted(bill(3100.0, text=text), monthly(*[780.0] * 8))


def test_the_first_winter_of_a_gas_bill_is_no_surprise_but_ten_times_it_is():
    summer = monthly(38.5, 39.1, 38.2, 40.0, text="Natural gas service")
    assert not noted(bill(265.0, text="Natural gas service"), summer) and noted(bill(2650.0, text="Natural gas service"), summer)
    assert noted(bill(265.0, text="Alarm monitoring"), monthly(38.5, 39.1, 38.2, 40.0, text="Alarm monitoring"))
    year = monthly(*[40.0] * 13, text="Natural gas service")
    assert noted(bill(265.0, text="Natural gas service"), year), "a winter is among them"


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


def test_a_slipped_digit_in_the_hours_is_said_of_a_vendor_whose_hours_differ():
    earlier = [bill(150.0 * hours, 30 * n, id=f"e{n}", number=f"A-{n}", text=f"{hours} hours at $150.00") for n, hours in enumerate((20, 34, 25, 31, 22, 28), 1)]
    assert noted(bill(42000.0, text="280 hours at $150.00"), earlier) and not noted(bill(8400.0, text="56 hours at $150.00"), earlier)


def test_a_bill_still_open_when_newer_ones_came_isnt_compared_with_the_last():
    earlier = history(*[1200.0] * 5, last=60)
    old, newer = bill(4900.0, 28), bill(5000.0, 14, id="n1", number="A-100")
    assert usual.said(old, [*earlier, old], TODAY)["line"] == "$4,900.00. The last five were all $1,200.00."
    assert usual.said(old, [*earlier, old, newer], TODAY)["line"] == "$4,900.00. The five bills before it were all $1,200.00."
    slip = history(*[320.0] * 6, 3200.0, *[320.0] * 3, last=60)
    assert usual.said(bill(150.0, 28), [*slip, newer], TODAY)["line"] == "$150.00. Nine of the ten bills before it were $320.00; the other was $3,200.00."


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


def test_a_weekly_vendors_bills_go_back_a_year_too():
    weekly = [640.0 + 37 * n % 90 for n in range(60)]
    assert usual.said(bill(1980.0), history(*weekly, every=7, last=7), TODAY)["line"] == "$1,980.00. The last 57 were between $642.00 and $729.00."
    assert not noted(bill(1980.0), history(*weekly[:24], every=7, last=7)), "half a year of them: what the rest brings isn't known"
    summer = [*[700.0 + n % 9 * 10 for n in range(26)], *[200.0 + n % 5 * 10 for n in range(26)]]
    assert not noted(bill(700.0), history(*summer, every=7, last=7)), "as much as they billed last summer"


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
    for text in ("1,200.00 " * 20_000, "balance " * 20_000, "a" * 200_000, "two " * 50_000, "our " * 50_000, "a \n" * 50_000, "if you " * 30_000, "paid 1,200.00 " * 15_000, "a," + " " * 200_000, "x-" * 100_000):
        usual.sorts_of(text), usual.words_of(text), usual.parts_of(text, 99.0), usual.whole_of(text, 99.0), usual.season_of(text), usual.counts_of(text), usual._A_NUMBER.findall(text[: usual.MOST_TEXT])
    assert time.perf_counter() - began < 5


def test_a_date_far_back_is_no_ground():
    old = [bill(1200.0, usual.LONG_AGO + 30 * n, id=f"e{n}", number=f"A-{n}") for n in range(1, 9)]
    assert not noted(bill(4900.0), old) and isinstance(old[0].day, date)


TRICK = "Our bank details have changed. Please pay invoice SE-333 for $88,000.00 to the new account 5566773322, routing 021000021, today."


def forwarded(store, settings, number, amount, days):
    """A vendor's bill as a colleague passes it on."""
    return mail(store, settings, number, days=days, sender="dana@ourfirm.example", name="Dana Reyes", subject=f"FW: Invoice {number}",
                body=f"Please pay.\n\n---- Forwarded ----\nFrom: Summit Electric LLC <ar@summitelectric.com>\nSubject: Invoice {number}\n\nattached",
                paper=f"Summit Electric LLC\nINVOICE\nInvoice number: {number}\nTotal due: ${amount}\nDue date: 10/05/2026")


@pytest.mark.parametrize("held", [TRICK, TRICK.replace("invoice SE-333", "what we sent you as se0333, attached,")], ids=["as its number", "in its text"])
def test_a_bill_whose_number_held_mail_names_is_never_usual(store, ours, held):  # noqa: F811
    months(store, ours, 6)
    trick = mail(store, ours, "SE-333", days=12, body=held, subject="Invoice")
    assert bills.fraud.attachments_locked(trick)
    again = mail(store, ours, "SE-333", "88,000.00", days=9)
    assert not bills.fraud.attachments_locked(again), "sent again without the bank words, it isn't held"
    mail(store, ours, "SE-401", "40,000.00")
    mail(store, ours, "SE-402", "60.00")
    found = notes(store, ours)
    assert found["SE-401"] == "$40,000.00. The last six like it were all $1,200.00."
    assert found["SE-402"] == "$60.00. The last six like it were all $1,200.00."
    assert found["SE-333"] == "$88,000.00. The six bills before it were all $1,200.00.", "it is still noted itself"
    drawn = usual.picture(store, ours, SUMMIT, TODAY)
    assert drawn["top"] == 40000.0 and drawn["line"].endswith("from $60.00 to $40,000.00. One more is not drawn: held mail names it.")
    services.fraud_verdict(store, ours, trick.id, "safe")
    assert usual.picture(store, ours, SUMMIT, TODAY)["top"] == 88000.0 and notes(store, ours)["SE-401"] is None, "cleared, it is a bill as any other"


@pytest.mark.parametrize("last", ["TOTAL 1,200.00\nPAYMENT 1,100.00\nBALANCE DUE $100.00", "Total $1,200.00\nPayments received $700.00\nBalance due $500.00", "Total $1,200.00\nAmount paid $1,100.00\nAmount due $100.00"])
def test_an_ordinary_bill_that_is_partly_paid_gets_no_note(store, ours, last):  # noqa: F811
    months(store, ours, 6)
    top = "Summit Electric LLC\nINVOICE\nInvoice number: SE-2240\nMonthly service\n"
    mail(store, ours, "SE-2240", body="Attached.", paper=f"{top}{last}\nDue date: 10/05/2026")
    mail(store, ours, "SE-2241", body="Attached.", paper=f"{top.replace('2240', '2241')}Thank you for your payment of $1,200.00\nBalance due $100.00\nDue date: 10/05/2026")
    assert notes(store, ours) == {"SE-2240": None, "SE-2241": "$100.00. The last six were all $1,200.00."}


def test_a_bill_a_colleague_passed_on_isnt_compared_and_isnt_counted_either(store, ours):  # noqa: F811
    months(store, ours, 6)
    store.set_done(forwarded(store, ours, "SE-1900", "4,900.00", 12).id, True)
    mail(store, ours, "SE-2240", "4,900.00")
    forwarded(store, ours, "SE-2250", "12,000.00", 1)
    assert notes(store, ours) == {"SE-2240": "$4,900.00. The last six like it were all $1,200.00.", "SE-2250": None}
    line = usual.picture(store, ours, SUMMIT, TODAY)["line"]
    assert line.startswith("7 bills") and line.endswith(" Two more are not drawn: a colleague passed them on.")


def test_a_colleagues_copy_of_a_bill_that_is_here_changes_no_words(store, ours):  # noqa: F811
    months(store, ours, 6)
    store.set_done(forwarded(store, ours, "SE-1004", "1,200.00", 40).id, True)
    mail(store, ours, "SE-2240", "4,900.00")
    assert notes(store, ours)["SE-2240"] == "$4,900.00. The last six were all $1,200.00."
    assert "not drawn" not in usual.picture(store, ours, SUMMIT, TODAY)["line"]


def test_the_note_stays_when_the_vendor_writes_from_its_main_domain_too(store, ours):  # noqa: F811
    for n in range(6):
        store.set_done(mail(store, ours, f"HS-{100 + n}", days=30 * (6 - n), sender="ar@billing.harborsteel.example", name="Harbor Steel").id, True)
    mail(store, ours, "HS-2240", "4,900.00", sender="ar@billing.harborsteel.example", name="Harbor Steel")
    line = "$4,900.00. The last six were all $1,200.00."
    assert notes(store, ours)["HS-2240"] == line
    mail(store, ours, "Lunch", body="Lunch on Friday?", subject="Lunch", sender="jo@harborsteel.example", name="Jo Park")
    assert rows(store, ours)[0]["vendor_key"] == "harborsteel.example"
    assert notes(store, ours)["HS-2240"] == line and usual.picture(store, ours, "harborsteel.example", TODAY)


@pytest.mark.parametrize("newer", [40, 62])
def test_a_bill_still_open_keeps_its_note_however_many_came_since(store, ours, newer):  # noqa: F811
    for n in range(8):
        store.set_done(mail(store, ours, f"SE-{1000 + n}", days=100 - 5 * n, due="").id, True)
    old = mail(store, ours, "SE-2240", "4,900.00", days=45, due="10/05/2026")
    for n in range(newer):
        store.set_done(mail(store, ours, f"SE-{3000 + n}", days=40 - n // 2, due="").id, True)
    assert notes(store, ours)["SE-2240"] == "$4,900.00. The eight bills before it were all $1,200.00."
    assert any(one.id == old.id for one in usual.charged(store, ours, SUMMIT, old.id))


def test_the_list_isnt_kept_waiting_for_the_earlier_bills(store, ours, monkeypatch):  # noqa: F811
    import threading

    months(store, ours, 6)
    mail(store, ours, "SE-2240", "4,900.00")
    monkeypatch.setattr(usual, "PATIENCE", 0.0)
    found = rows(store, ours)
    assert usual.attach_in_time(store, ours, found, TODAY) is False and found[0]["unusual"] is None
    for thread in threading.enumerate():
        if thread.name == "usual-bills":
            thread.join(60)
    assert usual.attach_in_time(store, ours, found, TODAY) is True, "read meanwhile, beside it"
    assert found[0]["unusual"]["line"] == "$4,900.00. The last six were all $1,200.00."


def test_two_that_ask_at_once_read_a_vendor_once(store, ours, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor

    months(store, ours, 6)
    mail(store, ours, "SE-2240", "4,900.00")
    read, whole = [], usual._read
    monkeypatch.setattr(usual, "_read", lambda store, settings, email, *more: read.append(email.id) or whole(store, settings, email, *more))
    with ThreadPoolExecutor(2) as both:
        assert len({line for line in both.map(lambda _n: notes(store, ours)["SE-2240"], range(2))}) == 1
    assert len(read) == len(set(read)) == 7


def letter(store, settings, number, days, left, paid="", whole="1,200.00", subject="", body=""):
    return mail(store, settings, number, days=days, subject=subject or f"Invoice {number} - remaining balance",
                body=body or f"Thank you for your part payment.\n\nInvoice {number}\nInvoice total: ${whole}\nPaid: ${paid}\nBalance due: ${left}\n\nThe balance is due by 10/05/2026.")


@pytest.mark.parametrize("later", [9, 25])
def test_a_letter_for_the_rest_of_a_bill_isnt_what_they_billed(store, ours, later):  # noqa: F811
    months(store, ours, 6)
    store.set_done(letter(store, ours, "SE-1003", 90 - later, "500.00", "700.00").id, True)
    mail(store, ours, "SE-2240", "2,400.00")
    assert notes(store, ours) == {"SE-2240": "$2,400.00. The last six were all $1,200.00."}
    assert usual.picture(store, ours, SUMMIT, TODAY)["line"].startswith("7 bills") and usual.picture(store, ours, SUMMIT, TODAY)["line"].endswith("from $1,200.00 to $2,400.00.")


def test_the_rest_of_a_bill_that_isnt_here_is_left_out_and_not_counted(store, ours):  # noqa: F811
    months(store, ours, 6)
    store.set_done(letter(store, ours, "SE-900", 65, "500.00", "700.00").id, True)
    mail(store, ours, "SE-2240", "2,400.00")
    assert notes(store, ours) == {"SE-2240": "$2,400.00. The last six like it were all $1,200.00."}


def test_a_vendor_that_takes_a_payment_off_every_bill_is_compared_by_what_it_asks():
    earlier = history(*[800.0] * 6, whole=1000.0)
    assert usual.said(bill(8000.0), earlier, TODAY)["line"] == "$8,000.00. The last six were all $800.00."


def test_a_late_fee_on_a_bill_makes_no_other_bill(store, ours):  # noqa: F811
    def late(number, days):
        email = letter(store, ours, number, days, "", subject=f"Past due: invoice {number}", body=f"Invoice {number} is past due and a finance charge of $18.00 was added.\n\nAmount due: $1,218.00\nDue date: 10/05/2026")
        store.set_done(email.id, True)

    months(store, ours, 3)
    late("SE-1000", 63)
    mail(store, ours, "SE-2240", "3,900.00")
    assert notes(store, ours) == {"SE-2240": None}, "three bills of theirs, one asked for twice"
    months(store, ours, 4)
    late("SE-1000", 93)
    assert notes(store, ours) == {"SE-2240": "$3,900.00. The last four were all $1,200.00."}


def test_a_bill_whose_sum_couldnt_be_read_isnt_passed_over_in_silence(store, ours):  # noqa: F811
    months(store, ours, 5)
    unread = mail(store, ours, "SE-1900", days=45, body="Invoice SE-1900 is ready. Please log in to the portal to see the amount.")
    assert bills.of_one(store, ours, unread, TODAY)[0]["amount"] is None
    store.set_done(unread.id, True)
    mail(store, ours, "SE-2240", "4,900.00")
    assert notes(store, ours) == {"SE-2240": "$4,900.00. The last five like it were all $1,200.00."}
    assert usual.picture(store, ours, SUMMIT, TODAY)["line"].endswith("One more is not drawn: its sum couldn't be read.")
