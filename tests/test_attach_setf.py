"""Faults found on a set of made-up bills the reading had not seen: a photo's wide comma, and an order that says not to pay it."""

from datetime import date

from controller_inbox import ocr, to_pay

TODAY = date(2026, 12, 22)


def test_wide_punctuation_from_a_photo_is_read_as_plain():
    assert ocr._polish("Date: December 11，2026") == "Date: December 11, 2026"
    assert ocr._polish("Terms：net 30；Total $12．50") == "Terms:net 30;Total $12.50"


def test_an_order_that_says_not_to_pay_from_it_is_nothing_to_pay():
    order = "ORDER CONFIRMATION\nOrder no. SO-1\nOrder value $355.00\nDo not pay from this document. An invoice will follow on dispatch."
    assert to_pay.answer(order, 355.0, TODAY).settled
    assert to_pay.nothing_owed_on_paper("order.pdf", order, "Order SO-1 confirmed", "Thanks for your order.")


def test_a_bill_that_holds_part_back_is_still_owed():
    for words in ("INVOICE\nTotal due $355.00\nDo not pay before January 5.", "INVOICE\nTotal due $355.00\nDo not pay from this account after June; see the new terms."):
        assert not to_pay.answer(words, 355.0, TODAY).settled
