"""What a first day with CloseDesk ran into: an email marked done takes its tasks with it, the chat's answers about
bills are Bills to pay's, and an empty calendar is said to be empty."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import assistant, services, web
from controller_inbox.digest import _headline
from controller_inbox.models import RawMessage
from controller_inbox.pipeline import process_message
from helpers import PAGE

NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)  # a Tuesday
TODAY = "2026-09-22"


def _mail(store, settings, number, body, *, vendor="Harbor Packaging", days=1, subject=""):
    sender = f"ap@{vendor.split()[0].lower()}.example"
    raw = RawMessage(
        id=f"m-{number}", subject=subject or f"Invoice {number}", sender_name=vendor, sender_email=sender,
        received_at=NOW - timedelta(days=days), body_text=body, body_preview="", has_attachments=False, internet_message_id=f"<{number}@x>",
    )
    return process_message(raw, store, settings, now=NOW)


def _ask(store, settings, question):
    focus = services.digest_now(store, settings, date.fromisoformat(TODAY))["focus"]
    events = list(assistant.answer_stream(store, settings, question, focus=focus, today=TODAY))
    return "".join(e.get("text", "") for e in events if e["type"] == "delta")


def _status(store, email_id):
    return {action.source: action.status.value for action in store.get_email(email_id).actions}


# An email's tasks go with it ----------------------------------------------------------------------------


def test_an_overdue_bill_marked_done_is_overdue_nowhere(store, settings):
    bill = _mail(store, settings, "CE-55", "Invoice number: CE-55\nAmount due: $890.10\nDue date: September 16, 2026", days=8)
    before = services.digest_now(store, settings, date.fromisoformat(TODAY))
    assert before["kpis"]["overdue_actions"] == 1

    closed = services.mark_done(store, bill.id, True)

    after = services.digest_now(store, settings, date.fromisoformat(TODAY))
    assert closed == 1 and set(_status(store, bill.id).values()) == {"done"}
    assert after["kpis"]["overdue_actions"] == 0 and after["kpis"]["open_actions"] == 0 and "overdue" not in after["headline"]


def test_undo_opens_the_tasks_closed_with_the_email_and_no_other(loaded):
    email = next(e for e in loaded.list_emails(limit=100) if len(loaded.get_email(e.id).actions) > 1 and "fraud_risk" not in e.flags)
    ticked, *others = loaded.get_email(email.id).actions
    loaded.set_action_status(ticked.id, "done")

    assert loaded.set_done(email.id, True) == len(others)
    loaded.set_done(email.id, True)  # and again, in a second window
    assert all(a.status.value == "done" for a in loaded.get_email(email.id).actions)

    assert loaded.set_done(email.id, False) == len(others)
    after = {a.id: a.status.value for a in loaded.get_email(email.id).actions}
    assert after == {ticked.id: "done", **{a.id: "open" for a in others}}


def test_the_phone_check_stays_open_when_the_email_is_marked_done(loaded):
    loaded.set_done("demo-bec-wire", True)
    assert _status(loaded, "demo-bec-wire")["fraud_rule"] == "open"


def test_a_done_email_put_away_comes_back_with_its_tasks(loaded):
    loaded.set_done("demo-tax", True)
    loaded.set_later("demo-tax", "2026-09-25")
    assert set(_status(loaded, "demo-tax").values()) == {"snoozed"}
    loaded.wake_later("2026-09-25")
    assert set(_status(loaded, "demo-tax").values()) == {"open"} and "demo-tax" not in loaded.done_ids()


def test_the_page_is_told_how_many_tasks_went_with_the_email(loaded, settings):
    client = TestClient(web.create_app(settings, loaded))
    tasks = len(loaded.get_email("demo-tax").actions)
    said = client.post("/api/mail/demo-tax/done", headers=PAGE, content=json.dumps({"done": True})).json()
    assert said["done"] is True and said["tasks"] == tasks > 0


def test_a_finished_task_is_not_called_overdue(store, settings):
    from controller_inbox.web_api import due_label

    today = date(2026, 9, 22)
    assert due_label("2026-09-16", today) == "Overdue · Wed Sep 16"
    assert due_label("2026-09-16", today, done=True) == "Was due Wed Sep 16"
    assert due_label("2026-09-22", today, done=True) == "Was due Tue Sep 22"
    assert due_label("", today, done=True) == ""


@pytest.mark.parametrize("need, emails, said", [
    (1, 1, "1 of 1 email since Fri Dec 18 needs you."),
    (1, 6, "1 of 6 emails since Fri Dec 18 needs you."),
    (0, 6, "0 of 6 emails since Fri Dec 18 need you."),
    (3, 6, "3 of 6 emails since Fri Dec 18 need you."),
])
def test_the_headline_reads_as_a_sentence(need, emails, said):
    kpis = {"emails": emails, "need_you": need, "open_actions": 0, "overdue_actions": 0, "fraud_alerts": 0}
    assert _headline(kpis, "Fri Dec 18") == said


# The chat and Bills to pay agree --------------------------------------------------------------------------


@pytest.fixture
def bills_in(store, settings):
    """Nine bills, two of them due this week, and mail that has the word "bill" in it."""
    _mail(store, settings, "EU-9001", "Invoice number: EU-9001\nTotal: €980.00\nDue date: September 24, 2026", vendor="Euro Tools")
    _mail(store, settings, "YD-900", "Invoice number: YD-900\nInvoice date: August 26, 2026\nTotal: $1,000.00\nTerms: Net 30", vendor="Yard Dept")
    for n in range(7):
        _mail(store, settings, f"LT-{n}00", f"Invoice number: LT-{n}00\nTotal: ${n + 1},000.00\nDue date: September {28 + n % 3}, 2026", vendor=f"Vendor{n} Supply")
    _mail(store, settings, "news", "Our utility bill calculator is live. Read how bills are changing this autumn.", vendor="Power Weekly", subject="Bills, bills, bills")
    return store


@pytest.mark.parametrize("question", [
    "what bills are due this week?", "bills due this week", "Which invoices are due this week?", "do we have any bills due this week",
    "what vendor bills do I need to pay that are due this week?", "how many invoices are due this week?",
])
def test_bills_due_this_week_are_the_ones_bills_to_pay_shows(bills_in, settings, question):
    said = _ask(bills_in, settings, question)
    assert "EU-9001" in said and "€980.00" in said and "Thu Sep 24" in said, said
    assert "YD-900" in said and "Fri Sep 25" in said and "Net 30" in said, "due by its terms, as Bills to pay has it"
    assert "LT-" not in said and "Power Weekly" not in said


def test_every_bill_due_next_week_is_listed_not_the_first_few(bills_in, settings):
    said = _ask(bills_in, settings, "Which bills are due next week?")
    assert [n for n in range(7) if f"LT-{n}00" not in said] == [] and "EU-9001" not in said, said


def test_no_bill_due_says_so(bills_in, settings):
    assert "No bill is overdue" in _ask(bills_in, settings, "Which bills are overdue?")


def test_a_named_vendors_bills_are_still_searched(bills_in, settings):
    said = _ask(bills_in, settings, "Which Euro Tools invoices are due this week?")
    assert "EU-9001" in said and "YD-900" not in said, said


def test_the_model_is_given_bills_to_pays_list(bills_in, settings, monkeypatch):
    seen = {}

    class Told(Exception):
        pass

    def workspace(*args, **kwargs):
        seen.update(kwargs)
        raise Told

    monkeypatch.setattr(assistant, "llm_active", lambda settings: True)
    monkeypatch.setattr(assistant.agent, "Workspace", workspace)
    with pytest.raises(Told):
        list(assistant.answer_stream(bills_in, settings, "what bills are due this week?", focus=[], today=TODAY))
    assert "EU-9001" in seen["past"] and "YD-900" in seen["past"] and "Fri Sep 25" in seen["past"]


# Nothing to answer from ------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", ["am I free Friday?", "do I have any meetings Friday?", "what's on my calendar this week?"])
def test_an_empty_calendar_is_said_to_be_empty(store, settings, question):
    _mail(store, settings, "x1", "Lunch menu for the canteen this week.", subject="Canteen")
    said = _ask(store, settings, question)
    assert "no meetings in CloseDesk's calendar" in said and "Settings → Sync inbox" in said, said
    assert "couldn't find" not in said and "LM Studio" not in said


def test_nothing_urgent_is_said_plainly(store, settings):
    assert "Nothing needs you right now" in _ask(store, settings, "what's urgent today?")


# The digest page ---------------------------------------------------------------------------------------------


def test_the_workspace_digest_says_when_it_was_written_and_is_written_again(loaded, settings):
    client = TestClient(web.create_app(settings, loaded))
    client.post("/api/digest/rebuild", headers=PAGE)
    first = client.get("/api/digest", headers=PAGE).json()
    assert first["today"] and first["written"].startswith("Written at ")
    focus = [row["email_id"] for row in first["payload"]["focus"]]
    done = next(one for one in focus if one != "demo-bec-wire")
    client.post(f"/api/mail/{done}/done", headers=PAGE, content=json.dumps({"done": True}))

    assert client.post("/api/digest/rebuild", headers=PAGE).json()["ok"]

    again = client.get("/api/digest", headers=PAGE).json()
    assert done not in [row["email_id"] for row in again["payload"]["focus"]]


def test_written_on_an_earlier_day_says_which(settings):
    from controller_inbox.web_api import written_at

    assert written_at("2025-12-20T21:54:00+00:00", timezone.utc) == "Written Dec 20, 2025 at 9:54pm"
    assert written_at("", timezone.utc) == ""


def test_the_digests_emails_say_their_due_date_in_words(loaded, settings):
    payload = services.digest_now(loaded, settings, date.fromisoformat(TODAY))
    said = {item["subject"]: item["due_label"] for rows in payload["new_mail"].values() for item in rows if item["due"]}
    assert said["Notice CP2000 — Information mismatch"] == "Mon Oct 12", said


# Searching -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("typed, found", [
    ("muller", True), ("MÜLLER", True), ("Zoë Müller", True), ("zoe muller", True), ("O'Brien Drywall", True), ("o’brien", True),
    ('"change order"', True), ("“change order”", True), ('"order change"', False), ("lukasz", True), ('pipe 5"', True), ("mueller", False),
])
def test_search_finds_a_name_however_it_is_typed(store, settings, typed, found):
    _mail(store, settings, "co-7", "Please sign the change\norder for Séan O’Brien Drywall.\nThe 5\" pipe is in.\nŁukasz", vendor="Zoë Müller", subject="Lien waiver")
    assert bool(store.list_emails(q=typed)) is found


def test_a_percent_sign_or_underscore_is_looked_for_as_typed(store, settings):
    _mail(store, settings, "pc", "The 10% retainage is held.", subject="Retainage")
    assert store.list_emails(q="10%") and not store.list_emails(q="1_%") and not store.list_emails(q='"10_ retainage"')


def test_a_phrase_is_found_across_a_line_break_of_either_kind(store, settings):
    _mail(store, settings, "wrap", "Please sign the change\r\norder today.", subject="Papers")
    assert store.list_emails(q='"change order"')


def test_a_file_card_shows_the_files_words_not_the_labels_it_was_read_with(client, loaded):
    clip = client.get("/api/mail/demo-inv-10482", headers={"X-CloseDesk": "1"}).json()["attachments"][0]["clip"]
    assert clip.startswith("Northwind Supplies")
    for path in ("/inbox/demo-inv-10482", "/attachments"):
        page = client.get(path).text
        assert "Northwind Supplies\nInvoice INV-10482" in page.replace("\r", "") and "[notes]" not in page, path


@pytest.mark.parametrize("asked", ["what did Bill send that is due this week?", "is Bill due this week?"])
def test_bill_with_a_capital_is_a_person(bills_in, settings, asked):
    from controller_inbox.assistant import _about_bills, _names_mail, due_window

    assert _names_mail(asked)
    any_bill = asked.replace("Bill", "a bill").replace("did a bill send that", "bill")
    window = due_window(any_bill, "2026-09-22")
    assert window is not None and _about_bills(any_bill, window) and not _names_mail(any_bill)
