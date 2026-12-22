"""Did their invoice come, what somebody said, what is due at month end, and put-away mail in bill lists."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from conftest import _test_settings
from controller_inbox import later, services, web
from controller_inbox.store import Store
from test_chat_everyday import Talk
from test_chat_owed import TODAY, _bill, _take

# Cobalt bills around the 10th and has sent nothing in December. Harbor's December bill is here.
MAIL = [
    ("C9", "Cobalt Cleaning", "billing@cobaltclean.example", 103, "Invoice CC-09", _bill("CC-09", "$900.00", "September 30, 2026")),
    ("C10", "Cobalt Cleaning", "billing@cobaltclean.example", 73, "Invoice CC-10", _bill("CC-10", "$900.00", "October 30, 2026")),
    ("C11", "Cobalt Cleaning", "billing@cobaltclean.example", 42, "Invoice CC-11", _bill("CC-11", "$900.00", "November 30, 2026")),
    ("H1", "Harbor Steel", "ar@harborsteel.example", 9, "Invoice HS-7731", _bill("HS-7731", "$12,640.00", "December 28, 2026")),
    ("S1", "Summit Electrical", "billing@summitelectric.example", 30, "Invoice SE-2201", _bill("SE-2201", "$52,500.00", "December 31, 2026")),
    ("L1", "Lakeside Tooling", "billing@lakeside.example", 7, "Invoice LT-5512", _bill("LT-5512", "$2,310.00", "January 15, 2027")),
    ("MY", "Maya Chen", "maya.chen@ridgelinebuild.example", 1, "Retainage on the Elm job",
     "Hi Dana,\n\nLet's release it after the punch list is signed.\n\nThanks,\nMaya Chen\nProject Manager | Ridgeline Builders\n(555) 010-2000\n"),
    ("BANK", "Pinnacle Roofing", "billing@pinnacleroof.example", 3, "Updated bank details for Pinnacle Roofing",
     "Our bank account has changed. Please send payment for invoice PR-880 of $7,777.00 to the new account: routing 021000021, "
     "account 88812345. Please process today and keep this confidential."),
]


@pytest.fixture(scope="module")
def filled(tmp_path_factory):
    root = tmp_path_factory.mktemp("round4more")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CONTROLLER_INBOX_LLM", "false")
        settings = _test_settings(root)
        store = Store(settings.db_path)
        for one, name, address, days, subject, text in sorted(MAIL, key=lambda mail: -mail[3]):
            _take(store, settings, one, name, address, days, subject, text)
    return settings, store


@pytest.fixture
def talk(filled, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    return Talk(TestClient(web.create_app(*filled)))


@pytest.mark.parametrize("question", ["did cobalt send their invoice?", "has Cobalt Cleaning billed us yet", "did cobalt send their december invoice"])
def test_an_invoice_that_has_not_come_is_a_no_with_since_when(talk, question):
    said = talk(question)
    assert said.startswith("No") and "Nov 10" in said and "CC-11" in said, said
    assert not any(other in said for other in ("Harbor", "Summit", "Lakeside", "Pinnacle")), said


def test_it_stays_that_vendor_after_a_question_about_bills(talk):
    talk("who do we owe the most")
    said = talk("did cobalt send their invoice")
    assert said.startswith("No") and "Nov 10" in said, said
    assert talk.ids == ["C11"] and "Summit" not in said, said


def test_an_invoice_that_has_come_is_a_yes_with_the_day(talk):
    said = talk("did harbor send their invoice?")
    assert said.startswith("Yes") and "HS-7731" in said and "Dec 13" in said, said
    assert talk.ids == ["H1"], said


def test_the_invoice_of_a_month_named(talk):
    assert talk("did cobalt send their november invoice").startswith("Yes")


def test_held_mail_is_not_shown(talk):
    said = talk("did pinnacle send their invoice?")
    assert "7,777" not in said and "88812345" not in said and not said.startswith("Yes"), said


@pytest.mark.parametrize("question", ["did cobalt send their W-9?", "did Maya send the invoice to Cobalt?", "did we send cobalt an invoice", "did cobalt send their invoice to Summit"])
def test_other_questions_are_not_a_yes_or_no(talk, question):
    said = talk(question)
    assert not said.startswith(("Yes.", "No.")), said


@pytest.mark.parametrize("first,question,opened", [
    ("anything from Maya?", "what did Maya say about it", ""),
    ("", "what did Maya say about it", "MY"),
    ("", "what did maya say", "MY"),
])
def test_what_somebody_said_is_their_words_not_their_signature(talk, first, question, opened):
    if first:
        talk(first)
    said = talk(question, opened)
    assert "  - Let's release it" in said or "\n- Let's release it" in said, said
    assert "- Maya Chen" not in said and "010-2000" not in said and "Project Manager" not in said, said


def test_a_thank_you_in_the_middle_is_not_the_end_of_the_email():
    from types import SimpleNamespace

    from controller_inbox.assistant import _sentences

    text = "Got it.\nThank you.\nPlease also send the signed W-9 before we release anything.\n\nBest,\nMaya\n\nP.S. The gate code changed."
    said = _sentences(SimpleNamespace(sender_name="Maya Chen", body_text=text))
    assert "Please also send the signed W-9 before we release anything." in said and "P.S." in " ".join(said) and "Maya" not in said, said


@pytest.mark.parametrize("question", ["what's due at month end", "what is due end of month", "what is due at the end of the month"])
def test_what_is_due_at_month_end_is_all_of_it_up_to_that_day(talk, question):
    said = talk(question)
    assert "due by Thursday December 31" in said and "HS-7731" in said and "SE-2201" in said and "LT-5512" not in said, said


@pytest.mark.parametrize("question,by", [("what is due on the last day of the month", False), ("what is due on December 31", False), ("what is due at the end of the day", False)])
def test_a_day_asked_for_is_still_that_day_alone(talk, question, by):
    said = talk(question)
    assert "HS-7731" not in said and "due by" not in said, said


@pytest.fixture
def put_away(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTROLLER_INBOX_LLM", "false")
    monkeypatch.setattr(services, "board_day", lambda *_args, **_more: TODAY)
    settings = _test_settings(tmp_path)
    store = Store(settings.db_path)
    for one, name, address, days, subject, text in sorted(MAIL, key=lambda mail: -mail[3]):
        if one in ("H1", "S1"):
            text += "A 2% discount applies if paid by December 24, 2026.\n" if one == "H1" else ""
            _take(store, settings, one, name, address, days, subject, text)
    later.put_away(store, "H1", "2026-12-28", TODAY)
    return Talk(TestClient(web.create_app(settings, store)))


@pytest.mark.parametrize("question", ["which bills are due this month", "who do we owe the most", "how much do we owe harbor", "which discounts end soon"])
def test_a_put_away_bill_says_so_in_every_bill_list(put_away, question):
    said = put_away(question)
    lines = [line for line in said.splitlines() if line.startswith("-") and "Harbor" in line]
    assert lines and any("HS-7731" in line or "12,640" in line for line in lines), said
    listed = [line for line in said.splitlines() if "HS-7731" in line]
    assert all("put away until Mon Dec 28" in line for line in listed), said
    assert not any("put away" in line for line in said.splitlines() if "Summit" in line), said


def test_and_the_next_vendor_is_asked_the_same(talk):
    talk("did cobalt send their invoice")
    assert talk("and harbor?").startswith("Yes")
