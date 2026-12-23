"""A vendor's statement checked against the mail (statements.py): what is said of each invoice on it, the task's title, the
request for what isn't here, and "We have it"."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from urllib.parse import unquote

import pytest

from controller_inbox import bills, cli, fraud, services, statements, teach
from controller_inbox.demo import make_pdf
from controller_inbox.models import DocumentType, RawAttachment, RawMessage
from controller_inbox.pipeline import process_message
from controller_inbox.services import Invalid
from controller_inbox.store import Store

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 21)
PDF = "application/pdf"
VENDOR = "sue@ridgeconcrete.example"
LINES = (("RC-2201", "11/03/2026", "18,400.00"), ("RC-2207", "11/18/2026", "22,950.00"), ("RC-2212", "11/26/2026", "4,310.00"), ("RC-2219", "12/09/2026", "6,120.00"))


@pytest.fixture(autouse=True)
def _today(monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *args, **kwargs: TODAY)
    monkeypatch.setattr(statements, "board_day", lambda *args, **kwargs: TODAY)


def _pdf(name: str, lines: list) -> RawAttachment:
    data = make_pdf([lines])
    return RawAttachment(id=name, filename=name, content_type=PDF, size_bytes=len(data), content=data)


def _invoice(number: str, amount: str, name: str = "", day: str = "11/05/2026") -> RawAttachment:
    return _pdf(name or f"Invoice {number}.pdf", ["Ridge Concrete LLC", "INVOICE", f"Invoice Number: {number}", f"Invoice Date: {day}", f"Total Due: ${amount}"])


def _statement(lines=LINES, *, total: str = "", name: str = "Statement.pdf", extra=()) -> RawAttachment:
    total = total or f"{sum(float(amount.replace(',', '')) for *_rest, amount in lines):,.2f}"
    return _pdf(name, ["Ridge Concrete LLC", "STATEMENT OF ACCOUNT", ["Invoice", "Date", "Balance"], *[list(line) for line in lines], *[list(line) for line in extra], ["Total Due", "", f"${total}"]])


def _mail(store, settings, name: str, *files: RawAttachment, subject: str = "", body: str = "See attached.", sender: str = VENDOR, who: str = "Sue Ridge", days: float = 5, to: str = "me@ours.example"):
    return process_message(
        RawMessage(
            id=name, subject=subject or name, sender_name=who, sender_email=sender, received_at=NOW - timedelta(days=days), body_text=body, body_preview="",
            has_attachments=bool(files), attachments=list(files), internet_message_id=f"<{name}@x>", threading={"to": [to]},
        ), store, settings, now=NOW,
    )


def _sent(store, settings, *files, days: float = 1, name: str = "stmt", **more):
    email = _mail(store, settings, name, *(files or (_statement(),)), subject=more.pop("subject", "December statement"), body="Our statement of account is attached.", days=days, **more)
    assert any(att.document_type == DocumentType.VENDOR_STATEMENT for att in email.attachments)
    return email


def _earlier(store, settings):
    """Mail going back to before the statement's first line, so an invoice that isn't here isn't from before it."""
    for days in (48, 24):
        _mail(store, settings, f"hello{days}", subject="Hello", body="Nothing of note.", days=days)


def _check(store, settings, email_id: str = "stmt"):
    return statements.check(store, settings, store.get_email(email_id), TODAY)


def _said(found) -> dict[str, str]:
    return {row["number"]: row["text"] for row in found["rows"]}


def _states(found) -> dict[str, str]:
    return {row["number"]: row["state"] for row in found["rows"]}


def _task(store, settings, email_id: str = "stmt"):
    statements.refresh(store, settings)
    return next(task for task in store.get_email(email_id).actions if task.source == "vendor_statement")


# What is said of each invoice ------------------------------------------------------------------------------------


def test_each_invoice_of_a_statement_is_looked_up_in_the_mail(store: Store, settings):
    first = _mail(store, settings, "first", _invoice("RC-2201", "18,400.00"), days=48)
    _mail(store, settings, "second", _invoice("RC-2207", "22,750.00"), days=30)
    _mail(store, settings, "chase", subject="Past due", body="Hi, when will you pay our invoice RC-2212? Thanks, Sue", days=3)
    _sent(store, settings, _statement(extra=[("Payment CK 10441", "12/11/2026", "-18,400.00")], total="33,380.00"))
    found = _check(store, settings)
    assert _said(found) == {
        "RC-2212": "Named in an email from Dec 18, but the invoice isn't here",
        "RC-2219": "Not in your mail since Nov 3",
        "RC-2207": "Here, but for $22,750.00: $200.00 less",
        "RC-2201": "Here, same amount",
    }
    assert [row["number"] for row in found["rows"]] == ["RC-2219", "RC-2212", "RC-2207", "RC-2201"]  # what needs something first
    assert found["head"] == "4 invoices and 1 payment on this statement, $33,380.00 in all."
    assert found["also"] == ["payment CK 10441 -$18,400.00 (Dec 11)"] or found["also"] == ["payment -$18,400.00 (Dec 11)"]
    assert (found["badge"], found["tone"], found["ask_label"]) == ("2 not in your mail", "warn", "Ask for the 2 missing invoices")
    same = found["rows"][-1]
    assert (same["email_id"], same["file_n"], same["can_have"]) == (first.id, 1, False)
    assert _task(store, settings).title == "Statement from Sue Ridge: 2 invoices not in your mail ($10,430.00), 1 for a different amount"


def test_an_invoice_marked_done_says_so_with_its_day(store: Store, settings):
    _mail(store, settings, "first", _invoice("RC-2201", "18,400.00"))
    _mail(store, settings, "second", _invoice("RC-2207", "22,750.00"))
    services.mark_done(store, "first", True), services.mark_done(store, "second", True)
    with store.connect() as conn:
        conn.execute("UPDATE emails SET done_at = '2026-12-04T15:00:00+00:00' WHERE done_at != ''")
    _sent(store, settings, _statement(LINES[:2]))
    assert _said(_check(store, settings)) == {
        "RC-2207": "You marked it done Dec 4, for $22,750.00: $200.00 less",
        "RC-2201": "You marked it done Dec 4",
    }


def test_an_invoice_whose_number_was_never_read_is_found_in_its_file(store: Store, settings):
    odd = _pdf("scan.pdf", ["Ridge Concrete LLC", "INVOICE", "RC-2207 / 11-18", "Bill to: Ours", "Total Due: $22,750.00"])
    email = _mail(store, settings, "odd", odd, subject="Invoice attached")
    email.attachments[0].extracted_fields.invoice_numbers = []
    email.attachments[0].document_type = DocumentType.AP_INVOICE
    store.upsert_email(email)
    _sent(store, settings, _statement(LINES[1:2]))
    assert _said(_check(store, settings))["RC-2207"] == "Here, but for $22,750.00: $200.00 less"


def test_another_invoice_that_lists_it_as_past_due_is_not_the_invoice(store: Store, settings):
    other = _pdf("Invoice RC-2300.pdf", ["Ridge Concrete LLC", "INVOICE", "Invoice Number: RC-2300", "Total Due: $900.00", "Past due: RC-2207 of 11/18/2026 $22,950.00"])
    _mail(store, settings, "other", other)
    _sent(store, settings, _statement(LINES[1:2]))
    row = _check(store, settings)["rows"][0]
    assert row["state"] == "look" and "another invoice" in row["text"]


def test_what_is_held_back_is_no_difference(store: Store, settings):
    _mail(store, settings, "big", _invoice("KD-2291", "64,000.00"))
    pdf = _pdf("Statement.pdf", ["Keystone Drywall", "STATEMENT OF ACCOUNT", ["Invoice", "Billed", "Balance"], ["KD-2291", "64,000.00", "57,600.00"], ["KD-2304", "1,000.00", "900.00"], ["Total Due", "", "$58,500.00"]])
    _sent(store, settings, pdf)
    found = _check(store, settings)
    row = next(row for row in found["rows"] if row["number"] == "KD-2291")
    assert row["state"] == "same" and row["text"] == "Here for $64,000.00; $57,600.00 of it is still open on the statement"


def test_orders_and_credits_with_its_number_are_not_the_invoice(store: Store, settings):
    _earlier(store, settings)
    _mail(store, settings, "credit", _pdf("Credit memo.pdf", ["Ridge Concrete LLC", "CREDIT MEMO", "Credit Memo Number: CM-9", "Applies to RC-2212", "Credit total: $4,310.00"]), subject="Credit memo CM-9")
    _sent(store, settings, _statement(LINES[2:3], name="Statement.pdf"))
    assert _states(_check(store, settings))["RC-2212"] == "missing"


def test_a_number_inside_a_longer_one_is_another(store: Store, settings):
    _earlier(store, settings)
    _mail(store, settings, "talk", body="About order 12-10482-7, ticket 104821 and the $10482.50 deposit. Your statement will follow.")
    _sent(store, settings, _statement((("10482", "12/01/2026", "500.00"),)))
    assert _states(_check(store, settings)) == {"10482": "missing"}


def test_an_invoice_from_before_the_mail_begins_is_not_missing(store: Store, settings):
    _mail(store, settings, "old", subject="Hello", body="An email dropped in from a year ago.", days=380)
    _mail(store, settings, "first", _invoice("RC-2219", "6,120.00", day="12/09/2026"), days=20)
    _sent(store, settings, _statement((("RC-2100", "10/12/2026", "100.00"), LINES[3])))
    found = _check(store, settings)
    assert found["since"] == "Dec 1"  # one old email doesn't make it look as if the year were here
    assert _said(found)["RC-2100"] == "Dated Oct 12, before the mail here begins (Dec 1)"
    assert found["missing"] == 0 and found["badge"] == "1 of 2 agree" and not found["ask_label"]
    assert _task(store, settings).title.endswith(": 1 invoice agrees, 1 is from before the mail here begins")


def test_an_invoice_a_colleague_forwards_counts_for_the_same_amount(store: Store, settings):
    _earlier(store, settings)
    _mail(store, settings, "pm", _invoice("10482", "500.00"), sender="dana@ours.example", who="Dana", subject="Fwd: invoice")
    _mail(store, settings, "pm2", _invoice("10483", "999.00"), sender="dana@ours.example", who="Dana", subject="Fwd: another invoice")
    _mail(store, settings, "pm3", _invoice("RC-2219", "5,000.00"), sender="dana@ours.example", who="Dana", subject="Fwd: one more invoice")
    _sent(store, settings, _statement((("10482", "12/01/2026", "500.00"), ("10483", "12/02/2026", "700.00"), LINES[3])))
    found = _check(store, settings)
    # 10483 is a number any vendor may use; RC-2219 is hardly anyone else's, and is said to be looked at.
    assert _states(found) == {"10482": "same", "10483": "missing", "RC-2219": "look"}
    assert "for $5,000.00 came from Dana" in _said(found)["RC-2219"]


def test_amounts_in_two_currencies_are_not_compared(store: Store, settings):
    euros = _pdf("Invoice RC-2219.pdf", ["Ridge Concrete", "INVOICE", "Invoice Number: RC-2219", "Total Due: EUR 6,120.00"])
    _mail(store, settings, "euros", euros)
    _sent(store, settings, _statement(LINES[3:]))
    row = _check(store, settings)["rows"][0]
    assert row["state"] == "look" and "another currency" in row["text"]


def test_a_file_of_the_vendor_that_could_not_be_read_is_said(store: Store, settings):
    _earlier(store, settings)
    broken = RawAttachment(id="b", filename="scan0012.pdf", content_type=PDF, size_bytes=9, content=b"%PDF-1.4 cut short")
    _mail(store, settings, "broken", broken, subject="Invoice")
    _sent(store, settings)
    assert _check(store, settings)["unread"] == 1


# When nothing is compared ----------------------------------------------------------------------------------------


def test_a_statement_that_does_not_add_up_is_not_compared(store: Store, settings):
    _sent(store, settings, _statement(total="99,000.00"))
    found = _check(store, settings)
    assert found["rows"] == [] and found["badge"] == "Not compared"
    assert found["why"] == "Couldn't read this statement's lines, so nothing was compared." and found["file_n"] == 1
    assert _task(store, settings).title.startswith("Check")


def test_one_of_two_statements_unread_means_nothing_is_compared(store: Store, settings):
    _sent(store, settings, _statement(LINES[:2]), _statement(LINES[2:], total="1.00", name="Statement 2.pdf"))
    assert _check(store, settings)["why"]


def test_the_same_statement_in_two_files_counts_each_invoice_once(store: Store, settings):
    _sent(store, settings, _statement(), _statement(name="Statement copy.pdf", lines=LINES[:3]))
    assert _check(store, settings)["head"] == "4 invoices on this statement, $51,780.00 in all."


def test_an_email_that_is_no_statement_has_no_check(store: Store, settings):
    _mail(store, settings, "first", _invoice("RC-2201", "18,400.00"))
    assert _check(store, settings, "first") is None


# Held mail -------------------------------------------------------------------------------------------------------


def _hold(store: Store, email_id: str) -> None:
    email = store.get_email(email_id)
    email.flags = [*email.flags, "fraud_risk"]
    store.upsert_email(email)


def test_a_held_statement_is_not_checked(store: Store, settings):
    email = _sent(store, settings)
    before = next(task.title for task in email.actions if task.source == "vendor_statement")
    _hold(store, "stmt")
    assert _check(store, settings) is None
    assert _task(store, settings).title == before
    assert statements.ask(store, settings, store.get_email("stmt"), TODAY)["mode"] == "safety"
    with pytest.raises(Invalid):
        statements.have(store, settings, store.get_email("stmt"), "RC-2201", True, TODAY)


def test_an_invoice_only_in_held_mail_is_said_to_be_there_and_never_asked_for(store: Store, settings):
    _earlier(store, settings)
    _mail(store, settings, "bad", _invoice("RC-2219", "6,120.00"))
    _hold(store, "bad")
    _sent(store, settings, _statement(LINES[2:]))
    found = _check(store, settings)
    row = next(row for row in found["rows"] if row["number"] == "RC-2219")
    assert (row["state"], row["email_id"], row["file_n"], row["can_have"]) == ("held", "bad", 0, False)
    assert row["text"] == "Only in an email held as possible fraud: check it by phone"
    assert found["missing"] == 1 and found["to_look_at"] == 1 and found["agree"] == 0
    text = statements.ask(store, settings, store.get_email("stmt"), TODAY)["text"]
    assert "RC-2212" in text and "RC-2219" not in text


def test_a_held_file_passed_on_with_the_statement_is_not_read(store: Store, settings, monkeypatch):
    email = _sent(store, settings)
    monkeypatch.setattr(fraud, "held_files", lambda *args, **kwargs: {att.id for att in email.attachments})
    monkeypatch.setattr(fraud, "_carried", lambda *args, **kwargs: fraud.Carried(files={att.id for att in email.attachments}))
    found = _check(store, settings)
    assert found is None or not found["rows"]


# We have it ------------------------------------------------------------------------------------------------------


def test_we_have_it_is_remembered_on_the_next_statement_and_undone(store: Store, settings):
    _earlier(store, settings)
    _sent(store, settings, _statement(LINES[3:]))
    email = store.get_email("stmt")
    statements.have(store, settings, email, "RC-2219", True, TODAY)
    found = _check(store, settings)
    assert _said(found) == {"RC-2219": "You said you have it (Dec 21)"} and found["badge"] == "All agree"
    assert _task(store, settings).title == "Statement from Sue Ridge: its 1 invoice agrees"

    _sent(store, settings, _statement(LINES[2:]), days=0, name="next", sender="billing@ar.ridgeconcrete.example")
    assert _states(_check(store, settings, "next")) == {"RC-2212": "missing", "RC-2219": "missing"}  # a subdomain is its own sender
    _sent(store, settings, _statement(LINES[2:]), days=0, name="next2", sender="billing@ridgeconcrete.example")
    assert _states(_check(store, settings, "next2")) == {"RC-2212": "missing", "RC-2219": "have"}

    statements.have(store, settings, email, "RC-2219", False, TODAY)
    assert _states(_check(store, settings)) == {"RC-2219": "missing"}
    with pytest.raises(Invalid):
        statements.have(store, settings, email, "RC-9999", True, TODAY)


@pytest.mark.parametrize("one, other", [("a@one.example", "b@two.example"), ("anna@gmail.com", "bert@gmail.com")])
def test_we_have_it_is_one_vendors_and_stays_when_the_mail_is_cleared(store: Store, settings, one, other):
    _earlier(store, settings)
    _sent(store, settings, _statement(LINES[3:]), sender=one)
    statements.have(store, settings, store.get_email("stmt"), "RC-2219", True, TODAY)
    store.clear_mail()
    _earlier(store, settings)
    _sent(store, settings, _statement(LINES[3:]), sender=one)
    _sent(store, settings, _statement(LINES[3:]), sender=other, name="theirs")
    assert _states(_check(store, settings)) == {"RC-2219": "have"}
    assert _states(_check(store, settings, "theirs")) == {"RC-2219": "missing"}


def test_vendors_that_bill_through_one_service_are_told_apart_by_name(store: Store, settings):
    _earlier(store, settings)
    service = "quickbooks@notification.intuit.com"
    _mail(store, settings, "theirs", _invoice("1001", "80.00"), sender=service, who="Other Vendor")
    _sent(store, settings, _statement((("1001", "12/01/2026", "500.00"),)), sender=service, who="Ridge Concrete")
    assert _states(_check(store, settings)) == {"1001": "missing"}


def test_a_statement_a_colleague_passes_on_is_the_vendors(store: Store, settings):
    _mail(store, settings, "second", _invoice("RC-2219", "6,000.00"))
    _mail(store, settings, "ours", _invoice("RC-2212", "9.00"), sender="dana@ours.example", who="Dana", subject="Fwd: invoice")
    _mail(store, settings, "stmt", _statement(LINES[2:]), sender="dana@ours.example", who="Dana Cole", days=1, subject="Fwd: statement of account",
          body="FYI\n\nFrom: Sue Ridge <sue@ridgeconcrete.example>\nSent: Friday\nSubject: statement of account\n\nOur statement of account is attached.")
    found = _check(store, settings)
    assert _states(found)["RC-2219"] == "other"
    reply = statements.ask(store, settings, store.get_email("stmt"), TODAY)
    assert reply["mailto"].startswith("mailto:sue%40ridgeconcrete.example") and "It goes to sue@ridgeconcrete.example" in reply["note"]


# Bills it doesn't list ---------------------------------------------------------------------------------------------


def test_a_bill_to_pay_that_the_statement_leaves_out(store: Store, settings):
    _mail(store, settings, "left", _invoice("RC-2188", "1,960.00", day="12/01/2026"), days=6)
    _mail(store, settings, "paid", _invoice("RC-2190", "50.00", day="12/01/2026"), days=6)
    _mail(store, settings, "after", _invoice("RC-2230", "70.00", day="12/20/2026"), days=0.5)
    _mail(store, settings, "elsewhere", _invoice("ZZ-77", "10.00", day="12/01/2026"), sender="x@other.example", who="Other", days=6)
    services.mark_done(store, "paid", True)
    _sent(store, settings)
    assert [(bill["number"], bill["amount_label"]) for bill in _check(store, settings)["not_on_it"]] == [("RC-2188", "$1,960.00")]
    services.mark_paying(store, settings, "left", "", "hold", TODAY)
    assert [bill["number"] for bill in _check(store, settings)["not_on_it"]] == ["RC-2188"], "one on hold is owed all the same"


def test_a_bill_dated_after_the_statement_is_not_said_to_be_left_off(store: Store, settings):
    """A statement sent days after its own date can't list an invoice raised in between: it isn't to be marked done."""
    _mail(store, settings, "left", _invoice("RC-2188", "1,960.00", day="12/01/2026"), days=6)
    _mail(store, settings, "later", _invoice("RC-2231", "888.00", day="12/15/2026"), days=2)
    dated = _pdf("Statement.pdf", ["Ridge Concrete LLC", "STATEMENT OF ACCOUNT", "Statement Date: December 10, 2026", ["Invoice", "Date", "Balance"],
                                   *[list(line) for line in LINES[2:]], ["Total Due", "", f"${sum(float(line[2].replace(',', '')) for line in LINES[2:]):,.2f}"]])
    _sent(store, settings, dated)
    assert [bill["number"] for bill in _check(store, settings)["not_on_it"]] == ["RC-2188"]


def test_a_bill_the_statement_shows_as_paid_is_on_it(store: Store, settings):
    _mail(store, settings, "one", _invoice("RC-2188", "1,960.00", day="12/01/2026"), days=6)
    _sent(store, settings, _statement((("RC-2188", "12/01/2026", "1,960.00"), LINES[3]), total="6,120.00", extra=[("RC-2188 Payment", "12/11/2026", "-1,960.00")]))
    found = _check(store, settings)
    assert [row["number"] for row in found["rows"]] == ["RC-2219"] and found["not_on_it"] == []


# The task --------------------------------------------------------------------------------------------------------


def test_the_title_follows_the_mail_and_the_task_stays_the_same(store: Store, settings):
    _earlier(store, settings)
    _sent(store, settings, _statement(LINES[2:]))
    task = _task(store, settings)
    assert task.title == "Statement from Sue Ridge: 2 invoices not in your mail ($10,430.00)"
    assert task.detail == "Checked against the mail here since Nov 3. Open the email to see each invoice."
    _mail(store, settings, "late", _invoice("RC-2212", "4,310.00"), days=0)
    now = _task(store, settings)
    assert now.id == task.id and now.title == "Statement from Sue Ridge: 1 invoice not in your mail ($6,120.00)"
    _mail(store, settings, "late2", _invoice("RC-2219", "6,120.00"), days=0)
    assert _task(store, settings).title == "Statement from Sue Ridge: all 2 invoices agree"
    digest = cli.make_digest(store, settings, as_of=TODAY, now=NOW)
    assert "all 2 invoices agree" in digest["markdown"] and "all 2 invoices agree" in cli.export_actions_csv(store)

    # Read again, it is the same task; done, it stays done and as it was.
    _sent(store, settings, _statement(LINES[2:]))
    assert _task(store, settings).id == task.id
    store.set_action_status(task.id, "done")
    store.delete_emails(["late2"])
    assert _task(store, settings).status.value == "done" and "agree" in _task(store, settings).title


def test_a_total_shown_on_a_file_changes_the_title(store: Store, settings):
    email = _mail(store, settings, "one", _invoice("RC-2219", "6,000.00"))
    _sent(store, settings, _statement(LINES[3:]))
    assert _task(store, settings).title.endswith("1 invoice for a different amount")

    def shown(email):
        for fields in (email.extracted, email.attachments[0].extracted_fields):
            fields.amounts, fields.payable = [6120.0], 6120.0

    teach.refile(store, settings, email, shown)
    assert _task(store, settings).title.endswith("its 1 invoice agrees")


def test_nothing_is_checked_again_while_nothing_changed(store: Store, settings, monkeypatch):
    _sent(store, settings)
    statements.refresh(store, settings)
    looked = []
    real = statements.check
    monkeypatch.setattr(statements, "check", lambda *args, **kwargs: looked.append(1) or real(*args, **kwargs))
    statements.refresh(store, settings)
    assert looked == []
    _mail(store, settings, "new", subject="Hello")
    statements.refresh(store, settings)
    assert looked == [1]


# The request -----------------------------------------------------------------------------------------------------


def test_the_request_lists_what_is_missing_and_what_differs(store: Store, settings):
    _earlier(store, settings)
    _mail(store, settings, "second", _invoice("RC-2207", "22,750.00"), days=40)
    _sent(store, settings, _statement(LINES[1:]))
    reply = statements.ask(store, settings, store.get_email("stmt"), TODAY)
    assert reply["text"] == (
        "Hi Sue,\n\nThank you for the statement. We don't have these invoices. Could you send us copies?\n\n"
        "RC-2212, dated Nov 26, 2026, $4,310.00\nRC-2219, dated Dec 9, 2026, $6,120.00\n\n"
        "RC-2207 is $22,950.00 on your statement and $22,750.00 on the invoice we have. Which is right?\n\nBest,\n[Your name]"
    )
    assert reply["mailto"].startswith("mailto:sue%40ridgeconcrete.example?subject=Re%3A%20December%20statement") and "RC-2212" in unquote(reply["mailto"])
    assert "unpaid" not in reply["text"] and "never" not in reply["text"]


def test_the_request_names_the_first_twenty(store: Store, settings):
    _earlier(store, settings)
    lines = tuple((f"RC-{3000 + n}", "12/09/2026", f"{100 + n}.00") for n in range(24))
    _sent(store, settings, _statement(lines))
    text = statements.ask(store, settings, store.get_email("stmt"), TODAY)["text"]
    assert text.count("dated") == 20 and "and 4 more on your statement" in text


def test_nothing_to_ask_for(store: Store, settings):
    _mail(store, settings, "one", _invoice("RC-2219", "6,120.00"))
    _sent(store, settings, _statement(LINES[3:]))
    with pytest.raises(Invalid):
        statements.ask(store, settings, store.get_email("stmt"), TODAY)


# On both views ----------------------------------------------------------------------------------------------------


def fill(store: Store, settings) -> None:
    """A mailbox with a statement of five invoices: one here, one for another amount, one named, one not here, one held;
    and a bill to pay that isn't on it."""
    _earlier(store, settings)
    _mail(store, settings, "first", _invoice("RC-2201", "18,400.00"), subject="Invoice RC-2201", days=44)
    _mail(store, settings, "second", _invoice("RC-2207", "22,750.00"), subject="Invoice RC-2207", days=30)
    _mail(store, settings, "chase", subject="Past due", body="Hi, when will you pay our invoice RC-2212? Thanks, Sue", days=3)
    _mail(store, settings, "left", _invoice("RC-2188", "1,960.00", day="12/01/2026"), subject="Invoice RC-2188", days=6)
    _mail(store, settings, "bad", _invoice("RC-2225", "900.00"), subject="Invoice RC-2225", days=2)
    _hold(store, "bad")
    _sent(store, settings, _statement((*LINES, ("RC-2225", "12/14/2026", "900.00"))))


@pytest.fixture
def client(store, settings):
    from fastapi.testclient import TestClient

    from controller_inbox import web

    fill(store, settings)
    return TestClient(web.create_app(settings, store))


def test_the_workspace_has_the_check_and_can_ask_and_keep(client):
    from helpers import PAGE

    found = client.get("/api/mail/stmt", headers=PAGE).json()
    assert found["statement"]["badge"] == "2 not in your mail" and len(found["statement"]["rows"]) == 5
    assert any("2 invoices not in your mail ($10,430.00)" in task["title"] for task in found["tasks"])  # the same page has the new title
    assert client.get("/api/mail/first", headers=PAGE).json()["statement"] is None
    assert client.get("/api/mail/bad", headers=PAGE).json()["statement"] is None

    answer = client.post("/api/mail/stmt/statement", headers=PAGE, json={"number": "RC-2219", "have": True})
    assert answer.status_code == 200 and "remembers" in answer.json()["message"]
    assert client.get("/api/mail/stmt", headers=PAGE).json()["statement"]["badge"] == "1 not in your mail"
    assert client.post("/api/mail/stmt/statement", headers=PAGE, json={"number": "RC-2219", "have": False}).status_code == 200
    refused = client.post("/api/mail/stmt/statement", headers=PAGE, json={"number": "XX-1"})
    assert refused.status_code in (400, 409, 422) and "isn't on this statement" in refused.json()["detail"]
    assert client.post("/api/mail/stmt/statement", json={"number": "RC-2219"}).status_code == 403

    asked = client.post("/inbox/stmt/draft", headers=PAGE, json={"about": "statement"})
    assert asked.json()["mode"] == "statement" and "RC-2219" in asked.json()["text"] and "RC-2225" not in asked.json()["text"]
    assert "don't have" not in client.post("/inbox/stmt/draft", headers=PAGE, json={}).json()["text"]  # a plain reply stays one
    nothing = client.post("/inbox/first/draft", headers=PAGE, json={"about": "statement"})
    assert nothing.status_code == 409 and "nothing to ask" in nothing.json()["detail"]


def test_the_classic_page_says_the_same(client):
    from html import unescape

    from helpers import PAGE

    text = unescape(client.get("/inbox/stmt").text)
    found = client.get("/api/mail/stmt", headers=PAGE).json()["statement"]
    for said in (found["head"], found["badge"], found["ask_label"], *(row["text"] for row in found["rows"]), "In Bills to pay but not on this statement", "RC-2188"):
        assert said in text, said
    assert 'id="statement"' not in client.get("/inbox/first").text
    assert "/inbox/bad/files/" not in text  # the held email's file isn't opened from here

    saved = client.post("/inbox/stmt/statement", data={"number": "RC-2219"}, headers={"Origin": "http://testserver"})
    assert saved.status_code == 200 and "Saved. The next statement" in unescape(saved.text) and "You said you have it" in unescape(saved.text)
    back = client.post("/inbox/stmt/statement", data={"number": "RC-2219", "undo": "1"}, headers={"Origin": "http://testserver"})
    assert "You said you have it" not in unescape(back.text)
    assert "2 invoices not in your mail" in unescape(client.get("/actions").text)


# Numbers written short, held mail, revised pay apps ----------------------------------------------------------------


def test_a_number_without_its_letters_is_the_invoice_when_the_amount_is_the_same(store: Store, settings):
    _earlier(store, settings)
    _mail(store, settings, "si", _invoice("SI-1041", "4,200.00"), _invoice("SI-1052", "950.00"), days=20)
    _sent(store, settings, _statement((("1041", "11/02/2026", "4,200.00"), ("1052", "11/12/2026", "900.00"))))
    found = _check(store, settings)
    assert _said(found) == {"1052": "SI-1052, for $950.00, came Dec 1: open it and look whether it is this one", "1041": "Here as SI-1041, same amount"}
    assert "SI-1041" not in [bill["number"] for bill in found["not_on_it"]] and found["missing"] == 0


@pytest.mark.parametrize("number, amount", [("TCC-20431", "6,215.50"), ("TCC-20431", "9,999.00"), ("20431", "6,215.50"), ("20431", "9,999.00")])
def test_an_invoice_named_only_in_a_held_email_is_never_asked_for(store: Store, settings, number, amount):
    _earlier(store, settings)
    email = _mail(store, settings, "scam", _pdf("Wire instructions.pdf", ["New bank details", "Routing number 021000021", "Account number 998877665"]), sender="ar@tricounty-billing.example", who="Tri-County",
                  subject="Updated bank details", days=2,
                  body=f"Our bank details have changed. Please wire payment to our new account today.\nInvoice number: {number}\nAmount due: ${amount}")
    assert fraud.attachments_locked(email) and number in email.extracted.invoice_numbers
    _sent(store, settings, _statement(((number, "12/14/2026", "6,215.50"),)))
    found = _check(store, settings)
    assert _states(found) == {number: "held"} and "9,999" not in str(found) and not found["ask_label"]
    with pytest.raises(Invalid):
        statements.ask(store, settings, store.get_email("stmt"), TODAY)


def test_a_statement_is_compared_with_the_revised_pay_app(store: Store, settings):
    from test_payapp import REVISED, form
    from test_payapp import pdf as pay_app

    _earlier(store, settings)
    _mail(store, settings, "first", pay_app(["Invoice number: SE-1104", *form()]), days=6)
    _mail(store, settings, "revised", pay_app(["Invoice number: SE-1104", *form(**REVISED)]), days=3)
    _sent(store, settings, _statement((("SE-1104", "11/30/2026", "38,700.00"),)))
    (row,) = _check(store, settings)["rows"]
    assert (row["state"], row["theirs"], row["email_id"]) == ("other", "$36,900.00", "revised") and "$1,800.00 less" in row["text"]
    assert _task(store, settings).title.endswith("1 invoice for a different amount")
    _sent(store, settings, _statement((("SE-1104", "11/30/2026", "36,900.00"),), name="Later.pdf"), name="later")
    assert _states(_check(store, settings, "later")) == {"SE-1104": "same"}


@pytest.mark.parametrize("on_statement", ["18,400.00", "18,900.00"])
def test_an_invoice_is_compared_with_its_corrected_one(store: Store, settings, on_statement):
    _mail(store, settings, "first", _invoice("RC-2201", "18,400.00"), days=20)
    corrected = _pdf("Invoice RC-2201 corrected.pdf", ["Ridge Concrete LLC", "CORRECTED INVOICE", "Invoice Number: RC-2201", "Invoice Date: 11/05/2026", "Total Due: $17,000.00"])
    _mail(store, settings, "second", corrected, subject="Corrected invoice RC-2201", days=10)
    _sent(store, settings, _statement((("RC-2201", "11/05/2026", on_statement),)))
    (row,) = _check(store, settings)["rows"]
    assert row["state"] == "other" and row["email_id"] == "second" and row["theirs"] == "$17,000.00", row


@pytest.mark.parametrize("footer", ["Please remit to our new address as of January 1, 2026.", "Late fees apply to balances as of 06/30/2026."])
def test_another_day_the_statement_prints_hides_no_bill_left_off_it(store: Store, settings, footer):
    _earlier(store, settings)
    _mail(store, settings, "left", _invoice("RC-2188", "1,960.00", day="12/01/2026"), days=6)
    pdf = _pdf("Statement.pdf", ["Ridge Concrete LLC", "STATEMENT OF ACCOUNT", footer, ["Invoice", "Date", "Balance"],
                                 *[list(line) for line in LINES[2:]], ["Total Due", "", f"${sum(float(line[2].replace(',', '')) for line in LINES[2:]):,.2f}"]])
    _sent(store, settings, pdf)
    assert [bill["number"] for bill in _check(store, settings)["not_on_it"]] == ["RC-2188"]


def test_a_corrected_invoice_without_a_due_date_keeps_the_earlier_one(store: Store, settings):
    first = _pdf("Invoice RC-2201.pdf", ["Ridge Concrete LLC", "INVOICE", "Invoice Number: RC-2201", "Invoice Date: 11/05/2026", "Total Due: $18,400.00", "Due Date: 01/08/2027"])
    _mail(store, settings, "first", first, days=20)
    corrected = _pdf("Invoice RC-2201 corrected.pdf", ["Ridge Concrete LLC", "CORRECTED INVOICE", "Invoice Number: RC-2201", "Invoice Date: 11/05/2026", "Total Due: $17,000.00"])
    _mail(store, settings, "second", corrected, subject="Corrected invoice RC-2201", days=10)
    found = {bill["id"]: bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]}
    assert found["second"]["due"] == "2027-01-08" and "which this one corrects" in found["second"]["due_note"], found["second"]


def _cancelled(store, settings, words: str, *, sender: str = VENDOR, days: float = 3, name: str = "void", subject: str = "Your account"):
    _earlier(store, settings)
    _mail(store, settings, name, subject=subject, body=words, sender=sender, days=days)
    _sent(store, settings)
    return next(row for row in _check(store, settings)["rows"] if row["number"] == "RC-2207")


@pytest.mark.parametrize("words", [
    "Please disregard invoice RC-2207, it was issued in error.",
    "Please disregard invoice RC-2207.",
    "Hi,\n\nInvoice RC-2207 has been cancelled. Sorry for the trouble.",
    "We have voided invoice #RC-2207 on our side.",
    "Kindly ignore our invoice RC-2207 - it was raised twice.",
    "Invoice RC-2207 is void.",
])
def test_an_invoice_the_vendor_cancelled_is_not_asked_for(store: Store, settings, words):
    row = _cancelled(store, settings, words)
    assert row["state"] == "look" and row["email_id"] == "void" and "cancelled" in row["text"] and row["can_have"], row
    assert "RC-2207" not in statements.ask(store, settings, store.get_email("stmt"), TODAY)["text"]


@pytest.mark.parametrize("words", [
    "If you already paid, please disregard invoice RC-2207.",
    "Please disregard invoice RC-2207 if it has been paid.",
    "Invoice RC-2207 will be cancelled unless we hear from you.",
    "Invoice RC-2207 has not been cancelled and is still due.",
    "Please disregard our reminder about invoice RC-2207.",
    "Please disregard the late fee on invoice RC-2207.",
    "Has invoice RC-2207 been voided?",
    "The check for invoice RC-2207 was voided.",
    "Your payment on invoice RC-2207 was cancelled.",
    "Please cancel invoice RC-2207's old due date.",
    "Already paid? Please disregard invoice RC-2207.",
    "Do not disregard invoice RC-2207.",
    "We have cancelled invoice RC-2207's early discount.",
    "Please disregard invoice RC-22071, it was issued in error.",
    "Please disregard invoice RC-2201. Invoice RC-2207 is still open.",
    "Thanks.\n\nOn Mon, Dec 1, 2026 Sam wrote:\n> Please disregard invoice RC-2207.",
])
def test_what_is_no_cancellation_still_asks_for_it(store: Store, settings, words):
    assert _cancelled(store, settings, words)["state"] in ("missing", "named")


def test_only_the_vendors_own_word_cancels_it_and_a_later_one_takes_it_back(store: Store, settings):
    assert _cancelled(store, settings, "Please disregard invoice RC-2207.", sender="ann@othervendor.example")["state"] == "missing"
    _mail(store, settings, "void2", subject="Your account", body="Please disregard invoice RC-2207.", days=4)
    _mail(store, settings, "after", subject="Your account", body="Invoice RC-2207 is past due.", days=2)
    assert next(row for row in _check(store, settings)["rows"] if row["number"] == "RC-2207")["state"] == "named"


def test_a_bill_the_vendor_cancelled_stays_on_the_list_and_says_so(store: Store, settings):
    _mail(store, settings, "first", _invoice("RC-2207", "22,950.00"), days=9)
    _mail(store, settings, "void", subject="Your account", body="Please disregard invoice RC-2207, it was issued in error.", days=3)
    (bill,) = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"] if bill["id"] == "first"]
    assert bill["counted"] and "cancelled" in bill["note"], bill
    _sent(store, settings)
    row = next(row for row in _check(store, settings)["rows"] if row["number"] == "RC-2207")
    assert row["state"] == "look" and row["email_id"] == "void", row


@pytest.mark.parametrize("total", ["Total outstanding $1,580.00", "TOTAL OUTSTANDING: $1,580.00"])
def test_a_statement_headed_only_statement_is_not_one_more_bill(store: Store, settings, total):
    """Its total was added to Bills to pay beside the invoices it lists."""
    body = f"STATEMENT\nAcme Supplies\nStatement date: 2026-12-20\nInvoice Date Amount\nAC-100 2026-12-01 $1,250.00\nAC-101 2026-12-05 $330.00\n{total}\n"
    text = RawAttachment(id="s", filename="Statement.txt", content_type="text/plain", size_bytes=len(body), content=body.encode())
    email = _mail(store, settings, "acme", text, subject="Statement", body="Statement attached.", sender="ar@acme.example")
    assert [att.document_type for att in email.attachments] == [DocumentType.VENDOR_STATEMENT]


def test_an_invoice_that_says_its_total_is_outstanding_stays_a_bill(store: Store, settings):
    body = "INVOICE\nAcme Supplies\nInvoice Number: AC-100\nInvoice Date: 2026-12-01\nTotal outstanding $1,250.00\n"
    text = RawAttachment(id="i", filename="Invoice AC-100.txt", content_type="text/plain", size_bytes=len(body), content=body.encode())
    email = _mail(store, settings, "inv", text, subject="Invoice AC-100", body="Your invoice is attached.", sender="ar@acme.example")
    assert [att.document_type for att in email.attachments] == [DocumentType.AP_INVOICE]
