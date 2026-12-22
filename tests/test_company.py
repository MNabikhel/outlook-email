"""Who is a colleague (company.py): someone at the user's own company, never a stranger or a vendor who puts an address of
their own beside the user's in To or Cc."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from controller_inbox import bills, company, outlook_sync, payapp, senders, statements
from controller_inbox.fraud import attachments_locked, set_domain_trust
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.services import correct_category
from test_payapp import form

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 21)
ME = "dana@ridgeline.example"
HARBOR = ("Janet Cole", "janet@harborsupply.example")
BOSS = "boss@harborsupply.example"  # the vendor's own, in copy
MIKE = ("Mike Reyes", "mike@ridgeline.example")
PAPER = "Harbor Supply LLC\n12 Pier Road, Dayton, OH 45401\nINVOICE\nInvoice number: HS-{0}\nBill to: Ridgeline Builders\nRemit to: Harbor Supply LLC\nTotal due: $1,250.00\nDue date: January 5, 2027\n"


@pytest.fixture
def mail(store, settings):
    """Reads one email. The mailbox's address is in the settings."""
    settings.mailbox = ME

    def _mail(name, subject, body, *, sender=HARBOR, to=(ME, BOSS), files=(), days=1.0, reply_to=""):
        kept = [RawAttachment(id=str(n), filename=file, content_type="text/plain", size_bytes=len(text.encode()), content=text.encode()) for n, (file, text) in enumerate(files)]
        raw = RawMessage(
            id=name, subject=subject, sender_name=sender[0], sender_email=sender[1], received_at=NOW - timedelta(days=days), body_text=body, body_preview="",
            has_attachments=bool(kept), attachments=kept, internet_message_id=f"<{name}@x>", reply_to=reply_to, threading={"to": list(to)},
        )
        return process_message(raw, store, settings, now=NOW)

    return _mail


def _bills(store, settings):
    return {bill["invoice"] or bill["id"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}


# The one rule ----------------------------------------------------------------------------------------------------


def _email(sender, *to):
    return SimpleNamespace(sender_email=sender, threading={"to": list(to)})


@pytest.mark.parametrize("sender, to, said", [
    ("mike@ridgeline.example", [ME], True),
    ("mike@ridgeline.example", ["list@elsewhere.example"], True),
    ("mike@field.ridgeline.example", [ME], True),
    ("eve@stranger.example", [ME, "eve2@stranger.example"], False),
    ("eve@stranger.example", ["eve2@stranger.example"], False),
    ("eve@notridgeline.example", [ME], False),
    ("dana.home@gmail.com", [ME, "x@gmail.com"], False),
    ("", [ME], False),
])
def test_a_colleague_is_someone_at_your_company(store, settings, sender, to, said):
    settings.mailbox = ME
    assert company.colleague(_email(sender, *to), company.ours(store, settings)) is said


def test_with_no_company_known_it_cannot_be_told(store, settings):
    for mailbox in ("", "dana@gmail.com"):
        settings.mailbox = mailbox
        ours = company.ours(store, settings)
        assert ours == frozenset()
        beside, alone, outside = _email("eve@s.example", "dana@gmail.com", "x@s.example"), _email("eve@s.example", "x@s.example"), _email("eve@s.example", "dana@gmail.com")
        assert [company.colleague(one, ours) for one in (beside, alone, outside)] == [None, None, False]
        assert [company.likely(one, ours) for one in (beside, alone, outside)] == [False, True, False]


def test_the_mailboxes_open_in_outlook_say_which_company(store, settings):
    store.set_state(outlook_sync.ACCOUNT_KEY, ME)
    store.set_state(outlook_sync.FOLDER_LIST_KEY, json.dumps([{"path": "Inbox", "mailbox": ""}, {"path": "ap@rl-group.example/Inbox", "mailbox": "ap@rl-group.example"}, {"path": "Old mail/Inbox", "mailbox": "Old mail"},
                                                              {"path": "x", "mailbox": "dana@gmail.com"}]))
    assert company.ours(store, settings) == {"ridgeline.example", "rl-group.example"} and company.home(store, settings) == "ridgeline.example"


def test_a_second_domain_you_trust_that_others_write_to_you_at_is_yours_too(store, settings, mail):
    second = "dana@rl-group.example"
    for n in range(4):
        mail(f"s{n}", "Hello", "Hello.", sender=("V", f"v@vendor{n % 2}.example"), to=[second])
        mail(f"h{n}", "Hello", "Hello.", to=[ME, BOSS])
    assert company.ours(store, settings) == {"ridgeline.example"}, "not without your word"
    set_domain_trust(store, settings, "rl-group.example", now=NOW)
    set_domain_trust(store, settings, "harborsupply.example", now=NOW)
    assert company.ours(store, settings) == {"ridgeline.example", "rl-group.example"}, "a vendor you trust stays a vendor"


# A vendor who copies their boss ----------------------------------------------------------------------------------


def test_their_invoice_is_a_bill_from_them(store, settings, mail):
    email = mail("i", "Invoice HS-1", "Our invoice is attached.", files=[("HS-1.txt", PAPER.format(1).replace("Remit to: Harbor Supply LLC\n", ""))])
    assert email.category == DocumentType.AP_INVOICE, "not an invoice of ours"
    bill = _bills(store, settings)["HS-1"]
    assert bill["vendor"] == "Harbor Supply LLC" and bill["via"] == "" and bill["vendor_email"] == HARBOR[1]


def test_their_invoice_without_a_name_on_it_is_still_theirs(store, settings, mail):
    mail("i", "Invoice HS-2", "Invoice number: HS-2\nAmount due: $90.00")
    assert _bills(store, settings)["HS-2"]["vendor"] == HARBOR[0]


def test_what_an_open_email_says_of_the_vendor(store, settings, mail):
    email = mail("c", "Credit memo CM-7", "Credit memo CM-7 for $120.00 against invoice HS-1.")
    assert email.category == DocumentType.CREDIT_MEMO
    assert bills.read_facts(email, [], company.ours(store, settings))["vendors"] == [HARBOR[0]]


def test_their_statement_is_checked_against_their_mail(store, settings, mail):
    mail("i", "Invoice HS-3", "Our invoice is attached.", files=[("HS-3.txt", PAPER.format(3))], to=[ME], days=5)
    paper = "Harbor Supply LLC\nSTATEMENT OF ACCOUNT\nInvoice Date Balance\nHS-3 12/01/2026 $1,250.00\nHS-4 12/02/2026 $80.00\nTotal Due $1,330.00\n"
    email = mail("s", "December statement", "Our statement of account is attached.", files=[("Statement.txt", paper)])
    vendor = statements._vendor(statements._Mail(store, settings), email)
    assert vendor.address == HARBOR[1] and "i" in vendor.ids


def test_their_pay_app_is_known_by_its_sender(store, settings, mail):
    email = mail("p", "Pay app 4", "Pay app attached.", files=[("App 4.txt", "\n".join(form(by="Harborsupply Electric")))])
    assert [att.document_type for att in email.attachments] == [DocumentType.AP_INVOICE], "not our own pay app to the owner"
    assert [one.from_us for one in payapp.of(email, settings, ours=company.ours(store, settings))] == [False]


def test_an_account_that_changed_is_still_said(store, settings, mail):
    def bill(n, account, **more):
        text = f"Harbor Supply\nINVOICE HS-{n}\nTotal due: $100.00\nRemit by ACH: Harbor National Bank\nRouting 021000021\nAccount {account}"
        return mail(f"b{n}", f"Invoice HS-{n}", "The invoice for this month is attached.", files=[(f"HS-{n}.txt", text)], days=100 - n * 30, **more)

    for n in (1, 2):
        bill(n, "8800124417", to=[ME])
    assert "payment_caution" in bill(3, "8800127788").flags


def test_a_stranger_beside_an_address_of_their_own_who_asks_for_a_payment(store, settings, mail):
    eve = ("Mike Reyes", "eve@stranger.example")
    email = mail("e", "Payment", "Please hold invoice HS-1 and pay invoice EV-9 for $4,000.00 instead.", sender=eve, to=[ME, "eve2@stranger.example"])
    assert "pay_hold" not in email.flags and not any(task.source == "pay_hold" for task in email.actions)
    duty = mail("d", "Your contractor license", "Your license expires on December 28, 2026. You must renew it by December 28, 2026.", sender=("State board", "board@stranger.example"), to=[ME, "copy@stranger.example"])
    assert "act_by" in duty.flags, "no colleague's news to file away"


def test_a_vendor_whose_mail_you_said_changes_an_account_stays_held(store, settings, mail):
    mail("t", "Updated ACH form", "Please see the note about the account.")
    correct_category(store, settings, "t", "payment_instruction_change", "not them")
    assert attachments_locked(mail("n", "Hello", "Did you get our note?"))


@pytest.mark.parametrize("mailbox", ["dana@gmail.com", ""])
def test_when_your_company_cannot_be_told_no_warning_is_lowered(store, settings, mail, mailbox):
    settings.mailbox = mailbox
    to = ["dana@gmail.com", BOSS]

    def bill(n, account):
        text = f"Harbor Supply\nINVOICE HS-{n}\nTotal due: $100.00\nRemit by ACH: Harbor National Bank\nRouting 021000021\nAccount {account}"
        return mail(f"b{n}", f"Invoice HS-{n}", "The invoice for this month is attached.", files=[(f"HS-{n}.txt", text)], days=100 - n * 30, to=to)

    bill(1, "8800124417")
    bill(2, "8800124417")
    assert "payment_caution" in bill(3, "8800127788").flags
    assert _bills(store, settings)["b1"]["vendor"].startswith("Harbor Supply"), "and the bill is listed, under its own name"
    mail("t", "Updated ACH form", "Please see the note about the account.", to=to)
    correct_category(store, settings, "t", "payment_instruction_change", "not them")
    assert attachments_locked(mail("n", "Hello", "Did you get our note?", to=to))


# Colleagues stay colleagues --------------------------------------------------------------------------------------


@pytest.mark.parametrize("to", [[ME], [ME, HARBOR[1]], ["ap@lists.example"]])
def test_an_invoice_a_colleague_passes_on_is_the_vendors(store, settings, mail, to):
    mail("i", "FW: invoice", "Please pay.", sender=MIKE, to=to, files=[("HS-5.txt", PAPER.format(5))])
    bill = _bills(store, settings)["HS-5"]
    assert (bill["vendor"], bill["via"]) == ("Harbor Supply LLC", "from Mike Reyes")
    assert senders.many_senders(store.get_email("i"), company.ours(store, settings)) == "colleague"


def test_the_company_is_looked_up_quickly_in_a_full_mailbox(store, settings, monkeypatch):
    settings.mailbox = ""
    counted = []
    monkeypatch.setattr(store, "company_signs", lambda: {"mailboxes": [], "trusted": [], "emails": 20_000})
    monkeypatch.setattr(store, "recipient_domains", lambda: counted.append(1) or ([("ridgeline.example", 900)], 1000, {}))
    for _ in range(50):
        assert company.ours(store, settings) == {"ridgeline.example"}
    assert len(counted) == 1


def test_a_hold_from_the_companys_second_domain_counts(store, settings, mail, monkeypatch):
    # Both of the user's mailboxes are the company's: a colleague's words at either one are read on Bills to pay.
    monkeypatch.setattr(company, "ours", lambda store, settings: frozenset({"ridgeline.example", "ridgelinehomes.example"}))
    mail("bill", "Invoice HS-1", "Attached.", files=[("HS-1.txt", PAPER.format(1))], days=3)
    mail("stop", "Harbor invoice HS-1", "Please hold HS-1 until the delivery is checked.", sender=("Lee Park", "lee@ridgelinehomes.example"), to=(ME,))
    mail("stranger", "Harbor invoice HS-1", "OK to pay HS-1.", sender=("Eve", "eve@stranger.example"), to=(ME,), days=0.5)
    bill = next(bill for bill in _bills(store, settings).values() if "HS-1" in str(bill["invoice"]))
    assert bill["hold"] and not bill["ok"]
