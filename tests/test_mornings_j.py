"""Holds that reached too far: "hold all ... payments", "pay part and hold the rest", a sum with no number."""

import pytest

from test_pay_word import _bill, _mail, _page

RENTAL = ("Harbor Rental", "ar@harbor.example")
STEEL = ("Harbor Steel", "ar@harborsteel.example")


def _three(store, settings):
    _bill(store, settings, "55163", "400.00", sender=RENTAL)
    _bill(store, settings, "55164", "250.00", sender=RENTAL)
    _bill(store, settings, "9001", "700.00", sender=STEEL)


def _held(store, settings):
    found, rows = _page(store, settings)
    return sorted(number for number, bill in rows.items() if bill["hold"]), len(found["asks"])


@pytest.mark.parametrize("words", [
    "Please hold all Harbor payments until I get their certificate.",  # two vendors are Harbor
    "We usually hold all Harbor Rental payments.",
    "We usually hold all Harbor Rental payments at month end.",
    "Hold all payments on the Harbor Rental View job.",
    "Hold the Harbor Rental check for all the June work.",
    "Hold all Harbor Rental payments over $1,000.",
    "Hold off on Harbor Rental for any damaged equipment.",
])
def test_all_of_one_vendor_is_held_only_when_the_words_say_just_that(store, settings, words):
    _three(store, settings)
    _mail(store, settings, "stop", "RE: rentals", words)
    held, _asked = _held(store, settings)
    assert held == [], words


@pytest.mark.parametrize("words", [
    "Please hold all Harbor Rental payments until I get their certificate.",
    "Hold all payments to Harbor Rental for now.",
    "Put all of Harbor Rental's invoices on hold.",
    "Don't pay Harbor Rental anything until Friday.",
    "Do not release any Harbor Rental checks.",
])
def test_all_of_one_vendor_is_held_without_asking(store, settings, words):
    _three(store, settings)
    _mail(store, settings, "stop", "RE: rentals", words)
    assert _held(store, settings) == (["55163", "55164"], 0), words


def _concrete(store, settings):
    _bill(store, settings, "TCC-20418", "6,315.00")
    _bill(store, settings, "TCC-20533", "900.00")
    _bill(store, settings, "TCC-20600", "500.00")


@pytest.mark.parametrize("words", [
    "Pay TCC-20418 and hold the rest, including the $500.00 one.",
    "Pay TCC-20418 but hold the others, the $500.00 one too.",
    "Pay TCC-20418 and hold the rest of the invoices under $1,000.00.",
    "Pay the $500.00 one and TCC-20418, and hold the rest.",
])
def test_the_bill_to_be_paid_is_not_the_one_held(store, settings, words):
    _concrete(store, settings)
    _mail(store, settings, "word", "Concrete", words)
    assert "TCC-20418" not in _held(store, settings)[0], words


@pytest.mark.parametrize("words", [
    "On TCC-20418 pay $4,000.00 only and hold the rest.",
    "Pay $4,000.00 of TCC-20418 and hold the rest.",
    "Pay part of TCC-20418 and hold the rest.",
])
def test_part_to_be_paid_holds_that_bill_and_says_part_is_still_to_pay(store, settings, words):
    _concrete(store, settings)
    _mail(store, settings, "word", "Concrete", words)
    assert _held(store, settings) == (["TCC-20418"], 0), words
    assert "pay that part yourself" in _page(store, settings)[1]["TCC-20418"]["hold"]["line"]


def test_a_sum_two_bills_share_is_not_shown_on_either(store, settings):
    falcon = ("Falcon Roofing", "office@falconroof.example")
    _bill(store, settings, "FR-RET-01", "23,780.00", sender=falcon)
    _bill(store, settings, "FR-12", "23,780.00", sender=falcon)
    _mail(store, settings, "word", "Falcon retainage approved", "Falcon retainage release of $23,780.00 is approved. OK to pay.", days=2)
    assert [bill["wrote"] for bill in _page(store, settings)[1].values()] == [None, None]


@pytest.mark.parametrize("words", [
    "No action required today, but send the report Friday.",
    "No action required today, just send the report Friday.",
    "No further action required except to send the report Friday.",
])
def test_no_action_required_but_something_is_asked_is_still_a_task(words):
    from test_mornings_b import tasks

    assert [item.source for item in tasks("Report", words)] == ["body"], words


def test_a_bill_question_that_mentions_a_change_order_is_still_answered_from_the_bills():
    from controller_inbox import bills_asked

    for question in ("Can I pay CO #5?", "Is CO#5 ok to pay?"):
        assert bills_asked.kind_of(question), question


def test_a_file_put_on_the_shared_drive_is_not_a_missing_one():
    from controller_inbox.extract import ATTACHMENT_MENTION_RE
    from controller_inbox.mail_asks import without_your_file

    assert not ATTACHMENT_MENTION_RE.search(without_your_file("I attached it to the shared drive."))


def test_the_vendor_sent_the_rest_lifts_the_hold_and_we_sent_the_rest_does_not(store, settings):
    ferro = ("Ferro Metals", "ar@ferro.example")
    _bill(store, settings, "90211", "900.00", sender=ferro)
    _mail(store, settings, "stop", "Ferro", "Please hold invoice 90211 until Ferro sends the certificates.", days=3)
    _mail(store, settings, "word", "Ferro", "We sent the rest. Invoice 90211 is OK to pay.", days=2)
    assert _held(store, settings)[0] == ["90211"]
    _mail(store, settings, "over", "Ferro", "Ferro sent the rest. Invoice 90211 is OK to pay.", days=1)
    assert _held(store, settings)[0] == [] and _page(store, settings)[1]["90211"]["ok"]
