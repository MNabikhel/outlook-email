"""Sort my mail again (sort_again.py): the mail an older version stored, read as this one reads mail, with everything
the user did kept."""

from __future__ import annotations

import json
import shutil
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage

import pytest

from controller_inbox import backups, bills, fraud, learn, overnight, services, sort_again, teach
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import READING_VERSION, ActionItem, ActionStatus, DocumentType, Importance
from helpers import unwatched
from pdffactory import Text, build_pdf

NOW = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)
VENDOR = "Lone Star Office Supply <billing@lonestaroffice.com>"
RECEIPT = "Thank you for your payment of $310.00 for invoice 5521. It was received on 12/15/2026. No further action is needed."
INVOICE = "Hi Dana, please find invoice 7710 for $425.00, due January 14, 2027. Thank you, Kim"
SCAM = ("Our bank details have changed. Please update our account before the next payment: all future payments go to routing 021000021, "
        "account 998877665. Do not call the old number.")


def pdf(*lines: str) -> bytes:
    return build_pdf([[Text(60, 740 - 18 * i, line, size=11) for i, line in enumerate(lines)]])


@pytest.fixture
def drop(store, settings):
    """Drops one message in the folder, has it read, and returns it as stored."""
    settings.ensure_data_dir()
    count = 0

    def _drop(subject: str, body: str = "", *, sender=VENDOR, files=(), day=17, answers=""):
        nonlocal count
        count += 1
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = sender, "dana@harborpointgroup.com", subject
        message["Date"] = datetime(2026, 12, day, 9, count % 60, tzinfo=timezone.utc)
        message["Message-ID"] = f"<{count}@test.example>"
        if answers:
            message["In-Reply-To"] = answers
        message.set_content(body)
        for name, data in files:
            message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
        (settings.inbox_incoming / f"m{count}.eml").write_bytes(message.as_bytes())
        (record,) = ingest_folder(store, settings, now=NOW)
        return store.get_email(record.id)

    return _drop


def task(email, title: str, priority: Importance, source: str) -> ActionItem:
    return ActionItem(id=uuid.uuid4().hex, email_id=email.id, title=title, detail="", due_date=None, priority=priority, source=source)


def as_a_bill(store, email, *, amount: str = "310.00", by_model: bool = False):
    """The email as an older version filed it: a bill to enter, whatever it is."""
    email.category, email.importance, email.folder, email.summary = DocumentType.AP_INVOICE, Importance.HIGH, "important", f"AP invoice · 5521 · ${amount}"
    email.flags = []
    email.actions = [task(email, f"Code and enter invoice 5521 (${amount})", Importance.HIGH, "invoice")]
    if by_model:
        email.model_status = "bionic"
    store.upsert_email(email)
    aged(store, email.id)
    return store.get_email(email.id)


def aged(store, *email_ids):
    """Read by an older version (all of them, without ``email_ids``)."""
    with store.connect() as conn:
        for email_id in email_ids or [row[0] for row in conn.execute("SELECT id FROM emails")]:
            conn.execute("UPDATE emails SET read_version = 0 WHERE id = ?", (email_id,))


def sort(store, settings, **kwargs):
    return sort_again.run(store, settings, now=NOW, **kwargs)


def tasks(email, status=ActionStatus.OPEN):
    return sorted(item.title for item in email.actions if item.status == status)


# --- What changes ---------------------------------------------------------------------------------------------------


def test_mail_an_older_version_read_is_read_as_this_one_does(store, settings, drop):
    fresh = drop("Payment received", RECEIPT)
    assert fresh.category != DocumentType.AP_INVOICE and not tasks(fresh)
    as_a_bill(store, store.get_email(fresh.id))
    result = sort(store, settings)
    again = store.get_email(fresh.id)
    assert (again.category, again.folder, again.summary, again.flags, tasks(again)) == (fresh.category, fresh.folder, fresh.summary, fresh.flags, [])
    assert result["message"] == "1 email sorted again. 1 changed folder, 1 task went."
    assert store.read_before_count() == 0


def test_figures_and_files_are_read_again(store, settings, drop):
    email = drop("Invoice 7710", "Invoice attached.", files=[("inv7710.pdf", pdf("INVOICE", "Lone Star Office Supply", "Invoice number: 7710", "Subtotal $400.00", "Tax $25.00", "Total due $425.00", "Due date: 01/14/2027"))])
    fresh = store.get_email(email.id)
    assert fresh.extracted.primary_amount == 425.0
    for part in (email.attachments[0].extracted_fields, email.extracted):
        part.payable, part.amounts, part.due_dates = 400.0, [400.0], []
    email.attachments[0].document_type = DocumentType.OTHER
    email.actions = [task(email, "Code and enter invoice 7710 ($400.00)", Importance.MEDIUM, "invoice")]
    store.upsert_email(email)
    aged(store)
    result = sort(store, settings)
    again = store.get_email(email.id)
    assert again.extracted.primary_amount == 425.0 and again.extracted.primary_due == "2027-01-14"
    assert again.attachments[0].document_type == DocumentType.AP_INVOICE
    assert tasks(again) == ["Code and enter invoice 7710 ($425.00)"]
    assert again.actions[0].id == email.actions[0].id  # the same task, with the right amount
    assert "1 amount was corrected" in result["message"] and result["tasks_gone"] == 0


def test_no_file_is_opened_and_no_model_asked(store, settings, drop, monkeypatch):
    import httpx

    from controller_inbox import extract

    as_a_bill(store, drop("Payment received", RECEIPT, files=[("receipt.pdf", pdf("Receipt", "Paid $310.00"))]))
    shutil.rmtree(settings.inbox_dir)

    def never(*_args, **_kwargs):
        raise AssertionError("asked")

    monkeypatch.setattr(httpx.Client, "send", never)
    monkeypatch.setattr(httpx, "post", never)
    monkeypatch.setattr(extract, "extract_text_from_bytes", never)
    assert sort(store, settings)["moved"] == 1


def test_bills_to_pay_says_it_holds_older_readings(store, settings, drop, monkeypatch):
    """Until the mail is sorted again a receipt filed as a bill is still counted: nothing is taken out by a guess, and
    both pages say why it may be there and what to press. A real bill is counted before and after."""
    from fastapi.testclient import TestClient

    from controller_inbox import services
    from controller_inbox.web import create_app

    # The pages' today, whatever day this is run: a bill long past due is no longer counted.
    monkeypatch.setattr(services, "local_today", lambda *_args, **_kw: NOW.date())
    bill = drop("Invoice 7710", INVOICE)
    as_a_bill(store, drop("Payment received", RECEIPT))
    client = TestClient(create_app(settings, store))
    found = client.get("/api/bills", headers=PAGE).json()
    assert found["count"] == 2  # both still listed and counted
    assert "older version" in found["older"] and "Settings → Sort my mail again" in found["older"]
    assert "Settings → Sort my mail again" in client.get("/bills").text
    sort(store, settings)
    found = client.get("/api/bills", headers=PAGE).json()
    assert found["older"] == "" and [row["id"] for group in found["groups"] for row in group["bills"]] == [bill.id]
    assert "older version" not in client.get("/bills").text


def test_an_old_bill_is_not_urgent_because_time_passed(store, settings, drop):
    """How urgent it was is judged by the day it was first read: sorting again isn't what makes last month's mail late."""
    email = drop("Invoice 7710", INVOICE)
    aged(store)
    before = store.get_email(email.id)
    result = sort_again.run(store, settings, now=NOW + timedelta(days=90))
    assert store.get_email(email.id) == before
    assert result["message"] == "1 email sorted again. Nothing changed."


def test_the_first_copy_of_an_invoice_is_not_called_a_repeat_of_the_second(store, settings, drop):
    first = drop("Invoice 7710", INVOICE, day=10)
    second = drop("Invoice 7710", INVOICE, day=16)
    assert "duplicate_invoice" not in first.flags and "duplicate_invoice" in second.flags
    aged(store)
    assert sort(store, settings)["tasks_new"] == 0
    assert "duplicate_invoice" not in store.get_email(first.id).flags
    assert "duplicate_invoice" in store.get_email(second.id).flags


def test_a_bill_is_no_repeat_of_one_an_older_version_misread(store, settings, drop):
    """The mail judged by another is looked at again once that one is read as it is now, in whichever order they came."""
    invoice = drop("Invoice 5521", "Please find invoice 5521 for $310.00, due January 14, 2027.", day=10)
    receipt = as_a_bill(store, drop("Payment received", RECEIPT, day=16))
    invoice.flags, invoice.importance = ["duplicate_invoice"], Importance.HIGH
    invoice.actions.append(task(invoice, "Review possible duplicate invoice 5521", Importance.HIGH, "duplicate_rule"))
    store.upsert_email(invoice)
    aged(store)
    sort(store, settings)
    assert store.get_email(receipt.id).category != DocumentType.AP_INVOICE
    again = store.get_email(invoice.id)
    assert "duplicate_invoice" not in again.flags and tasks(again) == ["Code and enter invoice 5521 ($310.00)"]


# --- What you did stays ---------------------------------------------------------------------------------------------


def test_done_stays_done_and_opens_with_its_new_task(store, settings, drop):
    """A new task the reading gives an email marked done is done with it: nothing comes back to Today."""
    email = drop("Quarterly numbers", "Hi Dana, could you send me the Q4 accrual schedule by Tuesday?", sender="Priya Rao <priya@harborpointgroup.com>")
    asked = tasks(email)
    assert asked
    email.category, email.folder, email.actions = DocumentType.OTHER, "informational", []
    with store.connect() as conn:
        conn.execute("DELETE FROM action_items")
    store.upsert_email(email)
    store.set_done(email.id, True)
    aged(store)
    result = sort(store, settings)
    assert store.is_done(email.id) and not tasks(store.get_email(email.id)) and result["tasks_new"] == 0
    store.set_done(email.id, False)
    assert tasks(store.get_email(email.id)) == asked


def test_later_stays_later(store, settings, drop):
    email = as_a_bill(store, drop("Payment received", RECEIPT))
    waiting = drop("Invoice 7710", INVOICE)
    for one in (email, waiting):
        store.set_later(one.id, "2026-12-28")
    aged(store)
    sort(store, settings)
    assert {store.later_day(email.id), store.later_day(waiting.id)} == {"2026-12-28"}
    # The wrong task doesn't come back with it; the right one does.
    assert not store.get_email(email.id).actions
    assert tasks(store.get_email(waiting.id), ActionStatus.SNOOZED) == ["Code and enter invoice 7710 ($425.00)"]
    store.wake_later("2026-12-28")
    assert tasks(store.get_email(waiting.id)) == ["Code and enter invoice 7710 ($425.00)"]


def test_a_ticked_task_stays_ticked(store, settings, drop):
    email = drop("Invoice 7710", INVOICE)
    store.set_action_status(email.actions[0].id, "done")
    aged(store)
    sort(store, settings)
    assert not tasks(store.get_email(email.id))
    assert tasks(store.get_email(email.id), ActionStatus.DONE) == ["Code and enter invoice 7710 ($425.00)"]


@pytest.mark.parametrize("chosen", [DocumentType.CONTRACT, DocumentType.NEWSLETTER, DocumentType.AP_INVOICE, DocumentType.REPLY_NEEDED])
def test_a_category_you_chose_stays(store, settings, drop, chosen):
    email = drop("Payment received", RECEIPT)
    learn.record_correction(store, settings, email_id=email.id, corrected_category=chosen.value, reason="It is one")
    before = store.get_email(email.id)
    aged(store)
    sort(store, settings)
    again = store.get_email(email.id)
    assert (again.category, again.folder, again.importance, again.model_status) == (chosen, before.folder, before.importance, before.model_status)
    assert again.importance_reasons == before.importance_reasons and again.importance_reasons[0].startswith("You corrected this")
    assert {item.id for item in again.actions} == {item.id for item in before.actions}


def test_a_category_you_chose_for_one_email_does_not_move_the_senders_older_mail(store, settings, drop):
    """A correction is for the email and the mail that comes after it: a purchase order you saw and left is no contract
    because you filed the sender's next email as one."""
    older = drop("Invoice 7710", INVOICE, day=10)
    newer = drop("Terms", "The signed terms are attached.", day=11)
    learn.record_correction(store, settings, email_id=newer.id, corrected_category="contract", reason="It is one")
    follows = drop("Terms again", "The new terms.", day=12)
    assert follows.category == DocumentType.CONTRACT
    with store.connect() as conn:  # read before you corrected the other, as it was
        conn.execute("UPDATE emails SET created_at = '2026-12-10T10:00:00+00:00' WHERE id = ?", (older.id,))
        conn.execute("UPDATE emails SET created_at = '2099-01-01T10:00:00+00:00' WHERE id = ?", (follows.id,))
    aged(store)
    sort(store, settings)
    assert [store.get_email(one.id).category for one in (older, newer, follows)] == [DocumentType.AP_INVOICE, DocumentType.CONTRACT, DocumentType.CONTRACT]


def test_a_category_you_chose_stays_after_the_correction_itself_is_gone(store, settings, drop):
    email = drop("Payment received", RECEIPT)
    learn.record_correction(store, settings, email_id=email.id, corrected_category="contract", reason="It is one")
    with store.connect() as conn:
        conn.execute("DELETE FROM corrections")
    aged(store)
    sort(store, settings)
    assert store.get_email(email.id).category == DocumentType.CONTRACT


def test_your_fraud_verdicts_stay(store, settings, drop):
    safe = drop("New bank details", SCAM)
    assert fraud.attachments_locked(safe)
    fraud.record_fraud_verdict(store, settings, safe.id, verdict="safe")
    bad = drop("Invoice 8801", "Please find invoice 8801 for $90.00.", sender="Other Co <ar@other-co.example>")
    fraud.record_fraud_verdict(store, settings, bad.id, verdict="fraud")
    aged(store)
    result = sort(store, settings)
    assert "fraud_cleared" in store.get_email(safe.id).flags and not fraud.attachments_locked(store.get_email(safe.id))
    assert "fraud_confirmed" in store.get_email(bad.id).flags and fraud.attachments_locked(store.get_email(bad.id))
    assert result["held"] == 0


def test_trusted_and_reported_senders_are_judged_by(store, settings, drop):
    email = drop("Invoice 8801", "Please find invoice 8801 for $90.00.", sender="Other Co <ar@other-co.example>")
    store.set_trust("domain", "other-co.example", "fraud", source="you", note="", at="2026-12-18T10:00:00+00:00")
    aged(store)
    assert sort(store, settings)["held"] == 1
    assert fraud.attachments_locked(store.get_email(email.id))


def test_cost_codes_you_confirmed_stay(store, settings, drop):
    email = drop("Invoice 7710", INVOICE)
    codes = [{"code": "6100", "description": "Supplies"}]
    store.save_cost_coding(email.id, status="confirmed", codes=codes)
    receipt = as_a_bill(store, drop("Payment received", RECEIPT))
    store.save_cost_coding(receipt.id, status="suggested", codes=codes)
    aged(store)
    sort(store, settings)
    assert (store.cost_coding(email.id)["status"], store.cost_coding(email.id)["codes"]) == ("confirmed", codes)
    assert store.cost_coding(receipt.id) is None  # a suggestion for what is no invoice goes


def test_a_value_you_showed_on_a_file_stays(store, settings, drop):
    email = drop("Invoice 7710", "Invoice attached.", files=[("inv7710.pdf", pdf("INVOICE", "Lone Star Office Supply", "Invoice number: 7710", "Total due $425.00", "Net amount after agreed discount 400.00"))])
    teach.teach_file(store, settings, email, 1, "total", "400.00", label="Net amount after agreed discount")
    before = store.get_email(email.id)
    assert before.extracted.primary_amount == 400.0
    aged(store)
    assert sort(store, settings)["amounts"] == 0
    again = store.get_email(email.id)
    assert again.extracted.primary_amount == 400.0 and tasks(again) == ["Code and enter invoice 7710 ($400.00)"]


@pytest.mark.parametrize("mark", ["done", "not_bill"])
def test_a_bill_you_marked_stays_marked(store, settings, drop, mark):
    lines = ("Lone Star Office Supply", "INVOICE", "Total due $425.00", "Due date: 01/14/2027")
    email = drop("Two invoices", "Two invoices attached.", files=[(f"inv{n}.pdf", pdf(f"Invoice number: {n}", *lines)) for n in (7710, 7711)])
    from controller_inbox import bills

    today = NOW.date()
    one = bills.of_email(store, settings, email, today)[0]
    services.mark_bill(store, settings, email.id, one.key, mark, today)
    marks, open_tasks = store.bill_marks([email.id]), tasks(store.get_email(email.id))
    assert len(open_tasks) == 1
    aged(store)
    sort(store, settings)
    assert store.bill_marks([email.id]) == marks and tasks(store.get_email(email.id)) == open_tasks


def test_what_the_model_wrote_stays_with_mail_filed_the_same_way(store, settings, drop):
    email = drop("Invoice 7710", INVOICE)
    email.model_status, email.folder, email.summary, email.importance = "bionic", "important", "Kim sends invoice 7710; pay it in January.", Importance.CRITICAL
    email.actions.append(task(email, "Ask Kim for the packing slip", Importance.MEDIUM, "bionic"))
    store.upsert_email(email)
    aged(store)
    sort(store, settings)
    again = store.get_email(email.id)
    assert (again.model_status, again.summary, again.importance) == ("bionic", "Kim sends invoice 7710; pay it in January.", Importance.CRITICAL)
    assert tasks(again) == ["Ask Kim for the packing slip", "Code and enter invoice 7710 ($425.00)"]


def test_the_models_words_for_a_task_the_scripts_found_too_stay_and_a_deadline_beside_them_is_read_again(store, settings, drop):
    """The scripts' dated tasks stay beside the model's: read again, they are as this version reads them."""
    from controller_inbox.reading import apply_bionic_reading

    email = drop("PBC list", "Hi Dana,\n\nPlease send the bank reconciliations by January 8, 2027.\n\nPlease sign the engagement letter by January 15, 2027.\n\nKim")
    due = {item.due_date: item.title for item in email.actions}
    assert set(due) == {"2027-01-08", "2027-01-15"}
    words = due["2027-01-08"].rstrip(".") + " today"
    apply_bionic_reading(store, email.id, {
        "category": email.category.value, "folder": "important", "importance": "high", "summary": "Kim needs two things.",
        "why": "Asks for files.", "actions": [{"title": words, "due": None}],
    })
    read = store.get_email(email.id)
    assert {item.due_date: item.title for item in read.actions} == {"2027-01-08": words, "2027-01-15": due["2027-01-15"]}
    # An older version had made a deadline of something this one doesn't.
    stale = task(read, "Please note our office is closed.", Importance.MEDIUM, "body")
    stale.due_date = "2027-01-20"
    ticked = task(read, "Please confirm you got this.", Importance.MEDIUM, "body")
    ticked.status = ActionStatus.DONE
    read.actions += [stale, ticked]
    store.upsert_email(read)
    aged(store)
    sort(store, settings)
    again = store.get_email(email.id)
    assert again.model_status == "bionic" and again.summary == "Kim needs two things."
    assert {item.due_date: item.title for item in again.actions if item.status == ActionStatus.OPEN} == {"2027-01-08": words, "2027-01-15": due["2027-01-15"]}
    assert tasks(again, ActionStatus.DONE) == [ticked.title]


def test_mail_the_model_read_as_something_else_waits_for_it_again(store, settings, drop):
    email = as_a_bill(store, drop("Payment received", RECEIPT), by_model=True)
    sort(store, settings)
    again = store.get_email(email.id)
    assert again.category != DocumentType.AP_INVOICE and again.model_status == "script_draft" and not tasks(again)


# --- Held as possible payment fraud ---------------------------------------------------------------------------------


def test_held_mail_stays_held_whatever_this_version_makes_of_it(store, settings, drop):
    email = drop("Lunch", "Are you free for lunch on Tuesday?", sender="Priya Rao <priya@harborpointgroup.com>")
    email.flags, email.category, email.summary = ["fraud_risk", "do_not_process"], DocumentType.PAYMENT_INSTRUCTION_CHANGE, "Held."
    store.upsert_email(email)
    aged(store)
    before = store.get_email(email.id)
    result = sort(store, settings)
    assert store.get_email(email.id) == before and fraud.attachments_locked(before)
    assert result["message"] == "1 email sorted again. Nothing changed." and result["left"] == 0


def test_mail_this_version_holds_is_held_now(store, settings, drop):
    fresh = drop("New bank details", SCAM)
    assert fraud.attachments_locked(fresh)
    old = store.get_email(fresh.id)
    old.flags, old.category, old.folder, old.importance = [], DocumentType.REPLY_NEEDED, "important", Importance.MEDIUM
    old.model_status, old.summary = "bionic", "The vendor asks you to use routing 021000021 from now on."
    old.actions = [task(old, "Update the vendor's bank account", Importance.HIGH, "bionic")]
    store.upsert_email(old)
    aged(store)
    result = sort(store, settings)
    again = store.get_email(fresh.id)
    assert fraud.attachments_locked(again)
    # What the model wrote goes, and it isn't given the email again.
    assert again.summary == fresh.summary and tasks(again) == tasks(fresh)
    assert not overnight.waiting_for_reading(store, 10)
    assert store.fraud_check(again.id)["level"] == "high"
    assert result["held"] == 1 and "1 is now held as possible payment fraud" in result["message"]


def test_mail_put_away_that_is_held_now_comes_back(store, settings, drop):
    email = drop("New bank details", SCAM)
    call = tasks(email)
    email.flags, email.category, email.actions = [], DocumentType.OTHER, []
    store.upsert_email(email)
    store.set_later(email.id, "2027-03-01")
    aged(store)
    sort(store, settings)
    assert store.later_day(email.id) == "" and tasks(store.get_email(email.id)) == call


# --- While you go on working ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("click", ["done", "task", "later", "category", "safe", "fraud"])
def test_a_click_made_while_it_runs_is_kept(store, settings, drop, monkeypatch, click):
    """You click while this very email is being read: between reading it and writing it."""
    email = drop("Invoice 7710", INVOICE) if click != "safe" else drop("New bank details", SCAM)
    email.summary = "As an older version wrote it"
    store.upsert_email(email)
    aged(store)
    clicked = []
    real = sort_again.read_again

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        if not clicked:
            clicked.append(True)
            {
                "done": lambda: store.set_done(email.id, True),
                "task": lambda: store.set_action_status(email.actions[0].id, "done"),
                "later": lambda: store.set_later(email.id, "2027-01-04"),
                "category": lambda: learn.record_correction(store, settings, email_id=email.id, corrected_category="contract", reason="It is one"),
                "safe": lambda: fraud.record_fraud_verdict(store, settings, email.id, verdict="safe"),
                "fraud": lambda: fraud.record_fraud_verdict(store, settings, email.id, verdict="fraud"),
            }[click]()
        return out

    monkeypatch.setattr(sort_again, "read_again", slow)
    result = sort(store, settings)
    again = store.get_email(email.id)
    assert result["left"] == 0 and clicked
    assert {
        "done": lambda: store.is_done(email.id) and not tasks(again),
        "task": lambda: not tasks(again) and len(tasks(again, ActionStatus.DONE)) == 1,
        "later": lambda: store.later_day(email.id) == "2027-01-04" and not tasks(again),
        "category": lambda: again.category == DocumentType.CONTRACT,
        "safe": lambda: "fraud_cleared" in again.flags and not fraud.attachments_locked(again),
        "fraud": lambda: "fraud_confirmed" in again.flags and fraud.attachments_locked(again),
    }[click]()


def test_an_email_removed_meanwhile_stays_away(store, settings, drop, monkeypatch):
    email = drop("Invoice 7710", INVOICE)
    store.upsert_email(email)
    aged(store)
    real = sort_again.read_again

    def removed(*args, **kwargs):
        out = real(*args, **kwargs)
        store.delete_emails([email.id])
        return out

    monkeypatch.setattr(sort_again, "read_again", removed)
    sort(store, settings)
    assert store.get_email(email.id) is None


def test_stopped_and_started_again_it_goes_on(store, settings, drop, monkeypatch):
    emails = [as_a_bill(store, drop(f"Payment received {n}", RECEIPT.replace("5521", f"55{n}1"), day=10 + n)) for n in range(1, 6)]
    done, copied = [], []
    real = backups.fresh
    monkeypatch.setattr(backups, "fresh", lambda *args: copied.append(True) or real(*args))
    first = sort(store, settings, on_progress=lambda stage, n, total, note: stage == "sorting" and done.append((n, total)), should_stop=lambda: len(done) == 2)
    assert first["stopped"] and first["left"] == 3
    assert first["message"] == "Stopped. 2 emails sorted again so far, 3 still to go: go on in Settings."
    assert [store.get_email(one.id).category == DocumentType.AP_INVOICE for one in emails] == [False, False, True, True, True]
    assert sort_again.describe(store) == {
        "left": 3, "sorted": 2, "message": "2 emails sorted again so far, 3 still to go.", "button": "Go on sorting",
    }
    seen = []
    second = sort(store, settings, on_progress=lambda stage, n, total, note: stage == "sorting" and seen.append((n, total)))
    assert seen[:3] == [(1, 3), (2, 3), (3, 3)]
    assert not second["stopped"] and second["message"] == "5 emails sorted again. 5 changed folder, 5 tasks went."  # of both runs
    assert len(copied) == 1  # the copy is of the mail before any of it was sorted
    assert store.get_state(sort_again.RUN_KEY) == ""


def test_closed_half_way_today_offers_to_go_on_and_the_counts_are_kept(store, settings, drop, monkeypatch):
    """The window closed with no warning (kill -9): nothing on Today said the sorting wasn't finished, and what the
    first part had changed was left out of the count."""
    for n in range(1, 6):
        as_a_bill(store, drop(f"Payment received {n}", RECEIPT.replace("5521", f"55{n}1"), day=10 + n))
    monkeypatch.setattr(sort_again, "SAVE_EVERY", 0, raising=False)
    seen, left_behind = [], []

    def ends_here():
        if len(seen) < 3:
            return False
        left_behind.append(store.get_state(sort_again.RUN_KEY))  # what is on disk if it ends now, after three
        return True

    sort(store, settings, on_progress=lambda stage, n, total, note: stage == "sorting" and seen.append(n), should_stop=ends_here)
    assert "You stopped" in sort_again.offer(store)["message"]
    store.set_state(sort_again.RUN_KEY, left_behind[0])
    offered = sort_again.offer(store)
    assert offered and offered["count"] == 2 and "cut off" in offered["message"]
    assert sort_again.describe(store)["button"] == "Go on sorting"
    sort_again.answered(store)  # "Not now"
    assert sort_again.offer(store) is None
    # The last note can be a few emails behind what was sorted: the count isn't.
    store.set_state(sort_again.RUN_KEY, json.dumps({**json.loads(left_behind[0]), "sorted": 1}))
    done = sort(store, settings)
    assert done["message"] == "5 emails sorted again. 5 changed folder, 5 tasks went."
    assert sort_again.offer(store) is None


def test_stopped_by_you_today_offers_to_go_on_until_answered(store, settings, drop):
    """The Stop button left the rest of the mail as it was, and Today said nothing about it: only Settings did."""
    for n in range(1, 6):
        as_a_bill(store, drop(f"Payment received {n}", RECEIPT.replace("5521", f"55{n}1"), day=10 + n))
    seen = []
    watch = lambda stage, n, total, note: stage == "sorting" and seen.append(n)
    sort(store, settings, on_progress=watch, should_stop=lambda: len(seen) == 2)
    offered = sort_again.offer(store)
    assert offered and offered["count"] == 3
    assert offered["message"] == "You stopped sorting your mail again. Go on with the 3 emails still to do?"
    seen.clear()
    sort(store, settings, on_progress=watch, should_stop=lambda: len(seen) == 1)  # stopped once more
    assert sort_again.offer(store)["count"] == 2
    sort_again.answered(store)  # "Not now"
    assert sort_again.offer(store) is None and sort_again.describe(store)["button"] == "Go on sorting"
    assert sort(store, settings)["message"] == "5 emails sorted again. 5 changed folder, 5 tasks went."
    assert sort_again.offer(store) is None


def test_an_email_looked_at_twice_is_counted_once(store, settings, drop):
    """The first email's bill is misread, so the second is looked at once more after it: two emails, never three."""
    receipt = as_a_bill(store, drop("Payment received", RECEIPT, day=16))
    invoice = drop("Invoice 5521", "Please find invoice 5521 for $310.00, due January 14, 2027.", day=10)
    third = drop("Invoice 7710", INVOICE, day=17)
    aged(store)
    seen = []
    first = sort(store, settings, on_progress=lambda stage, n, total, note: stage == "sorting" and seen.append(n), should_stop=lambda: len(seen) == 2)
    assert store.second_looks() == [invoice.id] and store.read_before() == [third.id]
    assert (first["sorted"], first["left"]) == (2, 1)
    store.set_read_version(third.id)
    assert sort_again.waiting(store) == 1  # the second look alone is still work
    assert sort(store, settings)["left"] == 0 and not store.second_looks()
    assert store.get_email(receipt.id).category != DocumentType.AP_INVOICE


def test_an_email_that_cannot_be_read_is_left_and_said(store, settings, drop, monkeypatch):
    good, bad = (as_a_bill(store, drop(f"Payment received {n}", RECEIPT, day=10 + n)) for n in (1, 2))
    real = sort_again.read_again
    monkeypatch.setattr(sort_again, "read_again", lambda store, settings, stored, *a, **k: real(store, settings, stored, *a, **k) if stored.id != bad.id else 1 / 0)
    result = sort(store, settings)
    assert store.get_email(good.id).category != DocumentType.AP_INVOICE and store.get_email(bad.id) == bad
    assert result["message"].endswith("1 email couldn't be read again and stays as it was.") and result["left"] == 0


def test_trouble_with_the_database_ends_the_run_and_loses_no_email(store, settings, drop, monkeypatch):
    email = as_a_bill(store, drop("Payment received", RECEIPT))

    def locked(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sort_again, "read_again", locked)
    with pytest.raises(sqlite3.OperationalError):
        sort(store, settings)
    monkeypatch.undo()
    assert store.get_email(email.id) == email and sort_again.waiting(store) == 1
    assert sort(store, settings)["moved"] == 1


# --- Before it starts -----------------------------------------------------------------------------------------------


def test_a_copy_of_the_database_is_made_first(store, settings, drop):
    email = as_a_bill(store, drop("Payment received", RECEIPT))
    sort(store, settings)
    newest = backups.copies(settings)[0]
    with sqlite3.connect(newest) as conn:
        assert conn.execute("SELECT category FROM emails WHERE id = ?", (email.id,)).fetchone()[0] == "ap_invoice"


def test_todays_earlier_copy_is_replaced_by_one_of_the_mail_as_it_is(store, settings, drop):
    drop("Invoice 7710", INVOICE)
    backups.fresh(store, settings)
    later = drop("Invoice 7711", INVOICE.replace("7710", "7711"))
    made = backups.fresh(store, settings)
    assert backups.copies(settings) == [made]
    with sqlite3.connect(made) as conn:
        assert conn.execute("SELECT COUNT(*) FROM emails WHERE id = ?", (later.id,)).fetchone()[0] == 1


def test_without_a_copy_it_does_not_start(store, settings, drop, monkeypatch):
    email = as_a_bill(store, drop("Payment received", RECEIPT))

    def full(*_args, **_kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(backups, "_copy", full)
    with pytest.raises(RuntimeError, match="Your mail wasn't sorted again: a copy of it is made first, and that didn't work"):
        sort(store, settings)
    assert store.get_email(email.id) == email and sort_again.waiting(store) == 1


def test_it_waits_for_no_other_run(store, settings, drop):
    as_a_bill(store, drop("Payment received", RECEIPT))
    with overnight.run_lock(settings) as locked:
        assert locked
        with pytest.raises(overnight.RunBusy):
            sort(store, settings)


# --- Asked once -----------------------------------------------------------------------------------------------------


def test_it_is_asked_once_after_an_update(store, settings, drop):
    drop("Invoice 7710", INVOICE)
    assert sort_again.offer(store) is None  # read by this version
    aged(store)
    assert sort_again.offer(store)["message"] == "CloseDesk reads mail better now. Sort the email you have again?"
    drop("Invoice 7711", INVOICE.replace("7710", "7711"))
    aged(store)
    assert sort_again.offer(store)["message"] == "CloseDesk reads mail better now. Sort the 2 emails you have again?"
    sort_again.answered(store)
    assert sort_again.offer(store) is None
    assert sort_again.describe(store)["left"] == 2  # Settings keeps the button


def test_it_is_asked_again_only_by_a_version_that_reads_differently(store, settings, drop, monkeypatch):
    drop("Invoice 7710", INVOICE)
    sort_again.answered(store)
    monkeypatch.setattr(sort_again, "READING_VERSION", READING_VERSION + 1)
    monkeypatch.setattr(store, "read_before_count", lambda: 1)
    assert sort_again.offer(store)


def test_mail_the_released_version_read_is_offered(store, settings, drop):
    """Version 3 is what was released before the warnings of this one: its mail is offered, also where Today asked then."""
    email = drop("Invoice 7710", INVOICE)
    store.set_read_version(email.id, 3)
    store.set_state(sort_again.ASKED_KEY, "3")
    assert sort_again.offer(store)["count"] == 1


def test_mail_version_4_read_is_offered_and_a_bill_it_took_for_a_receipt_comes_back(store, settings, drop):
    """Version 4 filed an email with one invoice paid and another open as a receipt, so the open one was on no list."""
    words = "Invoice 3301\nTotal: $108.00\nPAID\n\nInvoice 3309\nTotal due: $216.00\nDue date: 01/15/2027"
    receipt, held = drop("Your invoices", words), drop("Invoice 7710", INVOICE)
    receipt.category, receipt.importance, receipt.folder, receipt.actions = DocumentType.NOTIFICATION, Importance.LOW, "filed", []
    store.upsert_email(receipt)
    services.mark_paying(store, settings, held.id, "email", "hold", NOW.date(), reason="short")
    for email in (receipt, held):
        store.set_read_version(email.id, 4)
    store.set_state(sort_again.ASKED_KEY, "4")
    assert sort_again.offer(store)["count"] == 2 and "a bill be missing" in sort_again.older_said(store)
    sort(store, settings)
    found = {bill["invoice"]: bill for group in bills.board(store, settings, NOW.date())["groups"] for bill in group["bills"]}
    assert {number: bill["amount"] for number, bill in found.items()} == {"3309": 216, "7710": 425}
    assert found["7710"]["hold"] and not found["3309"]["hold"]
    assert sort_again.offer(store) is None and sort_again.older_said(store) == ""


def test_figures_an_older_version_misread_are_mended_without_asking(store, settings, drop):
    """What a stored bill comes to is read again by itself after an update (teach.bills_read_again): nobody is asked."""
    email = drop("Invoice K-9", "Invoice number: K-9\nTotal due: JOD 10.125\nDue date: 01/15/2027")
    email.extracted.payable, email.extracted.amounts = 10125.0, [10125.0]
    store.upsert_email(email)
    store.set_state("figures_read", "14:all")
    while teach.bills_read_again(store, settings):
        pass
    assert store.get_email(email.id).extracted.primary_amount == 10.125


def test_an_empty_mailbox_and_the_sample_are_not_asked_about(store, settings, loaded):
    assert sort_again.offer(store) is None and sort_again.describe(store)["left"] == 0
    aged(loaded)
    assert loaded.only_sample() and sort_again.offer(loaded) is None and sort_again.describe(loaded)["left"] == 0


def test_a_mailbox_from_before_versions_were_kept_is_asked_about(store, settings, drop):
    """The column is added to a mailbox the released version made: all of its mail was read by an older one."""
    from controller_inbox.store import Store

    drop("Invoice 7710", INVOICE)
    with store.connect() as conn:
        unwatched(conn)
        conn.execute("DROP INDEX idx_emails_read_version")
        conn.execute("ALTER TABLE emails DROP COLUMN read_version")
    opened = Store(settings.db_path)
    assert sort_again.offer(opened)["count"] == 1


def test_a_run_is_remembered_per_version(store, settings, drop):
    drop("Invoice 7710", INVOICE)
    aged(store)
    store.set_state(sort_again.RUN_KEY, json.dumps({"version": READING_VERSION - 1, "copied": "2026-12-18", "sorted": 40}))
    assert sort_again.describe(store)["sorted"] == 0
    assert sort(store, settings)["sorted"] == 1


# --- On the pages ---------------------------------------------------------------------------------------------------

PAGE = {"X-CloseDesk": "1"}
ORIGIN = {"origin": "http://testserver"}


@pytest.fixture
def app(store, settings, drop):
    """The app on a mailbox an older version made: a receipt filed as a bill."""
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    email = as_a_bill(store, drop("Payment received", RECEIPT))
    client = TestClient(create_app(settings, store))
    client.email = email
    return client


def finished(client, kind="sort"):
    """The run's end, waited for."""
    import time

    for _ in range(400):
        job = client.get("/process/status").json()
        if job["state"] in ("done", "error"):
            assert job["about"] == {"kind": kind}
            return job
        time.sleep(0.05)
    raise AssertionError("still running")


def test_today_asks_and_sorts_in_the_workspace(app, store):
    state = app.get("/api/state", headers=PAGE).json()
    assert state["sort_again"]["message"] == "CloseDesk reads mail better now. Sort the email you have again?"
    reply = app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE).json()
    assert reply["started"] and reply["message"].startswith("Sorting your mail again")
    job = finished(app)
    assert job["result"]["message"] == "1 email sorted again. 1 changed folder, 1 task went."
    after = app.get("/api/state", headers=PAGE).json()
    assert after["sort_again"] is None and after["version"] != state["version"]
    assert store.get_email(app.email.id).category != DocumentType.AP_INVOICE


def test_not_now_is_not_asked_again_and_settings_keeps_the_button(app, store):
    version = app.get("/api/state", headers=PAGE).json()["version"]
    reply = app.post("/api/sort-again", json={"answer": "no"}, headers=PAGE).json()
    assert not reply["started"] and "Settings" in reply["message"]
    state = app.get("/api/state", headers=PAGE).json()
    assert state["sort_again"] is None and state["version"] != version  # the page draws Today again without it
    offered = app.get("/api/settings", headers=PAGE).json()["sort_again"]
    assert (offered["left"], offered["button"]) == (1, "Sort my mail again")
    assert store.get_email(app.email.id) == app.email
    assert 'id="sort-offer"' not in app.get("/").text and "Sort my mail again</button>" in app.get("/settings").text


def test_today_asks_and_sorts_in_the_classic_view(app, store):
    page = app.get("/").text
    box = page.split('id="sort-offer"')[1].split("</div>")[0]
    assert "CloseDesk reads mail better now." in box and "Sort again</button>" in box and "Not now</button>" in box
    reply = app.post("/sort-again", data={"answer": "yes"}, headers=ORIGIN, follow_redirects=False)
    assert reply.status_code == 303 and reply.headers["location"] == "/?notice=sorting"
    finished(app)
    page = app.get("/").text
    assert 'id="sort-offer"' not in page and "1 email sorted again. 1 changed folder, 1 task went." in page
    assert "Your mail was all read by this version." in app.get("/settings").text


def test_not_now_in_the_classic_view(app):
    reply = app.post("/sort-again", data={"answer": "no", "next": "/"}, headers=ORIGIN, follow_redirects=False)
    assert reply.headers["location"] == "/?notice=sort-later"
    assert 'id="sort-offer"' not in app.get("/").text


def test_an_answer_that_is_neither_is_refused(app, store):
    assert app.post("/api/sort-again", json={}, headers=PAGE).status_code == 400
    assert app.get("/api/state", headers=PAGE).json()["sort_again"]


def test_the_end_links_to_fraud_check_when_some_are_held(app, store, drop):
    email = drop("New bank details", SCAM)
    email.flags, email.category, email.actions = [], DocumentType.OTHER, []
    store.upsert_email(email)
    aged(store)
    app.post("/sort-again", data={"answer": "yes"}, headers=ORIGIN)
    assert finished(app)["result"]["held"] == 1
    box = app.get("/").text.split('class="job done"')[1].split("</section>")[0]
    assert "1 is now held as possible payment fraud" in box and 'href="/fraud"' in box


def test_stop_and_go_on_from_settings(app, store, drop, monkeypatch):
    """The bar offers Stop while mail is sorted; Settings goes on from there."""
    import threading

    as_a_bill(store, drop("Payment received again", RECEIPT.replace("5521", "5599"), day=18))
    reading, go = threading.Event(), threading.Event()
    real = sort_again.read_again

    def slow(*args, **kwargs):
        reading.set()
        assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(sort_again, "read_again", slow)
    app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE)
    assert reading.wait(20)
    job = app.get("/api/state", headers=PAGE).json()["job"]
    assert job["can_stop"] and job["stage_label"] == "Sorting your mail again" and (job["done"], job["total"]) == (1, 2)
    assert app.get("/").text.split('class="job-stop"')[1].split(">")[0].strip() == ""  # shown, not hidden
    # Asked for twice: one run.
    assert not app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE).json()["started"]
    said = app.post("/api/process/stop", headers=PAGE).json()
    assert said["stopping"] and "goes on" in said["message"] and not app.get("/process/status").json()["can_stop"]
    go.set()
    result = finished(app)["result"]
    assert result["stopped"] and result["left"] == 1
    today = app.get("/api/state", headers=PAGE).json()["sort_again"]
    assert today["count"] == 1 and "You stopped" in today["message"]
    assert "You stopped" in app.get("/").text.split('id="sort-offer"')[1]
    offered = app.get("/api/settings", headers=PAGE).json()["sort_again"]
    assert offered["button"] == "Go on sorting" and "1 email sorted again so far, 1 still to go." in offered["message"]
    app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE)
    assert finished(app)["result"]["message"].startswith("2 emails sorted again.")


def test_a_run_that_could_not_copy_is_said_and_asked_again(app, store, monkeypatch):
    monkeypatch.setattr(backups, "_copy", lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE)
    job = finished(app)
    assert job["state"] == "error" and job["error"].startswith("Your mail wasn't sorted again")
    assert "Sorting stopped." in app.get("/").text
    assert app.get("/api/state", headers=PAGE).json()["sort_again"]  # nothing was done, so it asks again
    assert store.get_email(app.email.id) == app.email


def test_nothing_to_sort_starts_nothing(app, store):
    app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE)
    finished(app)
    reply = app.post("/api/sort-again", json={"answer": "yes"}, headers=PAGE).json()
    assert not reply["started"] and reply["message"] == "Your mail was all read by this version."


def test_the_sample_is_not_asked_about_on_the_pages(client, loaded):
    aged(loaded)
    assert client.get("/api/state", headers=PAGE).json()["sort_again"] is None
    assert 'id="sort-offer"' not in client.get("/").text and "Sort my mail again" not in client.get("/settings").text


@pytest.mark.parametrize("size", [{"width": 1280, "height": 900}, {"width": 390, "height": 844}], ids=["wide", "phone"])
def test_today_asks_in_a_browser_and_says_what_changed(store, settings, drop, page, size):
    from controller_inbox.web import create_app
    from liveserver import serving

    as_a_bill(store, drop("Payment received", RECEIPT))
    held = drop("New bank details", SCAM)
    held.flags, held.category, held.actions = [], DocumentType.OTHER, []
    store.upsert_email(held)
    aged(store)
    page.set_viewport_size(size)
    with serving(create_app(settings, store)) as site:
        page.goto(f"{site}/app")
        page.wait_for_selector(".sort-offer:visible")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator(".sort-offer:visible button", has_text="Sort again").click()
        page.wait_for_selector(".toast:has-text('2 emails sorted again.')")
        assert not page.locator(".sort-offer:visible").count()
        page.locator(".toast-action", has_text="Fraud check").click()
        page.wait_for_function("() => location.pathname === '/app/fraud'")
        page.goto(f"{site}/app/settings#set-outlook")
        assert "Your mail was all read by this version." in page.locator("#set-sort-again").inner_text()


@pytest.mark.browser
def test_stopped_in_a_browser_today_offers_to_go_on_without_a_reload(store, settings, drop, page, monkeypatch):
    import threading

    from playwright.sync_api import expect

    from controller_inbox.web import create_app
    from liveserver import serving

    for n in range(1, 3):
        as_a_bill(store, drop(f"Payment received {n}", RECEIPT.replace("5521", f"55{n}1"), day=10 + n))
    reading, go = threading.Event(), threading.Event()
    real = sort_again.read_again

    def slow(*args, **kwargs):
        reading.set()
        assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(sort_again, "read_again", slow)
    app = create_app(settings, store)
    with serving(app) as site:
        page.goto(f"{site}/app")
        offer = page.locator(".sort-offer:visible")
        offer.get_by_role("button", name="Sort again").click()
        assert reading.wait(20)
        expect(offer).to_have_count(0)
        assert page.request.post(f"{site}/api/process/stop", headers={**PAGE, "Origin": site}).ok
        go.set()
        expect(offer).to_contain_text("You stopped sorting your mail again. Go on with the 1 email still to do?", timeout=20000)
        offer.get_by_role("button", name="Sort again").click()
        expect(offer).to_have_count(0)
        expect(page.locator("body")).to_contain_text("2 emails sorted again.", timeout=20000)


def test_a_due_day_that_moved_is_said(store, settings, drop):
    email = drop("Contract", "Hi Dana,\n\nPlease send the W-9 for the new cleaner by December 23.\n\nThanks, Kim")
    (ask,) = email.actions
    assert ask.due_date == "2026-12-23"
    ask.due_date = "2026-12-22"  # the day the older version, or the zone it ran in, gave it
    store.upsert_email(email)
    aged(store)
    result = sort(store, settings)
    assert store.get_email(email.id).actions[0].due_date == "2026-12-23"
    assert result["days"] == 1 and result["message"] == "1 email sorted again. 1 due day changed."


def test_two_due_days_that_moved_are_counted():
    assert sort_again.said({"sorted": 2, "days": 2}) == "2 emails sorted again. 2 due days changed."
