"""A charity treasurer's mail: British wordings, and what still shows after days away."""

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from helpers import ndjson_events

from controller_inbox import assistant, later, mail_words
from controller_inbox.digest import build_digest
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.the_day import the_day
from controller_inbox.web import create_app


@pytest.mark.parametrize("word", ["dispatched", "despatched"])
def test_a_dispatched_order_asks_nothing(store, settings, word):
    settings.ensure_data_dir()
    body = f"Your order of 2 x A4 paper has been {word}. Order total: £11.98. Paid with Visa ending 4421."
    raw = RawMessage(
        id=word, subject=f"Your order has been {word}", sender_name="Amazon", sender_email="order-update@amazon.co.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings)
    assert email.actions == [] and email.folder != "important"


@pytest.mark.parametrize("told", ["I spent £42.06 on craft supplies", "I bought milk for £4.20", "I paid £12 for stamps"])
def test_the_day_money_was_spent_is_no_deadline(store, settings, told):
    """A claim sent the day of the purchase was "Overdue 3 days" at the next look, its day spent read as a day to act by."""
    settings.ensure_data_dir()
    body = f"Hello Priya, {told} on 2 March 2027. Please can I have it back?"
    raw = RawMessage(
        id="claim", subject="Expenses", sender_name="Bethan Price", sender_email="bethan@yahoo.co.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings, now=datetime(2027, 3, 4, 8, tzinfo=timezone.utc))
    assert email.actions and [action.due_date for action in email.actions if action.due_date] == []


@pytest.mark.parametrize("body", [
    "Your confirmation statement for Riverbank Community Trust is due by 24 March 2027. File it online. The fee is £34.",
    "Your insurance premium is due by 24 March 2027.",
])
def test_a_notice_with_the_day_before_the_month_is_work(store, settings, body):
    """"Due by 24 March", as written in Britain, was filed for reference: only "March 24" and "24th" were days."""
    settings.ensure_data_dir()
    raw = RawMessage(
        id="due", subject="A reminder", sender_name="Companies House", sender_email="noreply@companieshouse.gov.uk",
        received_at=datetime(2027, 3, 9, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings, now=datetime(2027, 3, 11, 8, tzinfo=timezone.utc))
    assert email.folder == "important" and "2027-03-24" in {action.due_date for action in email.actions}


def test_what_came_back_after_its_day_says_it_is_overdue(store, settings):
    """A grant offer put away past its last day read only "Back today" at the next look, as if nothing had gone by."""
    settings.ensure_data_dir()
    body = "Dear Priya, please sign the attached offer letter and return it by 19 March 2027, or the offer lapses."
    raw = RawMessage(
        id="offer", subject="Grant offer", sender_name="Riverside Foundation", sender_email="grants@riversidefdn.org.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    process_message(raw, store, settings, now=datetime(2027, 3, 4, 8, tzinfo=timezone.utc))
    later.put_away(store, "offer", "2027-03-29", date(2027, 3, 4))
    payload = build_digest(store, as_of=date(2027, 3, 29), generated_at=datetime(2027, 3, 29, 8, tzinfo=timezone.utc), tz=settings.tz, save=False)
    assert [row["label"] for row in payload["focus"]] == ["Back today · 10 days overdue"]


def test_what_did_i_miss_after_days_closed_covers_all_of_them(store, settings):
    """Opened five days after the last time: "what did I miss while I was away?" listed only yesterday's mail."""
    settings.ensure_data_dir()
    now = datetime.now(settings.tz).replace(hour=0, minute=1).astimezone(timezone.utc)  # today where the reader is
    for number, came, read in ((1, 6, 5), (2, 4, 0), (3, 2, 0)):
        body = f"Hello, here is news number {number}."
        raw = RawMessage(
            id=f"m{number}", subject=f"News {number}", sender_name="Sasha", sender_email="sasha@riverbanktrust.org.uk",
            received_at=now - timedelta(days=came), body_text=body, body_preview=body,
            has_attachments=False, source="folder", attachments=[],
        )
        process_message(raw, store, settings, now=now - timedelta(days=read))
        with store.connect() as conn:
            conn.execute("UPDATE emails SET created_at = ? WHERE id = ?", ((now - timedelta(days=read)).isoformat(), raw.id))
    reply = TestClient(create_app(settings)).post("/chat", headers={"X-CloseDesk": "1"}, json={"message": "what did I miss while I was away?"})
    said = "".join(event.get("text", "") for event in ndjson_events(reply) if event["type"] == "delta")
    assert "2 emails arrived" in said and "News 2" in said and "News 3" in said and "News 1" not in said, said


@pytest.mark.parametrize("question", ["what have I put away for later?", "what's in Later?", "Which emails are snoozed?"])
def test_what_is_in_later_lists_it_with_the_day_each_comes_back(store, settings, question):
    """The chat searched for the words and answered that it couldn't find emails about that."""
    settings.ensure_data_dir()
    now = datetime.now(timezone.utc)
    body = "Dear Priya, your monitoring report must be submitted soon."
    raw = RawMessage(
        id="grant", subject="Monitoring report", sender_name="Lottery Fund", sender_email="grants@fund.org.uk", received_at=now,
        body_text=body, body_preview=body, has_attachments=False, source="folder", attachments=[],
    )
    process_message(raw, store, settings, now=now)
    today = date.today()
    later.put_away(store, "grant", (today + timedelta(days=9)).isoformat(), today)
    reply = TestClient(create_app(settings)).post("/chat", headers={"X-CloseDesk": "1"}, json={"message": question})
    said = "".join(event.get("text", "") for event in ndjson_events(reply) if event["type"] == "delta")
    assert "1 email is put away until later" in said and "Monitoring report" in said and "back " in said.lower(), said


@pytest.mark.parametrize("asked", [
    "Balance outstanding £99.00 is now due.",
    "Proof of delivery is required. Return the signed note.",
    "The return form must be submitted by 30 March 2027.",
    "Import VAT of £18 is pending.",
])
def test_a_dispatched_order_that_also_wants_something_is_still_work(store, settings, asked):
    settings.ensure_data_dir()
    body = f"Your order 4471 has been dispatched. {asked}"
    raw = RawMessage(
        id="also", subject="Your order has been dispatched", sender_name="Sam Cole", sender_email="sam@smallfirm.co.uk",
        received_at=datetime(2027, 3, 2, 9, tzinfo=timezone.utc), body_text=body, body_preview=body, has_attachments=False,
        source="folder", attachments=[],
    )
    email = process_message(raw, store, settings, now=datetime(2027, 3, 2, 10, tzinfo=timezone.utc))
    assert email.folder == "important" and email.actions


@pytest.mark.parametrize("body, day", [
    ("I spent £42.06 on glue, please can I have it back by Friday?", "2027-03-12"),
    ("I spent £42 on glue and need it back by Friday.", "2027-03-12"),
    ("The fee you asked about is payable 5 March.", "2027-03-05"),
    ("I paid the deposit, the rest is payable on 5 March.", "2027-03-05"),
    ("I spent £42.06 on glue on 5 March.", None),
    ("Please see the note I sent on Tuesday.", None),
])
def test_a_day_asked_for_is_kept_beside_money_already_spent(body, day):
    """Written on Friday 5 March."""
    assert the_day(body, as_of=date(2027, 3, 5)) == day


@pytest.mark.parametrize("text", [
    "Fees are due on 2 separate invoices.",
    "The forms are due in 3 junior classes.",
    "Membership renewals are due in 2 marquees at the fete.",
])
def test_a_number_before_a_word_that_only_starts_like_a_month_is_no_day(text):
    assert not mail_words._DUE_THEN.search(text) and mail_words._DUE_THEN.search("Fees are due on 2 Sept.")


@pytest.mark.parametrize("question", ["What's on later?", "what is on later?"])
def test_what_is_on_later_asks_of_the_day_not_of_later(question):
    assert not assistant._WHAT_IS_AWAY.fullmatch(question)
