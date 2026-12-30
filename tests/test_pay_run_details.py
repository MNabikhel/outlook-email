"""Payment runs (pay_run.py): no bank details, payment links or pay-app addresses from an email on the page or in the
spreadsheet, however they are written. All mail here is invented."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from controller_inbox import pay_run, services
from controller_inbox.models import RawAttachment
from controller_inbox.web import create_app
from helpers import PAGE
from test_pay_run import TODAY, _all, _make, _two, bill, colleague  # noqa: F401  (the fixture)


@pytest.fixture(autouse=True)
def _the_day(monkeypatch):
    """The pages are of the day the mail here is from, whatever the clock says."""
    monkeypatch.setattr(services, "board_day", lambda *_args, **_named: TODAY)


def _pages(store, settings, n):
    client = TestClient(create_app(settings, store), headers=PAGE)
    return {url: client.get(url).text for url in (f"/pay-run/{n}", f"/pay-run/{n}/list.csv", f"/api/pay-runs/{n}", "/api/pay-runs")}


@pytest.mark.parametrize("words, secrets", [
    ("20-45-77 60214433", ("60214433", "45-77")),
    ("our new details: Barclays 20-45-77 60214433", ("60214433", "45-77")),
    ("SC 20-45-77 AN 60214433", ("60214433", "45-77")),
    ("checking 12345678", ("12345678",)),
    ("AcctNo 12345678", ("12345678",)),
    ("bankaccount 12345678", ("12345678",)),
    ("First National 021000021 / 12345678", ("021000021", "12345678")),
    ("account number changed to 45678", ("45678",)),
    ("account no 12,345,678", ("345,678",)),
    ("HSBC 60214433", ("60214433",)),
    ("pay at https://pay.stripe.example/i/acct_1Ab2Cd", ("stripe", "1Ab2Cd")),
    ("Zelle ap@evil.example", ("evil.example",)),
    ("Zelle to 555-123-4567", ("4567",)),
])
def test_a_subject_with_bank_details_shows_none(store, settings, bill, words, secrets):  # noqa: F811
    bill("HP-1", subject=f"Invoice HP-1 {words}")
    for url, text in _pages(store, settings, _make(store, settings, "HP-1")).items():
        assert [secret for secret in secrets if secret in text] == [], url


@pytest.mark.parametrize("name, secret", [("Harbor Packaging (Barclays 20-45-77 60214433)", "60214433"), ("Harbor www.harbor-pay.example/pay", "harbor-pay")])
def test_a_vendor_name_with_bank_details_shows_none(store, settings, bill, name, secret):  # noqa: F811
    bill("HP-1", name=name)
    assert [url for url, text in _pages(store, settings, _make(store, settings, "HP-1")).items() if secret in text] == []


@pytest.mark.parametrize("name, secret", [("MA-1 HSBC 20-45-77 60214433.pdf", "60214433"), ("MA-1_checking_12345678.pdf", "12345678"), ("MA-1_AcctNo_12345678.pdf", "12345678")])
def test_a_file_name_with_bank_details_shows_none(store, settings, bill, name, secret):  # noqa: F811
    _two(bill, name)
    assert [url for url, text in _pages(store, settings, _make(store, settings, "MA-1")).items() if secret in text] == []


def test_a_link_a_colleague_wrote_is_left_out_of_what_they_said(store, settings, bill):  # noqa: F811
    bill("HP-1", days=2)
    colleague(store, settings, "Approved to pay HP-1 https://pay.evil.example/x1")
    pages = _pages(store, settings, _make(store, settings, "HP-1"))
    assert any("Dana" in text for text in pages.values()), "what was written is on it"
    assert [url for url, text in pages.items() if "evil.example" in text] == []


@pytest.mark.parametrize("words, secret", [
    ("BACS 12-34-56 12345678", "12345678"), ("EFT 12345678", "12345678"), ("savings 1234567", "1234567"), ("DDA: 12345678", "12345678"), ("acct ends in 4417", "4417"),
    ("last four 4417", "4417"), ("last 4 digits: 4417", "4417"), ("AcctNo 4417", "4417"), ("062-000 11223344", "062"), ("Swiftcode BOFAUS3N", "BOFA"), ("BIC-Code: COBADEFFXXX", "COBA"), ("CHASUS33XXX", "CHAS"), ("CHASUS33", "CHAS"),
    ("bankgiro 123-4567", "4567"), ("account $12345678.90", "12345678"), ("Chase 12345678", "12345678"), ("credit to 12345678", "12345678"), ("SC: 204577 AN: 60214433", "204577"),
    ("Order 60214433", "60214433"), ("INV-60214433", "60214433"), ("60 21 44 33", "44"), ("60214433.00", "60214433"), ("ac\u200bcount 1234", "1234"), ("12/10/26 60214433", "60214433"), ("12345", "12345"),
    ("paypal.me/harborpack", "harborpack"), ("Venmo @harbor-pack", "harbor-pack"), ("Cash App $harborpack", "harborpack"), ("$harborpack on the app", "harborpack"), ("UPI harbor@okaxis", "okaxis"), ("harbor@okaxis", "okaxis"),
    ("PayPal: pay@evil.example", "evil"), ("Zelle only please, and send it to ap@evil.example", "evil"), ("pay to ap@evil.example", "evil"), ("Interac e-transfer dave@evil.example", "evil"), ("PayPal ID: harborpack", "harborpack"), ("HTTPS://PAY.EVIL.EXAMPLE/x", "EVIL"), ("pay.evil.example/x1", "evil"), ("pay online at harbor-pay.example", "harbor-pay"),
    ("6021+4433", "4433"), ("6021;4433", "4433"), ("(6021) 4433", "4433"), ("ending 4417", "4417"), ("Venmo harbor-pack", "harbor-pack"), ("PayPal me: harbor99", "harbor99"), ("wa.me/harborpay", "harborpay"),
    ("send funds to pay@evil.example", "evil"), ("mailto:pay@evil.example", "evil"),
    ("ht\u200btps://evil.example/x", "evil"), ("btc bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", "bc1q"), ("1BoatSLRHtKNngkdXEeobR76b53LETtpyT", "Boat"), ("0x52908400098527886E0F7030069857D2E4169EE7", "5290"),
])
def test_details_in_any_words_are_left_out(words, secret):
    assert secret not in pay_run.no_bank(words)


@pytest.mark.parametrize("words", [
    "Invoice HP-20431 of 09/21/2026", "Invoice 20431, INV20431 and #20431", "PO 45001234 on your account", "HP-20431: $12,850.00 due", "EUR 12500 and 12.500,00 EUR", "$1,250,000.00 for unit 12, 2026", "Cleaning 09/01-09/15", "Cleaning 9/1 - 9/15/2026",
    "Rent 2025/2026", "Invoice_20260921.pdf", "Statement of your account 09/21/2026: $12,850.00", "Sep 1-15, 2026", "Harbor Packaging, 4500 Main St", "Savings on 4 pallets", "Year ending 2026", "Dana's e-mail about PayPal fees", "2% off if paid by Fri Sep 25",
])
def test_the_bills_own_number_money_and_days_stay(words):
    assert pay_run.no_bank(words, ("HP-20431", "45001234")) == words


@pytest.mark.parametrize("words, secret", [
    ("Venmo harborpack", "harborpack"), ("Venmo HarborPack", "HarborPack"), ("Venmo Harborpack", "Harborpack"), ("VENMO HARBORPACK", "HARBORPACK"), ("pay PayPal harborpack", "harborpack"),
    ("CashApp harborpack", "harborpack"), ("Cash App: harborpack", "harborpack"), ("PayPal.Me harborpack", "harborpack"), ("Zelle harborpack Q3 2026.pdf", "harborpack"), ("Zelle: harborpack", "harborpack"),
    ("Venmo handle is harborpack", "harborpack"), ("Venmo acct harborpack", "harborpack"), ("PayPal account name harborpack", "harborpack"), ("PayPal - harborpack", "harborpack"),
    ("paypal[.]me/harborpack", "harborpack"), ("paypal . me / harborpack", "harborpack"), ("Zelle to ap(at)harbor-pay.example", "harbor-pay"), ("Zelle ap(at)evil.example", "evil"), ("Zelle ap [at] evil [dot] example", "evil"),
    ("ap @ evil.example", "evil"), ("ap at evil dot example", "evil"), ("settle at harbor-pay.example", "harbor-pay"), ("settle at harborpack.example", "harborpack"), ("evil-pay.com", "evil"), ("pay.evil.example", "evil"),
    ("account with HSBC: 4417", "4417"), ("account name Harbor no 1234", "1234"), ("account was 4417 now 5528", "5528"), ("account 60=21=44=33", "33"), ("account 60\u00b721\u00b744\u00b733", "33"), ("account 60#2144#33", "33"),
    ("Compte n\u00b0 1234", "1234"), ("IBAN GB82\u00b7WEST\u00b71234\u00b75698\u00b77654\u00b732", "5698"), ("ltc1qw508d6qejxtdg4y5r3zarvary0c5xw7kgmn4n9", "qw508"), ("LVg2kJoFNg45Nbpy53h7Fe1wKyeXVRhMH9", "LVg2"),
    ("account 602 144 EUR", "602"), ("021 000 021 USD", "021"), ("account 60214 33 euros", "60214"), ("bank 09-21-26", "21-26"),
])
def test_names_sites_and_numbers_written_another_way_are_left_out(words, secret):
    assert secret not in pay_run.no_bank(words)


@pytest.mark.parametrize("words", [
    "PayPal fees", "Zelle Harbor Packaging", "PayPal Canada", "PayPal invoice from Harbor", "Venmo payment received", "Paid by Venmo on 9/21/2026", "PayPal account balance", "PayPal - fees", "Venmo and Zelle accepted", "Invoice for Q3 2026", "Q3-2026 maintenance",
    "Week 38 2026", "Draw 4 2026", "Phase 2 2026", "Rent, Unit 12 2026", "Building 7 1200 Main St", "Suite 12 4500 Main St", "Sep 21, 2026 10:30 AM", "Sep 1 - 15 2026", "21/09/26", "21.09.26", "09-21-26", "9-21-26",
    "12500 euros", "12.500 EUR", "12 500 EUR", "12500 \u20ac", "EUR 1 250 000,00", "Venmo fees for Q3 2026",
])
def test_periods_addresses_days_and_sums_stay(words):
    assert pay_run.no_bank(words) == words


def test_a_name_after_an_app_is_on_no_page(store, settings, bill):  # noqa: F811
    bill("HP-20431", days=2, subject="Invoice HP-20431 for Q3 2026, Venmo harborpack", name="Harbor (Venmo HarborPack)")
    colleague(store, settings, "OK to pay HP-20431, use PayPal harborpack", subject="Re: Invoice HP-20431")
    for url, text in _pages(store, settings, _make(store, settings, "HP-20431")).items():
        assert "harborpack" not in text.lower(), url
        assert "Q3 2026" in text or url == "/api/pay-runs", url


def test_what_a_colleague_wrote_names_every_bill_it_is_about(store, settings, bill):  # noqa: F811
    """Else whoever approves can't tell which were approved and which were not."""
    for number in ("HP-20431", "HP-20432", "HP-20433"):
        bill(number, days=2, subject="Invoices HP-20431 and HP-20432")
    said = "Approved to pay HP-20431 and HP-20432, not HP-20433."
    colleague(store, settings, said, subject="Re: Invoices")
    for url, text in list(_pages(store, settings, _make(store, settings, "HP-20431", "HP-20432", "HP-20433")).items())[:3]:
        assert text.count(said) == 3 and text.count("Invoices HP-20431 and HP-20432") == 3, url


def test_another_bills_number_is_left_out_where_an_account_is_given():
    assert "4417" not in pay_run.no_bank("account 4417", (), ("4417",)) and "60214433" not in pay_run.no_bank("to HSBC account no 60214433", (), ("60214433",))
    assert pay_run.no_bank("not 60214433", (), ("60214433",)) == "not 60214433"


def test_the_senders_own_address_stays(store, settings, bill):  # noqa: F811
    bill("HP-1", sender="ar@bank-street.example")
    assert [url for url, text in _pages(store, settings, _make(store, settings, "HP-1")).items() if "ar@bank-street.example" not in text] == []


def test_the_apps_own_words_still_name_the_other_invoice(store, settings, bill):  # noqa: F811
    """"HP-20432 says it replaces this one" is of no use without the number."""
    bill("HP-20431", days=3)
    bill("HP-99120", "$80.00", days=1, subject="Corrected invoice HP-99120", body="This corrected invoice replaces invoice HP-20431.")
    page = _pages(store, settings, _make(store, settings, "HP-20431"))["/pay-run/1"]
    assert "HP-99120 of Sep 21 says it replaces this one" in page


def test_a_number_with_no_word_of_a_bank_is_not_called_bank_details():
    assert pay_run.no_bank("Order 60214433") == "Order [number left out]"
    assert "bank details left out" in pay_run.no_bank("account 60214433")


def test_long_words_are_read_at_once():
    # The work itself, however busy the computer is with other things.
    started = time.process_time()
    for words in ("a." * 15_000, "@" * 30_000, "a@" * 15_000, "$a" * 15_000, "zelle " * 5_000, "pay at " * 5_000, "1/1-" * 7_500, "12," * 10_000, "a" * 30_000, "GB82" * 7_500, "a at " * 6_000, "a @ " * 7_500, "venmo a" * 4_000, "paypal " + "id " * 8_000, "venmo account " * 2_500, "pay-" * 7_500, "a-pay." * 5_000, "1 234 " * 5_000, "account with " * 2_500, "L1" * 15_000, "account 1 " * 3_000, "www." * 7_500, "a-" * 15_000 + "x"):
        pay_run.no_bank(words)
    assert time.process_time() - started < 3


@pytest.mark.parametrize("words", [
    "Invoice INV-2026-10051 from Acme Paper", "Invoice 2026-10051", "Invoice no. 2026/10051 of 09/21/2026", "Your bill #AP-26-10051", "INV2026-10051.pdf", "Invoice INV-2026-09-10051", "Re: invoice: inv-0042-10051, $1,250.00",
    "INV/2026/10051", "Invoice INV/2026/10051 from Acme Paper", "Invoice INV.2026.10051", "Invoice #: ACP-2026-10051", "Invoice No.: ACP-2026-10051", "Invoices 2026-10051, INV-2026-10052", "Bills: 2026-10051",
    "Approved to pay INV-2026-10051, not INV-2026-10052",
])
def test_an_invoice_number_that_ends_in_the_bills_own_stays_whole(words):
    """The number read from a file's name is only the end of the one the email says."""
    assert pay_run.no_bank(words, ("10051",), ("10051", "10052")) == words


@pytest.mark.parametrize("words, secret", [
    ("Invoice INV-2026-60214433", "60214433"), ("Order 2026-10051", "2026"), ("account 6021-10051", "6021"), ("Invoice 60214433-10051", "60214433"), ("Invoice 6021-4433-10051", "4433"), ("Invoice 2026-10051-4433", "4433"),
    ("Invoice 10051, HSBC 20-45-77 60214433", "60214433"), ("Invoice INV-2026-10051 60214433", "60214433"), ("Invoice paid to account 6021-10051", "6021"), ("Invoice INV-2026-99999", "99999"),
    ("INV/60214433/10051", "60214433"), ("INV/6021.4433.10051", "4433"), ("Invoice 20.45.77.10051", "20.45"), ("Invoices: account 6021-10051", "6021"),
])
def test_no_other_number_passes_for_the_bills_own(words, secret):
    assert secret not in pay_run.no_bank(words, ("10051",))


def test_the_page_to_approve_shows_the_number_the_email_says(store, settings, bill):  # noqa: F811
    """Its number may have been read from the name of a file beside it, as the end of the one the email says."""
    bill("INV-2026-10051", subject="Invoice INV-2026-10051 from Acme Paper", files=[RawAttachment("a", "Invoice-10051-supporting-schedule.csv", "text/csv", 40, b"Item,Qty,Amount\nUnits,3,100.00\n")])
    [read] = _all(store, settings)
    for url, text in _pages(store, settings, _make(store, settings, read)).items():
        assert "number left out" not in text, url
        assert "Invoice INV-2026-10051 from Acme Paper" in text or url == "/api/pay-runs", url
