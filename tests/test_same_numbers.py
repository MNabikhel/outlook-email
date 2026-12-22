"""The pages count the same thing the same way: Bills to pay, AP coding, Today, Tasks, Fraud check, the spreadsheet and
the chat."""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest

from controller_inbox import assistant, bills, services
from controller_inbox.digest import build_digest
from controller_inbox.models import RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.store import Store

TODAY = date(2026, 9, 22)  # a Tuesday
NOW = datetime(2026, 9, 22, 13, 0, tzinfo=timezone.utc)


def _mail(store, settings, subject, body, *, sender="ar@parker.example", name="Parker Freight", days=1.0, files=(), reply_to=""):
    raw = RawMessage(
        id=f"{subject}-{days}", subject=subject, sender_name=name, sender_email=sender, received_at=NOW - timedelta(days=days), body_text=body,
        body_preview="", has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{len(subject)}-{days}@x>",
        threading={"to": ["ap@acme.example"], **({"in_reply_to": reply_to, "references": [reply_to]} if reply_to else {})},
    )
    return process_message(raw, store, settings, now=NOW)


def _paper(number, amount, due="", name="Parker Freight"):
    text = f"INVOICE\n{name}\nBill to: Acme\nInvoice number: {number}\nInvoice date: September 1, 2026\nTotal due: {amount}\n" + (f"Due date: {due}\n" if due else "")
    return RawAttachment(id=number, filename=f"{number}.txt", content_type="text/plain", size_bytes=len(text), content=text.encode())


def _bill(store, settings, number, amount, due="", **more):
    return _mail(store, settings, more.pop("subject", f"Invoice {number}"), "Invoice attached.", files=[_paper(number, amount, due)], **more)


def _board(store, settings):
    found = bills.board(store, settings, TODAY)
    return found, {bill["subject"]: bill for group in found["groups"] for bill in group["bills"]}


def _digest(store, settings, today=TODAY):
    return build_digest(store, as_of=today, generated_at=NOW, tz=settings.tz, save=False)


SCAM = (
    "Our bank account has changed. Please wire $3,400.00 for invoice PRK-88 to the new account today.\n"
    "Routing number 021000021, account number 9876543210. Do not call."
)


def _scam(store, settings):
    return _mail(store, settings, "Updated bank details for invoice PRK-88", SCAM, sender="ar@parker-pay.example", days=0)


@pytest.mark.parametrize("category, stays", [("other", False), ("credit_memo", False), ("approval_request", True)])
def test_an_invoice_you_file_as_something_else_is_no_bill_and_has_no_code(store, settings, category, stays):
    email = _bill(store, settings, "TWR-1", "$900.00", "September 25, 2026")
    assert store.coding_counts()["review"] == 1
    services.correct_category(store, settings, email.id, category, "this is not a bill for us")
    assert _board(store, settings)[0]["totals"] == (["$900.00"] if stays else [])
    assert store.coding_counts()["review"] == (1 if stays else 0)
    services.correct_category(store, settings, email.id, "ap_invoice", "it is ours after all")
    assert _board(store, settings)[0]["totals"] == ["$900.00"] and store.coding_counts()["review"] == 1


def test_a_bill_chased_again_is_counted_when_its_first_copy_is_from_long_ago(store, settings):
    _bill(store, settings, "PRK-88", "$3,400.00", "August 10, 2026", days=70)
    _bill(store, settings, "PRK-88", "$3,400.00", "September 29, 2026", subject="Second notice: invoice PRK-88")
    found, rows = _board(store, settings)
    assert found["totals"] == ["$3,400.00"] and found["count"] - found["uncounted"] == 1
    assert rows["Second notice: invoice PRK-88"]["counted"] and rows["Invoice PRK-88"]["note"] == "Another copy, counted once"


def test_a_held_email_marked_done_still_warns_on_the_bill_it_names(store, settings):
    _bill(store, settings, "PRK-88", "$3,400.00", "September 25, 2026")
    scam = _scam(store, settings)
    assert _board(store, settings)[1]["Invoice PRK-88"]["warned"]
    store.set_done(scam.id, True)
    found, rows = _board(store, settings)
    assert found["held"] == [] and rows["Invoice PRK-88"]["warned"], "the email is still held"
    assert rows["Invoice PRK-88"]["note"] == "", "and says nothing about whether the bill is paid"


@pytest.mark.parametrize("body", ["Which PO is this for? It is about PRK-88.", "When will invoice PRK-88 be paid?"])
def test_only_another_copy_marked_done_says_a_bill_may_be_paid(store, settings, body):
    first = _bill(store, settings, "PRK-88", "$3,400.00", "September 25, 2026", days=2)
    talk = _mail(store, settings, "RE: Invoice PRK-88", body, sender="sam@acme.example", name="Sam Lee", reply_to=first.internet_message_id)
    store.set_done(talk.id, True)
    assert _board(store, settings)[1]["Invoice PRK-88"]["note"] == ""
    store.set_done(first.id, True)
    # It comes after the first was marked done (today, by this computer's clock): it may ask for the money again.
    _bill(store, settings, "PRK-88", "$3,400.00", "September 25, 2026", subject="Invoice PRK-88 again", days=-20_000)
    assert "check it isn't paid already" in _board(store, settings)[1]["Invoice PRK-88 again"]["note"]


def test_the_spreadsheet_has_the_day_the_pages_show(store, settings):
    settings.timezone = "America/New_York"
    _bill(store, settings, "EVE-40", "$77.00", days=4.5)  # 01:00 UTC on September 18
    _scam(store, settings)
    rows = list(csv.DictReader(io.StringIO(bills.as_csv(_board(store, settings)[0]))))
    assert [row["received"] for row in rows] == ["2026-09-17", "2026-09-22"]


def test_ticking_every_task_takes_an_email_out_of_what_needs_you(store, settings):
    _bill(store, settings, "PRK-88", "$3,400.00", "September 25, 2026")
    _bill(store, settings, "PRK-89", "$10.00", "September 25, 2026")
    assert _digest(store, settings)["headline"].startswith("2 of 2 emails")
    for action, _email in store.list_actions(status="open"):
        store.set_action_status(action.id, "done")
    after = _digest(store, settings)
    assert after["focus"] == [] and after["kpis"]["need_you"] == 0 and after["headline"].startswith("0 of 2 emails")
    assert after["invoices_to_enter"] == []


def test_today_counts_the_phone_checks_as_tasks_does(store, settings):
    _bill(store, settings, "PRK-88", "$3,400.00", "September 22, 2026")
    _scam(store, settings)
    for today, name in ((TODAY, "due_today"), (TODAY + timedelta(days=1), "overdue_actions")):
        tasks = [a for a, _e in store.list_actions(status="open") if a.due_date and (a.due_date == today.isoformat() if name == "due_today" else a.due_date < today.isoformat())]
        assert _digest(store, settings, today)["kpis"][name] == len(tasks) > 1


def test_an_invoice_marked_done_no_longer_waits_for_a_code(store, settings):
    one, two = (_bill(store, settings, f"PRK-8{n}", "$10.00", "September 25, 2026") for n in (1, 2))
    _bill(store, settings, "PRK-83", "$10.00", "September 25, 2026")
    assert store.coding_counts()["review"] == 3
    store.set_done(one.id, True)
    services.mark_bill(store, settings, two.id, "", "not_bill", TODAY)
    counts = store.coding_counts()
    assert (counts["review"], counts["unmatched"] + counts["suggested"], counts["all"]) == (1, 1, 3)
    for status in ("review", "suggested", "unmatched", "confirmed", "all"):
        shown, rows, total = services.coding_rows(store, settings, status)
        assert shown == status and len(rows) == total == counts[status]


def test_mail_you_cleared_is_no_alert_anywhere(store: Store, settings):
    email = _scam(store, settings)
    assert store.counts()["fraud_alerts"] == _digest(store, settings)["kpis"]["fraud_alerts"] == len(store.held_ids()) == 1
    email = store.get_email(email.id)
    email.flags = [*email.flags, "fraud_cleared"]  # as an older version kept them, both together
    store.upsert_email(email)
    assert store.counts()["fraud_alerts"] == _digest(store, settings)["kpis"]["fraud_alerts"] == len(store.held_ids()) == 0


def test_the_chat_counts_the_bills_that_bills_to_pay_counts(store, settings):
    _bill(store, settings, "PRK-88", "$3,400.00", "September 11, 2026", days=9)
    _bill(store, settings, "PRK-88", "$3,400.00", "September 11, 2026", subject="Reminder: invoice PRK-88")
    _bill(store, settings, "DUN-7", "$950.00", "July 15, 2026", days=60)
    _mail(store, settings, "Invoice SUB-31", "Invoice number: SUB-31\nTotal: $49.00\nBalance due: $0.00\nDue date: September 20, 2026", sender="b@cloudly.example", name="Cloudly")
    events = assistant.answer_stream(store, settings, "What bills are overdue?", focus=[], today=TODAY.isoformat())
    said = "".join(event.get("text", "") for event in events if event["type"] == "delta")
    counted, rest = said.split("Not counted, as in Bills to pay:")
    assert "This bill is overdue" in counted and "PRK-88" in counted and "DUN-7" not in counted and "SUB-31" not in counted, said
    assert "most likely paid already" in rest and "DUN-7" in rest and "It says nothing is due" in rest, said
