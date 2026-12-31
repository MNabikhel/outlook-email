"""Search finds a number pasted with the punctuation round it, and a vendor's name typed without its accents."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox import vendor_page
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import _typed_terms


def _mail(store, settings, name, address, subject, body, key="one"):
    raw = RawMessage(id=key, subject=subject, sender_name=name, sender_email=address, received_at=datetime(2026, 9, 21, 9, tzinfo=timezone.utc),
                     body_text=body, body_preview=body, has_attachments=False, source="graph")
    process_message(raw, store, settings)


@pytest.mark.parametrize("pasted", ["88231,", "88231.", "(88231)", "#88231", "Invoice 88231:", "INV-00417;", "$4,000?", "4,000.00,", "[PO-7741]"])
def test_a_number_copied_with_the_punctuation_round_it_is_found(store, settings, pasted):
    _mail(store, settings, "Stonebridge Supply", "ar@stonebridge.example", "Invoice 88231",
          "Invoice 88231 for $4,000.00 is our INV-00417 against PO-7741 and is due on Friday")
    assert [email.id for email in store.list_emails(q=pasted)] == ["one"], pasted


def test_a_number_found_as_typed_is_not_looked_for_without_its_marks(store, settings):
    _mail(store, settings, "Help desk", "help@desk.example", "Ticket #4471 reopened", "Ticket #4471 is open again.", "ticket")
    _mail(store, settings, "Bank", "no-reply@bank.example", "Check #12 has not cleared", "Check #12 is still out.", "check")
    for n in range(11):
        _mail(store, settings, "Jo", "jo@client.example", f"Call {n}", "It is $1,200.00, call 555-4471 about it on the 12th (2026).", f"call{n}")
    for typed, key in (("#4471", "ticket"), ("#12", "check")):
        assert [e.id for e in store.list_emails(q=typed, order="starts", limit=8)] == [key], typed
        assert store.count_emails(q=typed) == store.quick_counts(q=typed)["all"] == 1, typed
    assert store.count_emails(q="(4471)") == 12  # nobody wrote it in brackets
    assert store.count_emails(q="#4471 (2026)") == 0  # each word on its own: the ticket has no 2026


def test_ap_coding_search_drops_the_marks_only_when_nothing_has_them(store, settings):
    _mail(store, settings, "Stonebridge Supply", "ar@stonebridge.example", "Invoice 88231", "Please pay invoice 88231 for $4,000.00 by Friday.")
    _mail(store, settings, "Ridge Power", "ar@ridge.example", "Invoice #5512", "Please pay invoice #5512 for $90.00 by Friday.", "two")
    _mail(store, settings, "Acme", "ar@acme.example", "Invoice 95512", "Please pay invoice 95512 for $12.00 by Friday.", "three")
    found = lambda typed: sorted(one["email_id"] for one in store.cost_codings(q=typed))
    assert found("#88231") == ["one"] and store.count_cost_codings(q="#88231") == 1
    assert found("#5512") == ["two"] and store.count_cost_codings(q="#5512") == 1


def test_what_is_in_quotation_marks_and_marks_that_are_words_stay_as_typed():
    assert [word for word, _bare in _typed_terms('"88231." c++ 100% S.A. ... # ( 1. 4?')] == ["88231.", "c++", "100%", "s.a.", "...", "#", "(", "1.", "4?"]
    assert [bare for _word, bare in _typed_terms('"88231." (88231), 12' + "." * 40)] == ["88231.", "88231", "12" + "." * 32]


@pytest.mark.parametrize("typed", ["muller", "MULLER", "Müller"])
def test_a_vendor_is_found_by_its_name_without_the_accents(store, settings, typed):
    _mail(store, settings, "Müller Büro", "billing@mb-office.example", "Invoice 7", "Please pay invoice 7 for $40.00 by Friday.")
    assert [one["name"] for one in vendor_page.find(store, settings, typed)] == ["Müller Büro"]


def test_a_number_pasted_with_the_full_stop_of_one_email_finds_the_others(store, settings):
    _mail(store, settings, "Stonebridge Supply", "ar@stonebridge.example", "Reminder", "Please pay invoice 88231.", "reminder")
    _mail(store, settings, "Stonebridge Supply", "ar@stonebridge.example", "Your invoice", "Invoice 88231 for $4,000.00 is attached (88231)", "bill")
    for typed in ("88231.", "(88231)", "88231"):
        assert {email.id for email in store.list_emails(q=typed)} == {email.id for email in store.list_emails()}, typed
