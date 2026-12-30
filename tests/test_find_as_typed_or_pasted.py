"""Search finds a number pasted with the punctuation round it, and a vendor's name typed without its accents."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from controller_inbox import vendor_page
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import search_words


def _mail(store, settings, name, address, subject, body):
    raw = RawMessage(id="one", subject=subject, sender_name=name, sender_email=address, received_at=datetime(2026, 9, 21, 9, tzinfo=timezone.utc),
                     body_text=body, body_preview=body, has_attachments=False, source="graph")
    process_message(raw, store, settings)


@pytest.mark.parametrize("pasted", ["88231,", "88231.", "(88231)", "#88231", "Invoice 88231:", "INV-00417;", "$4,000?", "4,000.00,", "[PO-7741]"])
def test_a_number_copied_with_the_punctuation_round_it_is_found(store, settings, pasted):
    _mail(store, settings, "Stonebridge Supply", "ar@stonebridge.example", "Invoice 88231",
          "Invoice 88231 for $4,000.00 is our INV-00417 against PO-7741 and is due on Friday")
    assert [email.id for email in store.list_emails(q=pasted)] == ["one"], pasted


def test_what_is_in_quotation_marks_and_marks_that_are_words_stay_as_typed():
    assert search_words('"88231." c++ 100% S.A. ... # ( 1. 4?') == ["88231.", "c++", "100%", "s.a.", "...", "#", "(", "1.", "4?"]


@pytest.mark.parametrize("typed", ["muller", "MULLER", "Müller"])
def test_a_vendor_is_found_by_its_name_without_the_accents(store, settings, typed):
    _mail(store, settings, "Müller Büro", "billing@mb-office.example", "Invoice 7", "Please pay invoice 7 for $40.00 by Friday.")
    assert [one["name"] for one in vendor_page.find(store, settings, typed)] == ["Müller Büro"]
