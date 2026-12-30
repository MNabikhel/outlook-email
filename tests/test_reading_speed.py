"""New mail is read as quickly in a mailbox of thousands as in a new one: who mail is from and which invoices are held is
found in the database's indexes, and the same words aren't gone through again. Work is counted rather than timed, and what
is found is what reading everything finds."""

from __future__ import annotations

import json
from datetime import date

import pytest

from controller_inbox import extract, fraud, mail_words, pdf_layout, store as stored
from controller_inbox.extract import bank_numbers, extract_fields
from controller_inbox.models import DocumentType, EmailRecord, ExtractedFields, Importance

DAY = date(2026, 9, 22)


def _email(email_id: str, sender: str, name: str, numbers: tuple[str, ...] = (), flags: tuple[str, ...] = ()) -> EmailRecord:
    return EmailRecord(
        id=email_id, subject="Invoice", sender_name=name, sender_email=sender, received_at="2026-09-20T10:00:00+00:00",
        body_text="", body_preview="", has_attachments=False, outlook_importance="normal", is_read=False,
        category=DocumentType.AP_INVOICE, category_confidence=0.9, importance=Importance.LOW, importance_score=10,
        extracted=ExtractedFields(invoice_numbers=list(numbers), po_numbers=["55001"]), flags=list(flags),
    )


def _plan(conn, sql: str, args: tuple) -> str:
    return "\n".join(row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, args))


def test_an_invoices_repeats_are_found_from_the_index(store):
    store.upsert_email(_email("a", "ap@pine.example", "Pine", ("INV-77001",)))
    store.upsert_email(_email("none", "ap@pine.example", "Pine"))
    store.upsert_email(_email("other", "ap@pine.example", "Pine", ("INV-88001",)))
    store.upsert_email(_email("b", "ap@pine.example", "Pine", ("INV-1", "INV 77001")))
    with store.connect() as conn:  # not as CloseDesk writes them: another order, other blanks, not readable at all
        for email_id, said in (("c", json.dumps({"po_numbers": [], "invoice_numbers": ["inv77001"]})), ("d", '{"invoice_numbers":["INV-77001"]}'), ("e", "INV-77001"), ("f", None)):
            columns = [row[1] for row in conn.execute("PRAGMA table_info(emails)")]
            chosen = ", ".join("?" if name in ("id", "extracted") else name for name in columns)
            values = [email_id if name == "id" else said for name in columns if name in ("id", "extracted")]
            try:
                conn.execute(f"INSERT INTO emails ({', '.join(columns)}) SELECT {chosen} FROM emails WHERE id = 'a'", values)
            except stored.sqlite3.IntegrityError:
                assert said is None  # the column takes no empty value
        plan = _plan(conn, f"SELECT email_id FROM ({stored._INVOICES_WITH_DIGITS}) WHERE number = ?", ("77001", "77001", "INV77001"))
    assert "idx_emails_numbers" in plan and "idx_att_numbers" in plan
    every = [email_id for email_id, number in store.invoice_numbers() if number == stored._invoice_key("INV-77001")]
    assert store.find_duplicate_invoices("INV-77001", "") == every == ["a", "b", "c", "d"]
    assert store.find_duplicate_invoices("INV-77001", "a") == ["b", "c", "d"]
    assert store.find_duplicate_invoices("55001", "") == []  # a PO number


def test_who_mail_is_from_is_counted_as_before(store):
    held, said_safe = ("bank_change_request",), ("bank_change_request", "cleared_by_user")
    people = [("one", "Ann@Pine.example", "Ann", ()), ("two", "bo@pine.example", "Bo", ("asks_you",)), ("three", "cy@sub.pine.example", "Ann", ()),
              ("four", "ann@pine.example", "Ann", ()), ("five", "x@notpine.example", "Ann", held), ("six", "bo@pine.example", "", said_safe)]
    for email_id, sender, name, flags in people:
        store.upsert_email(_email(email_id, sender, name, flags=flags))
    assert list(store.email_ids_from(domain="PINE.example")) == ["one", "two", "three", "four", "six"]
    every = store.domain_history("pine.example")
    assert store.domain_history("pine.example", exclude="one") == every - 1
    assert store.domain_history("pine.example", exclude="three") == store.domain_history("pine.example", exclude="nobody") == every
    # The quick answer for what nearly all mail is flagged with is the one that looking for each gives.
    with store.connect() as conn:
        for flags in ("[]", '["needs_model"]', '["asks_you"]', '["month_end"]', json.dumps(held), json.dumps(said_safe), '["asks_you", "month_end"]', '["pay_hold"]', ""):
            slow = stored._NOT_FLAGGED.split(" OR ", 1)[1].removesuffix(")")
            quick, looked = conn.execute(f"SELECT {stored._NOT_FLAGGED}, {slow} FROM (SELECT ? AS flags)", (*stored._NOT_FLAGGED_ARGS, *stored._NOT_FLAGGED_ARGS, flags)).fetchone()
            assert quick == looked, flags


@pytest.mark.parametrize("text", [
    "Please pay to account number 000123456789, routing number 021000021.",
    "IBAN DE89 3704 0044 0532 0130 00",
    "Invoice INV-20418\nAmount due: $1,250.00\nAccount | Routing\n4455667788 | 021000021",
    "G/L account 6100-20 for the marketing spend",
    "Card number 4111 1111 1111 1111",
    "Nothing of the kind.",
    "",
])
def test_bank_numbers_alone_are_those_among_all_the_fields(text):
    fields = extract_fields(text, as_of=DAY)
    assert bank_numbers(text) == (fields.account_last4, fields.mentions_routing_or_account)


def test_the_same_words_are_read_once():
    text = "Invoice No\tInvoice Date\tDue Date\nPN-5521\t09/01/2026\t09/30/2026\nTotal due: $410.00\nsaid once in this test"
    extract._one_row_tables.cache_clear()
    first = extract_fields(text, as_of=DAY)
    assert bank_numbers(text) == ([], False) and extract_fields(text, as_of=DAY) == first
    assert extract._one_row_tables.cache_info().misses == 1
    # A changed text is another text.
    assert extract_fields(text.replace("410", "420"), as_of=DAY).amounts != first.amounts

    fraud._is_notice.cache_clear()
    words = "We will never ask you to change our bank details by email. Our new bank account is below."
    assert fraud.strip_notices(words) == fraud.strip_notices(words) == "Our new bank account is below."
    assert fraud._is_notice.cache_info().misses == 2

    mail_words.asks_when_paid.cache_clear()
    assert mail_words.asks_when_paid("Invoice 2231", "When can we expect payment?") and mail_words.asks_when_paid("Invoice 2231", "When can we expect payment?")
    assert not mail_words.asks_when_paid("Invoice 2231", "Thank you for the payment.")
    assert mail_words.asks_when_paid.cache_info().misses == 2


def test_only_a_line_with_leaders_is_searched_for_them():
    def glyphs(text: str) -> list[pdf_layout.Glyph]:
        return [pdf_layout.Glyph(letter, 5.0 * n, 5.0 * n + 4, 100.0, 10.0, False) for n, letter in enumerate(text)]

    def left(text: str) -> str:
        return "".join(glyph.text for glyph in pdf_layout._without_leaders(glyphs(text)))

    assert left("Cash . . . . . 290.50") == "Cash 290.50"
    assert left("Cash……290.50") == "Cash290.50"
    for kept in ("Cash 1.00 2.00 3.00 4.00", "To follow...", "Wait… 5", ""):
        assert left(kept) == kept
