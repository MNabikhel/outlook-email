"""Early-payment discounts (discounts.py): what a bill says you may take off for paying early, and by when. A day or a
figure that isn't sure is never shown as if it were."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import bills, discounts, fraud, invoices, services, today
from controller_inbox import store as store_module
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from helpers import in_time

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


def test_the_pages_say_it(store, settings, monkeypatch):
    from fastapi.testclient import TestClient

    from controller_inbox import services
    from controller_inbox.web import create_app
    from helpers import PAGE

    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: TODAY)  # the pages' today, whatever day it is run
    email = _bill(store, settings, "HP-100", "Terms: 2% 10, net 30\nInvoice date: " + f"{TODAY - timedelta(days=5):%B %d, %Y}" + "\nTotal due: $2,000.00", days=0)
    with TestClient(create_app(settings)) as client:
        for url in ("/", "/bills", f"/inbox/{email.id}"):
            assert "Up to $40.00 off (2%)" in client.get(url).text, url
        assert client.get("/api/bills", headers=PAGE).json()["discounts"]["count"] == 1
        assert client.get("/api/focus", headers=PAGE).json()["today"]["discounts"]["rows"]


# Found by trying to fool it -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, saving",
    [
        ("Pay by December 28 and take €1.234,50 off.", 1234.5),
        ("Pay by December 28 and take €84,50 off.", 84.5),
        ("Pay by December 26 and take EUR 40.00 off.", 40.0),
        ("Pay by December 26 and take 40,00 € off.", 40.0),
    ],
)
def test_a_figure_is_read_as_it_is_written(text, saving):
    assert read(text, total=20000.0).saving == saving


@pytest.mark.parametrize(
    "text",
    [
        "2/10, 1/20, n/30",
        "3/10 2/15 net 30",
        "2/10, 1/30, n/45",
        "Subtotal $2,000.00\nLess 2% prompt payment discount -$40.00\nTotal due $1,960.00\nTerms: 2% 10 net 30",
        "Early payment discount ($40.00)\nTerms: 2% 10 net 30",
        "We no longer offer 2% 10 net 30.",
        "2% 10 net 30 does not apply to this invoice.",
        "Terms: 2% 10 net 30 (not applicable to this invoice)",
        "Previously our terms were 2% 10 net 30; effective January they are net 30.",
        "You may not take a 2% discount if paid within 10 days",
        "Pay online by December 31 and save $5.00 in processing fees.",
        "Pay by December 26 and save 10% on our service plan.",
        "Sign the quote and pay by December 26 to get 10% off.",
        "Pay your deposit by December 26 and take 5% off the remaining balance.",
        "Please deduct $100.00 credit when paying by December 30.",
        "Page 1/10 net 30",
        "Qty 2/10 Net 30",
        "Ship date 2/10 Net 30",
        "PO 4411 rev 2/10 net 45",
        "Markup 5% 12 net 30",
    ],
)
def test_more_that_is_no_offer(text):
    assert read(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Terms: 2% 10 net 30 ROG",
        "2% 10 net 30 from receipt of goods",
        "2% 10 net 30, days counted from delivery",
        "2% 10 net 30 from date of shipment",
        "2% 10 net 30 from end of month",
    ],
)
def test_days_counted_from_something_else_give_no_day(text):
    offer = read(text)
    assert offer is None or offer.day is None


def test_on_or_before_is_that_day():
    assert read("Pay on or before December 26 and take 2% off.").day == date(2026, 12, 26)


@pytest.mark.parametrize(
    "text, day",
    [
        ("A 2% discount may be deducted if paid within 10 days.", date(2026, 12, 24)),
        ("A 2% discount will be applied if paid within 10 days.", date(2026, 12, 24)),
        ("A 2% discount can be taken if paid within 10 days.", date(2026, 12, 24)),
        ("Save $40 if you pay within 10 days.", date(2026, 12, 24)),
        ("Early payment discount: $40.00 if paid by 12/26", date(2026, 12, 26)),
        ("2% early payment discount, expires 12/26/2026", date(2026, 12, 26)),
        ("2% discount if payment is received by Saturday, December 26.", date(2026, 12, 26)),
        ("Pay by 26th December 2026 to receive a 2% discount.", date(2026, 12, 26)),
        ("2% discount if paid within ten (10) days", date(2026, 12, 24)),
        ("2%10NET30", date(2026, 12, 24)),
        ("2%-10 Net 30", date(2026, 12, 24)),
        ("2% - 10 days, Net 30", date(2026, 12, 24)),
        ("2,5% discount if paid within 10 days", date(2026, 12, 24)),
        ("Amount if paid by 12/24/2026: $1,960.00", date(2026, 12, 24)),
        ("Disc. Date: 12/30/2026\nDisc. Amt: $40.00", date(2026, 12, 30)),
    ],
)
def test_common_ways_of_saying_it(text, day):
    offer = read(text)
    assert offer is not None and offer.day == day


def test_terms_in_an_earlier_email_quoted_below_are_not_this_bills(store, settings):
    body = "Total due: $2,000.00\nDue date: January 17, 2027\n\nFrom: AP <ap@harbor.example>\nSent: December 1, 2026\nSubject: Invoice HP-1\n\nTerms: 2% 10, net 30"
    _bill(store, settings, "HP-200", body)
    assert not _offers(store, settings)[1]["HP-200"]


@pytest.mark.parametrize(
    "text",
    [
        "Our 2% 10 net 30 terms have been discontinued.",
        "2% 10 net 30 terms do not apply to this invoice.",
        "Previous terms were 2% 10 net 30; current terms are net 15.",
        "Our former terms were 2% 10 net 30.",
    ],
)
def test_withdrawn_terms_are_no_offer(text):
    assert read(text) is None


def _mail(store, settings, key, body, *, sender="ap@harbor.example", name="Harbor Packaging", subject="Note", days=1):
    raw = RawMessage(
        id=key, subject=subject, sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=days),
        body_text=body, body_preview="", has_attachments=False, attachments=[], internet_message_id=f"<{key}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


def _none_left(store, settings):
    found = bills.board(store, settings, TODAY)
    assert found["discounts"]["count"] == 0, found["discounts"]
    assert all(not bill["discount"] for group in found["groups"] for bill in group["bills"])


def test_no_hurry_while_the_vendor_has_held_mail(store, settings):
    _bill(store, settings, "HP-100")
    held = _mail(store, settings, "h1", "Our bank details have changed. Please wire all outstanding payments to the new account today. Keep this confidential.", subject="Updated wiring instructions")
    assert fraud.attachments_locked(held), "the fixture must be held"
    _none_left(store, settings)


@pytest.mark.parametrize(
    "key, sender, name, body",
    [
        ("p1", "sam@ourco.example", "Sam Reyes", "HP-100 has been paid."),
        ("p2", "sam@ourco.example", "Sam Reyes", "We paid HP-100 yesterday, check 4471."),
        ("p3", "ap@harbor.example", "Harbor Packaging", "We received your payment of $2,000.00 for HP-100. Paid in full."),
        ("p4", "ap@harbor.example", "Harbor Packaging", "Invoice HP-100 has been voided. Please disregard it."),
    ],
)
def test_no_offer_on_a_bill_someone_says_is_paid_or_void(store, settings, key, sender, name, body):
    _bill(store, settings, "HP-100")
    _mail(store, settings, key, body, sender=sender, name=name, subject="RE: Invoice HP-100")
    _none_left(store, settings)


def test_no_offer_in_the_open_email_once_done(store, settings):
    email = _bill(store, settings, "HP-100")
    services.mark_done(store, email.id, True)
    assert all(not bill["discount"] for bill in bills.paying(store, settings, email, TODAY))


def test_a_bill_put_away_is_not_on_today(store, settings):
    from controller_inbox import today as today_page

    email = _bill(store, settings, "HP-100")
    store.set_later(email.id, "2027-01-05")
    assert today_page.discounts_soon(store, settings, TODAY)["rows"] == []


def _by_email(store, settings):
    found = bills.board(store, settings, TODAY)
    return {bill["id"]: bill for group in found["groups"] for bill in group["bills"]}


def test_paid_takes_the_offer_off_every_bill_with_that_number(store, settings):
    _bill(store, settings, "HP-100", days=7)
    _bill(store, settings, "HP-100", TERMS.replace("2,000", "3,000"), days=6)
    _mail(store, settings, "p1", "HP-100 has been paid.", sender="sam@ourco.example", name="Sam Reyes", subject="RE: Invoice HP-100")
    _none_left(store, settings)


@pytest.mark.parametrize(
    "body",
    [
        "We received a partial payment of $1,000.00 for HP-100.",
        "We have received your partial payment on invoice HP-100.",
        "We received a payment of $500.00 toward HP-100.",
    ],
)
def test_no_offer_on_a_bill_partly_paid(store, settings, body):
    _bill(store, settings, "HP-100")
    _mail(store, settings, "p1", body, subject="RE: Invoice HP-100")
    _none_left(store, settings)


@pytest.mark.parametrize(
    "body",
    [
        "We have not received your payment for HP-100.",
        "We haven't received a payment for HP-100 yet.",
        "We do not accept partial payments on HP-100.",
    ],
)
def test_an_offer_stays_while_no_payment_came(store, settings, body):
    _bill(store, settings, "HP-100")
    _mail(store, settings, "p1", body, subject="RE: Invoice HP-100")
    assert _by_email(store, settings)["b-HP-100-7"]["discount"]


def test_no_hurry_to_pay_one_that_may_be_paid_already(store, settings, monkeypatch):
    # Marked done on the test's own day, before the reminder below comes, whatever day the test runs.
    class Then(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(store_module, "datetime", Then)
    first = _bill(store, settings, "HP-100", days=7)
    services.mark_done(store, first.id, True)
    _bill(store, settings, "HP-100", days=-2, subject="Reminder: invoice HP-100")  # came after it was marked done
    again = _by_email(store, settings)["b-HP-100--2"]
    assert again["counted"] and "check it isn't paid already" in again["note"]
    _none_left(store, settings)


def test_another_vendors_done_number_takes_no_offer_off(store, settings):
    other = _bill(store, settings, "1001", sender="ap@cedar.example", name="Cedar Supply", days=7)
    services.mark_done(store, other.id, True)
    _bill(store, settings, "1001", days=-2)
    assert _by_email(store, settings)["b-1001--2"]["discount"]


def test_an_earlier_day_the_offer_expires_is_the_last_day():
    offer = read("Pay within 10 days and save 2%. Offer expires 12/17/2026.")
    assert offer and offer.day == date(2026, 12, 17) and offer.printed
    for text in ("2% 10, net 30. This discount offer is valid until December 17, 2026.", "Pay within 10 days and save 2%. The discount expires on 12/17/2026."):
        assert read(text).day == date(2026, 12, 17), text


@pytest.mark.parametrize("more", [
    "This quote expires 12/17/2026.",
    "Our holiday offer on new pallets ends 12/17/2026.",
    "Offer expires 12/30/2026.",
])
def test_another_days_end_does_not_move_the_last_day(more):
    plain = read("Pay within 10 days and save 2%.")
    assert read(f"Pay within 10 days and save 2%. {more}").day == plain.day


# A PDF and many mail programs break a long sentence over two lines. Made-up bills.
@pytest.mark.parametrize(
    "text",
    [
        "A 2% discount of $160.00 applies if paid by December\n24, 2026.",
        "A 2% discount of $160.00 applies if paid by\nDecember 24, 2026.",
        "A 2% discount of $160.00 applies\nif paid by December 24, 2026.",
        "A 2% discount of $160.00 applies if paid\nby December 24, 2026.",
    ],
)
def test_a_sentence_broken_over_two_lines_is_read_as_one(text):
    offer = read(f"Total: $8,000.00\n{text}\nThank you", total=8000.0)
    assert offer.saving == 160.0 and offer.pct == 2 and offer.day == date(2026, 12, 24)


def test_a_broken_sentence_that_takes_the_offer_back_is_no_offer():
    assert read("A 2% discount applies if paid by December 24, 2026 does\nnot apply to this invoice.", total=8000.0) is None


def test_two_lines_of_their_own_stay_two():
    offer = read("Pay by December 26 and take $84.00 off\nLate fee of 1.5% applies after January 13, 2027", total=4200.0)
    assert offer.saving == 84.0 and offer.day == date(2026, 12, 26)


def test_the_discount_is_not_the_bills_total():
    from controller_inbox.extract import extract_fields

    fields = extract_fields("INVOICE AC-4417\nA 2% discount of $160.00 applies if paid by December 24, 2026.", as_of=RECEIVED)
    assert fields.payable is None and fields.primary_amount != 160.0


def test_todays_line_does_not_work_out_the_bills_for_mail_that_only_has_a_date(store, settings, monkeypatch):
    """"12/10/2026" has "/10" in it, one of the words a discount could be said with: the words alone don't tell."""
    plain = "Invoice DT-1\nInvoice date: 12/10/2026\nOur office moved.\nAmount due: $100.00\n"
    _bill(store, settings, "DT-1", plain)
    worked = []
    real = bills.board
    monkeypatch.setattr(bills, "board", lambda *a, **k: worked.append(1) or real(*a, **k))
    assert today.discounts_soon(store, settings, TODAY) == {"rows": [], "more": 0}
    assert not worked


def test_one_bills_date_is_read_once_however_often_it_is_asked(monkeypatch):
    reads = []
    real = invoices._one_row_tables
    monkeypatch.setattr(invoices, "_one_row_tables", lambda text: reads.append(1) or real(text))
    text = "Invoice OD-1\nInvoice date: 12/10/2026\nAmount due: $1.00\n"
    for _ in range(3):
        assert invoices.invoice_date(text, RECEIVED, "OD-1") == date(2026, 12, 10)
    assert len(reads) == 1


def test_hidden_words_inside_an_offer_do_not_take_it_off_today(store, settings):
    import io

    import docx

    from controller_inbox.models import RawAttachment

    page = docx.Document()
    for line in ("Harbor Packaging", "INVOICE", "Invoice number: HW-1", "Invoice date: December 20, 2026", "Amount due: $1000.00", "Due date: January 19, 2027"):
        page.add_paragraph(line)
    offer = page.add_paragraph("2% discount if paid by ")
    offer.add_run(" (old) ").font.hidden = True
    offer.add_run("December 26")
    held = io.BytesIO()
    page.save(held)
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    file = RawAttachment(id="f", filename="invoice.docx", content_type=kind, size_bytes=len(held.getvalue()), content=held.getvalue())
    process_message(RawMessage(
        id="hw", subject="Invoice HW-1", sender_name="Harbor Packaging", sender_email="ap@harbor.example", received_at=NOW - timedelta(hours=3), body_text="See attached.",
        body_preview="", has_attachments=True, attachments=[file], internet_message_id="<hw@x>",
    ), store, settings, now=NOW)
    assert [bill["discount"]["day"] for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]] == ["2026-12-26"]
    assert len(today.discounts_soon(store, settings, TODAY)["rows"]) == 1


def test_a_line_that_says_discount_over_and_over_is_looked_at_in_time():
    def look(times):
        for text in ("Discount " * times, "less " + "discount " * times, "discount ($" * times):
            assert not discounts._ALREADY_OFF.search(text)

    in_time(look, 2_000, 0.5)


@pytest.mark.parametrize(
    ("line", "off"),
    [("Less 2% discount -$40.00", True), ("Discount ($40.00)", True), ("Early discount | discount 2% | - $40.00", True), ("less discount $40.00", True),
     ("Less: discount, trade discount $ 1,040.00 ", True), ("2% discount if paid by June 3", False), ("Discount $40.00 if paid early", False), ("Discounts - $40.00", False)],
)
def test_a_discount_already_taken_off_is_still_seen(line, off):
    assert bool(discounts._ALREADY_OFF.search(f"Subtotal $2,000.00\n{line}\nTotal $1,960.00")) is off
