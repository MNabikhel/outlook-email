"""Early-payment discounts (discounts.py): what a bill says you may take off for paying early, and by when. A day or a
figure that isn't sure is never shown as if it were."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, discounts, services
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message

RECEIVED = date(2026, 12, 15)
DATED = date(2026, 12, 14)


def read(text, *, total=2000.0, dated=DATED, received=RECEIVED):
    return discounts.read(text, received=received, dated=dated, total=total)


@pytest.mark.parametrize(
    "text",
    [
        "Terms: 2% 10, net 30",
        "Terms 2%/10 net 30",
        "Payment terms: 2% 10 Net 30",
        "Terms: 2/10, n/30",
        "2/10 net 30",
        "A 2% discount applies if paid within 10 days.",
        "Take a 2% discount for payment within 10 days of the invoice date.",
        "2% discount if paid within 10 days",
    ],
)
def test_terms_count_from_the_date_the_invoice_prints(text):
    offer = read(text)
    assert offer.pct == 2 and offer.day == date(2026, 12, 24) and not offer.printed
    assert offer.up_to and offer.saving == 40.0
    assert "Dec 14" in offer.how
    assert offer.quote in " ".join(text.split())


def test_without_the_invoice_date_no_day_is_given():
    offer = read("Terms: 2% 10 net 30", dated=None)
    assert offer.pct == 2 and offer.day is None
    assert "date" in offer.how


def test_days_from_receipt_count_from_the_day_it_came():
    offer = read("2% discount if paid within 10 days of receipt.", dated=None)
    assert offer.day == date(2026, 12, 25) and "came" in offer.how


def test_days_from_delivery_give_no_day():
    assert read("2% discount if paid within 10 days of delivery.").day is None


def test_a_day_of_the_next_month():
    assert read("Terms: 2% 10th prox, net 25th").day == date(2027, 1, 10)
    assert read("2% 10th of the following month, net 30").day == date(2027, 1, 10)


def test_end_of_month_terms_give_no_day():
    assert read("Terms 2% 10 EOM, net 30").day is None


@pytest.mark.parametrize(
    "text",
    [
        "Pay by December 26 and take $84.00 off.",
        "Deduct $84.00 if paid by 12/26/2026.",
        "Save $84.00 if paid by Dec 26, 2026",
        "A discount of $84.00 applies if payment is received before December 27, 2026.",
    ],
)
def test_a_printed_day_and_figure(text):
    offer = read(text, total=4200.0)
    assert offer.saving == 84.0 and not offer.up_to
    assert offer.day == date(2026, 12, 26) and offer.printed


def test_the_figure_to_pay_if_early():
    offer = read("Pay $1,960.00 if paid by December 30. After that pay $2,000.00.")
    assert offer.saving == 40.0 and not offer.up_to and offer.day == date(2026, 12, 30)


def test_labelled_discount_date_and_amount():
    offer = read("Discount date: 12/30/2026\nDiscount amount: $24.00", total=1200.0)
    assert offer.saving == 24.0 and offer.day == date(2026, 12, 30)


def test_the_printed_day_goes_before_the_counted_one():
    offer = read("Terms: 2% 10 net 30. Pay by December 28 to take the 2% discount.")
    assert offer.day == date(2026, 12, 28) and offer.printed and offer.pct == 2


@pytest.mark.parametrize(
    "text",
    [
        "A late fee of 1.5% per month applies after 30 days.",
        "Net 30. 2% interest is charged on overdue balances paid after 10 days.",
        "Take 10% off your next order if you pay by Friday.",
        "No cash discount. Net 30.",
        "No discount allowed if paid within 10 days.",
        "Less discount 10%: -$200.00",
        "Early bird: register and pay by January 5 to save $50 on the conference.",
        "You took a 2% discount that wasn't earned. Please pay the $40.00 within 10 days.",
        "Retainage 10% will be released with the final payment within 30 days.",
        "Sales tax 2% due within 10 days",
        "Net 30",
        "We deducted a 2% discount from payment 1042 sent within 10 days.",
        "3% surcharge if paid by card within 10 days",
        "The 2% discount offer expired; please pay the full amount within 10 days.",
        "Our fiscal 2/10 plan",
    ],
)
def test_what_is_no_offer(text):
    assert read(text) is None


def test_two_different_offers_are_not_guessed_between():
    assert read("Terms: 3% 10, 2% 20, net 30. 3% 10 net 30; 2% 20 net 30") is None
    assert read("Pay by December 26 to save $84.00.\nPay by December 30 to save $84.00.", total=4200.0) is None


def test_the_same_offer_said_twice_is_one():
    offer = read("Terms: 2% 10 net 30\nRemember: 2% 10 net 30.")
    assert offer.pct == 2 and offer.day == date(2026, 12, 24)


def test_a_saving_larger_than_a_tenth_is_not_believed():
    assert read("Pay by December 26 and take $900.00 off.", total=2000.0) is None


def test_no_total_gives_no_worked_out_figure():
    offer = read("Terms: 2% 10 net 30", total=None)
    assert offer.saving is None and offer.day == date(2026, 12, 24)


# On Bills to pay ------------------------------------------------------------------------------------------


TODAY = date(2026, 12, 22)  # a Tuesday
NOW = datetime(2026, 12, 22, 13, 0, tzinfo=timezone.utc)
TERMS = "Invoice date: December 14, 2026\nTerms: 2% 10, net 30\nTotal due: $2,000.00"


def _bill(store, settings, number, body=TERMS, *, sender="ap@harbor.example", name="Harbor Packaging", days=7, subject=""):
    raw = RawMessage(
        id=f"b-{number}-{days}", subject=subject or f"Invoice {number}", sender_name=name, sender_email=sender,
        received_at=NOW - timedelta(days=days), body_text=f"Invoice number: {number}\n{body}", body_preview="",
        has_attachments=False, attachments=[], internet_message_id=f"<{number}-{days}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


def _offers(store, settings, today=TODAY):
    found = bills.board(store, settings, today)
    return found, {bill["invoice"]: bill["discount"] for group in found["groups"] for bill in group["bills"]}


def test_a_bill_says_what_comes_off_and_by_when(store, settings):
    _bill(store, settings, "HP-100")
    found, offers = _offers(store, settings)
    offer = offers["HP-100"]
    assert offer["line"] == "Up to $40.00 off (2%) if paid by Thu Dec 24"
    assert offer["day"] == "2026-12-24" and offer["soon"]
    assert "2% 10, net 30" in offer["quote"]
    assert found["discounts"]["count"] == 1
    assert found["discounts"]["line"] == "1 early-payment discount open, up to $40.00; it ends Thu Dec 24."
    assert "Up to $40.00 off" in bills.as_csv(found)


def test_an_offer_whose_day_has_passed_is_gone(store, settings):
    _bill(store, settings, "HP-100")
    found, offers = _offers(store, settings, date(2026, 12, 25))
    assert offers["HP-100"] is None and found["discounts"]["count"] == 0


def test_the_last_day_is_today(store, settings):
    _bill(store, settings, "HP-100")
    assert _offers(store, settings, date(2026, 12, 24))[1]["HP-100"]["line"].endswith("if paid by today")


def test_no_offer_on_a_bill_that_asks_for_a_call_first(store, settings):
    _bill(store, settings, "HP-101", TERMS + "\nPlease wire it to our new bank account today.")
    found, offers = _offers(store, settings)
    assert not offers.get("HP-101") and found["discounts"]["count"] == 0
    assert all(not bill.get("discount") for bill in found["held"])


def test_one_offer_for_a_bill_sent_twice(store, settings):
    _bill(store, settings, "HP-102", days=7)
    _bill(store, settings, "HP-102", days=6, subject="Again: invoice HP-102")
    assert bills.board(store, settings, TODAY)["discounts"]["count"] == 1


def test_no_offer_on_a_bill_on_hold(store, settings):
    email = _bill(store, settings, "HP-103")
    bill = bills.paying(store, settings, email, TODAY)[0]
    services.mark_paying(store, settings, email.id, bill["key"], "hold", TODAY)
    found, offers = _offers(store, settings)
    assert not offers.get("HP-103") and found["discounts"]["count"] == 0


def test_today_names_the_discounts_that_end_this_week(store, settings):
    from controller_inbox import today as today_page

    _bill(store, settings, "HP-100")
    said = today_page.discounts_soon(store, settings, TODAY)
    assert [row["vendor"] for row in said["rows"]] == ["Harbor Packaging"] and said["more"] == 0
    assert said["rows"][0]["line"] == "Up to $40.00 off (2%) if paid by Thu Dec 24"
    assert today_page.discounts_soon(store, settings, date(2026, 12, 25)) == {"rows": [], "more": 0}


def test_the_pages_say_it(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app
    from helpers import PAGE

    email = _bill(store, settings, "HP-100", "Terms: 2% 10, net 30\nInvoice date: " + f"{date.today() - timedelta(days=5):%B %d, %Y}" + "\nTotal due: $2,000.00", days=0)
    with TestClient(create_app(settings)) as client:
        for url in ("/", "/bills", f"/inbox/{email.id}"):
            assert "Up to $40.00 off (2%)" in client.get(url).text, url
        assert client.get("/api/bills", headers=PAGE).json()["discounts"]["count"] == 1
        assert client.get("/api/focus", headers=PAGE).json()["today"]["discounts"]["rows"]
