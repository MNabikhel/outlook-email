"""Amounts in currencies besides dollars, euros and pounds keep their own name and never join a dollar total."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, services, web
from controller_inbox.extract import extract_fields
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.table_lookup import lookup
from helpers import PAGE
from test_chat_everyday import Talk

TODAY = date(2026, 12, 22)
NOW = datetime(2026, 12, 22, 14, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("written, amount, currency", [
    ("HK$ 1,200.00", 1200, "HKD"), ("HKD 1,200.00", 1200, "HKD"), ("1,200.00 HKD", 1200, "HKD"), ("$1,200.00 HKD", 1200, "HKD"), ("$1,200.00 (NZD)", 1200, "NZD"),
    ("S$1,200.00", 1200, "SGD"), ("R$ 1.200,00", 1200, "BRL"), ("JPY 120,000", 120000, "JPY"), ("120,000 JPY", 120000, "JPY"), ("JP¥120,000", 120000, "JPY"),
    ("120,000円", 120000, "JPY"), ("¥120,000", 120000, "¥"), ("kr 4.500,00 DKK", 4500, "DKK"), ("DKK 4.500,00", 4500, "DKK"), ("4 500,00 SEK", 4500, "SEK"),
    ("NOK 4,500.00", 4500, "NOK"), ("kr 4.500,00", 4500, "kr"), ("4 500,00 kr", 4500, "kr"), ("INR 1,200.00", 1200, "INR"), ("₹1,200.00", 1200, "INR"),
    ("Rs. 1,200.00", 1200, "Rs"), ("CN¥1,200.00", 1200, "CNY"), ("RMB 1,200.00", 1200, "CNY"), ("ZAR 1,200.00", 1200, "ZAR"), ("PLN 1 200,00", 1200, "PLN"),
    ("1.200,00 zł", 1200, "PLN"), ("$ 1.200,00 ARS", 1200, "ARS"), ("$120.000 CLP", 120000, "CLP"), ("1,200.00 BHD", 1200, "BHD"),
])
def test_an_amount_keeps_its_currency(written, amount, currency):
    found = extract_fields(f"Invoice number: A-1\nAmount due: {written}\nDue date: January 20, 2027\n", as_of=TODAY)
    assert amount in found.amounts and found.currency_of(amount) == currency


@pytest.mark.parametrize("said, currency", [
    ("All amounts are in Hong Kong dollars.", "HKD"), ("All amounts are in Japanese yen.", "JPY"), ("Currency: DKK", "DKK"), ("Amounts in SEK", "SEK"),
])
def test_what_the_mail_says_of_its_amounts_names_a_shared_mark(said, currency):
    mark = {"HKD": "$", "JPY": "¥", "DKK": "kr ", "SEK": "kr "}[currency]
    found = extract_fields(f"{said}\nTotal due: {mark}1,200.00\n", as_of=TODAY)
    assert found.currency_of(1200) == currency


def test_ordinary_words_are_no_currency():
    found = extract_fields("Please try 1,000 times. 500 ft of cable. Total due: $45.00 Try our app", as_of=TODAY)
    assert found.amounts == [45] and found.currencies == {}
    assert extract_fields("Parts list: HUF 120 000 rows", as_of=TODAY).amounts == []  # not 120


def _mailbox(store, settings, cases):
    for i, (name, written) in enumerate(cases):
        at = NOW - timedelta(hours=3 + i)
        process_message(RawMessage(
            id=f"C{i}", subject=f"Invoice NV-{1000 + i}", sender_name=f"{name} Supply", sender_email=f"ar@{name.lower()}supply.example", received_at=at,
            body_text=f"Invoice number: NV-{1000 + i}\nAmount due: {written}\nDue date: December 30, 2026\n", body_preview="", has_attachments=False,
            internet_message_id=f"<C{i}@money.example>",
        ), store, settings, now=at)


def test_a_mixed_mailbox_never_adds_one_currency_to_another(store, settings, monkeypatch):
    _mailbox(store, settings, [("Elm", "HK$1,100.00"), ("Fir", "JPY 120,000"), ("Ash", "kr 4.500,00 DKK"), ("Yew", "$1,000.00"), ("Oak", "$50,000.00 HKD")])
    found = bills.board(store, settings, TODAY)
    assert found["totals"] == ["$1,000.00", "DKK 4,500.00", "HK$51,100.00", "JPY 120,000"]
    assert {row["currency"] for row in csv.DictReader(io.StringIO(bills.as_csv(found)))} == {"USD", "DKK", "HKD", "JPY"}
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    client = TestClient(web.create_app(settings, store), headers=PAGE)
    euros = Talk(client)("what do I owe in euros?")  # none is in euros, and what is owed in others is said beside that
    assert "counts nothing as owed in euros" in euros and "$1,000.00 and DKK 4,500.00 and HK$51,100.00 and JPY 120,000" in euros
    assert "You owe $1,000.00 and DKK 4,500.00 and HK$51,100.00 and JPY 120,000" in Talk(client)("what do I owe in Hong Kong dollars?")
    over = Talk(client)("bills over 1,000 DKK")
    assert "over DKK 1,000" in over and "DKK 4,500.00" in over.split("Not compared")[0] and "JPY" not in over.split("Not compared")[0]


def test_mail_stored_as_dollars_is_read_again(store, settings):
    _mailbox(store, settings, [("Elm", "HKD 1,100.00")])
    with store.transaction() as conn:
        conn.execute("UPDATE emails SET extracted = json_set(extracted, '$.currencies', json('{}'))")
        conn.execute("INSERT OR REPLACE INTO sync_state(key, value) VALUES ('currencies_rowid', '999999')")  # as an earlier version left it
    store.read_currencies()
    assert store.get_email("C0").extracted.currency_of(1100) == "HKD"


def test_a_sheet_keeps_hong_kong_and_us_dollars_apart():
    sheet = '[sheet "a.csv" A1:B3]\nA1: Vendor | B1: Amount\nA2 (Vendor): V0 | B2 (Amount): $1,000.00\nA3 (Vendor): V1 | B3 (Amount): DKK 2,000.00'
    assert "more than one currency ($, DKK)" in lookup(sheet, "what is the total amount?")
    from controller_inbox import table_lookup

    assert table_lookup._signs_in(["$1,000.00", "HK$1,000.00", "R$ 5,00"]) == {"$", "HKD", "BRL"}


@pytest.mark.parametrize("written", [
    "$1,200.00 (HKD 9,360.00) by January 15, 2027.", "$1,200.00 (CAD 1,650.00)", "$1,200.00\n(SGD 1,600.00 for reference)", "$1,200.00\nHKD 9,360.00 for reference",
    "$1,200.00 (INR 100,000.00)", "$1,200.00\nTRY OUR NEW PORTAL", "$1,200.00 TRY OUR NEW PORTAL", "$1,200.00\nPHP Contracting LLC", "$1,200.00\nCOP 2 Ventures",
    "$1,200.00\nGHS Athletics Boosters", "$1,200.00\nAED Superstore", "$1,200.00\nHKD Trading Ltd", "1,200.00\nTRY OUR NEW PORTAL",
])
def test_a_dollar_sum_stays_in_dollars_beside_another_figure_or_name(written):
    found = extract_fields(f"Invoice 44 amount due: {written}", as_of=TODAY)
    assert 1200 in found.amounts and found.currency_of(1200) in ("", "USD")


@pytest.mark.parametrize("written, currency", [("$1,200.00\nHKD\n", "HKD"), ("1,200.00\nSEK", "SEK"), ("1,200.00\nEUR", "EUR"), ("$1,200.00 HKD Due now", "HKD"), ("$1,200.00 HKD, due now", "HKD"), ("$1,200.00 SGD by Friday", "SGD"), ("$1,200.00 (HKD) Due now", "HKD")])
def test_a_code_alone_after_a_sum_is_its_currency(written, currency):
    assert extract_fields(f"Invoice 44 amount due: {written}", as_of=TODAY).currency_of(1200) == currency


@pytest.mark.parametrize("words", [
    "PHP development, due January 15", "SAR training", "KES consulting", "DOP Services", "SEK Supplies Inc", "OMR scanning", "THB Construction", "RUB DOWN COMPOUND", "COP training, due January 15", "BSD license", "HKD Trading Ltd", "TTD Partners", "\n\nRON\n", "CRC Brakleen",
])
def test_a_word_after_a_dollar_sum_is_no_currency(words):
    assert extract_fields(f"Amount due: $1,200.00 {words}", as_of=TODAY).currencies == {}


def test_a_label_run_into_a_dollar_sign_is_no_singapore_dollar():
    assert extract_fields("Invoice 44\nTotals$1,234.56", as_of=TODAY).currencies == {}


@pytest.mark.parametrize("written", ["U.S.$4,500.00", "U.S. $4,500.00", "US$4,500.00"])
def test_us_dollars_with_points_are_no_singapore_dollars(written):
    from controller_inbox import table_lookup

    assert extract_fields(f"Total due: {written}", as_of=TODAY).currencies == {}
    assert table_lookup._signs_in([written, "$5.00"]) == {"$"}


@pytest.mark.parametrize("written, currency", [("HKD1,200.00", "HKD"), ("Rs1,200.00", "Rs"), ("1.200,00kr", "kr"), ("CAD1,200.00", "CAD")])
def test_a_code_that_touches_its_figure_is_seen_in_a_statement_too(written, currency):
    from controller_inbox.extract import currencies_in

    assert currencies_in(f"Invoice 1001 {written}") == {"1200.00": currency}


def test_yen_and_the_sign_it_shares_are_held_against_each_other():
    from controller_inbox import asked

    limit = asked.amount("bills over 100,000 yen")
    assert limit.compares("¥") and limit.compares("JPY") and not limit.compares("CNY") and not limit.compares("")
    sign = asked.amount("bills over ¥100,000")
    assert sign.compares("JPY") and sign.compares("CNY") and not sign.compares("DKK")


# Currencies counted in thousandths: "KWD 10.125" was read as ten thousand, or not at all.
@pytest.mark.parametrize("written, amount, currency", [
    *((f"{code} 10.125", 10.125, code) for code in ("KWD", "BHD", "OMR", "JOD", "TND", "LYD")), ("10.125 KWD", 10.125, "KWD"), ("10.125 TND", 10.125, "TND"),
    ("KWD 1,250.500", 1250.5, "KWD"), ("KWD 1250.500", 1250.5, "KWD"), ("1 250,500 KWD", 1250.5, "KWD"), ("KWD 1.250,500", 1250.5, "KWD"), ("KWD 0.750", 0.75, "KWD"),
    ("KWD 85.50", 85.5, "KWD"), ("KWD 10,125", 10125, "KWD"), ("Kuwaiti dinars 10.125", 10.125, "KWD"),
])
def test_a_currency_with_three_decimals_is_read_to_the_thousandth(written, amount, currency):
    found = extract_fields(f"Invoice number: A-1\nAmount due: {written}\nDue date: January 20, 2027\n", as_of=TODAY)
    assert found.amounts == [amount] and found.currency_of(amount) == currency


@pytest.mark.parametrize("written, amount", [
    ("€1.234", 1234), ("1.234 EUR", 1234), ("€1.234,56", 1234.56), ("$1,234.00", 1234), ("$10.12", 10.12), ("£1,234.56", 1234.56), ("QAR 1,234.50", 1234.5), ("DKK 4.500,00", 4500),
])
def test_other_currencies_are_read_as_before_also_beside_dinars(written, amount):
    said = f"Invoice number: A-1\nAmount due: {written}\n"
    assert extract_fields(said, as_of=TODAY).amounts == [amount]
    assert set(extract_fields(f"{said}Paid earlier: KWD 500.000\n", as_of=TODAY).amounts) == {amount, 500}


def test_dinars_keep_their_thousandths_on_the_board_and_in_the_csv(store, settings):
    _mailbox(store, settings, [("Elm", "KWD 10.125"), ("Fir", "KWD 1,250.500"), ("Ash", "$1,000.00")])
    page = bills.board(store, settings, TODAY)
    assert sorted(page["totals"]) == ["$1,000.00", "KWD 1,260.625"]
    assert sorted(bill["amount_label"] for group in page["groups"] for bill in group["bills"]) == ["$1,000.00", "KWD 1,250.500", "KWD 10.125"]
    assert sorted(row["amount"] for row in csv.DictReader(io.StringIO(bills.as_csv(page)))) == ["10.125", "1000.00", "1250.500"]


def test_a_dinar_bill_with_nothing_due_is_not_added_up(store, settings):
    _mailbox(store, settings, [("Elm", "KWD 0.000\nInvoice total: KWD 100.500\nPaid: KWD 100.500\nBalance due: KWD 0.000")])
    assert bills.board(store, settings, TODAY)["totals"] == []


def test_dinars_stored_as_thousands_are_read_again(store, settings):
    from controller_inbox import teach

    _mailbox(store, settings, [("Elm", "KWD 10.125")])
    email = store.get_email("C0")
    email.extracted.amounts, email.extracted.currencies = [10125.0], {"10125.00": "KWD"}
    assert teach.bill_read_again(store, settings, email).extracted.amounts == [10.125]
    assert int(teach.FIGURES_VERSION) >= 12  # so that every stored bill is


@pytest.mark.parametrize("written, amount", [
    ("IQD 250.000", 250_000), ("250.000 IQD", 250_000), ("IQD 250,000", 250_000), ("250 000 IQD", 250_000), ("IQD 1.250.000", 1_250_000), ("IQD 1,250,000.000", 1_250_000),
    ("IQD 12.500", 12_500), ("250.000 Iraqi dinars", 250_000), ("IQD 250,000.00", 250_000), ("IQD 250.000\nWhole contract: IQD 1,250,000.000", 250_000),
])
def test_iraqi_dinars_are_in_thousands_whichever_mark_they_have(written, amount):
    """Fils are hardly ever used in Iraq: "250.000" there is no 250 dinars, which would buy nothing."""
    found = extract_fields(f"Invoice number: A-1\nAmount due: {written}\n", as_of=TODAY)
    assert found.payable == amount and found.currency_of(amount) == "IQD"


def test_iraqi_dinars_are_shown_and_exported_whole(store, settings):
    _mailbox(store, settings, [("Elm", "IQD 250.000"), ("Fir", "IQD 1,250,000"), ("Ash", "750.000\nCurrency: IQD")])
    page = bills.board(store, settings, TODAY)
    assert page["totals"] == ["IQD 2,250,000"]
    rows = list(csv.DictReader(io.StringIO(bills.as_csv(page))))
    assert sorted(row["amount"] for row in rows) == ["1250000.00", "250000.00", "750000.00"] and not any(row["note"] for row in rows)


@pytest.mark.parametrize("code", ["TND", "LYD"])
@pytest.mark.parametrize("beside, written, amount", [
    ("Net: {} 1.100,250", "250,500", 250.5), ("Net: {} 1.100,250", "12.500", 12_500), ("Net: {} 1,100.250", "250.500", 250.5), ("Net: {} 1,100.250", "12,500", 12_500),
    ("Stamp: {} 85,50", "12.500", 12_500), ("Steel: {} 1.250.000", "12.500", 12_500), ("Steel: {} 1.250.000", "85,500", 85.5),
])
def test_the_other_sums_of_the_mail_say_what_the_mark_stands_for(store, settings, code, beside, written, amount):
    _mailbox(store, settings, [("Elm", f"{code} {written}\n{beside.format(code)}")])
    (row,) = csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, TODAY))))
    assert (row["amount"], row["currency"], row["note"]) == (f"{amount:.3f}", code, "")


@pytest.mark.parametrize("written, amount, other", [
    ("TND 250.000", "250.000", "TND 250,000.000"), ("250,000 TND", "250000.000", "TND 250.000"), ("LYD 12.500", "12.500", "LYD 12,500.000"), ("LYD 12,500", "12500.000", "LYD 12.500"),
])
def test_a_sum_that_can_be_read_two_ways_says_so(store, settings, written, amount, other):
    """In Tunis and Tripoli both are written, and one is 1,000 times the other."""
    _mailbox(store, settings, [("Elm", written)])
    (row,) = csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, TODAY))))
    assert (row["amount"], row["note"]) == (amount, f"Its total could also be read as {other}: check the amount")


@pytest.mark.parametrize("written", ["TND 1.250,500", "KWD 10.125", "KWD 10,125", "IQD 250.000", "€1.234", "$12,500"])
def test_a_sum_that_is_clear_says_nothing(store, settings, written):
    _mailbox(store, settings, [("Elm", written)])
    (row,) = csv.DictReader(io.StringIO(bills.as_csv(bills.board(store, settings, TODAY))))
    assert row["amount"] and row["note"] == ""


# Dinars, by name, by whose they are and by their code: before, a search for the word left out the bill that prints "KWD".
@pytest.fixture
def dinars(store, settings, monkeypatch):
    _mailbox(store, settings, [("Elm", "KWD 1,250.500"), ("Fir", "1,300.250 Kuwaiti dinars"), ("Ash", "BHD 310.125"), ("Yew", "$9,000.00")])
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return TestClient(web.create_app(settings, store), headers=PAGE)


@pytest.mark.parametrize("question, total", [
    ("how much do we owe in dinars?", "BHD 310.125 and KWD 2,550.750 in dinars, on 3 bills"), ("which bills are in dinars?", "BHD 310.125 and KWD 2,550.750 in dinars, on 3 bills"),
    ("how much do we owe in Kuwaiti dinars?", "KWD 2,550.750 in Kuwaiti dinars, on 2 bills"), ("which bills are in KWD?", "KWD 2,550.750 in Kuwaiti dinars, on 2 bills"),
    ("show me the BHD bills", "BHD 310.125 in Bahraini dinars, on 1 bill"),
])
def test_what_is_owed_in_dinars(dinars, question, total):
    said = Talk(dinars)(question)
    assert f"You owe {total}" in said and "$9,000.00" in said.split("Not in this")[1], said


@pytest.mark.parametrize("question, over, fit", [
    ("which bills are over 1,260 dinars?", "over 1,260 dinars", ["NV-1001"]), ("bills over 300 dinars", "over 300 dinars", ["NV-1000", "NV-1001", "NV-1002"]),
    ("bills over 300 KWD", "over KWD 300", ["NV-1000", "NV-1001"]), ("bills over 300 Kuwaiti dinars", "over KWD 300", ["NV-1000", "NV-1001"]), ("bills over KWD 1,260", "over KWD 1,260", ["NV-1001"]),
])
def test_bills_over_a_sum_in_dinars(dinars, question, over, fit):
    first, rest = Talk(dinars)(question).split("Not compared with that amount:")
    assert over in first and [n for n in ("NV-1000", "NV-1001", "NV-1002", "NV-1003") if n in first] == fit and "NV-1003" in rest, first
