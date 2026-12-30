"""The account a vendor is paid to is remembered by its last four digits: an invoice that looks as it always did, with
another account on it, gets a caution and a phone call. No wording gives such a change away."""

from __future__ import annotations

import time

import pytest

from controller_inbox import pay_accounts, services
from controller_inbox.fraud import set_domain_trust
from test_fraud import NOW
from test_held_passed_on import _put

LAKE = "ar@lakesidesupply.example"
KNOWN, NEW = "8800124417", "8800127788"
SAYS = "Asks for payment to an account ending 7788. The last {} from this sender gave 4417."


def _bill(number: int, account: str, *, bank: str = "Remit by ACH: Harbor National Bank\nRouting 021000021\nAccount {}") -> list:
    text = f"Lakeside Supply\nINVOICE LS-{number}\nCustomer account 5550{number}\nInvoice date: September 1, 2026\nTotal due: ${number}.00\n{bank.format(account)}"
    return [(f"LS-{number}.txt", text.encode())]


def _month(store, settings, n, account=KNOWN, *, sender=LAKE, body="Hi, the invoice for this month is attached. Thanks, Dee", files=None, **more):
    """The invoice of ``n`` months ago."""
    return _put(store, settings, f"m{n}{more.pop('tag', '')}", subject=f"Invoice LS-{100 + n}", sender=sender, name=more.pop("name", "Lakeside Supply"),
                body=body, files=_bill(100 + n, account) if files is None else files, minutes=60 * 24 * 30 * n, **more)


def _said(store, email_id) -> str:
    return next((signal["detail"] for signal in store.fraud_check(email_id)["signals"] if signal["key"] == "account_changed"), "")


def _cautioned(store, email_id, said) -> None:
    email = store.get_email(email_id)
    assert _said(store, email_id) == said
    assert {"payment_caution", "bank_change_caution"} <= set(email.flags) and "fraud_risk" not in email.flags
    assert email.actions[0].source == "caution_rule" and "phone" in email.actions[0].title
    assert said in email.importance_reasons, "said in the reasons"
    for number in (KNOWN, NEW):
        assert number not in str(email) + str(store.fraud_check(email_id)), "never the whole number"


@pytest.mark.parametrize("trusted", [True, False])
def test_an_invoice_with_another_account_is_cautioned(store, settings, trusted):
    if trusted:
        set_domain_trust(store, settings, "lakesidesupply.example", now=NOW)
    for n in (3, 2, 1):
        assert not _said(store, _month(store, settings, n).id)
    _month(store, settings, 0, NEW)
    _cautioned(store, "m0", SAYS.format(3))
    assert any(task.source == "invoice" for task in store.get_email("m0").actions), "the invoice is still there to enter, after the call"


# The new account, as mail and files write it.
@pytest.mark.parametrize("text", [
    "Hi, please pay invoice LS-100 for $100.00 by ACH: routing 021000021, account 8800127788.",
    "Invoice LS-100, $100.00.\n\nWire to:\nHarbor National Bank\nABA: 021000021\nAcct no. 8800127788",
    "Payment of $100.00 for LS-100 is due. Remit electronically to our bank account number 8800127788 at Harbor National.",
    "Invoice LS-100 for $100.00: pay by bank transfer to IBAN DE89 3704 0044 0532 0177 88.",
    "Invoice LS-100, $100.00. Our ACH payments go to the account ending in 7788.",
])
def test_whatever_way_the_account_is_written(store, settings, text):
    for n in (2, 1):
        _month(store, settings, n)
    _month(store, settings, 0, body=text, files=[])
    _cautioned(store, "m0", SAYS.format(2))


def test_another_address_at_the_vendors_domain_is_the_same_sender(store, settings):
    for n in (3, 2):
        _month(store, settings, n)
    _month(store, settings, 0, NEW, sender="dee@lakesidesupply.example")
    _cautioned(store, "m0", SAYS.format(2))


def test_at_a_public_mail_provider_only_the_address_is(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n, sender="lakeside.supply@gmail.com")
    assert not _said(store, _month(store, settings, 0, NEW, sender="another.vendor@gmail.com").id)
    assert _said(store, _month(store, settings, 0, NEW, sender="lakeside.supply@gmail.com", tag="b").id) == SAYS.format(3)


def test_nothing_is_said_after_one_email_or_none(store, settings):
    assert not _said(store, _month(store, settings, 5, NEW).id)
    _month(store, settings, 2, tag="b", sender="ar@harbor.example")
    assert not _said(store, _month(store, settings, 0, NEW, sender="ar@harbor.example").id)


OWN = "Remit by ACH: Harbor National Bank\nRouting 021000021\nAccount "


@pytest.mark.parametrize(("name", "files", "body"), [
    ("the same account", _bill(100, KNOWN), "Attached."),
    ("several, the known one among them", _bill(100, KNOWN, bank=OWN + "{}\nor First Lake Bank\nRouting 021000022\nAccount 8800127788"), "Attached."),
    ("the known one in the email, another in the file", _bill(100, NEW), "Pay by ACH to routing 021000021, account 8800124417, as always."),
    ("the customer's own number", [], "Invoice LS-100 for $100.00. Your account 8800127788 is due. Please pay by ACH."),
    ("the customer's number, in a file", _bill(100, "", bank="Customer account number 8800127788\nPay by ACH or check\nThank you"), "Attached."),
    ("an account number alone", [("LS-100.txt", b"INVOICE LS-100\nAccount number: 8800127788\nTotal due: $100.00")], "Attached."),
    ("a card", _bill(100, "", bank="Paid with card 4111111111117788 by ACH"), "Attached."),
    ("a payment that was made", [], "Your ACH payment of $100.00 was sent from account 8800127788 on September 20."),
    ("a bank statement", [("Bank statement August.txt", b"BANK STATEMENT\nHarbor National Bank\nRouting 021000021\nAccount 8800127788\nBeginning balance $1.00\nEnding balance $2.00\nDeposits $1.00")], "The statement."),
    ("a ledger account", [], "Invoice LS-100 for $100.00. Please code to account 615020 and pay by ACH."),
    ("no account", _bill(100, "", bank="Pay by check"), "Attached."),
])
def test_nothing_is_said_about(store, settings, name, files, body):
    for n in (3, 2, 1):
        _month(store, settings, n)
    _month(store, settings, 0, body=body, files=files)
    assert not _said(store, "m0") and "payment_caution" not in store.get_email("m0").flags, name


def test_a_vendor_who_uses_two_accounts_in_turn_is_left_alone(store, settings):
    for n, account in ((4, KNOWN), (3, NEW), (2, KNOWN), (1, NEW)):
        _month(store, settings, n, account)
    assert not _said(store, _month(store, settings, 0, KNOWN).id)
    assert not _said(store, _month(store, settings, 0, "8800125566", tag="b").id), "no one account it always gave"


def test_held_reported_and_cautioned_mail_teaches_no_account(store, settings):
    for n in (4, 3):
        _month(store, settings, n)
    _month(store, settings, 2, NEW)
    _month(store, settings, 1, NEW)
    _month(store, settings, 0, NEW)
    for email_id in ("m2", "m1", "m0"):
        _cautioned(store, email_id, SAYS.format(2))


def test_an_account_you_say_is_right_is_known_from_then_on(store, settings):
    for n in (4, 3):
        _month(store, settings, n)
    _month(store, settings, 2, NEW)
    _month(store, settings, 1, NEW)
    services.fraud_verdict(store, settings, "m2", "safe", now=NOW)
    assert "payment_caution" not in store.get_email("m2").flags
    assert not _said(store, "m1") and "payment_caution" not in store.get_email("m1").flags, "the next one stops asking too"
    assert not _said(store, _month(store, settings, 0, NEW).id)


def test_it_never_lowers_what_the_wording_holds(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n)
    _month(store, settings, 0, NEW, body="Our bank details have changed. Please pay the new account on the invoice.")
    assert store.fraud_check("m0")["level"] == "high"


def test_a_service_that_bills_for_many_companies(store, settings):
    from controller_inbox.models import RawAttachment, RawMessage
    from controller_inbox.pipeline import process_message

    def bill(n, company, account):
        files = _bill(100 + n, account)
        raw = RawMessage(id=f"q{n}", subject=f"Invoice {100 + n} from {company}", sender_name=company, sender_email="quickbooks@notification.intuit.example",
                         reply_to=f"ar@{company.lower()}.example", received_at=NOW.replace(day=20 - n), body_text="Your invoice is attached.", body_preview="",
                         has_attachments=True, source="folder", threading={"to": ["pat@taz.com"]},
                         attachments=[RawAttachment(id="0", filename=files[0][0], content_type="text/plain", size_bytes=9, content=files[0][1])])
        return process_message(raw, store, settings, now=NOW).id

    for n, company in ((9, "Alder"), (8, "Alder"), (7, "Alder")):
        bill(n, company, KNOWN)
    assert not _said(store, bill(6, "Birch", NEW)), "another company's invoice"
    assert _said(store, bill(5, "Alder", NEW)) == SAYS.format(3)


def test_a_colleague_passes_on_many_vendors_accounts(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n, sender="jamie@taz.com", name="Jamie Ortiz")
    assert not _said(store, _month(store, settings, 0, NEW, sender="jamie@taz.com", name="Jamie Ortiz").id)


@pytest.mark.parametrize("piece", ["account ****7788 ", "account ending ", "account ****7788\n", "account ", "routing ****0021 account ****", "your account ****7788 ACH ", "a/c * "])
def test_a_very_long_text_is_read_quickly(piece):
    """Four times the text takes about four times as long, not sixteen. A slow computer may need more than the 1.5 s."""

    def took(length: int) -> float:
        started = time.process_time()
        pay_accounts.endings(piece * (length // len(piece)))
        return time.process_time() - started

    long = took(200_000)
    assert long < 1.5 or min(long, took(200_000)) < 8 * max(took(50_000), took(50_000))


# The same invoice again with another account is the strongest sign: one earlier copy is enough.
def test_an_invoice_that_comes_again_with_another_account(store, settings):
    _month(store, settings, 1)
    _month(store, settings, 0, NEW, files=_bill(101, NEW))
    said = _said(store, "m0")
    assert said.startswith("Invoice LS-101 came before with an account ending 4417. This copy asks for one ending 7788.")
    assert NEW not in said and "payment_caution" in store.get_email("m0").flags


def test_the_same_invoice_again_with_the_same_account_is_quiet(store, settings):
    _month(store, settings, 1)
    assert not _said(store, _month(store, settings, 0, files=_bill(101, KNOWN)).id)


def test_one_digit_off_is_said_to_look_like_a_misread(store, settings):
    for n in (3, 2, 1):
        _month(store, settings, n)
    _month(store, settings, 0, "8800124418")
    assert "Only one digit differs" in _said(store, "m0")
