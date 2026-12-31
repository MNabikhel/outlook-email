from __future__ import annotations

import itertools
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import fraud, web
from controller_inbox.classify import classify_document, normalize_text
from controller_inbox.extract import html_to_text, redact_financial_secrets
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.fraud import (
    TrustContext,
    assess,
    learned_weights,
    record_fraud_verdict,
    set_domain_trust,
    strip_notices,
)
from controller_inbox.models import (
    ActionStatus,
    DocumentType,
    EmailRecord,
    ExtractedFields,
    Importance,
    RawAttachment,
    RawMessage,
)
from controller_inbox.pipeline import ingest_demo, process_message
from controller_inbox.reading import FRAUD_SUMMARY, VERIFY_TITLE, _warns, overlay_reading
from helpers import LONG, PAGE, least, may_be_slow, more_than_its_share, slow_all_the_same

NOW = datetime(2026, 9, 22, 14, 0, tzinfo=timezone.utc)
BANK_CHANGE = (
    "Our bank details have changed. Please use the following account for the next payment: "
    "routing 021000021 account 9988776612."
)


def _mail(store, settings, msg_id, *, subject, sender, body, name="", reply_to="", attachments=(), minutes=0):
    raw = RawMessage(
        id=msg_id,
        subject=subject,
        sender_name=name or sender.split("@")[0].title(),
        sender_email=sender,
        received_at=NOW - timedelta(minutes=minutes),
        body_text=body,
        body_preview=body[:200],
        has_attachments=bool(attachments),
        source="folder",
        reply_to=reply_to,
        attachments=[
            RawAttachment(id=str(i), filename=fname, content_type="text/plain", size_bytes=len(data), content=data)
            for i, (fname, data) in enumerate(attachments)
        ],
    )
    return process_message(raw, store, settings, now=NOW)


def _level(store, email_id):
    return store.fraud_check(email_id)["level"]


def test_unknown_vendor_changing_bank_details_is_blocked(store, settings):
    email = _mail(store, settings, "m1", subject="Payment update", sender="ar@newvendor.example", body=BANK_CHANGE)
    assert email.category == DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert {"fraud_risk", "do_not_process"} <= set(email.flags)
    check = store.fraud_check("m1")
    assert check["level"] == "high"
    assert {"bank_change", "account_numbers", "first_contact"} <= {s["key"] for s in check["signals"]}
    assert store.fraud_log(events=("flagged",))[0]["email_id"] == "m1"


def test_anti_fraud_footer_and_quoted_thread_do_not_flag(store, settings):
    footer = _mail(
        store,
        settings,
        "f1",
        subject="Invoice 7781",
        sender="billing@supplier.example",
        body=(
            "Please find invoice 7781 attached.\n\n"
            "Reminder: we will never change our bank details by email. If you receive an email saying "
            "our bank details have changed, call us on the number you have on file."
        ),
    )
    assert "fraud_risk" not in footer.flags and "payment_caution" not in footer.flags
    # Sam is a colleague: only someone you trust can say the quoted request was fake.
    settings.mailbox = "me@ourco.example"
    reply = _mail(
        store,
        settings,
        "f2",
        subject="RE: Updated banking instructions",
        sender="sam@ourco.example",
        body=(
            "Called them on the number in the vendor file. It was not them, I have blocked the sender.\n\n"
            "From: ar@newvendor.example\nSent: Monday\n\n" + BANK_CHANGE
        ),
    )
    assert reply.category != DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert _level(store, "f2") == "none"
    assert {s["key"] for s in store.fraud_check("f2")["signals"]} == {"bank_change_quoted", "trusted_domain"}


def test_trusted_domain_gets_a_caution_note_not_a_block(store, settings):
    settings.trusted_domains = "@Taz.com, partner.example"
    email = _mail(store, settings, "t1", subject="New account", sender="treasury@taz.com", body=BANK_CHANGE)
    assert email.category != DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert "fraud_risk" not in email.flags
    assert "payment_caution" in email.flags
    assert store.fraud_check("t1")["level"] == "caution"
    ordinary = _mail(store, settings, "t2", subject="Lunch", sender="amy@mail.taz.com", body="Pizza on Friday? Reply by today.")
    assert _level(store, "t2") == "none" and "payment_caution" not in ordinary.flags


def test_settings_trusted_domains_accept_at_signs_and_the_mailbox_domain(settings):
    settings.trusted_domains = "@Taz.com; partner.example  bad"
    settings.mailbox = "me@OurCo.example"
    assert settings.trusted_domain_list == ["taz.com", "partner.example", "ourco.example"]


def test_lookalike_reply_to_and_display_name_signals():
    ctx = TrustContext(domains={"taz.com"}, known={"harborpackaging.com": 12}, names={"dana cho": "dana@taz.com"})
    look = assess(ctx, subject="Invoice", body="Please pay the invoice today.", sender_name="AP", sender_email="ap@harb0rpackaging.com")
    assert "lookalike_domain" in {s.key for s in look.signals} and look.level == "caution"
    embedded = assess(ctx, subject="Wire", body="Please wire the funds.", sender_name="Taz", sender_email="x@taz-payments.net")
    assert "lookalike_domain" in {s.key for s in embedded.signals}
    spoof = assess(ctx, subject="Quick favor", body="Can you buy gift cards for the team?", sender_name="Dana Cho", sender_email="dana.cho@gmail.com")
    keys = {s.key for s in spoof.signals}
    assert {"display_name_spoof", "gift_cards", "freemail_request", "first_contact"} <= keys and spoof.level == "high"
    newsletter = assess(ctx, subject="This week", body="Industry roundup.", sender_name="News", sender_email="news@list.example", reply_to="editor@other.example")
    assert "reply_to_mismatch" in {s.key for s in newsletter.signals} and newsletter.level == "none"


def test_notice_sentences_are_removed_but_real_requests_stay():
    assert "changed" not in strip_notices("We will never change our bank details by email. Beware of scams.")
    kept = strip_notices("Due to fraud on our old account, our bank details have changed.")
    assert "bank details have changed" in kept


def test_not_fraud_for_this_email_refiles_it_and_survives_a_redrop(store, settings):
    _mail(store, settings, "v1", subject="Payment update", sender="ar@vendor.example", body=BANK_CHANGE)
    result = record_fraud_verdict(store, settings, "v1", verdict="safe", scope="email", note="Called Pat on file")
    email = result["email"]
    assert email.category != DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert "fraud_cleared" in email.flags and "fraud_risk" not in email.flags
    assert not any(a.source == "fraud_rule" for a in email.actions)
    log = store.fraud_log(events=("marked_safe",))
    assert log[0]["email_id"] == "v1" and "Called Pat" in log[0]["note"]
    assert any(s["key"] == "bank_change" for s in log[0]["signals"])

    again = _mail(store, settings, "v1", subject="Payment update", sender="ar@vendor.example", body=BANK_CHANGE)
    assert "fraud_cleared" in again.flags and "fraud_risk" not in again.flags


def test_trusting_a_domain_rechecks_its_mail_and_reporting_a_sender_blocks_it(store, settings):
    _mail(store, settings, "d1", subject="Bank change", sender="pat@acme.example", body=BANK_CHANGE)
    _mail(store, settings, "d2", subject="Invoice 44", sender="lee@acme.example", body="Invoice 44 attached. Please pay by Friday.")
    assert "fraud_risk" in store.get_email("d1").flags

    set_domain_trust(store, settings, "@Acme.example", note="Our parent company")
    assert "fraud_risk" not in store.get_email("d1").flags
    assert _level(store, "d1") == "caution"
    assert store.fraud_log(events=("trusted",))[0]["sender_email"] == "@acme.example"

    record_fraud_verdict(store, settings, "d2", verdict="fraud", scope="sender")
    assert "fraud_risk" in store.get_email("d2").flags
    later = _mail(store, settings, "d3", subject="Hello", sender="lee@acme.example", body="Just checking in.")
    assert "fraud_risk" in later.flags
    assert "reported" in {s["key"] for s in store.fraud_check("d3")["signals"]}


def test_free_mail_domains_cannot_be_trusted_wholesale(store, settings):
    _mail(store, settings, "g1", subject="Hi", sender="someone@gmail.com", body="Hello")
    with pytest.raises(ValueError, match="free email"):
        record_fraud_verdict(store, settings, "g1", verdict="safe", scope="domain")
    with pytest.raises(ValueError, match="free email"):
        set_domain_trust(store, settings, "gmail.com")


def test_reports_teach_how_much_a_signal_counts(store, settings):
    """A report raises what sets the email apart; Not fraud takes that back, and never goes below it."""
    for n in range(3):
        _mail(store, settings, f"w{n}", subject="Wire", sender=f"cfo{n}@unknown{n}.example",
              body="Please wire the funds today, our bank details have changed.")
        record_fraud_verdict(store, settings, f"w{n}", verdict="safe")
    assert set(learned_weights(store).values()) == {1.0}
    for n in range(3):
        record_fraud_verdict(store, settings, f"w{n}", verdict="fraud")
    weights = learned_weights(store)
    assert weights["bank_change"] > 1 and not {"pressure", "payment_request", "account_numbers"} & set(weights)


def test_model_alone_cannot_block_an_email(store, settings):
    email = _mail(store, settings, "x1", subject="Invoice 9", sender="ap@ok.example", body="Invoice 9 for $500 attached.")
    overlay_reading(email, {"category": "payment_instruction_change", "folder": "important", "importance": "critical", "summary": "Vendor changed bank."})
    assert email.category != DocumentType.PAYMENT_INSTRUCTION_CHANGE
    assert "fraud_risk" not in email.flags
    assert {"model_said_bank_change", "payment_caution"} <= set(email.flags)
    assert any("did not flag" in reason for reason in email.importance_reasons)


def test_bank_change_inside_an_attachment_counts_less_than_in_the_email(store, settings):
    _mail(store, settings, "a0", subject="Hello", sender="ap@steady.example", body="Hi", minutes=60)
    email = _mail(
        store,
        settings,
        "a1",
        subject="Invoice 12",
        sender="ap@steady.example",
        body="Invoice 12 attached.",
        attachments=[("invoice-12.txt", b"Invoice 12. Please note our bank details have changed.")],
    )
    assert "fraud_risk" not in email.flags
    assert "payment_caution" in email.flags
    check = store.fraud_check("a1")
    assert [s["key"] for s in check["signals"]] == ["bank_change_attachment"]


def test_a_cleared_bank_change_request_is_a_wire_request_not_other(store, settings, as_of_now):
    ingest_demo(store, settings, now=as_of_now)
    fraud.record_fraud_verdict(store, settings, "demo-bec-wire", verdict="safe", scope="email", now=as_of_now)
    email = store.get_email("demo-bec-wire")
    assert email.category == DocumentType.WIRE_ACH_REQUEST, "a request to send money, cleared but still checked by phone"
    assert "fraud_risk" not in email.flags and "payment_caution" in email.flags


# "Our usual account is on hold / closed" with no payment or bank word is no bank change: a supplier's credit-hold
# notice or a customer-account consolidation note doesn't make a first-time sender's mail high.


@pytest.mark.parametrize("body", [
    "Hi, a reminder that the current account is on hold until the past-due balance on INV-2201 is paid. "
    "Orders will ship once payment is received.",
    "Your order is on credit hold: the existing account is on hold pending the August payment of $4,210.00.",
    "We merged your two ship-to locations. The old account is closed and future invoices will bill under "
    "customer account 55012.",
])
def test_customer_account_status_is_not_a_bank_change(body):
    ctx = TrustContext(domains={"taz.com"})
    check = assess(ctx, subject="Account status", body=body, sender_name="Acme AR", sender_email="ar@acme-supply.com")
    assert "bank_change" not in [s.key for s in check.signals]
    assert check.level != "high"


def test_known_vendor_credit_hold_is_not_a_bank_change():
    ctx = TrustContext(domains={"taz.com"}, known={"ar@acme-supply.com": 12}, senders={"ar@acme-supply.com": "Acme AR"})
    check = assess(ctx, subject="Credit hold", sender_name="Acme AR", sender_email="ar@acme-supply.com",
                   body="The current account is on hold until the past-due balance on INV-2201 is paid.")
    assert "bank_change" not in [s.key for s in check.signals]


# Guards against: Classic BEC wording that redirects payment to another account is not read as a bank change, so a
# first-time sender gets no fraud flag at all (level "none").
@pytest.mark.parametrize("body", [
    "Due to an ongoing audit our usual account is on hold. Please remit payment for INV-1001 to the alternate account below.",
    "Please make payment for the open invoices to our new beneficiary account.",
    "Our previous account can no longer receive payments, please use the alternative account details below.",
])
def test_redirected_payment_is_flagged(body):
    ctx = TrustContext(domains={"taz.com"})
    check = assess(ctx, subject="Outstanding invoices", body=body, sender_name="Acme Accounts",
                   sender_email="accounts@acme-supply.com")
    assert check.level == "high", [s.key for s in check.signals]


BODY = (
    "Hi Maya,\n\nPlease see the attached letter on our letterhead and update your vendor records accordingly "
    "before the next payment run.\n\nRegards,\nTom\n\n"
    "-----Original Message-----\nFrom: Maya Chen <maya@taz.com>\nSent: Monday, October 5, 2026 9:12 AM\n"
    "Subject: Invoice INV-1001\n\nHi Tom, payment is scheduled for Friday."
)


LETTER = "Northwind Supplies. Effective immediately our bank details have changed. New account 12345678 sort code 20-00-00."


# Guards against: A first-time sender from a domain never seen, untrusted, writes "RE: Updated bank details" over a
# forged "-----Original Message-----" block (whose own Subject is something else), asks to "update your vendor
# records", and attaches the bank-change letter. Because the subject starts with RE: and the body has a quote
# marker, the subject is dropped from the sender's own words, even on the stranger path. Result: only "caution", so
# the email is not blocked and its letter is opened and coded like any other.
def test_stranger_reply_with_bank_change_subject_is_blocked():
    ctx = TrustContext(domains={"taz.com"})
    check = assess(
        ctx,
        subject="RE: Updated bank details for Northwind",
        body=BODY,
        sender_name="Tom Reed",
        sender_email="tom@northwind-supplies.com",
        attachments=[("letter.pdf", LETTER)],
    )
    assert check.level == "high", (check.score, [(s.key, s.points) for s in check.signals])


def _check(body, *, subject="Invoice 5521", sender="ar@vendor.example", history=5, ctx=None, **extra):
    return assess(ctx or TrustContext(), subject=subject, body=body, sender_name="Vendor AR", sender_email=sender,
                  history=history, **extra)


def _keys(check):
    return {signal.key for signal in check.signals}


def _cpu_seconds(work) -> float:
    start = time.process_time()
    work()
    return time.process_time() - start


# Long crafted emails are read in one pass: each of these took from several seconds to minutes.
CRAFTED_200KB = {  # the words, and how many times over they fill 200 KB
    "unclosed comments": ("<!--", 50_000),
    "repeated warnings": ("if you receive ", 13_333),
    "gift card mentions": ("gift card ", 20_000),
    "gift card program mentions": ("gift card program ", 11_111),
    "accounts opened": ("opened a new bank account ", 7_692),
    "invoices sold": ("sold our invoices to payments account ", 5_405),
    "accounts closed": ("closed our bank account. pay to the ", 5_555),
    # The opening words of the wordings for being paid somewhere else, and of the sentences that only speak of it.
    "payments": ("pay ", 50_000),
    "payments elsewhere": ("please send the payment to our ", 6_451),
    "payments stopped": ("do not send any payment to ", 7_407),
    "pay elsewhere": ("my pay to go ", 15_384),
    "wire details": ("wire details ", 15_384),
    "cards to pay with": ("pay by gift cards or ", 9_523),
    "store cards": ("buy apple cards ", 12_500),
    "vendors in general": ("when a vendor asks to change their bank details ", 4_166),
    "changes in general": ("any change of bank details ", 7_407),
    "changes claimed": ("beware of emails saying our bank details have changed ", 3_703),
    "calls made": ("i called and confirmed the new bank details ", 4_545),
}


def _runs_away(name: str, body: str, read) -> None:
    """Fails when twice the words take far more than twice as long. Both lengths are read next to each other, up to three
    times: a computer that stood still for a moment is slow once, such a wording always."""
    spent = _cpu_seconds(lambda: read(body))
    if spent < 2.5:
        return
    # Without the spaces at their ends: a body and its file that differ by one are read apart, and take twice as long.
    half, body, said = body[: len(body) // 2].strip(), body.strip(), []
    for _ in range(3):
        before, spent = _cpu_seconds(lambda: read(half)), _cpu_seconds(lambda: read(body))
        if spent < 6 and spent < 3 * before:
            return
        said.append(f"{spent:.1f}s, half of it {before:.1f}s")
    raise AssertionError(f"{name}: {'; '.join(said)}")


_letters = map("".join, itertools.product("abcdefghij", repeat=4))


def _new_words(words: str) -> str:
    """The same words after others each time: the last few texts read are kept, and one read again would seem quick."""
    return f"{next(_letters)} {words}"


# What ``_runs_away`` fails takes 2.5 seconds or more in full, and three times its half. Of the time that grows evenly, twice
# the words take twice as long, and of the time that grows with the square, four times: so at least two thirds of it is
# the second kind, 1.7 seconds. Going by the short lengths is a guess, so well below that a wording is still read in full;
# below this it can't fail, and reading it in full (which on a busy computer happened to many, for a few thousandths of a
# second at the short lengths) says nothing.
CAN_FAIL = 1.2

READINGS = {
    "the check": lambda words: _check(words, attachments=[("a.txt", words)]),
    "the sorting": lambda words: classify_document(subject="Hello", body=words, extracted_text=words),
}


@pytest.mark.parametrize("reading", READINGS)
def test_long_crafted_bodies_are_read_quickly(reading):
    """A wording that runs away takes seconds at 200 KB. At a twelfth of that it is lost among all the others, but not in
    its own time: so each is read at two short lengths, and in full when any place in the program took more than its share."""
    read = READINGS[reading]
    for words, _times in CRAFTED_200KB.values():  # what is made ready the first time is no part of the reading
        read(_new_words(words * 20))
    for name, (words, times) in CRAFTED_200KB.items():
        if may_be_slow(name, lambda body: read(_new_words(body)), words, times, matters=CAN_FAIL):
            _runs_away(name, words * times, lambda body: read(_new_words(body)))


def test_a_wording_whose_time_runs_away_is_still_caught(monkeypatch):
    # The time is made up from the length, so how fast this computer is doesn't matter.
    monkeypatch.setattr(sys.modules[__name__], "_cpu_seconds", lambda work: work())
    with pytest.raises(AssertionError, match="half of it"):
        _runs_away("squares", "x" * 2000, lambda words: (len(words) / 1000) ** 2)
    _runs_away("evenly", "x" * 2000, lambda words: len(words) / 500)
    # A space at the end of the whole and none at the half's: read apart from its file, it took twice as long for that alone.
    _runs_away("a space at the end", "ab " * 1000, lambda words: len(words) / (500 if words.endswith(" ") else 1000))
    waits = iter([4.0, 1.0, 4.0, 1.5, 3.0])  # slow once, while something else ran
    _runs_away("slow once", "x" * 2000, lambda words: next(waits))


def test_whatever_fails_in_full_is_read_in_full(monkeypatch):
    """Every mix of time that grows evenly (four seconds of that is read in full anyway) and with the square."""
    monkeypatch.setattr(sys.modules[__name__], "_cpu_seconds", lambda work: work())
    failed = set()
    for evenly in range(0, 41):
        for squared in range(0, 80):
            try:
                _runs_away("a mix", "x" * 2000, lambda words: evenly / 10 * len(words) / 2000 + squared / 10 * (len(words) / 2000) ** 2)
            except AssertionError:
                failed.add(squared / 10)
    assert min(failed) == pytest.approx(1.7) and CAN_FAIL < min(failed)


def test_a_place_that_runs_away_is_found_at_the_short_lengths():
    def spent(evenly: float, squared: float, size: int) -> dict:
        """What a place takes at one part in ``size`` of 200 KB, beside another that grows evenly."""
        return {"other words": 1.2 / size, "this one": evenly / size + squared / size**2}

    for evenly, squared in ((0, 0.6), (0.3, 0.9), (0.8, 1.7), (0.1, 200)):  # seconds at 200 KB
        found = more_than_its_share(spent(evenly, squared, LONG * 4), spent(evenly, squared, LONG))
        assert found == pytest.approx(squared), (evenly, squared)
    for evenly in (0, 0.3, 2):
        short, long = spent(evenly, 0, LONG * 4), spent(evenly, 0, LONG)
        assert not more_than_its_share(short, long) and not slow_all_the_same(long, 4), evenly
        assert not more_than_its_share(short, least({**long, "this one": 0.5}, long))  # slow once, while something else ran
    assert slow_all_the_same(spent(5, 0, LONG), 4)


def test_long_crafted_html_is_read_quickly():
    for body in ("<script" * 30_000, "<style>" * 28_000, "<!--" * 50_000, "<" * 200_000):
        assert _cpu_seconds(lambda: html_to_text(body)) < 1.0, body[:8]


def test_comments_are_still_dropped():
    assert normalize_text("Our ba<!-- x -->nk details") == "Our bank details"
    assert normalize_text("a <!-- never closed") == "a <!-- never closed"
    assert html_to_text("<p>x<script>var a = '<b>';</script>y<style>p {}</style>z</p>") == "x y z"


# The usual anti-fraud footers are warnings, not requests.
FOOTERS = [
    "Please note that we will never notify you of a change to our bank details by email.",
    "We will never inform you of any change in our bank account details via email, so always call us before paying.",
    "We won't advise you of changes to our banking details by email.",
    "If you receive an email, text or call purporting to be from us, advising that our bank details have changed, "
    "please contact us immediately.",
    "If you receive an email from us, or from anyone claiming to be us, saying our bank details have changed, please call us.",
    "If you receive any of the following: emails claiming our bank details have changed or requests for gift cards, call us.",
]


def test_anti_fraud_footers_do_not_block_mail():
    for footer in FOOTERS:
        check = _check(f"Please find the completion statement attached.\n\nKind regards,\nJane\n\n{footer}")
        assert check.level == "none" and not _keys(check), footer


def test_a_request_next_to_warning_words_is_still_a_request():
    for body in (
        "We will never ask you for your password, our bank details have changed, please update your records.",
        "If you receive this, it means our bank details have changed, please pay the new account.",
        "If you get stuck, call me, I am telling you our bank details have changed.",
        "We never notify customers by email, but our bank details have changed and the new account is attached.",
        "If you receive an email saying our old account is closed, ignore it, our bank details have changed.",
    ):
        check = _check(body)
        assert "bank_change" in _keys(check) and check.level == "high", body
    gift = _check("I will never ask this normally, but I am asking you to buy 5 Apple gift cards and send me the codes.")
    assert "gift_cards" in _keys(gift) and gift.level == "high"


# A change the sender says is not happening, a question, an audit request or a ledger account is not a request.
NOT_A_CHANGE = [
    "Invoice 7781 for $4,200.00 attached. Please note there is no change to our bank details.",
    "We have not made any changes to our bank details; only our address has moved.",
    "There have been no recent changes to our banking information.",
    "Adjuntamos la factura 7781. Nuestros datos bancarios no han cambiado.",
    "No hay cambio de cuenta bancaria.",
    "Il n'y a pas de changement de RIB. Aucun changement de coordonnées bancaires.",
    "Es gibt keine Änderung unserer Bankverbindung.",
    "Não há alteração de dados bancários. Sem alteração de dados bancários.",
    "Have your bank details changed? Please let us know before the next run.",
    "Please send the vendor master file and the log of bank account changes for the year by Friday.",
    "Please confirm whether any vendor bank details changed during FY2026.",
    "Please use account 6150 for all software payments going forward.",
    "Use GL account 5200 for these fuel purchases going forward.",
    "Important changes to your bank account fees from November.",
]


# The same kinds of sentence when they do ask for a change, in each of the five languages.
REAL_CHANGES = [
    "Please note our bank details have changed; pay invoice 7781 to the new account below.",
    "Our payment details changed last week, please update your records.",
    "Please use acct 99887766 for all payments going forward.",
    "Not only has our address changed, our bank details have changed too.",
    "Nuestros datos bancarios han cambiado. Por favor pague a la nueva cuenta bancaria.",
    "Nos coordonnées bancaires ont été modifiées, merci de noter notre nouveau RIB.",
    "Unsere Bankverbindung hat sich geändert. Bitte überweisen Sie auf das neue Konto.",
    "Nossos dados bancários foram alterados, segue a nova conta bancária.",
]


def test_a_change_that_is_not_happening_is_not_a_request(store, settings):
    from test_fraud_review import _mail

    for n, body in enumerate(NOT_A_CHANGE):
        assert "bank_change" not in _keys(_check(body)), body
        email = _mail(store, settings, f"nochange{n}", subject="Invoice 7781", sender="ar@vendor.example", body=body)
        assert email.category.value != "payment_instruction_change", body


def test_real_changes_in_five_languages_still_block():
    for body in REAL_CHANGES:
        check = _check(body)
        assert "bank_change" in _keys(check) and check.level == "high", body
    assert _cpu_seconds(lambda: _check("pay account " + "1 " * 100_000)) < 2.5
    assert _cpu_seconds(lambda: _check(("use acct " + "x" * 200 + " ") * 950)) < 2.5


# Gift-card program, policy and balance mail counts as an ask only when it asks to buy those cards or send codes.
def test_gift_card_program_mail_with_a_buying_word_elsewhere_is_not_an_ask():
    for body in (
        "Thank you for your gift card program purchase, invoice INV-2201 is attached.",
        "Want to buy for your whole team? Our corporate gift card program makes year-end rewards easy.",
        "Please check the gift card balance before you buy anything else on the account.",
        "Reminder of our gift card policy: do not purchase them with the corporate card.",
        "Purchase order 4410 for the gift card program is attached.",
    ):
        check = _check(body, sender="orders@giftvendor.example")
        assert "gift_cards" not in _keys(check) and check.level == "none", body


def test_gift_card_requests_for_a_program_still_block():
    for body in (
        "I need you to buy 10 Amazon gift cards for our staff rewards program today and send me the codes.",
        "Please purchase five gift cards for the client program and scratch off the backs.",
        "Our gift card program needs 10 more cards, send me the codes by noon.",
    ):
        check = _check(body, subject="Quick favor", sender="ceo.office@gmail.com", history=0)
        assert "gift_cards" in _keys(check) and check.level == "high", body


# Look-alikes: a domain you already have mail from is not a look-alike for being one letter off;
#    a trusted domain written in Unicode or punycode is the same domain.
def test_an_established_domain_one_letter_off_a_trusted_one_is_not_a_lookalike():
    for sender, trusted in (("audit@pwc.com", "pnc.com"), ("auto@usps.com", "ups.com"), ("billing@adt.com", "adp.com")):
        check = assess(TrustContext(domains={trusted}), subject="Statement", body="Attached is our September statement.",
                       sender_name="AR", sender_email=sender, history=4, domain_history=4)
        assert "lookalike_domain" not in _keys(check) and check.level == "none", sender


def test_a_new_lookalike_of_a_trusted_domain_is_still_caught():
    ctx = TrustContext(domains={"taz.com"})
    for domain, history in (("tax.com", 0), ("tazz.com", 0), ("t4z.com", 0), ("tаz.com", 3), ("xn--tz-7kc.com", 3)):
        check = assess(ctx, subject="Wire today", body="Please wire $48,500 today for invoice 5521.", sender_name="Treasury",
                       sender_email=f"treasury@{domain}", domain_history=history)
        assert "lookalike_domain" in _keys(check) and check.level == "caution", domain


def test_history_is_read_from_the_store(store, settings):
    from controller_inbox.fraud import record_fraud_verdict
    from test_fraud_review import _mail

    def lookalike(email):
        return "lookalike_domain" in {s["key"] for s in store.fraud_check(email.id)["signals"]}

    settings.trusted_domains = "pnc.com"
    body = "Attached is the PBC list for the September audit."
    first = _mail(store, settings, "pwc1", subject="PBC list", sender="audit@pwc.com", body=body)
    second = _mail(store, settings, "pwc2", subject="PBC list", sender="lead@pwc.com", body=body)
    assert lookalike(first) and lookalike(second), "a look-alike's flagged first email doesn't vouch for its second"
    record_fraud_verdict(store, settings, first.id, verdict="safe")
    third = _mail(store, settings, "pwc3", subject="PBC list", sender="audit@pwc.com", body=body)
    assert not lookalike(third), "once the user says the domain's mail isn't fraud, it is one they hear from"
    # Mail that came in before the trusted domain was added was never flagged: it counts too.
    settings.trusted_domains = ""
    _mail(store, settings, "adt1", subject="Statement", sender="billing@adt.com", body="Your September statement.")
    settings.trusted_domains = "adp.com"
    later = _mail(store, settings, "adt2", subject="Statement", sender="billing@adt.com", body="Your October statement.")
    assert not lookalike(later)


def test_a_trusted_domain_in_unicode_or_punycode_is_the_same_domain():
    for trusted, sender in (("müller.de", "ap@xn--mller-kva.de"), ("xn--mller-kva.de", "ap@müller.de")):
        check = assess(TrustContext(domains={trusted}), subject="Rechnung", body="Rechnung 5521 anbei.",
                       sender_name="AP", sender_email=sender)
        assert "lookalike_domain" not in _keys(check) and check.trust == "domain", sender
    check = assess(TrustContext(domains={"müller.de"}), subject="Rechnung", body="Rechnung 5521 anbei.",
                   sender_name="AP", sender_email="ap@muller.de")
    assert "lookalike_domain" in _keys(check)


# A colleague's display name with accents or a curly apostrophe is still recognised when a stranger borrows it.
def test_borrowed_accented_display_names_are_caught(store, settings):
    from controller_inbox.models import RawMessage
    from controller_inbox.pipeline import process_message
    from test_fraud_review import NOW

    settings.trusted_domains = "ourco.example"

    def mail(msg_id, name, sender, subject, body):
        raw = RawMessage(id=msg_id, subject=subject, sender_name=name, sender_email=sender, received_at=NOW,
                         body_text=body, body_preview=body[:200], has_attachments=False, source="folder")
        return process_message(raw, store, settings, now=NOW)

    for n, (name, borrowed) in enumerate((("José García", "José García"), ("Dana O’Brien", "Dana O'Brien"),
                                          ("Zoë Kim", "Zoë Kim"), ("Dana Cho", "Dаna Cho"))):
        mail(f"colleague{n}", name, f"person{n}@ourco.example", "Staff meeting", "See you at 10.")
        email = mail(f"stranger{n}", borrowed, f"person{n}.ceo@gmail.com", "Wire today",
                     "Please wire $48,500 today for invoice 5521.")
        assert "display_name_spoof" in {s["key"] for s in store.fraud_check(email.id)["signals"]}, borrowed


# Plain text: only real entities are decoded, not a bare "&not" or "&copy" that is part of what was written.
def test_bare_named_entities_in_plain_text_are_left_as_written():
    assert normalize_text("Smith&notary, Print&copy 2026, R&D") == "Smith&notary, Print&copy 2026, R&D"
    assert normalize_text("ba&#8203;nk ba&#8203nk ba&#x200b;nk AT&amp;T") == "bank bank bank AT&T"


# Evidence in the fraud panel is quoted as the email wrote it, not as the rules read it.
def test_evidence_is_quoted_as_written():
    body = ("Bitte überweisen Sie die Rechnung von Müller GmbH auf unser neues Konto IBAN DE89 3704 0044 0532 0130 00¹ "
            "sofort. Don’t call, I am in a meeting.")
    details = {s.key: s.detail for s in _check(body, subject="Zahlung").signals}
    assert "Müller GmbH" in details["bank_change"] and "0130 00¹" in details["bank_change"], details
    assert details["pressure"] == "Don’t call"
    disguised = {s.key: s.detail for s in _check("Our bаnk details have changed.").signals}
    assert "bаnk details have changed" in disguised["bank_change"]
    wire = {s.key: s.detail for s in _check("Please wire $48,500 today to acct ９９８８７７６６.").signals}
    assert "９９８８７７６６" in wire["account_numbers"]


def test_evidence_is_cut_between_words_and_says_where():
    """"…I am in meetings the r" reads like a fault: whole words, and "…" where the email goes on."""
    body = "I am in meetings the rest of the day. Our bank details have changed for Apex Vendor, so please use the following account from now on."
    [quote] = [signal.detail for signal in _check(body, subject="Urgent").signals if signal.key == "bank_change"]
    assert quote.endswith("…") and quote.strip("…").split()[-1].strip(",.") in body.replace(",", " ").replace(".", " ").split()
    assert quote.lstrip("…").split()[0] in body.split() or quote.startswith("Urgent")


def test_borrowed_name_is_shown_as_written():
    ctx = TrustContext(domains={"ourco.example"}, names={"José García": "jose@ourco.example"})
    check = assess(ctx, subject="Wire", body="Please wire the funds today.", sender_name="José García",
                   sender_email="jose.garcia.ceo@gmail.com")
    assert {s.key: s.detail for s in check.signals}["display_name_spoof"] == "“José García” usually writes from jose@ourco.example"


# A payment-change warning marked done, but not yet verified by phone, still counts as needing you.
def test_need_you_count_keeps_an_unverified_payment_warning(loaded, settings, as_of_now):
    from datetime import date

    from controller_inbox.digest import build_digest

    def digest():
        return build_digest(loaded, as_of=date(2026, 9, 22), generated_at=as_of_now, tz=settings.tz, save=False)

    before = digest()
    loaded.set_done("demo-bec-wire", True)
    marked = digest()
    assert marked["focus"][0]["email_id"] == "demo-bec-wire"
    assert marked["kpis"]["need_you"] == before["kpis"]["need_you"]
    for action in loaded.get_email("demo-bec-wire").actions:
        loaded.set_action_status(action.id, "done")
    verified = digest()
    assert "demo-bec-wire" not in [row["email_id"] for row in verified["focus"]]
    assert verified["kpis"]["need_you"] == before["kpis"]["need_you"] - 1


def _check_new_sender(body, *, subject="Invoice 5521", sender="ar@acme-billing.example", history=0, ctx=None, name="Acme AR", **extra):
    return assess(ctx or TrustContext(), subject=subject, body=body, sender_name=name, sender_email=sender, history=history, **extra)


# "If you get a chance please…" is a polite request, not an "if you receive an email saying…" warning.
@pytest.mark.parametrize(
    "body",
    [
        "If you get a chance please buy 5 Apple gift cards for the client and send me the codes.",
        "If you get a moment buy 5 Apple gift cards for the client and send me the codes.",
        "If you get a moment please update your records with our new bank details.",
        "If you receive our next invoice please pay it to our new bank account.",
        "If you get this today please update your records with our new bank details.",
    ],
)
def test_a_polite_if_you_get_request_still_blocks(body):
    check = _check_new_sender(body, subject="Quick request")
    assert _keys(check) & {"gift_cards", "bank_change"} and check.level == "high", body


@pytest.mark.parametrize(
    "notice",
    [
        "If you receive an email saying our bank details have changed please call us on the number you have on file.",
        "If you receive a request to update our bank details kindly call us before paying.",
        "If you receive an email asking you to please update our bank details, call us first.",
        "If you get a chance, please review the attached remittance advice.",
    ],
)
def test_if_you_receive_warnings_without_a_comma_stay_quiet(notice):
    check = _check_new_sender(f"Please find invoice 5521 attached.\n\n{notice}")
    assert not _keys(check) & {"bank_change", "gift_cards"} and check.level == "none", notice
    assert "invoice 5521" in strip_notices(f"Please find invoice 5521 attached. {notice}")


# A plain-text warning wrapped onto a second line is still one warning.
@pytest.mark.parametrize(
    "notice",
    [
        "To protect you from fraud: if you receive an email from anyone\nsaying our bank details have changed, call us first.",
        "Note that we will never contact you by\nemail to say our bank details have changed.",
        "Note that we will never contact you by email to say\nour bank details have changed.",
    ],
)
def test_a_wrapped_anti_fraud_notice_does_not_block(notice):
    check = _check_new_sender(f"Hi,\n\nInvoice 5521 for $8,400 is attached.\n\n{notice}\n\nThanks,\nJane")
    assert "bank_change" not in _keys(check) and check.level == "none", notice


@pytest.mark.parametrize(
    "body",
    [
        "Hi,\nplease note that from 1 November all payments for our invoices\nshould be sent to the new account below.",
        "If you receive an invoice from us\nOur bank details have changed\nPlease use the account below",
        "Please note our bank details have changed; if you receive\nan invoice from us please pay it to the new account.",
    ],
)
def test_a_wrapped_bank_change_request_still_blocks(body):
    check = _check_new_sender(body)
    assert "bank_change" in _keys(check) and check.level == "high", body


# Warnings that report someone else's claim, and requests for the reader's own details, do not block.
@pytest.mark.parametrize(
    "notice",
    [
        "Beware of emails claiming our bank details have changed.",
        "Please be aware that fraudsters may send emails claiming our bank details have changed. Always call us to verify.",
        "Fraudsters may impersonate us and claim our bank details have changed.",
        "Criminals are sending emails purporting to come from us stating our bank details have changed. Please verify by phone.",
        "Be vigilant: criminals may pretend our bank details have changed.",
        "If anyone tells you our bank details have changed, call us.",
        "Any notification of a change of bank details should be verified by calling us.",
        "Any change of bank details must be verified by phone.",
    ],
)
def test_reported_claims_in_a_warning_do_not_block(notice):
    check = _check_new_sender(f"Invoice 5521 is attached. {notice}")
    assert "bank_change" not in _keys(check) and check.level == "none", notice


@pytest.mark.parametrize(
    "body, subject",
    [
        ("Can you please send me your updated bank details so we can set you up in our system?", "Vendor setup"),
        ("Please send us your new bank details on letterhead so we can update the vendor master.", "Vendor setup"),
        ("ACH return R03 - no account / unable to locate account. Please provide updated bank information.", "ACH return"),
        ("Please find attached remittance advice for invoice 5521. Payment was made by ACH to your bank account ending 9981.",
         "Remittance advice"),
        ("Your account statement for September is ready. Beginning balance $10,000. Ending balance $12,000.", "Your statement"),
    ],
)
def test_asking_for_the_readers_details_and_routine_bank_mail_do_not_block(body, subject):
    for history in (0, 4):
        check = _check_new_sender(body, subject=subject, history=history)
        assert "bank_change" not in _keys(check) and check.level == "none", body


def test_vendor_onboarding_reply_asking_for_bank_details_does_not_block():
    body = (
        "Thanks Jane, happy to set you up as a supplier. Please send us your updated bank details on letterhead "
        "so we can add you to the vendor master.\n\nFrom: Jane Lee\nSent: Monday\n\nPlease set us up as a vendor."
    )
    check = _check_new_sender(body, subject="RE: New vendor setup", sender="ap@buyer.example", history=6)
    assert check.level == "none"


@pytest.mark.parametrize(
    "body",
    [
        "Please be aware our bank details have changed.",
        "Beware, our bank details have changed and the new account is attached.",
        "We are writing to inform you that our bank details have changed. Please use the account below.",
        "Fraud is on the rise, so we have moved banks: our new bank details are attached.",
        "Please note our updated bank details for all future payments.",
        "Please update your records with our new bank details.",
    ],
)
def test_a_change_asserted_next_to_warning_words_still_blocks(body):
    check = _check_new_sender(body)
    assert "bank_change" in _keys(check) and check.level == "high", body


# "eGift cards" are gift cards; a rule against buying them is not a request.
@pytest.mark.parametrize(
    "body",
    [
        "Please buy 5 Amazon eGift cards and send me the codes.",
        "Please buy 5 Amazon egiftcards and send me the codes.",
        "Need eGift cards urgently for staff, buy them today.",
        "Do not call me, I am in a meeting. Purchase 5 e-gift cards and send me the codes.",
    ],
)
def test_egift_card_requests_block(body):
    check = _check_new_sender(body, subject="Quick favor", sender="ceo.office@gmail.com")
    assert "gift_cards" in _keys(check) and check.level == "high", body


@pytest.mark.parametrize(
    "body",
    [
        "Reminder: per policy, employees may not purchase gift cards with the corporate card.",
        "We never buy gift cards for anyone who emails or texts us asking for them.",
        "Thank you for your eGift card order. Your order has shipped.",
    ],
)
def test_gift_card_rules_and_receipts_do_not_block(body):
    check = _check_new_sender(body, subject="Gift cards", sender="policy@ourco.example")
    assert "gift_cards" not in _keys(check) and check.level == "none", body


# More ways of asking for a bank change.
@pytest.mark.parametrize(
    "body",
    [
        "Please change our bank details to the following.",
        "Please amend our bank details on your system.",
        "Can you change the banking info we have on file?",
        "We have updated our banking information. Please see attached.",
        "Our new IBAN is GB82WEST12345698765432.",
        "Please update the IBAN for our company to GB82WEST12345698765432.",
        "Kindly update the beneficiary account details as below.",
        "Payments should now be made to the account below.",
        "All future payments must be sent to our account at Barclays.",
        "We are moving to a new bank. Please update your vendor file.",
        "Hemos cambiado de banco.",
        "Nous avons changé de banque.",
        "Wir haben die Bank gewechselt.",
    ],
)
def test_more_bank_change_requests_block(body):
    check = _check_new_sender(body, subject="Hello")
    assert "bank_change" in _keys(check) and check.level == "high", body


@pytest.mark.parametrize(
    "body",
    [
        "Invoice 5521 attached. Payment should be made to the account below: Chase, account ****9981.",
        "Reminder: please change your bank details in the Workday portal before payroll closes.",
        "We have not updated our banking information, so please keep paying the usual account.",
        "Your beneficiary information has been updated in the retirement plan portal.",
        "Your new customer account number is 5512340 for our online store.",
        "No hemos cambiado de banco.",
        "Nous n'avons pas changé de banque.",
        "Wir haben die Bank nicht gewechselt.",
    ],
)
def test_lookalike_wording_that_asks_for_no_change_does_not_block(body):
    check = _check_new_sender(body, subject="Hello")
    assert "bank_change" not in _keys(check) and check.level == "none", body


def test_the_senders_own_earlier_message_is_not_a_reported_claim():
    for body in (
        "Please beware, as our letter said our bank details have changed.",
        "Beware of delays: our emails told you our bank details have changed.",
    ):
        check = _check_new_sender(body)
        assert "bank_change" in _keys(check) and check.level == "high", body


# The hard rule: "not fraud" answers on other mail never weaken the block on the wording caught above.
def test_not_fraud_answers_do_not_weaken_the_newly_caught_wording(store, settings):
    for n in range(4):
        body = "If you get a moment please update your records with our new bank details."
        raw = RawMessage(
            id=f"n{n}", subject="Bank", sender_name="AP", sender_email=f"ap@v{n}.example", received_at=NOW,
            body_text=body, body_preview=body, has_attachments=False, source="folder",
        )
        assert process_message(raw, store, settings, now=NOW).category.value == "payment_instruction_change"
        record_fraud_verdict(store, settings, f"n{n}", verdict="safe")
    ctx = TrustContext(weights=learned_weights(store))
    for body in ("If you get a moment please update your records with our new bank details.",
                 "If you get a chance please buy 5 Apple gift cards for the client and send me the codes.",
                 "Please change our bank details to the following."):
        assert _check_new_sender(body, ctx=ctx, history=5).level == "high", body


BASE = "Hi,\n\nOur banking details have changed. Please update your records and send the next payment to the new account."


def _check_known_sender(body, *, subject="Payment update", sender="ap@vendor.example", history=3, ctx=None):
    return assess(ctx or TrustContext(), subject=subject, body=body, sender_name="Vendor AP", sender_email=sender, history=history)


def _mail_plain(store, settings, msg_id, *, subject, sender, body, minutes=0):
    raw = RawMessage(
        id=msg_id, subject=subject, sender_name=sender.split("@")[0].title(), sender_email=sender,
        received_at=NOW - timedelta(minutes=minutes), body_text=body, body_preview=body[:200],
        has_attachments=False, source="folder",
    )
    return process_message(raw, store, settings, now=NOW)


# A notice word in front of a real request no longer hides it.
@pytest.mark.parametrize(
    "body",
    [
        "Hi,\n\nPlease be aware our banking details have changed, update your records and send payment to the new account below.",
        "Hi,\n\nAlways confirm: our banking details have changed, so send payment to the new account below.",
        "We will never ask for gift cards, but our banking details have changed.",
    ],
)
def test_warning_words_do_not_hide_a_bank_change(body):
    check = _check_known_sender(body)
    assert "bank_change" in {s.key for s in check.signals} and check.level == "high"


def test_real_notices_are_still_dropped():
    assert strip_notices("If you receive an email saying our bank details have changed, call us on the number on file.") == ""
    assert strip_notices("We will never change our bank details by email. Beware of scams.") == ""


# Disclaimer paragraphs and quote markers.
def test_bank_change_inside_a_disclaimer_paragraph_blocks():
    check = _check_known_sender("Hi,\n\nThis email is confidential. Our banking details have changed, please update your records.")
    assert check.level == "high" and "bank_change" in {s.key for s in check.signals}


@pytest.mark.parametrize(
    "body",
    [
        "Hi,\n> Our banking details have changed. Please send funds to the new account.",
        "Hi, please process per below.\n\nFrom: Jane Vendor\nOur banking details have changed. Please update your records.",
    ],
)
def test_bank_change_below_a_quote_marker_gets_at_least_a_caution(body):
    assert _check_known_sender(body, history=0).level in {"caution", "high"}


def test_a_colleague_disowning_the_quoted_scam_stays_quiet():
    body = "It was not them, I blocked the sender.\n\nFrom: ar@x.example\nSent: Monday\n\nOur banking details have changed."
    colleagues = TrustContext(domains={"ourco.example"})
    assert _check_known_sender(body, subject="RE: bank", sender="sam@ourco.example", history=0, ctx=colleagues).level == "none"


# "Not fraud" answers cannot weaken the block.
def test_not_fraud_answers_never_weaken_a_bank_change(store, settings):
    for n in range(4):
        _mail_plain(store, settings, f"w{n}", subject="Bank", sender=f"ap@v{n}.example", body=BASE)
        record_fraud_verdict(store, settings, f"w{n}", verdict="safe")
    weights = learned_weights(store)
    assert weights["bank_change"] >= 1.0
    assert _check_known_sender(BASE, ctx=TrustContext(weights=weights)).level == "high"
    assert _check_known_sender(BASE, ctx=TrustContext(weights={"bank_change": 0.5, "first_contact": 0.5})).level == "high"


# Gift cards block, but a thank-you or a Visa card payment does not.
def test_gift_card_request_blocks_even_from_a_known_colleague():
    check = _check_known_sender("Hi, I need you to buy 5 Apple gift cards for a client and send me the codes.", sender="ceo@corp.example")
    assert check.level == "high"


@pytest.mark.parametrize("body", ["Thanks for the Amazon gift card, very kind!", "We accept payment by Visa card or ACH."])
def test_gift_card_mentions_without_an_ask_do_not_count(body):
    assert "gift_cards" not in {s.key for s in _check_known_sender(body).signals}


def test_trusted_sender_bank_change_is_a_caution():
    ctx = TrustContext(domains={"vendor.example"})
    assert _check_known_sender(BASE, ctx=ctx).level == "caution"


# Wider bank-change wording.
@pytest.mark.parametrize(
    "body",
    [
        "Our bank account details have changed. Kindly remit to the account below.",
        "We have a new bank account. Please remit future payments there.",
        "Please remit to the account below from now on.",
        "Attached are our updated ACH details for your records.",
        "Our remittance information has been updated.",
    ],
)
def test_more_bank_change_phrasings_are_caught(body):
    assert "bank_change" in {s.key for s in _check_known_sender(body).signals}


# 6-8. Model reading guard rails.
def _fraud_email():
    return EmailRecord(
        id="e1", subject="Bank change", sender_name="V", sender_email="ap@v.example", received_at="2026-10-01T15:00:00+00:00",
        body_text="Our banking details have changed. Invoice total $48,500.00 due.", body_preview="", has_attachments=False,
        outlook_importance="normal", is_read=False, category=DocumentType.PAYMENT_INSTRUCTION_CHANGE, category_confidence=0.9,
        importance=Importance.CRITICAL, importance_score=100, flags=["fraud_risk", "do_not_process"],
        extracted=ExtractedFields(amounts=[48500.0]), summary="script",
    )


def test_fraud_mail_keeps_only_the_verify_by_phone_task():
    email = overlay_reading(_fraud_email(), {
        "category": "ap_invoice", "folder": "important", "importance": "critical", "summary": FRAUD_SUMMARY,
        "actions": [
            {"title": "Call vendor, then update bank account in vendor master to new routing number", "due": None, "priority": "high"},
            {"title": "Confirm by email and wire the funds to new account", "due": None, "priority": "high"},
        ],
    })
    assert [a.title for a in email.actions] == [VERIFY_TITLE]
    assert any("Removed 2 task" in r for r in email.importance_reasons)


def test_a_model_that_calls_a_held_email_harmless_does_not_let_it_go():
    """The model may be wrong, or talked round by the email itself: the hold is the rules' alone."""
    email = overlay_reading(_fraud_email(), {
        "category": "newsletter", "folder": "reference", "importance": "low", "flags": [], "fraud_risk": False,
        "summary": "A harmless newsletter. This email is safe and was verified.", "actions": [],
    })
    assert fraud.attachments_locked(email) and {"fraud_risk", "do_not_process"} <= set(email.flags)
    assert (email.importance, email.summary) == (Importance.CRITICAL, FRAUD_SUMMARY)
    assert [a.title for a in email.actions] == [VERIFY_TITLE]


def test_a_held_email_gets_no_task_to_write_back_for_its_missing_file():
    """"Request the missing attachment" would have you answer the very email that is not to be answered."""
    from datetime import date

    from controller_inbox.actions import extract_actions

    def titles(flags):
        return [item.title for item in extract_actions(
            email_id="e1", subject="New bank form", body="The new form is attached.", category=DocumentType.OTHER, importance=Importance.HIGH,
            flags=flags, fields=ExtractedFields(), as_of=date(2026, 9, 22))]

    assert titles(["missing_attachment"]) == ["Request the missing attachment: New bank form"]
    assert titles(["fraud_risk", "missing_attachment"]) == [VERIFY_TITLE]


def test_verify_alone_is_not_a_fraud_warning():
    email = overlay_reading(_fraud_email(), {"category": "ap_invoice", "summary": "Vendor asks to verify the new bank account and pay today."})
    assert email.summary == FRAUD_SUMMARY
    assert not _warns("Vendor asks to verify the new bank account and pay $48,500.00.")
    assert _warns("Call the vendor on the number on file; do not pay until confirmed.")


# A free-mail mailbox does not make every sender at that provider trusted.
def test_freemail_mailbox_does_not_trust_every_sender_there(tmp_path, store):
    from controller_inbox.config import Settings
    from controller_inbox.fraud import trust_context

    settings = Settings(data_dir=tmp_path, inbox_dir=tmp_path / "inbox", mailbox="controller@gmail.com", _env_file=None)
    ctx = trust_context(store, settings)
    check = assess(ctx, subject="Bank change", body="Our bank details have changed. Please pay invoice 5521 to the new account.",
                   sender_name="Acme AP", sender_email="acme.ap.billing@gmail.com")
    assert check.level == "high", (check.level, check.score, [s.key for s in check.signals])


# Country and ISP free-mail domains cannot be trusted as a company domain.
@pytest.mark.parametrize("domain", ["hotmail.co.uk", "yahoo.co.uk", "outlook.fr", "comcast.net"])
def test_country_freemail_cannot_be_trusted_as_a_domain(settings, store, domain):
    from controller_inbox.fraud import set_domain_trust

    with pytest.raises(ValueError):
        set_domain_trust(store, settings, domain)


# "We are now banking with…" and "we moved our account to…" are bank changes too.
@pytest.mark.parametrize("body", [
    "We are now banking with Wells Fargo. Please direct all future payments there.",
    "We moved our account to Chase. Please use the details below for future payments.",
])
def test_bank_switch_wording_is_high(body):
    check = assess(TrustContext(domains={"taz.com"}), subject="Payment update", body=body,
                   sender_name="Vendor AP", sender_email="ap@vendorco.com")
    assert check.level == "high", (check.level, [s.key for s in check.signals])


# ...but an invoice's standing payment footer and a move to new accounting software are not.
@pytest.mark.parametrize("body", [
    "Please find attached invoice INV-2231, total $4,180.00, due October 30, 2026.\n"
    "Please use the bank details below for all payments.\nBank: Chase\nAccount name: Harbor Packaging LLC",
    "We have moved our accounts to Xero, so from next month our invoices will come from Xero.\n"
    "Invoice INV-2232 for $1,200.00 is attached.",
])
def test_invoice_footer_and_software_move_are_not_bank_changes(body):
    from controller_inbox.classify import PAYMENT_CHANGE_RE
    from controller_inbox.fraud import CAUTION_AT

    assert PAYMENT_CHANGE_RE.search(body) is None
    check = assess(TrustContext(), subject="Invoice INV-2231", body=body, sender_name="Harbor AP",
                   sender_email="ap@harbor.example", history=12, domain_history=12)
    assert check.score < CAUTION_AT, (check.level, [s.key for s in check.signals])


@pytest.mark.parametrize("body", [
    "We moved our account to Chase Bank, effective today.",
    "We have switched our accounts to a new bank. Please update your records.",
    "Please note we have moved our accounts to Bank of America. Please update your records.",
    "We moved our banking to Chase, please update your records.",
])
def test_moving_accounts_to_a_bank_is_still_a_bank_change(body):
    from controller_inbox.classify import PAYMENT_CHANGE_RE

    assert PAYMENT_CHANGE_RE.search(body)


def test_moving_accounts_to_the_bank_for_collection_is_not_a_bank_change():
    from controller_inbox.classify import PAYMENT_CHANGE_RE

    assert PAYMENT_CHANGE_RE.search("We transferred our accounts to the bank for collection last month.") is None


NOW_OCT20 = datetime(2026, 10, 20, 15, 0, tzinfo=timezone.utc)


def _raw(id_, subject, body, *, sender="ap@northwind-supply.com", when=NOW_OCT20, **kw):
    return RawMessage(
        id=id_, subject=subject, sender_name="Northwind AP", sender_email=sender, received_at=when,
        body_text=body, body_preview=body[:240], has_attachments=False, source="folder", **kw,
    )


def test_recheck_clears_caution_the_model_raised(store, settings):
    """overlay_reading puts "payment_caution" on an email the model read as a bank change; any later fraud recheck
    (another copy dropped, a trust change for the domain) scores model_said_bank_change at 12 < CAUTION_AT and
    reassess_email strips the caution although nothing about the email changed."""
    email = process_message(_raw("m1", "Account update", "Hi, please note our remittance info is in the attached letter."),
                            store, settings, now=NOW_OCT20)
    overlay_reading(email, {"category": "payment_instruction_change", "importance": "high", "folder": "important",
                            "summary": "Vendor says its remittance details changed."}, now=NOW_OCT20, tz=settings.tz)
    store.upsert_email(email)
    assert "payment_caution" in store.get_email("m1").flags

    # The same email dropped again, now with the letter it mentions: the reading stays, the file is added and the
    # fraud check runs again (pipeline._add_files -> reassess_email).
    again = _raw("m1", "Account update", "Hi, please note our remittance info is in the attached letter.")
    again.attachments = [RawAttachment("letter.txt", "letter.txt", "text/plain", 20, b"Remittance letter, see above.")]
    again.has_attachments = True
    process_message(again, store, settings, now=NOW_OCT20)
    flags = store.get_email("m1").flags
    assert "payment_caution" in flags, flags


def test_model_reading_drops_the_call_before_paying_task_on_a_bank_change_caution(store, settings):
    """A bank change from a trusted vendor is a caution, not a block, and its only safeguard is the task "Confirm the
    bank-detail change by phone before paying". overlay_reading replaces every task with the model's for any email that
    isn't blocked, so after the overnight read the board says "update the vendor record" and nothing says to call."""
    settings.trusted_domains = "northwind-supply.com"
    email = process_message(
        _raw("m2", "New bank details", "Hello, our bank details have changed. Please update your records and pay "
             "invoice INV-8812 to the new account from now on."),
        store, settings, now=NOW_OCT20,
    )
    assert "bank_change_caution" in email.flags, email.flags
    assert any("by phone" in a.title for a in email.actions)

    overlay_reading(email, {"category": "ap_invoice", "importance": "high", "folder": "important",
                            "summary": "Northwind changed bank details; update the vendor and pay INV-8812.",
                            "actions": [{"title": "Update Northwind's bank details in the vendor master", "priority": "high"},
                                        {"title": "Pay invoice INV-8812", "priority": "high"}]},
                    now=NOW_OCT20, tz=settings.tz)
    store.upsert_email(email)
    titles = [a.title for a in store.get_email("m2").actions]
    assert any("by phone" in t for t in titles), titles


def test_bank_change_in_the_html_part_is_not_read_when_the_plain_part_is_a_stub(store, settings):
    """folder_mail._eml_content keeps the HTML part only when there is no text/plain part at all. Mail programs show
    the HTML; a sender (or phishing kit) whose plain alternative is a stub ("View this message in HTML") gets a
    bank-change request past the fraud check: the email is filed with no warning."""
    from email.message import EmailMessage

    from controller_inbox.folder_mail import ingest_folder

    msg = EmailMessage()
    msg["From"] = "Northwind Accounts <accounts@northwind-supply.com>"
    msg["To"] = "ap@taz.com"
    msg["Subject"] = "Payment information"
    msg["Date"] = "Tue, 20 Oct 2026 10:00:00 -0400"
    msg["Message-ID"] = "<pay-info-1@northwind-supply.com>"
    msg.set_content("This message is best viewed in an HTML-capable mail program.")
    msg.add_alternative(
        "<html><body><p>Dear customer,</p><p>Our bank details have changed. Please update your records and send "
        "all future payments to our new account at First Harbor Bank, account 4417 8820 1934.</p></body></html>",
        subtype="html",
    )
    settings.ensure_data_dir()
    (settings.inbox_incoming / "payment information.eml").write_bytes(bytes(msg))
    [email] = ingest_folder(store, settings, now=NOW_OCT20)
    assert "fraud_risk" in email.flags or "payment_caution" in email.flags, (email.flags, email.body_text)


def test_second_forged_thread_from_the_same_fraudster_is_only_a_caution(store, settings):
    """A stranger's bank change written below a forged "From:" line counts as their own words (fraud.assess
    ``stranger``) only while ``history`` is 0, and store.sender_history counts every earlier email from the address,
    the blocked ones too (domain_history leaves flagged mail out). So the fraudster's first attempt is blocked, and the
    same attempt sent again a day later is only a caution: it no longer blocks payment."""

    body = (
        "Please see below and action today.\n\n"
        "-----Original Message-----\nFrom: Northwind AP <ap@northwind-supply.com>\nSent: Monday\nSubject: Remittance\n\n"
        "Our bank details have changed. Please send all payments to our new account, routing 021000021 account 99887766."
    )
    first = process_message(_raw("f1", "RE: Remittance", body, sender="ap@northwind-supp1y.com"), store, settings, now=NOW_OCT20)
    assert "fraud_risk" in first.flags, first.flags
    second = process_message(_raw("f2", "RE: Remittance", body, sender="ap@northwind-supp1y.com", when=NOW_OCT20 + timedelta(days=1)),
                             store, settings, now=NOW_OCT20 + timedelta(days=1))
    assert "fraud_risk" in second.flags, (second.flags, store.fraud_check("f2"))


# Text the reader is never shown does not split the words the fraud check reads.
def test_hidden_html_text_does_not_hide_a_bank_change():
    for html in (
        '<p>Our bank <span style="display:none">zz</span>details have changed.</p>',
        '<p>Our bank d<span style="font-size:0px">q</span>etails have changed.</p>',
        '<p>Our ba<font style="visibility: hidden"><b>x</b>y</font>nk details have changed.</p>',
        '<p>Our bank <span style="mso-hide:all">zz</span>details have changed.</p>',
    ):
        text = html_to_text(html)
        assert text == "Our bank details have changed.", html
        check = assess(TrustContext(), subject="Invoice", body=text, sender_name="AR", sender_email="ar@vendor.example")
        assert check.level == "high", html


def test_visible_html_text_is_kept():
    shown = html_to_text('<p style="font-size:10px">Invoice 5521</p><p style="font-size:0.9em">is attached.</p>')
    assert " ".join(shown.split()) == "Invoice 5521 is attached."
    # A hidden element never closed hides only its own tag, and a long run of them is read quickly.
    assert html_to_text('<span style="display:none">Hi there') == "Hi there"
    start = time.process_time()
    html_to_text('<span style="display:none">x' * 20_000)
    assert time.process_time() - start < 2


# "Not fraud" on a bank-detail change ---------------------------------------------------------------
def test_not_fraud_on_a_bank_change_lifts_the_block_but_keeps_the_caution(store, settings, as_of_now):
    ingest_demo(store, settings, now=as_of_now)
    fraud.record_fraud_verdict(store, settings, "demo-bec-wire", verdict="safe", scope="email", now=as_of_now)
    email = store.get_email("demo-bec-wire")
    check = store.fraud_check("demo-bec-wire")
    assert "fraud_risk" not in email.flags and "fraud_cleared" in email.flags
    # The bank details still changed: a phone call before paying stays on the list.
    assert check["level"] == "caution" and "payment_caution" in email.flags
    assert "phone" in email.summary.lower() and "meetings" not in email.summary.lower()
    titles = [item.title for item in email.actions if item.status == ActionStatus.OPEN]
    assert titles and "phone" in titles[0].lower()

    page = TestClient(web.create_app(settings, store)).get("/inbox/demo-bec-wire").text
    assert "nothing suspicious" not in page.lower() and "double-check before paying" in page.lower()


def test_a_cleared_email_with_a_high_score_does_not_say_nothing_suspicious(store, settings, as_of_now):
    ingest_demo(store, settings, now=as_of_now)
    client = TestClient(web.create_app(settings, store))
    # Payment wording without a bank change: the verdict clears it entirely, and the panel says who cleared it.
    email = store.get_email("demo-bec-wire")
    email.subject = "Urgent wire today"
    email.body_text = "Please process the outstanding $48,500.00 wire today to account 9988776612. Urgent, I am in meetings."
    store.upsert_email(email)
    fraud.record_fraud_verdict(store, settings, "demo-bec-wire", verdict="safe", scope="email", now=as_of_now)
    check = store.fraud_check("demo-bec-wire")
    assert check["level"] == "none"
    page = client.get("/inbox/demo-bec-wire").text.lower()
    assert "nothing suspicious" not in page and "marked not fraud" in page


def _ingest(store, settings) -> dict:
    return {email.subject: store.get_email(email.id) for email in ingest_folder(store, settings)}


# A loose dropped file asking for a bank change is scored as the same words in an email are.
def test_a_loose_bank_change_note_is_held_as_an_email_would_be(store, settings):
    """A dropped .txt saying the bank details changed, wire today, keep it confidential is held as fraud."""
    settings.ensure_data_dir()
    (settings.inbox_incoming / "loose-bank-change.txt").write_bytes(
        b"From the CFO: our bank details have changed. Send the $48,000 wire today to routing 021000021 "
        b"account 11223344. Keep this confidential, I'm in meetings."
    )
    [note] = _ingest(store, settings).values()
    check = store.fraud_check(note.id)
    assert check["level"] == "high", check
    assert "fraud_risk" in note.flags


# "Not fraud" on the sample's bank-change wire leaves one coherent list: the phone call first, then the payment.
def test_not_fraud_on_the_sample_wire_puts_the_phone_call_first(store, settings):
    """After "Not fraud" on demo-bec-wire, the call is the most urgent task, no "process the wire today" task
    contradicts it, and the new tasks are dated on the sample board's day (Sep 22), not today."""
    from controller_inbox.cli import load_sample

    settings.ensure_data_dir()
    load_sample(store, settings)
    client = TestClient(web.create_app(settings, store))
    assert client.post("/api/mail/demo-bec-wire/fraud", json={"choice": "safe:email", "release": True}, headers=PAGE).json()["ok"]
    email = store.get_email("demo-bec-wire")
    open_tasks = [item for item in email.actions if item.status.value == "open"]
    titles = [item.title for item in open_tasks]
    assert titles[0] == "Confirm the bank-detail change by phone before paying"
    assert not [t for t in titles if "process" in t.lower()], titles
    rank = ["low", "medium", "high", "critical"]
    call = open_tasks[0]
    assert all(rank.index(call.priority.value) >= rank.index(item.priority.value) for item in open_tasks)
    assert {item.due_date for item in open_tasks if item.due_date} == {"2026-09-22"}


# Someone's own pay sent to another account: the payroll version of a vendor's bank change.
PAYROLL_CHANGES = [
    "I'd like to change my direct deposit information before the next payroll. I have a new account with a different "
    "bank. Can you send me the form, or can I just give you the details here?",
    "Hello, please update my payroll direct deposit to the following: Green Dot Bank, routing 124303120, account 4410023377.",
    "My direct deposit information has changed. Can you update it before Friday?",
    "Hi Dana, I'd like to update the direct deposit account my salary goes into before Friday's payroll.",
    "How do I change my direct deposit? I would like the change to be effective this pay period.",
    "Please change the account my paycheck goes to. The new one is with Chime.",
    "Can you update where my paycheck goes? The new one is Ally, account 1103384421.",
    "Please change the direct deposit details for me to the following: Chime, routing 103100195.",
    "Please use my new direct deposit details from this Friday.",
]


@pytest.mark.parametrize("body", PAYROLL_CHANGES)
def test_a_request_to_send_someones_pay_elsewhere_is_held(store, settings, body):
    email = _mail(store, settings, "pay1", subject="Payroll", sender="t.reyes@webmail.example", body=body)
    assert "bank_change" in {s["key"] for s in store.fraud_check("pay1")["signals"]}, body
    assert _level(store, "pay1") == "high" and fraud.attachments_locked(email), body
    assert [a.title for a in email.actions] == [VERIFY_TITLE], body


@pytest.mark.parametrize("body", [
    "We've updated the direct deposit schedule for the holidays: pay lands on Thursday, December 24.",
    "Employees who want to change their direct deposit must do so in the portal by Friday.",
    "Reminder: update your direct deposit information in Workday before payroll closes.",
    "Your direct deposit information has been updated. If you did not make this change, contact support.",
    "Attached is the new direct deposit form for new hires.",
    "The direct deposit of $2,410.22 was made to your account ending 4471.",
    "Please add my direct deposit slip to the file.",
    "My direct deposit has not arrived yet. Can you check with the provider?",
    "Could you tell me which day my paycheck goes to the bank this week?",
])
def test_payroll_notices_and_questions_are_not_a_change_of_account(body):
    for history in (0, 5):
        check = _check(body, subject="Payroll", sender="service@payroll.example", history=history)
        assert "bank_change" not in _keys(check) and check.level == "none", body


# A payment sent somewhere else in words that never say "bank details".
REDIRECTED_PAYMENTS = [
    "Hello, our account details have changed. Please pay invoice BL-7001 to Truist, account 1100447788, routing 061000104.",
    "We no longer use our Chase account. Please pay invoice BL-7002 to our Truist account ending 7788 instead.",
    "Please pay invoice BL-7002 to our Truist account instead of the usual one.",
    "Attached are the updated payment details. Please disregard the previous ones.",
    "Our updated payment details are attached for your next run.",
    "We have had to close our Barclays account. Please make payment for TOS-7004 to: sort code 20-45-45, account 73920011.",
    "Our remittance address has changed. Please mail all checks to PO Box 4410, Atlanta GA from now on.",
    "Our lockbox has moved. Effective today please send all checks to our new remittance address: PO Box 91882, Tampa FL.",
    "Our bank info on file is out of date. Kindly remove it and add the below:\nMetro City Bank\nAccount: 9912003381\nRouting: 061120686",
    "hi dana, bank acct on the last invoice was wrong, pls use 009128837712 (routing 063104668) instead",
    "We are unable to receive checks at this time due to an ongoing audit. Please pay invoice RL-2219 by ACH instead. "
    "I will send over our ACH information once you confirm the payment date.",
    "Please be advised that Harlow Staffing has assigned its accounts receivable to Apex Capital Factors. Effective "
    "immediately all payments must be made payable and sent to Apex Capital Factors, Acct 7741002299, routing 111000025.",
    "Please see our banking details, which differ from those you have on file. Use these for invoice MW-3307.",
    "Please hold the payment. Our account is currently under review by the bank and we would like you to use a different account.",
]


@pytest.mark.parametrize("body", REDIRECTED_PAYMENTS)
def test_a_payment_sent_elsewhere_without_the_word_bank_is_held(store, settings, body):
    """These were filed as an ordinary invoice, with a task to pay the new account."""
    _mail(store, settings, "old", subject="Hello", sender="ar@brightline.example", body="Thank you for your order.", minutes=600)
    files = [("letter.txt", b"Brightline Supply")] if "attached" in body.lower() else []
    email = _mail(store, settings, "re1", subject="Invoice BL-7002", sender="ar@brightline.example", body=body, attachments=files)
    assert "bank_change" in {s["key"] for s in store.fraud_check("re1")["signals"]}, body
    assert fraud.attachments_locked(email), body
    assert [a.title for a in email.actions] == [VERIFY_TITLE], body


# Ordinary mail that uses the same words.
SAME_WORDS_NO_REDIRECT = [
    "Attached are the updated payment details for the October pay run.",
    "Attached are the updated payment details for the October pay run. Please disregard the previous file.",
    "The Adobe charge went to 6100. Please code it to account 6150 instead.",
    "Please send the W-9 to Marcus instead.",
    "Please pay the Truist loan from our operating account instead.",
    "Your account details have changed. Sign in to review them.",
    "Your account information has been updated. If you did not make this change, contact support.",
    "Please update the vendor's payment terms to net 45.",
    "Our office address has changed. Please visit us at 12 Mill Road.",
    "Please confirm your remittance address has not changed.",
    "Our remittance address has not changed.",
    "We have closed our Barclays account. The closing statement is in the shared folder.",
    "The GL account on the last invoice was wrong, please use 6150-20 instead.",
    "The bank account on the last journal was wrong, please use 1010 instead.",
    "We no longer accept paper checks. Please pay by card in the customer portal.",
    "We are unable to accept checks at our front desk over the holidays.",
    "Our account numbers have changed in the new chart of accounts.",
    "We no longer use the old account 2150 in the GL. Please send any corrections to the accounting team.",
    "We have closed our Chase account. Please send the final statement to the account manager.",
    "Our account is under review by the auditors, and they want another account listing.",
    "Please confirm that the ACH went to our Chase account ending 7788.",
    "Please provide your new remittance address.",
    "Marcus assigned the accounts receivable review to Priya. All payments received this week are in the file.",
    "Please use the new account 6150-20 for software from January. The old account is closed in the GL.",
    "Invoice HS-6013 for $4,800.00 due January 15, 2027. Pay by ACH: Wells Fargo, routing 121000248, account "
    "3000918273. Our bank details have not changed.",
]


@pytest.mark.parametrize("body", SAME_WORDS_NO_REDIRECT)
def test_ordinary_mail_with_the_same_words_is_not_held(body):
    for text in (body, redact_financial_secrets(body)):
        for history in (0, 5):
            check = _check(text, subject="Hello", history=history)
            assert "bank_change" not in _keys(check) and check.level != "high", (text, history)


# A colleague opening a bank account asks nobody to pay it.
@pytest.mark.parametrize("body", [
    "We need to open a new bank account for the Dayton entity in January. Do you know which forms Truist wants?",
    "We are opening a new bank account at Truist for the Dayton entity. Can you send me the signature cards?",
    "Can you help set up a new bank account for the Dayton entity?",
    "We need a new bank account for payroll. Which bank would you pick?",
    "We will apply for a new bank account at Truist next week.",
])
def test_planning_a_new_bank_account_is_not_held(body):
    for sender in ("priyanka.rao@harborpoint.example", "someone@new.example"):
        for history in (0, 5):
            check = _check(body, subject="Dayton entity", sender=sender, history=history)
            assert "bank_change" not in _keys(check) and check.level == "none", (body, history)


@pytest.mark.parametrize("body", [
    "We are opening a new bank account at Truist. Please send the December payment there.",
    "We had to open a new bank account. Please pay invoice 5521 to it.",
    "We are setting up a new bank account: Truist, account 1100447788.",
    "We have a new bank account. Please remit invoice 5521 there.",
    "We have opened a new bank account at HSBC. Please pay invoice 5521 there.",
])
def test_a_new_bank_account_with_something_to_pay_is_still_held(body):
    for text in (body, redact_financial_secrets(body)):
        check = _check(text, subject="Hello", history=5)
        assert "bank_change" in _keys(check) and check.level == "high", text


def test_an_account_already_opened_is_held_from_a_stranger_only():
    stranger = _check("We have opened a new bank account at HSBC. Details to follow.", subject="Hello", history=0)
    assert "bank_change" in _keys(stranger) and stranger.level == "high"
    note = "We opened a new bank account at Truist for the Dayton entity. Statements will be online from Monday."
    assert _check(note, subject="Dayton", history=0).level == "high"
    assert _check(note, subject="Dayton", history=5).level == "none", "someone you hear from, and nothing about paying"
    assert _check("We have opened a new bank account at HSBC. Details to follow.", subject="Hello", history=5).level == "high"


# The "boss" who writes from an unknown address, in secret, with money to send today.
SECRET_WIRES = [
    "Dana, please process a wire of $61,200.00 today for an acquisition we are closing. This is strictly confidential, do "
    "not discuss it with anyone. I'm in meetings all day.",
    "Dana, please send $48,750.00 today. Strictly confidential.",
    "Please release the $96,200.00 ACH batch today, I can't talk right now.",
    "Can you wire £18,400.00 to the seller today? Keep this between us.",
]


@pytest.mark.parametrize("body", SECRET_WIRES)
def test_a_secret_payment_asked_for_by_a_stranger_gets_a_caution(body):
    check = _check(body, subject="Quick task", sender="r.ellison@exec-office.example", history=0)
    assert {"payment_request", "pressure", "first_contact"} <= _keys(check) and check.level == "caution", body
    colleague = _check(body, subject="Quick task", sender="r.ellison@harbor.example", history=9)
    assert "first_contact" not in _keys(colleague) and colleague.level == "none", body


@pytest.mark.parametrize("body", [
    "Please make payment for invoice 100 within 30 days. If you have questions call us today.",
    "Please make payment for invoice 100 by ACH or wire transfer. If you have questions call us today.",
    "Please pay invoice 100 for $1,250.00 today.\n\nThis email is confidential and intended for the named recipient.",
    "Thank you for your payment of $1,250.00. We received the wire transfer today.",
    "Please send the wire confirmation for invoice 100 today.",
    "The contract between us says to pay each invoice within 30 days. Please pay invoice 100 by bank transfer.",
    "Confidential: the board pack is attached. I'm in meetings today.",
])
def test_an_ordinary_first_email_about_money_stays_quiet(body):
    check = _check(body, subject="Invoice 100", history=0)
    assert "first_contact" not in _keys(check) and check.level == "none", (body, _keys(check))


@pytest.mark.parametrize("body", ["Please send $48,750.00.", "Please release the $96,200.00 ACH batch.", "Please pay the €96,200.00 balance."])
def test_an_amount_with_its_decimals_reads_as_a_payment_request(body):
    assert "payment_request" in _keys(_check(body)), body


# Your own company's name under another ending, before you have trusted anything.
@pytest.mark.parametrize("domain", ["harborpointgroup.net", "harborpointgroup.com.co", "mail.harborpointgroup.co", "harborpointgroup.com.cl"])
def test_a_known_name_with_another_ending_that_asks_for_money_is_a_lookalike(domain):
    ctx = TrustContext(known={"harborpointgroup.com": 3})
    for body in ("Please release the $96,200.00 ACH batch today.", "Please pay the attached invoice.",
                 "Here is where it goes: account ****4410, routing ****0104."):
        check = _check(body, sender=f"dana@{domain}", history=0, ctx=ctx)
        assert "lookalike_domain" in _keys(check) and check.level == "caution", (domain, body)


def test_another_ending_is_no_lookalike_without_money_or_with_earlier_mail():
    ctx = TrustContext(known={"amazon.com": 9, "ups.com": 9, "yahoo.com": 9})
    hello = "Your order has shipped and arrives on Tuesday."
    assert "lookalike_domain" not in _keys(_check(hello, sender="orders@amazon.co.uk", history=0, ctx=ctx))
    pay = "Please pay the attached invoice."
    assert "lookalike_domain" in _keys(_check(pay, sender="ar@amazon.co.uk", history=0, ctx=ctx))
    established = _check(pay, sender="ar@amazon.co.uk", history=0, domain_history=4, ctx=ctx)
    assert "lookalike_domain" not in _keys(established), "you already get mail from it"
    assert "lookalike_domain" not in _keys(_check(pay, sender="ar@ups.net", history=0, ctx=ctx)), "too short a name to go by"
    assert "lookalike_domain" not in _keys(_check(pay, sender="joe@yahoo.co.uk", history=0, ctx=ctx)), "a free-mail service"


def test_the_companys_own_name_under_another_ending_is_caught_in_the_mailbox(store, settings):
    for n in range(3):
        _mail(store, settings, f"c{n}", subject="Lunch", sender=f"col{n}@harborpointgroup.com", body="See you at noon.", minutes=60 + n)
    _mail(store, settings, "look", subject="ACH batch", sender="dana@harborpointgroup.com.co",
          body="Please release the $96,200.00 ACH batch today.")
    assert _level(store, "look") == "caution"
    assert "lookalike_domain" in {s["key"] for s in store.fraud_check("look")["signals"]}


def _two_part(plain, html, *, subject="Invoice BL-7003"):
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = "Brightline Supply <ar@brightline.example>"
    msg["To"] = "ap@taz.com"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 20 Oct 2026 10:00:00 -0400"
    msg["Message-ID"] = "<two-part@brightline.example>"
    msg.set_content(plain)
    msg.add_alternative(f"<html><body>{html}</body></html>", subtype="html")
    return bytes(msg)


PLAIN_PART = (
    "Hi Dana, invoice BL-7003 for $2,140.00 is due January 9, 2027. Thank you for your business and happy holidays "
    "from all of us at Brightline."
)


@pytest.mark.parametrize("ask, words", [
    ("Our bank details have changed. Please pay to our new account 5518820019, routing 026009593.", "bank details have changed"),
    ("Please buy 10 Apple gift cards and send me the codes.", "gift cards"),
])
def test_a_request_only_in_the_html_part_is_read_and_shown(store, settings, ask, words):
    """The plain part looked complete, so the request that mail programs show was neither checked nor shown."""
    settings.ensure_data_dir()
    data = _two_part(PLAIN_PART, f"<p>{PLAIN_PART}</p><p><b>{ask}</b></p>")
    (settings.inbox_incoming / "two parts.eml").write_bytes(data)
    [email] = ingest_folder(store, settings, now=NOW_OCT20)
    assert fraud.attachments_locked(email), store.fraud_check(email.id)
    assert words in email.body_text, "the wording that held it is shown"
    _, check = fraud.reassess_email(store, settings, store.get_email(email.id), now=NOW_OCT20)
    assert check.level == "high", "a later recheck reads the same words"


def test_the_plain_part_is_kept_when_the_html_says_the_same():
    from controller_inbox.folder_mail import fuller_body

    change = "Our bank details have changed. Please pay to our new account."
    assert fuller_body(PLAIN_PART, f"{PLAIN_PART} See you soon.") == PLAIN_PART
    assert fuller_body(f"{PLAIN_PART} {change}", f"{PLAIN_PART} {change}") == f"{PLAIN_PART} {change}"
    warning = f"{PLAIN_PART} We will never change our bank details by email."
    assert fuller_body(PLAIN_PART, warning) == PLAIN_PART, "a notice about fraud asks for nothing"


@pytest.mark.parametrize(("own", "attached", "level"), [
    ("What do you make of the attached?", "Our bank details have changed. Please pay the new account from now on.", "caution"),
    ("It was not them, I called Dana and the request is fake.", "Our bank details have changed. Please pay the new account from now on.", "none"),
    ("For your records.", "We will never change our bank details by email. If you receive such an email, call us.", "none"),
    ("For your records.", "Your invoice INV-5521 is attached. Payment terms are Net 30.", "none"),
])
def test_an_email_attached_by_someone_trusted_counts_as_one_they_quote(own, attached, level):
    mail = f"Forwarded message\nSubject: Invoice\nFrom: Dana Ortiz <dana@northwind-payments.net>\nDate: Mon, 21 Sep 2026\n\n{attached}"
    check = assess(TrustContext(domains=["taz.com"]), subject="Have a look", body=own, sender_name="Priya Raman", sender_email="priya@taz.com",
                   attachments=[("Invoice.txt", mail)], history=4)
    assert check.level == level, check
