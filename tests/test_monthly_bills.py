"""Who sends a bill every month and hasn't yet (monthly_bills.py). One named here wrongly is worse than one left out."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from controller_inbox import invoices
from controller_inbox.monthly_bills import Bill, Mail, by_vendor, expected, rhythm

NOV, DEC, JAN = date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)


def b(day: str, amount: float | None = 1210.0, *, vendor="Brightline Cleaning", number=None, currency="USD", **more) -> Bill:
    names = more.pop("goes_by", None)
    if names is None:
        names = {invoices._plain(vendor), f"@{vendor.split()[0].lower()}example"}
    name = number if number is not None else f"BC-{day}-{amount}"
    return Bill(
        id=more.pop("id", f"{vendor}-{day}-{number}-{amount}"), key=more.pop("key", name), day=date.fromisoformat(day), received_at=f"{day}T15:00:00+00:00", vendor=vendor, goes_by=frozenset(names), amount=amount, currency=currency,
        amount_label="" if amount is None else f"${amount:,.2f}", number=name, dated=date.fromisoformat(day), period=None, work=None, paper=more.pop("paper", f"{vendor}\ninvoice {name}".casefold()), said=more.pop("said", name), **more)


def look(bills, month, today, *, others=(), held=(), days=None, statement=False):
    today = date.fromisoformat(today)
    days = days or [date(2026, 1, 1) + timedelta(days=n) for n in range((today - date(2026, 1, 1)).days + 1)]
    mail = Mail(days, list(others), list(held), list(bills), {name for one in bills if one.day < month for name in one.goes_by})
    return [found for vendor in by_vendor(bills) if (found := expected(vendor, month, today, mail, statement=statement))]


def states(*args, **more):
    return [found.state for found in look(*args, **more)]


THREE = [b("2026-08-15", 1210), b("2026-09-14", 1198), b("2026-10-15", 1240)]


def test_a_vendor_that_billed_three_months_running_and_not_this_one():
    (found,) = look(THREE, NOV, "2026-12-02")
    assert (found.state, found.vendor) == ("missing", "Brightline Cleaning")
    assert found.due in (date(2026, 11, 14), date(2026, 11, 15))
    assert [one.amount_label for one in found.based_on] == ["$1,210.00", "$1,198.00", "$1,240.00"]


def test_it_is_only_late_a_week_after_its_day():
    assert states(THREE, NOV, "2026-11-05") == ["waiting"]
    assert states(THREE, NOV, "2026-11-20") == ["waiting"]
    assert states(THREE, NOV, "2026-11-24") == ["missing"]


@pytest.mark.parametrize("more", [{}, {"counts": False}])
def test_one_that_came_is_here(more):
    assert look([*THREE, b("2026-11-16", 1215, **more)], NOV, "2026-12-02") == []


def test_a_bill_that_came_late_into_the_next_month_is_here():
    assert look([*THREE, b("2026-12-04", 1215)], NOV, "2026-12-06") == []


def test_what_isnt_monthly_is_left_out():
    weekly = [b(str(date(2026, 8, 3) + timedelta(days=7 * n)), 400) for n in range(13)]
    twice = [b(f"2026-{m:02}-{d:02}", 400) for m in (8, 9, 10) for d in (1, 15)]
    quarterly = [b("2026-01-15", 900), b("2026-04-15", 900), b("2026-07-15", 900), b("2026-10-15", 900)]
    yearly = [b("2024-11-15", 900), b("2025-11-15", 900)]
    now_and_then = [b("2026-08-02", 900), b("2026-09-19", 900), b("2026-10-07", 900)]
    skipped = [b("2026-07-15", 900), b("2026-09-15", 900), b("2026-10-15", 900)]
    for history in (weekly, twice, quarterly, yearly, now_and_then, skipped, THREE[1:]):
        assert look(history, NOV, "2026-12-10") == []


def test_amounts_far_apart_need_a_fourth_month():
    wild = [b("2026-08-15", 200), b("2026-09-15", 900), b("2026-10-15", 90)]
    assert look(wild, NOV, "2026-12-02") == []
    assert states([b("2026-07-15", 500), *wild], NOV, "2026-12-02") == ["missing"]


def test_two_currencies_are_not_alike():
    mixed = [b("2026-08-15", 1210), b("2026-09-14", 1198, currency="EUR"), b("2026-10-15", 1240)]
    assert look(mixed, NOV, "2026-12-02") == []


RENT = [b("2026-07-01", 4000), b("2026-08-01", 4000), b("2026-09-01", 4000), b("2026-10-01", 4000), b("2026-10-31", 4000), b("2026-12-01", 4000)]


def test_rent_that_comes_around_the_turn_of_the_month_is_never_missing():
    """Oct 31 is November's, Dec 1 is December's: no bill came in November itself."""
    assert look(RENT, NOV, "2026-12-10") == []
    assert look(RENT, DEC, "2026-12-30") == []
    assert look([*RENT, b("2027-01-02", 4000)], JAN, "2027-01-20") == []
    assert states(RENT, JAN, "2027-01-20") == ["missing"]


def test_the_end_of_the_month_in_february_and_over_the_new_year():
    ends = [b("2026-10-31", 70), b("2026-11-30", 70), b("2026-12-31", 70), b("2027-01-31", 70)]
    (found,) = look(ends, date(2027, 2, 1), "2027-03-10")
    assert found.state == "missing" and found.due.month == 2
    assert look([*ends, b("2027-02-28", 70)], date(2027, 2, 1), "2027-03-10") == []
    (found,) = look([b("2026-10-12", 70), b("2026-11-12", 70), b("2026-12-12", 70)], JAN, "2027-01-25")
    assert (found.state, found.due) == ("missing", date(2027, 1, 12))


def test_a_copy_or_a_reminder_doesnt_stand_for_a_bill():
    copy = b("2026-11-02", 1240, number=THREE[2].number, id="copy")
    asks = b("2026-11-16", None, number="", asks=True)
    assert states([*THREE, copy, asks], NOV, "2026-12-02") == ["missing"]


def test_copies_dont_make_a_vendor_monthly():
    """One bill sent again and again is one bill."""
    again = [b(day, 1210, number="BC-77", id=day) for day in ("2026-08-15", "2026-09-14", "2026-10-15")]
    again = [Bill(**{**one.__dict__, "dated": date(2026, 8, 15)}) for one in again]
    assert look(again, NOV, "2026-12-02") == []


def test_a_new_number_for_the_same_account_each_month_isnt_a_copy():
    account = [b(day, 88.5, number="ACCT-9", id=day) for day in ("2026-08-15", "2026-09-15", "2026-10-15")]
    assert states(account, NOV, "2026-12-02") == ["missing"]
    assert look([*account, b("2026-11-15", 88.5, number="ACCT-9", id="nov")], NOV, "2026-12-02") == []


def test_a_final_bill_ends_it():
    assert look([*THREE[:2], b("2026-10-15", 1240, ends=True)], NOV, "2026-12-02") == []


def test_a_vendor_with_two_names_is_one():
    known = [b("2026-08-15", vendor="Harbor Steel", goes_by={"harbor steel", "@harborexample"}), b("2026-09-15", vendor="Harbor Steel", goes_by={"harbor steel", "@harborexample"}),
             b("2026-10-15", vendor="Harbor Steel", goes_by={"harbor steel", "@harborexample"})]
    by_place = b("2026-11-15", vendor="HS Billing Desk", goes_by={"hs billing desk", "@harborexample"})
    longer = b("2026-11-15", vendor="Harbor Steel Supply", goes_by={"harbor steel supply", "@otherexample"})
    for one in (by_place, longer):
        assert look([*known, one], NOV, "2026-12-02") == []


def other(day, names, *, unread="", statement=False, subject="Hello"):
    return {"id": "x", "day": date.fromisoformat(day), "received_at": f"{day}T15:00:00+00:00", "goes_by": frozenset(names), "unread": unread, "statement": statement, "subject": subject}


OWN = {"brightline cleaning", "@brightlineexample"}


@pytest.mark.parametrize(("others", "said"), [
    ([other("2026-11-16", OWN, unread="scan0031.pdf")], "A file they sent on Nov 16 couldn't be read"),
    ([other("2026-11-16", OWN, statement=True)], "They sent a statement on Nov 16"),
    ([other("2026-11-16", OWN, subject="Your invoice is ready")], "They wrote on Nov 16"),
])
def test_what_may_be_the_bill_is_said_and_not_called_missing(others, said):
    (found,) = look(THREE, NOV, "2026-12-02", others=others)
    assert found.state == "unsure" and found.why.startswith(said)


def test_their_other_mail_doesnt_matter():
    assert states(THREE, NOV, "2026-12-02", others=[other("2026-11-16", OWN, subject="Holiday hours")]) == ["missing"]


def test_another_bill_that_names_them_or_looks_like_theirs():
    via = b("2026-11-16", 1215, vendor="Paydesk", goes_by={"paydesk"}, paper="paydesk for brightline cleaning invoice 9")
    unknown = b("2026-11-16", 1215, vendor="Vendor not read", goes_by=(), paper="invoice")
    renamed = b("2026-11-16", 1215, vendor="Sparkle Group", goes_by={"sparkle group"}, paper="invoice")
    for one in (via, unknown, renamed):
        assert [found.state for found in look([*THREE, one], NOV, "2026-12-02") if found.vendor.startswith("Bright")] == ["unsure"], one.vendor


def test_a_held_email_of_theirs_leaves_them_out_and_says_nothing():
    assert look(THREE, NOV, "2026-12-02", held=[(date(2026, 11, 16), frozenset(OWN))]) == []


def test_mail_that_stops_before_the_day_or_has_a_gap_around_it():
    until = [date(2026, 1, 1) + timedelta(days=n) for n in range(317)]  # Nov 13
    assert states(THREE, NOV, "2026-12-20", days=until) == ["waiting"]
    gap = [*until, date(2026, 12, 19)]
    assert states(THREE, NOV, "2026-12-20", days=gap) == ["unsure"]


def test_not_a_bill():
    mine = [Bill(**{**one.__dict__, "not_bill": True}) for one in THREE]
    assert look(mine, NOV, "2026-12-02") == []
    marked = Bill(**{**b("2026-11-15").__dict__, "not_bill": True})
    (found,) = look([*THREE, marked], NOV, "2026-12-02")
    assert found.state == "unsure" and "not a bill" in found.why


def test_bills_before_that_had_no_day_make_it_no_monthly_vendor():
    jobs = [b("2026-05-03", 1200), b("2026-05-27", 1200), b("2026-06-04", 1200), b("2026-07-02", 1200)]
    assert look([*jobs, *THREE], NOV, "2026-12-02") == []


def test_statements_have_their_own_day():
    sent = [Bill(**{**b(day, None, number="").__dict__, "statement": True, "key": "email"}) for day in ("2026-08-03", "2026-09-02", "2026-10-02")]
    assert states(sent, NOV, "2026-12-02", statement=True) == ["missing"]
    assert states(sent, NOV, "2026-12-02") == []


def test_the_day_is_the_one_they_all_come_nearest_to():
    found = rhythm([b("2026-08-14"), b("2026-09-15"), b("2026-10-16")])
    assert found is not None and found.due == date(2026, 11, 15) and found.late == 1
