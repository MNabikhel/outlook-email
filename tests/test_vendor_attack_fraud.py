"""The vendor page attacked: a held sender named through a colleague's forward, and account numbers in what it shows."""

from __future__ import annotations

import json

import pytest

from controller_inbox import bills, vendor_page
from controller_inbox.fraud import attachments_locked
from test_fraud import NOW
from test_held_passed_on import CASCADE, CP_FILE, _known, _outlook, _put

TODAY = NOW.date()
FAKE, DOMAIN = "billing@cascadepackaging-pay.example", "cascadepackaging-pay.example"
THEIR_NAME = "Oriel Vantongeren"
# The same asking in few words: the colleague's copy of it gets a caution, but isn't told as passing held mail on.
SHORT = ("Our bank details have changed. Invoice CP-20931 for $41,882.19 is attached. Please send the payment to account 7781120043, "
         "routing 211370545 at Obsidian Harbor Bank.")


@pytest.mark.parametrize("words", [CASCADE, SHORT])
def test_a_colleagues_forward_of_held_mail_gives_its_sender_no_page(store, settings, words):
    settings = settings.model_copy(update={"mailbox": "pat@taz.com"})
    _known(store, settings)
    held = _put(store, settings, "h1", subject="Updated bank details", sender=FAKE, name=THEIR_NAME, body=words, files=[("CP-20931.txt", CP_FILE)], minutes=60)
    assert attachments_locked(held)
    forward = _put(store, settings, "j1", subject="FW: Updated bank details", sender="jamie@taz.com", name="Jamie Ortiz",
                   body="Pat, please pay this one.\n\nJamie\n\n" + _outlook(THEIR_NAME, FAKE, "Updated bank details", words),
                   files=[("CP-20931.txt", CP_FILE)], minutes=5)
    assert vendor_page.page(store, settings, DOMAIN, TODAY) is None
    assert THEIR_NAME not in json.dumps(vendor_page.find(store, settings, "cascade"))
    assert DOMAIN not in json.dumps(vendor_page.find(store, settings, "cascade"))
    assert vendor_page.links_of(store, settings, "j1", bills.paying(store, settings, forward, TODAY)) == {"sender": "", "vendor": ""}


def test_a_full_account_number_in_a_name_or_a_subject_is_not_shown(store, settings):
    _put(store, settings, "a", subject="Please use 8800127788 for payments", sender="ar@lakesidesupply.example", name="Lakeside Supply account 8800127788",
         body="Hi, the invoice is attached.", files=[("LS-1.txt", b"Lakeside Supply\nINVOICE LS-1\nTotal due: $5.00\nDue date: January 8, 2027")])
    shown = [vendor_page.page(store, settings, "lakesidesupply.example", TODAY), vendor_page.find(store, settings, "lakeside")]
    assert shown[0] and shown[1] and "8800127788" not in json.dumps(shown)
