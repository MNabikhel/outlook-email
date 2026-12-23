"""Month-end for a utility with an account for each building: ticks, the chat and a new account number."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest


from controller_inbox import bills_asked, month_end
from controller_inbox.demo import make_pdf
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message

from test_mail_kinds import drop  # noqa: F401
from test_month_end import NOV, TODAY, box, every_day, page  # noqa: F401
from test_mornings_d import look, water

SENDER = ("Rivertown Water", "billing@rivertownwater.example")


def together(store, settings, day: str, accounts, name: str):
    """One email with a bill attached for each account."""
    files = [RawAttachment(id=f"{name}-{account}", filename=f"water-{account}-{name}.pdf", content_type="application/pdf", size_bytes=9, content=make_pdf([[
        "Rivertown Water", f"Account number: RW-{account}", f"Invoice number: {account}-{name}", f"Invoice date: {day}", "Amount due: $400.00", "Due date: December 28, 2026"]])) for account in accounts]
    raw = RawMessage(id=name, subject=f"Your water bills {name}", sender_name=SENDER[0], sender_email=SENDER[1], received_at=datetime.fromisoformat(f"{day}T15:00:00+00:00"),
                     body_text="Your bills are attached.", body_preview="", has_attachments=True, attachments=files, internet_message_id=f"<{name}@x>", conversation_id=name,
                     threading={"to": [settings.mailbox]})
    process_message(raw, store, settings, now=datetime(2026, 12, 7, 20, tzinfo=timezone.utc))


def history(box, store, settings):  # noqa: F811
    every_day(box)
    for month in ("08", "09", "10"):
        together(store, settings, f"2026-{month}-03", ("100112", "100140", "100107"), f"w{month}")


def test_a_tick_stays_with_its_account_when_that_bill_comes(box, store, settings):  # noqa: F811
    history(box, store, settings)
    rows = {row["vendor"]: row for row in page(store, settings)["expected"]}
    assert len(rows) == 3
    ticked = rows["Rivertown Water, account ending 0140"]
    month_end.mark(store, settings, TODAY, "2026-11", ticked["item"], ticked=True, note="Called them about 0140")
    together(store, settings, "2026-11-06", ("100140", "100112"), "late")
    found = page(store, settings)
    assert [(row["vendor"][-4:], row["ticked"], row["note"]) for row in found["expected"]] == [("0107", False, "")]
    assert [(row["vendor"][-4:], row["note"]) for row in found["off"]] == [("0140", "Called them about 0140")]


def test_the_chat_names_the_account_each_line_is_about(box, store, settings):  # noqa: F811
    history(box, store, settings)
    said, _ids = bills_asked.did_they_send(store, settings, "Did Rivertown Water send November's bill?", TODAY)
    for account in ("0107", "0112", "0140"):
        assert f"account ending {account}" in said


def test_the_chat_says_an_account_month_end_is_not_sure_about(box, store, settings):  # noqa: F811
    history(box, store, settings)
    together(store, settings, "2026-11-03", ("100112", "100140"), "nov")
    box("about", "2026-11-05", "Your bill is delayed", "The bill for account RW-100107 will be late this month.", SENDER)
    assert [row["vendor"][-4:] for row in page(store, settings)["unsure"]] == ["0107"]
    said, _ids = bills_asked.did_they_send(store, settings, "Did Rivertown Water send November's bill?", TODAY)
    assert "account ending 0107" in said


def test_an_account_that_got_a_new_number_is_not_said_to_be_missing():
    old = [water(f"2026-{month:02}-03", account, 400.0) for month in (7, 8, 9, 10) for account in ("100112", "100140")]
    came = [water("2026-11-03", "100112", 400.0), water("2026-11-03", "100999", 400.0)]
    (found,) = look([*old, *came], "2026-11-20")
    assert found.state == "unsure" and "0999" in found.why


@pytest.mark.parametrize("question", [
    "Which invoices are we waiting on payment for?", "Which bills are we waiting on approval for?", "What bills am I waiting on a PO for?",
    "Which bills are we missing lien waivers for?", "Which invoices are we missing W-9s for?", "Which bills are missing for approval?",
    "Which invoices are not in the system yet?", "Which bills are not in QuickBooks?", "Which invoices haven't arrived at the job site?",
    "Which bills have not been received by accounting?", "Which invoices have not come due?", "Which invoices are we still waiting on the customer to pay?",
    "Which invoices are we waiting for a reply on?",
])
def test_the_chat_keeps_questions_about_something_else_of_a_bill(question):
    assert not bills_asked.asks_what_did_not_come(question)


@pytest.mark.parametrize("question", [
    "Which bills haven't come in yet?", "Which bills are not in yet?", "What bills are we still waiting for this month?",
    "Which bills are missing for November?", "Which invoices are we missing?", "Which bills haven't arrived so far?",
])
def test_the_chat_still_takes_these_to_month_end(question):
    assert bills_asked.asks_what_did_not_come(question)


@pytest.mark.parametrize("body, asked", [
    ("RSVP by Friday if you are interested in keeping your slot at the lender dinner.", True),
    ("Sign up before Friday if you are interested, after that your seat goes to the next firm.", True),
    ("Join us at the landlord breakfast. RSVP by email if you are interested.", False),
])
def test_an_invitation_with_a_day_or_something_to_lose_wants_an_answer(drop, body, asked):  # noqa: F811
    email = drop("Lender dinner", body, sender="Priya Shah <priya@shahcpa.example>")
    assert bool(email.actions) is asked
