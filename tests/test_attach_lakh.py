"""An Indian amount is grouped in lakhs ("1,20,000.00"): it is read whole, never as a smaller sum beside it."""

from datetime import date

import pytest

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
