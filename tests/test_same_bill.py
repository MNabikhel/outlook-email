"""Two emails with one invoice number: which the other is, what differs, and the two answers (same_bill.py)."""

from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, folder_mail, same_bill
from controller_inbox.web import create_app

START = datetime(2026, 9, 21, 14, tzinfo=timezone.utc)
TODAY = date(2026, 9, 22)


def read(store, settings, name, *, number="CP-5521", amount="1,200.00", due="October 15, 2026", hours=0, sender="Coastal Print AR <ar@coastalprint.com>", body=""):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, "AP <ap@taz.com>", f"Invoice {number}"
    message["Date"], message["Message-ID"] = format_datetime(START + timedelta(hours=hours)), f"<{name}@coastalprint.com>"
    message.set_content(body or f"Vendor invoice attached.\nInvoice number: {number}\nAmount due: ${amount}\nDue date: {due}\n")
    settings.ensure_data_dir()
    (settings.inbox_incoming / f"{name}.eml").write_bytes(bytes(message))
    folder_mail.ingest_folder(store, settings, now=START + timedelta(hours=hours + 1))
    return next(email.id for email in store.list_emails(limit=-1) if email.received_at == (START + timedelta(hours=hours)).isoformat())


def flagged(store, email_id):
    email = store.get_email(email_id)
    return "duplicate_invoice" in email.flags, [task.title for task in email.actions if task.source == "duplicate_rule" and task.status.value == "open"]


@pytest.fixture
def client(store, settings):
    return TestClient(create_app(settings, store), headers={"X-CloseDesk": "1"})


def test_the_box_names_the_other_email_and_what_differs(store, settings, client):
    first = read(store, settings, "a")
    again = read(store, settings, "b", amount="1,650.00", hours=5)
    assert flagged(store, first)[0] is False and flagged(store, again) == (True, ["Review possible duplicate invoice CP-5521"])
    box = same_bill.view(store, settings, store.get_email(again), TODAY)
    (other,) = box["others"]
    assert other["id"] == first and other["sender"] == "Coastal Print AR" and other["differs"] == "$450.00 more on this one"
    assert same_bill.view(store, settings, store.get_email(first), TODAY) is None
    assert client.get(f"/api/mail/{again}").json()["copy"] == box
    page = client.get(f"/inbox/{again}").text
    assert f'href="/inbox/{first}">Coastal Print AR' in page and "$450.00 more on this one." in page
    assert "Same bill: this one holds" in page and "Same bill: the other one holds" in page and "Different bills" in page
    assert "Same bill: this one holds" in client.get(f"/inbox/{again}/preview").text


def test_closing_the_copy_says_nothing_of_the_bill(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", hours=5)
    assert client.post(f"/api/mail/{again}/copy", json={"answer": "same"}).json()["message"].startswith("Closed as another copy")
    assert store.is_done(again) and not store.is_done(first) and flagged(store, again)[1] == []
    (bill,) = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert bill["id"] == first and bill["counted"] and not bill["note"], "not 'you marked an email with this number done'"
    assert store.done_times([again]) == {}
    assert same_bill.view(store, settings, store.get_email(again), TODAY)["closed"] is True
    # Not done after all: the question is there again.
    client.post(f"/api/mail/{again}/done", json={"done": False})
    assert flagged(store, again)[1] and same_bill.view(store, settings, store.get_email(again), TODAY)["closed"] is False


def test_different_bills_is_remembered_and_both_count(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", hours=5)
    assert client.post(f"/inbox/{again}/copy", data={"answer": "different"}, follow_redirects=False).headers["location"].endswith("notice=copy-different")
    assert flagged(store, again) == (False, []) and same_bill.view(store, settings, store.get_email(again), TODAY) is None
    from controller_inbox import fraud

    for email_id in (first, again):  # read again later: neither is flagged because of the other
        fraud.refile_checked(store, settings, store.get_email(email_id))
        assert flagged(store, email_id) == (False, [])
    found = [bill for group in bills.board(store, settings, TODAY)["groups"] for bill in group["bills"]]
    assert len(found) == 2 and all(bill["counted"] and not bill["note"] for bill in found), found
    # A third with the number is asked about again.
    third = read(store, settings, "c", hours=9)
    assert flagged(store, third)[0] and len(same_bill.view(store, settings, store.get_email(third), TODAY)["others"]) == 2


def test_a_held_email_has_no_such_task_or_buttons(store, settings, client):
    read(store, settings, "a")
    held = read(store, settings, "b", hours=5, sender="Coastal Print AR <ar@coastalprlnt.com>",
                body="Our bank details have changed. Please send the payment for invoice CP-5521, $1,200.00, to our new account 12345678, routing 021000021.\n")
    email = store.get_email(held)
    assert "fraud_risk" in email.flags and flagged(store, held)[1] == []
    assert same_bill.view(store, settings, email, TODAY) is None and "Same bill" not in client.get(f"/inbox/{held}").text
    for said in ("same", "different"):
        assert client.post(f"/api/mail/{held}/copy", json={"answer": said}).status_code == 400
    assert not store.is_done(held) and store.different_bills(held) == set()


# Two amounts: which one holds is the user's to say, and an invoice that says it is the corrected one replaces the other -----


def _bills(store, settings, today=TODAY):
    found = bills.board(store, settings, today)
    return found, {bill["id"]: bill for group in found["groups"] for bill in group["bills"]}


def test_same_bill_with_another_amount_asks_which_one_holds(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", amount="1,650.00", hours=5)
    assert same_bill.view(store, settings, store.get_email(again), TODAY)["which"] is True
    refused = client.post(f"/api/mail/{again}/copy", json={"answer": "same"})
    assert refused.status_code == 400 and "which one holds" in refused.text and not store.is_done(again)
    assert "The other one is closed" in client.post(f"/api/mail/{again}/copy", json={"answer": "this"}).json()["message"]
    assert store.is_done(first) and not store.is_done(again) and flagged(store, again) == (False, [])
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$1,650.00"] and rows[again]["note"] == ""
    # Not done after all: both are there, and each says so.
    client.post(f"/api/mail/{first}/done", json={"done": False})
    assert all("different amount" in bill["note"] for bill in _bills(store, settings)[1].values())


def test_the_other_one_holds(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", amount="1,650.00", hours=5)
    assert client.post(f"/inbox/{again}/copy", data={"answer": "other"}, follow_redirects=False).headers["location"].endswith("notice=copy-closed")
    assert store.is_done(again) and not store.is_done(first)


def test_a_paid_one_is_not_closed_as_a_copy(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", amount="1,650.00", hours=5)
    store.set_done(first, True)
    assert same_bill.view(store, settings, store.get_email(again), TODAY)["which"] is False
    assert client.post(f"/api/mail/{again}/copy", json={"answer": "this"}).status_code == 400
    assert first not in store.closed_copies()


CORRECTED = "Please use this corrected invoice in place of the one we sent.\nInvoice number: CP-5521\nAmount due: $950.00\nDue date: October 15, 2026\n"


def test_a_corrected_invoice_replaces_the_one_before_it(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", hours=5, body=CORRECTED)
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$950.00"] and rows[again]["counted"]
    assert not rows[first]["counted"] and rows[first]["note"] == "Replaced by the corrected one of Sep 21: not added up"
    tasks = {task["title"]: task["detail"] for task in client.get(f"/api/mail/{first}").json()["tasks"]}
    assert "Don't enter invoice CP-5521 ($1,200.00): replaced by the corrected one of Sep 21" in tasks
    # You say they are two bills: both count.
    client.post(f"/api/mail/{again}/copy", json={"answer": "different"})
    assert _bills(store, settings)[0]["totals"] == ["$2,150.00"]


@pytest.mark.parametrize(("body", "sender"), [
    ("Updated with the late fee.\nInvoice number: CP-5521\nAmount due: $945.00\n", ""),
    ("If you need a corrected invoice, call us.\nInvoice number: CP-5521\nAmount due: $945.00\n", ""),
    ("This is not a corrected invoice.\nInvoice number: CP-5521\nAmount due: $945.00\n", ""),
    (CORRECTED, "Coastal Print AR <ar@coastalprint-billing.net>"),
])
def test_only_the_same_sender_saying_so_replaces_a_bill(store, settings, body, sender):
    read(store, settings, "a")
    read(store, settings, "b", hours=5, body=body, **({"sender": sender} if sender else {}))
    rows = _bills(store, settings)[1].values()
    assert all(bill["counted"] for bill in rows)
    if not sender:
        assert [bill["note"] for bill in rows] == ["Same invoice number as another bill, with a different amount"] * 2
