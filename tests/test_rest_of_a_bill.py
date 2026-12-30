"""A mail that asks for the rest of a bill and names no invoice: what is left is counted once when it is certain which
bill is meant, and both are kept with a word to check when it isn't."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)
PAID = "Thank you for your payment of $400.00. The remaining balance is $600.00. Please pay by January 5."
CHECK = "They give $600.00 as the balance: check which holds"
PART_PAID = "Part paid: what is left is on the one of Dec 20: not added up"


def mail(store, settings, id, days, subject, body, sender="ar@elmsupply.example", name="Elm Supply"):
    at = NOW - timedelta(days=days)
    process_message(RawMessage(
        id=id, subject=subject, sender_name=name, sender_email=sender, received_at=at, body_text=body, body_preview="", has_attachments=False,
        attachments=[], internet_message_id=f"<{id}@rest.example>",
    ), store, settings, now=at)


def bill(store, settings, id="whole", number="INV-1001", amount="$1,000.00", days=10, **who):
    mail(store, settings, id, days, f"Invoice {number}", f"Invoice number: {number}\nAmount due: {amount}\nDue date: January 5, 2027\n", **who)


def rest(store, settings, said, id="rest", days=2, subject="Your account", **who):
    mail(store, settings, id, days, subject, f"Hi,\n\n{said}\n\nThanks,\nPat\nElm Supply", **who)


def page(store, settings):
    board = bills.board(store, settings, TODAY)
    return board["totals"], {one["id"]: (one["counted"], one["note"]) for group in board["groups"] for one in group["bills"]}


@pytest.mark.parametrize("said", [
    PAID,
    "Thank you for your payment of $400. The remaining balance is $600. Please pay by January 5.",
    "The remaining balance on your $1,000.00 invoice is $600.00. Please pay by January 5.",
])
def test_the_rest_of_one_known_bill_is_counted_once(store, settings, said):
    bill(store, settings)
    rest(store, settings, said)
    assert page(store, settings) == (["$600.00"], {"whole": (False, PART_PAID), "rest": (True, "")})


@pytest.mark.parametrize("said, subject", [
    ("The remaining balance is $600.00. Please pay by January 5.", "Your account"),
    (PAID.replace("$400.00", "$300.00"), "Your account"),  # the sums don't fit
    (PAID.replace("$400.00", "$400.00 for job 2231"), "Your account"),
    (PAID + " This is for the November rent.", "Your account"),
    (PAID, "Kitchen remodel balance"),
])
def test_when_unclear_both_stay_and_say_to_check(store, settings, said, subject):
    bill(store, settings)
    rest(store, settings, said, subject=subject)
    assert page(store, settings) == (["$1,600.00"], {"whole": (True, CHECK), "rest": (True, CHECK)})


OF = "Thank you for your payment of $400.00"


@pytest.mark.parametrize("said", [
    f"{OF} (Henderson house). The remaining balance is $600.00.",
    "Henderson house: thank you for your payment of $400.00. The remaining balance is $600.00.",
    f"{OF} toward the generator. The remaining balance is $600.00.",
    f"{OF}. The remaining balance is $600.00 for generator parts.",
    f"{OF}.\n\nPump repair\nThe balance is $600.00. Please pay by January 5.",
    f"{OF}. The remaining balance is $600.00. Please pay by January 5.\nJob: Henderson house",
    f"{OF} on last month's invoice. The remaining balance is $600.00.",
    f"{OF} on 11/02. The remaining balance is $600.00.",  # five weeks before the bill came
])
def test_other_work_or_an_earlier_payment_never_takes_the_bill_off(store, settings, said):
    bill(store, settings)
    rest(store, settings, said)
    assert page(store, settings) == (["$1,600.00"], {"whole": (True, CHECK), "rest": (True, CHECK)})


@pytest.mark.parametrize("said", [
    f"{OF} on December 15. The remaining balance is $600.00.",
    "Your check for $400.00 was received and applied to your account. The remaining balance is $600.00.",
])
def test_the_same_said_in_other_plain_words_is_still_the_rest(store, settings, said):
    bill(store, settings)
    rest(store, settings, said)
    assert page(store, settings)[0] == ["$600.00"]


def test_the_work_the_bill_itself_names_is_no_other_work(store, settings):
    bill(store, settings, amount="$1,000.00\nJob: Henderson house")
    rest(store, settings, f"{OF} for the Henderson house. The remaining balance is $600.00.")
    assert page(store, settings)[0] == ["$600.00"]


def test_two_bills_it_could_be_the_rest_of_both_stay(store, settings):
    bill(store, settings)
    bill(store, settings, "other", "INV-1002", days=9)
    rest(store, settings, PAID)
    assert page(store, settings) == (["$2,600.00"], {"whole": (True, ""), "other": (True, ""), "rest": (True, CHECK)})


def test_the_payment_tells_which_of_two_bills(store, settings):
    bill(store, settings)
    bill(store, settings, "other", "INV-1002", "$750.00", days=9)
    rest(store, settings, PAID)
    assert page(store, settings)[0] == ["$1,350.00"]


@pytest.mark.parametrize("who", [
    {"sender": "ar@firsupply.example", "name": "Fir Supply"},
    {"days": 12},  # it came before the bill
])
def test_another_sender_or_an_earlier_mail_is_a_bill_of_its_own(store, settings, who):
    bill(store, settings)
    rest(store, settings, PAID, **who)
    assert page(store, settings) == (["$1,600.00"], {"whole": (True, ""), "rest": (True, "")})


def test_one_address_that_sends_for_many_vendors_joins_only_the_same_one(store, settings):
    shared = "quickbooks@notification.intuit.com"
    bill(store, settings, sender=shared, name="Elm Supply")
    rest(store, settings, PAID, sender=shared, name="Oak Plumbing")
    assert page(store, settings)[0] == ["$1,600.00"]


def test_a_new_charge_is_not_the_rest(store, settings):
    bill(store, settings)
    rest(store, settings, "For the December gutter cleaning you owe $600.00. Please pay by January 5.")
    assert page(store, settings)[0] == ["$1,600.00"]


def test_the_whole_bill_does_not_come_back_when_the_rest_is_marked_done(store, settings):
    bill(store, settings)
    rest(store, settings, PAID)
    services.mark_bill(store, settings, "rest", "email", "done", TODAY)
    totals, rows = page(store, settings)
    assert totals == [] and rows["whole"] == (False, f"{PART_PAID.partition(':')[0]}: what is left is on the one of Dec 20, which you marked done: not added up")


def test_dinars_too(store, settings):
    bill(store, settings, amount="KWD 100.500")
    rest(store, settings, "Thank you for your payment of KWD 40.250. The remaining balance is KWD 60.250. Please pay by January 5.")
    assert page(store, settings)[0] == ["KWD 60.250"]


def test_a_hold_on_the_bill_is_on_the_rest_of_it_too(store, settings):
    from test_pay_word import MARCUS, _mail

    bill(store, settings)
    _mail(store, settings, "stop", "Payment", "Please hold payment on INV-1001 until they fix the delivery.", sender=MARCUS, days=9)
    rest(store, settings, PAID)
    board = bills.board(store, settings, TODAY)
    rows = {one["id"]: one for group in board["groups"] for one in group["bills"]}
    assert rows["rest"]["hold"] and board["totals"] == []
