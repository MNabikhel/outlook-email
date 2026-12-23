"""What one sentence says about paying (pay_sentences.py): a table of wordings, with plenty that must not count.

"hold" takes the bill out of the total, so only what is plain is one. "doubt" is what may be a stop: it takes back an
earlier OK. "wrote" and "" change nothing."""

from __future__ import annotations

import time

import pytest

from controller_inbox import pay_sentences

STOPS = [
    "Hold for lien waiver.", "Don't issue the check.", "We are holding payment until the waiver comes in.", "Withhold payment please.", "Hold #20418", "This hasn't been approved.", "Hold pending waiver",
    "Holding payment", "Hold both", "Hold inv. 55163", "Do not issue payment", "Do not wire this", "Pause payment on this", "Hold off.", "Please hold off on this one", "Please hold.", "Hold.", "HOLD THIS PAYMENT",
    "Hold it.", "Hold Harbor's check.", "Hold Bayou 1001.", "Hold Harbor", "Please hold Summit pay app 4 until we have their lien waiver.", "Hold pay app 4", "Don't pay app 4 yet.", "Hold draw 4 payment",
    "Do not release this.", "Don't release payment.", "Never pay this one.", "We won't pay this until they come back.", "This should not be paid.", "Not to be paid.", "Don't cut the check.", "Don't cut this check yet",
    "Don't send them a check.", "Do not send payment.", "Don't mail the check until Friday.", "Do not process.", "Not approved.", "I have not approved this.", "I haven't approved this invoice.", "This is not approved for payment.",
    "Suspend payment.", "Stop the payment.", "Stop payment on this please.", "Freeze this one.", "Postpone payment on 55163.", "Please wait to pay this.", "Wait on this one.", "Put this on hold.", "Put Harbor on hold please, they double billed.",
    "Keep this on hold.", "This one is on hold.", "This is still on hold until Monday.", "This needs to be held.", "This must be held until we get the credit.", "Hold everything from Harbor invoice wise.", "Hold until I say so.",
    "Hold until 1/15.", "Hold for now.", "Hold for Mike's review.", "No payment until the waiver is in.", "Can you hold this one until Monday?", "Could you please not pay this yet?", "Can you put this on hold?", "Please hold this one?",
    "Reject this one.", "Send it back.", "Sit on it for now.", "Leave this one off the check run", "Pull Harbor from this run.", "I can't approve this.", "Can't sign off on this.", "Don't pay RC-2207 in full.", "Hold this if you haven't paid it.",
    "If you haven't sent it, hold the check.", "Hold the check at the office until we get the waiver.", "Hold this week's check run payment to Harbor.", "Hold Friday's payment.", "Not OK to pay.", "Don't let them pay this.",
    "Do not go ahead and pay this.", "Let's not pay this yet.", "I would not pay this one.", "Hold invoice 55163 because the count is wrong", "Dana, hold this one.", "Dana - hold", "Hi Dana, please hold 55163, thanks",
    "Hold payment: waiver missing", "Tony said hold this.", "Do NOT pay!!", "don't pay harbor", "Please don't process this payment", "Hold on paying this.", "Hold up payment on this.", "Hold back payment.", "Do not ACH this.",
]
DOUBTS = [
    "Do we hold this?", "Should we hold this?", "Hold this?", "We might hold this one.", "I may need to hold this.", "If they don't fix it, we will hold payment.", "Hold 10%.", "Hold retainage.", "Hold back 5% please.", "Don't pay the freight.",
    "Don't pay sales tax on it.", "Don't pay the late fee.", "Pay half for now.", "Disputing the second line with Vera.", "Wait.", "Not yet.", "Not so fast.", "Hold on, let me check with Tony.", "This looks like a duplicate.", "The amount is wrong.",
    "Is this a duplicate?", "Didn't we pay this twice?", "I think this is already paid.", "Scratch that.", "Never mind, disregard my OK.", "We need the waiver first.", "We still need their waiver.", "On second thought, let me look at it.",
    "I changed my mind.", "Only pay the first two lines.", "Skip this one.", "Hold off?", "Cancel that.", "There is a problem with this one.", "They overbilled us.", "Don't pay the landlord twice like last year.", "Don't release the hold yet.",
    "The hold is not lifted.", "Will the owner's approval come first? We need approval.", "The bank rejected their ACH.", "Leave this one out.", "Let me know if I should hold this.", "Please confirm we should hold this.", "The check hasn't been released.",
]
NO_STOPS = [  # none of them a hold; some may take an OK back
    "We cannot hold this any longer, pay it.", "Our account is on hold until we pay this.", "They will put us on credit hold if we don't pay.", "Don't pay late again please.", "The owner won't pay us until January.",
    "Hold the check at the front desk, he will pick it up.", "We don't pay sales tax.", "Hold the check for pickup.", "Hold the check for him.", "Please hold Thursday 2pm for the close meeting.", "Hold the date.", "Hold this Thursday for the walkthrough.",
    "Hold that slot for us.", "Hold tight.", "Hold on to this for your records.", "I'm on hold with the bank.", "Please don't hold their check.", "No need to hold this.", "Don't hold this up.", "There's no reason to hold it.", "We are not holding this one.",
    "We can't afford to hold this.", "Harbor put our account on hold.", "They will hold our next delivery.", "They're holding our shipment until this is paid.", "Our orders are on hold.", "If we don't pay by Friday they stop work.",
    "This hasn't been paid.", "This isn't paid yet.", "We haven't paid them since June.", "They can't pay their crew until we pay.", "Pay attention to the due date.", "Don't pay any attention to that.", "Why not pay it today?", "Can't wait to be done with this one.",
    "The holding company is Bayou Holdings.", "What's the hold up?", "Hold a minute.", "Get hold of Vera.", "Withholding tax is their problem.", "The hold was on 7701 only.", "We held a meeting.", "The customer hasn't paid.",
    "We don't process payments on Fridays.", "Hold my calls.", "Hold them to the price.", "Pay it before they stop the work.", "This one is not on hold.", "You can release VP-3035 once the beams are in.", "Can you release 55163?",
]
LIFTS = [
    "Hold released.", "The hold is lifted.", "Hold is off, pay it.", "OK to pay now, the hold is lifted.", "Release the hold.", "Take it off hold.", "You can take 55163 off hold.", "Lift the hold on this.", "The hold on 55163 has been released.",
    "This is no longer on hold.", "Hold is over.", "Hold's off.", "Please remove the hold.", "I released the hold.", "Release my hold on this one.", "Hold lifted, thanks.", "Drop the hold.",
    "The hold on 55163 is over.", "The hold on VP-3005 is over, OK to pay it.", "Hold on invoice 55163 is off.", "The hold on this is gone.", "You can release VP-3035.", "You can now release invoice 55163, thanks.", "The hold is over now, pay it.", "The hold on 55163 is over and it can be paid.",
]
NOT_OVER = ["The hold on HS-4410 is over two weeks old now.", "The hold on 55163 is over the damaged beams.", "The hold is over $500 of freight.", "The hold is over pricing."]
NO_OKS = [
    "Harbor says:\nPlease release payment for TCC-20418.", "Below is from the vendor\n\nPlease pay TCC-20418\n\nThanks\nVera", "Vendor's message below.\n\nOK to pay TCC-20418.\nVera Lund\nTri-County Concrete", "Tony wrote:\nOK to pay TCC-20418.",
    "Approved by Tony.", "Per Tony, OK to pay.", "OK to pay per Tony", "Tony:\nOK to pay.", "See what they sent:\n\nPlease pay TCC-20418", "Got this from the sub.\nPlease pay TCC-20418.", "Tony emailed.\nOK to pay.", "From Vera: please pay it.",
    "Here is what Theo texted:\nApproved.", "Passing this on.\nOK to pay.", 'He wrote "This is late. OK to pay TCC-20418. Thanks."', "-----\nOK to pay TCC-20418.", "Pasted from Teams\n\nApproved.", "Harbor's email:\nPlease pay it.",
    "Hold 90233, please pay 90234.", "OK to pay but not the freight", "Please pay half.", "Did Tony say OK to pay?", "I need an OK to pay this.", "Send me an ok to pay please.", "Tony's OK to pay is attached.",
]
OKS = [
    "OK to pay TCC-20418", "Approved", "Approved, thanks.", "OK to pay.", "OK to pay TCC-20418 and HM-3318.", "Hi Dana,\nOK to pay.\nMike", "Dana,\n\nOK to pay TCC-20418.\n\nThanks,\nMike Reyes\nRidgeline Builders\n512-555-0134", "Yes, OK to pay. Thanks",
    "Please pay it.", "Go ahead and pay this one.", "OK to pay app 4", "Forwarding Harbor's invoice. OK to pay.", "Here is the invoice from the vendor. OK to pay.", "Please see the invoice below. OK to pay.", "Approved. Job 2433, code 31-200.",
]


def _read(body, subject="RE: Invoice 9"):
    return pay_sentences.read(subject, body)


@pytest.mark.parametrize("body", STOPS)
def test_a_plain_stop_is_a_hold(body):
    assert "hold" in {said.kind for said in _read(body)}


@pytest.mark.parametrize("body", DOUBTS)
def test_what_may_be_a_stop_is_doubted_and_holds_nothing(body):
    said = _read(body)
    assert any(one.doubt for one in said) and not {"hold", "ok", "lift"} & {one.kind for one in said}


@pytest.mark.parametrize("body", NO_STOPS)
def test_what_only_sounds_like_a_stop_holds_nothing(body):
    assert not {"hold", "ok", "lift"} & {one.kind for one in _read(body)}


@pytest.mark.parametrize("body", ["We cannot hold this any longer, pay it.", "Our account is on hold until we pay this.", "Don't pay late again please.", "Hold the check at the front desk, he will pick it up.", "Please don't hold their check.", "This hasn't been paid.", "Thanks!", "Paid Harbor yesterday."])
def test_what_urges_to_pay_leaves_an_ok_alone(body):
    assert not any(one.doubt for one in _read(body))


@pytest.mark.parametrize("body", LIFTS)
def test_the_end_of_a_hold_is_read(body):
    assert "lift" in {one.kind for one in _read(body)} and "hold" not in {one.kind for one in _read(body)}


@pytest.mark.parametrize("body", NOT_OVER)
def test_what_a_hold_is_over_does_not_end_it(body):
    assert "lift" not in {one.kind for one in _read(body)}


@pytest.mark.parametrize("body", NO_OKS)
def test_someone_elses_ok_is_none(body):
    assert "ok" not in {one.kind for one in _read(body)}


@pytest.mark.parametrize("body", OKS)
def test_a_plain_ok_is_one(body):
    assert {one.kind for one in _read(body)} == {"ok"}


@pytest.mark.parametrize("sentence, parts", [
    ("Hold 90233, pay 90234.", ["Hold 90233", "pay 90234."]),
    ("Hold 7701, 7702 and 7703, pay 7704", ["Hold 7701, 7702 and 7703", "pay 7704"]),
    ("7701 and 7702 approved, 7703 hold", ["7701 and 7702 approved", "7703 hold"]),
    ("7701 approved, 7702 and 7703 hold", ["7701 approved", "7702 and 7703 hold"]),
    ("Hold 7701, 7702 is fine.", ["Hold 7701", "7702 is fine."]),
    ("Pay Harbor but hold Bayou", ["Pay Harbor", "hold Bayou"]),
    ("Hold all of them except 7702", ["Hold all of them", "except 7702"]),
    ("Hold 7701, not 7702", ["Hold 7701", "not 7702"]),
    ("Go ahead and pay this one", ["Go ahead and pay this one"]),
    ("OK to pay $1,200.00, job 2418", ["OK to pay $1,200.00, job 2418"]),
])
def test_a_sentence_is_read_in_parts(sentence, parts):
    assert pay_sentences.clauses(sentence) == parts


def test_the_drafts_own_words_are_no_answer():
    line = 'A reply with "OK to pay TCC-20418", or "Hold TCC-20418" and why, is enough.'
    assert not _read(f"Hi,\n\nIs this one OK to pay?\n\nVendor: Tri-County\nInvoice: TCC-20418\n\n{line}\n\nThanks", "OK to pay? TCC-20418")
    wrapped = line.replace("Hold TCC-20418\" and", "Hold TCC-20418\"\n> and")
    for quoted in (line, "> " + wrapped):
        for answer in ("OK to pay TCC-20418", "Approved"):
            body = f"{answer}\n\nFrom: Dana\nSent: Monday, December 14, 2026\nTo: Mike\nSubject: OK to pay? TCC-20418\n\nIs this one OK to pay?\n\n{quoted}\n\nThanks"
            assert [one.kind for one in _read(body, "RE: OK to pay? TCC-20418")] == ["ok"]
    assert [one.kind for one in _read("OK to pay TCC-20418", "OK to pay? TCC-20418")] == ["wrote"], "in the email that asks"


def test_long_text_is_read_quickly():
    for text in ("hold the " * 3000, "do not " * 4000, "a, " * 9000, "and pay " * 3000, "Aa " * 9000, "hold Aa " * 3000, "we do not pay " * 2000, "- " * 9000, "\"a\" " * 5000, "if we " * 4000, "no payment " * 2500, "has not been " * 2000, "x's " * 5000):
        started = time.perf_counter()
        _read(text)
        assert time.perf_counter() - started < 1.5, text[:12]


@pytest.mark.parametrize("body", [
    "The hold on Granite Rentals invoice GR-4007 is over.", "The hold on the Granite Rentals invoice 4007 is lifted, thanks.",
    "Hold on Smith & Sons bill 4007 has been released.", "The hold on Vera's Concrete invoice GR-4007 is off.",
])
def test_a_hold_is_lifted_with_the_vendors_name_before_the_number(body):
    assert {one.kind for one in _read(body)} == {"lift"}


@pytest.mark.parametrize("body", [
    "The hold on Granite Rentals invoice GR-4007 is not over.", "The hold on Granite Rentals invoice GR-4007 isn't lifted.",
    "Wait until the hold on Granite Rentals invoice GR-4007 is over.", "Is the hold on Granite Rentals invoice GR-4007 over?",
    "Once the hold on Granite Rentals invoice GR-4007 is lifted we can pay.", "The hold on Granite Rentals invoice GR-4007 is over two weeks old.",
    "Keep the hold on Granite Rentals until invoice GR-4007 is cleared.", "Hold on paying anything unless Granite invoice 4007 is cleared.",
])
def test_no_lift_where_the_named_vendors_hold_is_not_over(body):
    assert "lift" not in {one.kind for one in _read(body)}
