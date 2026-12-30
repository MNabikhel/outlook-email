"""An Indian amount is grouped in lakhs ("1,20,000.00"): it is read whole, never as a smaller sum beside it."""

import time
from datetime import date

import pytest

from controller_inbox import plain_bills
from controller_inbox import table_lookup
from controller_inbox.extract import extract_fields, extract_text_from_bytes
from controller_inbox.money import fmt_money, parse_amount, symbol_for

DAY = date(2026, 1, 5)


@pytest.mark.parametrize(
    ("written", "amount"),
    [("₹ 1,20,000.00", 120000.0), ("₹1,20,000", 120000.0), ("Rs. 12,34,567.50", 1234567.5), ("INR 1,20,000.00", 120000.0), ("1,20,000.00", 120000.0)],
)
def test_a_total_due_in_lakhs_is_read_whole(written, amount):
    found = extract_fields(f"Invoice INV-9\nTotal due: {written}\n", as_of=DAY)
    assert found.amounts == [amount]


def test_the_tax_beside_a_total_in_lakhs_is_not_the_only_sum():
    found = extract_fields("Invoice INV-9\nGST: ₹18,305.08\nTotal due: ₹1,20,000.00\n", as_of=DAY)
    assert max(found.amounts) == 120000.0


def test_parse_amount():
    assert parse_amount("₹1,20,000.00") == 120000
    assert parse_amount("(1,20,000)") == -120000


def test_a_column_in_lakhs_adds_up():
    csv = 'Vendor,Amount\nAsha,"₹1,20,000.00"\nBala,"30,000.00"\n'
    found = table_lookup.answer(extract_text_from_bytes("bills.csv", "", csv.encode()), "what is the total amount?")
    assert found and "1,50,000" not in table_lookup.render(found) and "150,000.00" in table_lookup.render(found)


@pytest.mark.parametrize(
    ("first", "second", "total"),
    [("HK$1,200.00", "HK$300.00", "HKD 1,500.00"), ("NZ$ 1,200.00", "NZ$ 300.00", "NZD 1,500.00"), ("R$ 1.200,00", "R$ 300,00", "BRL 1,500.00"),
     ("R 1,200.00", "R 300.00", "ZAR 1,500.00"), ("R1 200,00", "R300,00", "ZAR 1,500.00"), ("RM1,200.00", "RM300.00", "MYR 1,500.00"),
     ("MYR 1,200.00", "MYR 300.00", "MYR 1,500.00"), ("Rs. 1,200.00", "Rs. 300.00", "Rs 1,500.00")],
)
def test_a_typed_column_in_another_currency_adds_up(first, second, total):
    csv = f'Vendor,Amount\nAsha,"{first}"\nBala,"{second}"\n'
    found = table_lookup.answer(extract_text_from_bytes("bills.csv", "", csv.encode()), "what is the total amount?")
    assert found and total in table_lookup.render(found)


def test_room_numbers_and_revisions_are_not_rand():
    csv = "Item,Room,Count\nDesk,R1,2\nChair,RM 101,3\n"
    text = extract_text_from_bytes("rooms.csv", "", csv.encode())
    [table] = table_lookup.tables_in(text)
    assert table.kinds["Room"] == "text"


@pytest.mark.parametrize(
    ("written", "amount", "currency"),
    [("R 1,200.00", 1200.0, "ZAR"), ("R1,200.00", 1200.0, "ZAR"), ("R450.00", 450.0, "ZAR"), ("R 1 200,00", 1200.0, "ZAR"),
     ("RM1,200.00", 1200.0, "MYR"), ("RM 88.50", 88.5, "MYR")],
)
def test_a_total_due_in_rand_or_ringgit_is_read(written, amount, currency):
    found = extract_fields(f"Invoice INV-9\nTotal due: {written}\n", as_of=DAY)
    assert found.amounts == [amount] and found.currency_of(amount) == currency


@pytest.mark.parametrize("words", ["Drawing R1.10 and R2.00", "Meet in RM 101", "Model R 2026", "R 1 200.00", "Ref TR 45.00", "Part R-100"])
def test_revisions_and_rooms_are_no_sum(words):
    assert extract_fields(words, as_of=DAY).amounts == []


def test_yen_has_no_cents():
    assert fmt_money(120000, symbol=symbol_for("JPY")) == "JPY 120,000"
    assert fmt_money(-1200.0, symbol=symbol_for("¥")) == "-¥1,200"
    assert fmt_money(1200.5, symbol="¥") == "¥1,200.50"  # yuan, or a sum worked out: nothing is rounded away
    assert fmt_money(1200, symbol="$") == "$1,200.00"


@pytest.mark.parametrize("unit", ["11,", "111,", "111.", "111 ", "1,11,", "₹11,11", "Total due: 11,"])
def test_a_long_run_of_figures_and_commas_is_read_quickly(unit):
    text = unit * (60000 // len(unit))
    started = time.perf_counter()
    extract_fields(text, as_of=DAY)
    assert time.perf_counter() - started < 8  # it took from half a minute to several


@pytest.mark.parametrize(
    "words",
    ["$25,50,100 gift cards", "Choose $10,25,100 tiers", "Pages 10,12,100 USD", "Total due: $10,12,100", "Codes 10,12,100 apply", "€10,25,100 tiers",
     "Seats $ 10,12,100 USD", "EUR 10,12,100"],
)
def test_a_list_of_numbers_is_no_sum_in_lakhs(words):
    assert extract_fields(words, as_of=DAY).amounts == []
    assert parse_amount("$10,12,100") is None


@pytest.mark.parametrize("words", ["Rs 1,20,000 is due", "INR 1,20,000", "We owe you 1,20,000 INR", "Paid 1,20,000.00 so far, ₹1,20,000", "Total due: 1,20,000", "Total due: INR 1,20,000/-"])
def test_lakhs_with_a_rupee_mark_inr_cents_or_a_total_label(words):
    assert extract_fields(words, as_of=DAY).amounts == [120000.0]


def test_a_column_of_lists_does_not_add_up_as_lakhs():
    csv = 'Item,Amount\nTiers,"$10,12,100"\nCard,$5\n'
    found = table_lookup.answer(extract_text_from_bytes("tiers.csv", "", csv.encode()), "what is the total amount?")
    assert not found or "1,012,105" not in table_lookup.render(found)


@pytest.mark.parametrize(
    ("words", "amounts", "currency"),
    [("Rate R 150.00 per hour. Total due: $150.00", [150.0], "USD"), ("R 1,200.00 USD", [1200.0], "USD"),
     ("Total due: R 150.00 USD", [150.0], "USD"), ("All amounts are in USD.\nTotal due: R 150.00", [150.0], "USD"),
     ("Tax code R 45.00\nTotal due $100.00", [100.0], "USD"), ("Sec. R 12.50 of the code. Total due: €80.00", [80.0], "EUR"),
     ("Version R12.01\nTotal due: 500.00", [500.0], None), ("Total due: R 1,200.00 (about $65.00)", [1200.0, 65.0], "ZAR"),
     ("Please pay R 450.00. Bank fee $5.00", [450.0, 5.0], "ZAR"), ("Amount due: R 450.00", [450.0], "ZAR")],
)
def test_a_bare_r_never_retags_a_sum_marked_otherwise(words, amounts, currency):
    found = extract_fields(words, as_of=DAY)
    assert sorted(found.amounts) == sorted(amounts)
    of_interest = 500.0 if 500.0 in amounts else found.amounts[0] if len(amounts) == 1 else max(amounts)
    assert found.currency_of(of_interest) == ("" if currency in ("USD", None) else currency)  # "" is dollars


@pytest.mark.parametrize("cells", [("R 1,200.00 USD", "USD 300.00"), ("R 1,200.00 USD", "$300.00")])
def test_a_cell_marked_usd_beside_an_r_is_dollars(cells):
    csv = f'Vendor,Amount\nAsha,"{cells[0]}"\nBala,"{cells[1]}"\n'
    found = table_lookup.answer(extract_text_from_bytes("bills.csv", "", csv.encode()), "what is the total amount?")
    assert found is None or "ZAR" not in table_lookup.render(found)


@pytest.mark.parametrize(
    ("words", "amount", "currency"),
    [("We charged ZAR 450.00 and a $5.00 fee", 450.0, "ZAR"), ("MYR 99.00 plus $5.00", 99.0, "MYR")],
)
def test_ringgit_and_codes_written_out_are_kept_beside_dollars(words, amount, currency):
    found = extract_fields(words, as_of=DAY)
    assert amount in found.amounts and found.currency_of(amount) == currency


@pytest.mark.parametrize(
    "words",
    ["The drawings are now Version R12.01. Please pay by October 30.", "Sec. R 12.50 of the code", "Attn RM 12.50", "Form 1040 Schedule R 22.00"],
)
def test_a_lone_r_with_no_label_is_no_money(words):
    assert extract_fields(words, as_of=DAY).amounts == []
    assert plain_bills.in_mail("Work", words, colleague=False, as_of=DAY) is None


@pytest.mark.parametrize(
    ("words", "amount"),
    [
        ("Please pay R 450.00 by October 30.", 450.0), ("Balance due: R450.00. Please remit.", 450.0), ("Please pay R 4,500.00 by October 30.", 4500.0),
        ("Total due: Rs. 1,20,000. Please pay by October 30.", 120000.0), ("We fixed the roof. Total due: \u20b91,20,000.00. Please pay.", 120000.0),
        ("You still owe us INR 1,20,000.00. Please pay.", 120000.0), ("Rs 500 is due. Please pay.", 500.0), ("Please pay Rs.20,000 by October 30.", 20000.0),
    ],
)
def test_a_bill_said_in_words_shows_the_whole_sum(words, amount):
    bill = plain_bills.in_mail("Work", words, colleague=False, as_of=DAY)
    assert bill is not None and bill.amount == amount


@pytest.mark.parametrize("words", ["Please pay $1,20,000 by October 30.", "Please remit R 450.00."])
def test_a_sum_that_cannot_be_read_whole_is_not_shown_in_part(words):
    assert plain_bills.in_mail("Work", words, colleague=False, as_of=DAY) is None


def test_the_point_of_rs_is_no_decimal_point():
    csv = 'Vendor,Amount\nAsha,"Rs.1,200.50"\nBala,"Rs.2,300.25"\n'
    found = table_lookup.answer(extract_text_from_bytes("bills.csv", "", csv.encode()), "what is the total amount?")
    assert found and "3,500.75" in table_lookup.render(found)


def test_one_unit_r_makes_no_bill_a_rand_bill():
    found = extract_fields("Rent Unit R 1,250.00\nLate fee 50.00\nTotal due: 1,300.00\n", as_of=DAY)
    assert found.payable == 1300.0 and found.currency_of(1300.0) != "ZAR"
    parts = extract_fields("Parts R 1,250.00 series and RM 1,300.00 series.\nParts R 1,350.00.\nAmount due: 962.00\n", as_of=DAY)
    assert parts.payable == 962.0 and parts.currency_of(962.0) not in {"ZAR", "MYR"}
    rand = extract_fields("Labour 1,250.00\nTotal due: R 3,250.00\n", as_of=DAY)
    assert rand.currency_of(3250.0) == rand.currency_of(1250.0) == "ZAR"


def test_a_release_number_beside_the_word_invoice_is_no_sum():
    from controller_inbox.classify import _names_no_bill, only_mentions_an_invoice

    body = "Our invoice module moves to R12.01 over the weekend."
    assert _names_no_bill("Weekend release", body) and only_mentions_an_invoice("Weekend release", body)
    assert not _names_no_bill("Weekend work", "Our invoice comes to R 1,200.00 for the weekend.")
