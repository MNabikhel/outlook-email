"""Two emails with one invoice number: which the other is, what differs, and the two answers (same_bill.py)."""

from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from controller_inbox import bills, folder_mail, fraud, pipeline, same_bill, services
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


def test_two_vendors_own_invoice_1001_is_no_duplicate(store, settings):
    """A plain number is any vendor's: another company's, for another amount, is another bill."""
    rapid = "Rapid Plumbing <billing@rapidplumbing.example>"
    first = read(store, settings, "a", number="1001", amount="640.00", sender=rapid)
    zenith = read(store, settings, "b", number="1001", amount="5,230.00", sender="Zenith Glass <ar@zenithglass.example>", hours=2)
    assert not flagged(store, zenith)[0] and not flagged(store, first)[0]
    fraud.refile_checked(store, settings, store.get_email(first), now=START + timedelta(days=1), settle=False)
    assert not flagged(store, first)[0]


@pytest.mark.parametrize("more", [
    {"sender": "Zenith Glass <ar@zenithglass.example>", "amount": "640.00"},  # the same amount
    {"sender": "Rapid Plumbing <pay@rapid-plumbing-ar.example>"},  # the same name
    {"sender": "Billing <pay@rapidplumbinq.example>"},  # a letter off
    {"sender": "Zenith Glass <ar@zenithglass.example>", "number": "ZG-10441"},  # no vendor shares a number like this
])
def test_what_may_be_the_same_bill_is_still_flagged(store, settings, more):
    more = {"number": "1001", "amount": "5,230.00", **more}
    read(store, settings, "a", number=more["number"], amount="640.00", sender="Rapid Plumbing <billing@rapidplumbing.example>")
    again = read(store, settings, "b", hours=2, **more)
    email = store.get_email(again)
    assert "duplicate_invoice" in email.flags or fraud.attachments_locked(email)


@pytest.mark.parametrize("sender, another", [
    ("ar@zenithglass.com", True), ("zenithglass@gmail.com", True), ("ar@rapidplumbing.net", False), ("ar@mail.rapidplumbing.com", False),
    ("dana@taz.com", False),  # a colleague: whose vendor it is isn't said
])
def test_who_counts_as_another_vendor(sender, another):
    def head(name, address, amount):
        return SimpleNamespace(sender_name=name, sender_email=address, amount=amount, files=set(), threading={"to": ["ap@taz.com"]})

    mine = head("Rapid Plumbing", "ar@rapidplumbing.com", 640.0)
    assert pipeline._another_vendors(mine, head("Billing", sender, 5230.0)) is another
    assert pipeline._another_vendors(head("Billing", sender, 5230.0), mine) is another
    assert not pipeline._another_vendors(mine, head("Billing", sender, None))


def test_the_box_names_the_other_email_and_what_differs(store, settings, client, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: TODAY)  # from January on, the day says its year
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
    assert "Same bill: keep this one, close the other" in page and "Same bill: keep the other, close this one" in page and "Different bills" in page
    assert "Same bill: keep this one, close the other" in client.get(f"/inbox/{again}/preview").text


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
    assert refused.status_code == 400 and "which one to keep" in refused.text and not store.is_done(again)
    assert "The other one is closed" in client.post(f"/api/mail/{again}/copy", json={"answer": "this"}).json()["message"]
    assert store.is_done(first) and not store.is_done(again) and flagged(store, again) == (False, [])
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$1,650.00"] and rows[again]["note"] == ""
    # Not done after all: both are there, and each says so.
    client.post(f"/api/mail/{first}/done", json={"done": False})
    assert all("different amount" in bill["note"] for bill in _bills(store, settings)[1].values())


def test_with_several_the_button_says_the_others_are_closed(store, settings, client):
    read(store, settings, "a"), read(store, settings, "b", amount="1,300.00", hours=2)
    again = read(store, settings, "c", amount="1,650.00", hours=5)
    assert "Same bill: keep this one, close the others" in client.get(f"/inbox/{again}").text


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


@pytest.mark.parametrize("number", ["CP-5521-R", "CP-5521A"])
def test_one_replaced_under_a_new_ending_stays_out_when_that_one_is_done(store, settings, client, number):
    """The corrected one has the number with an ending. Paying it and marking it done doesn't bring the old one back."""
    first = read(store, settings, "a")
    again = read(store, settings, "b", number=number, amount="950.00", hours=5, body=f"This invoice replaces CP-5521.\nInvoice number: {number}\nAmount due: $950.00\nDue date: October 15, 2026\n")
    assert _bills(store, settings)[0]["totals"] == ["$950.00"]
    client.post(f"/api/mail/{again}/done", json={"done": True})
    found, rows = _bills(store, settings)
    assert found["totals"] == [] and rows[first]["note"] == "Replaced by the corrected one of Sep 21, which you marked done: not added up"
    assert any(task["title"].startswith("Don't enter invoice CP-5521") for task in client.get(f"/api/mail/{first}").json()["tasks"])
    client.post(f"/api/mail/{again}/done", json={"done": False})
    assert _bills(store, settings)[0]["totals"] == ["$950.00"]


def test_the_replaced_one_stays_out_of_the_total_when_the_corrected_one_is_done(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", hours=5, body=CORRECTED)
    client.post(f"/api/mail/{again}/done", json={"done": True})
    found, rows = _bills(store, settings)
    assert found["totals"] == [] and rows[first]["note"] == "Replaced by the corrected one of Sep 21, which you marked done: not added up"
    assert any(task["title"].startswith("Don't enter invoice CP-5521") for task in client.get(f"/api/mail/{first}").json()["tasks"])
    # Closed because the older one holds, it replaces nothing.
    client.post(f"/api/mail/{again}/done", json={"done": False})
    client.post(f"/api/mail/{again}/copy", json={"answer": "other"})
    assert _bills(store, settings)[0]["totals"] == ["$1,200.00"]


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


# A page left open while the question was answered somewhere else ---------------------------------------------------------


@pytest.mark.parametrize("first_said, then", [("other", "this"), ("this", "other")])
def test_an_old_page_never_closes_both_copies(store, settings, client, first_said, then):
    first, again = read(store, settings, "a"), read(store, settings, "b", amount="1,200.00", hours=5, body="Invoice number: CP-5521\nAmount due: $1,200.00\n")
    client.post(f"/api/mail/{again}/copy", json={"answer": first_said})
    reply = client.post(f"/api/mail/{again}/copy", json={"answer": then})
    assert reply.status_code == 400 and "Nothing was changed" in reply.text
    assert [store.is_done(first), store.is_done(again)].count(True) == 1
    where = client.post(f"/inbox/{again}/copy", data={"answer": then}, follow_redirects=False).headers["location"]
    assert where.endswith("notice=copy-since") and [store.is_done(first), store.is_done(again)].count(True) == 1


def test_the_one_left_is_not_offered_to_be_closed_as_a_copy(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", hours=5)
    client.post(f"/api/mail/{again}/copy", json={"answer": "same"})
    assert client.post(f"/api/mail/{first}/copy", json={"answer": "same"}).status_code == 400
    assert not store.is_done(first) and store.is_done(again)


@pytest.mark.parametrize("first_said, closed", [("other", "again"), ("this", "first")])
def test_different_bills_from_an_old_page_opens_the_closed_copy(store, settings, client, first_said, closed):
    first, again = read(store, settings, "a"), read(store, settings, "b", amount="1,650.00", hours=5)
    client.post(f"/api/mail/{again}/copy", json={"answer": first_said})
    client.post(f"/api/mail/{again}/copy", json={"answer": "different"})
    assert not store.is_done(first) and not store.is_done(again)
    assert _bills(store, settings)[0]["totals"] == ["$2,850.00"]
    # Marked paid later, it is a paid bill, not a copy.
    shut = {"first": first, "again": again}[closed]
    client.post(f"/api/mail/{shut}/done", json={"done": True})
    assert shut not in store.closed_copies()


def test_different_bills_leaves_one_marked_paid_as_done(store, settings, client):
    first, again = read(store, settings, "a"), read(store, settings, "b", amount="1,650.00", hours=5)
    client.post(f"/api/mail/{first}/done", json={"done": True})
    client.post(f"/api/mail/{again}/copy", json={"answer": "different"})
    assert store.is_done(first) and not store.is_done(again)


@pytest.mark.parametrize("amount", ["1,650.00", "950.00"])
def test_same_bill_after_the_first_was_marked_done_asks_when_the_amounts_differ(store, settings, client, monkeypatch, amount):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: TODAY)
    first = read(store, settings, "a")
    client.post(f"/api/mail/{first}/done", json={"done": True})
    again = read(store, settings, "b", amount=amount, hours=5)
    box = same_bill.view(store, settings, store.get_email(again), TODAY)
    assert box["paid_differs"] and not box["which"]  # there is no open one to close: the done one holds, or this one stays
    page = client.get(f"/inbox/{again}").text
    assert "Same bill: close this copy" not in page and "Same bill: keep this one" not in page
    assert "the amount you marked done holds, close this one" in page and "leave this one open" in page
    refused = client.post(f"/api/mail/{again}/copy", json={"answer": "same"})
    assert refused.status_code >= 400 and not store.is_done(again)
    assert _bills(store, settings)[0]["totals"] == [f"${amount}"]
    assert client.post(f"/api/mail/{again}/copy", json={"answer": "other"}).status_code == 200
    assert store.is_done(again) and _bills(store, settings)[0]["totals"] == []


def test_same_bill_after_the_first_was_marked_done_is_one_button_when_the_amount_is_the_same(store, settings, client, monkeypatch):
    monkeypatch.setattr(services, "board_day", lambda *_args, **_said: TODAY)
    first = read(store, settings, "a")
    client.post(f"/api/mail/{first}/done", json={"done": True})
    again = read(store, settings, "b", hours=5)
    assert not same_bill.view(store, settings, store.get_email(again), TODAY)["which"]
    assert client.post(f"/api/mail/{again}/copy", json={"answer": "same"}).status_code == 200 and store.is_done(again)


@pytest.mark.parametrize("not_a_bill", [True, False])
def test_a_reminder_of_what_is_not_a_bill_is_no_bill_in_the_chats_count(store, settings, client, not_a_bill):
    from controller_inbox import bills_asked

    if not_a_bill:
        first = read(store, settings, "a")
        bill = _bills(store, settings)[1][first]
        client.post("/api/bills/mark", json={"id": first, "bill": bill["key"], "mark": "not_bill"})
    read(store, settings, "c", number="ZZ-1", amount="10.00", hours=1, sender="Zed <ar@zed.example>")
    read(store, settings, "b", hours=30, body="Just a reminder: invoice CP-5521 is still open. Please pay.\n")
    said = bills_asked.owed_answer("", bills_asked.who_is_owed(store, settings, "how much do we owe?", TODAY), {})
    if not_a_bill:
        assert "$10.00 in all, on 1 bill," in said and "a reminder of one you said is not a bill" in said
    else:
        assert "$10.00 in all, on 2 bills," in said and "not a bill" not in said


@pytest.mark.parametrize("words", ["Corrected CP-5521 attached.", "Here is the revised CP-5521."])
def test_the_corrected_one_need_not_be_called_an_invoice_when_its_number_is_said(store, settings, words):
    first = read(store, settings, "a")
    read(store, settings, "b", hours=5, body=f"{words}\nInvoice number: CP-5521\nAmount due: $950.00\nDue date: October 15, 2026\n")
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$950.00"] and not rows[first]["counted"]


def test_one_that_says_it_replaces_another_number_is_said_on_that_one(store, settings):
    first = read(store, settings, "a")
    again = read(store, settings, "b", number="CP-5530", amount="950.00", hours=5,
                 body="This replaces invoice CP-5521, sent in error.\nInvoice number: CP-5530\nAmount due: $950.00\nDue date: October 15, 2026\n")
    found, rows = _bills(store, settings)
    # Nothing is taken off: which one is owed is yours to check.
    assert found["totals"] == ["$2,150.00"] and rows[first]["note"] == "CP-5530 of Sep 21 says it replaces this one: check which to pay"
    assert rows[again]["note"] == ""


def test_another_senders_replacing_says_nothing_of_the_bill(store, settings):
    first = read(store, settings, "a")
    read(store, settings, "b", number="ZG-5530", hours=5, sender="Zenith Glass <ar@zenithglass.example>",
         body="This replaces invoice CP-5521.\nInvoice number: ZG-5530\nAmount due: $950.00\n")
    assert _bills(store, settings)[1][first]["note"] == ""


@pytest.mark.parametrize("words", [
    "Please disregard the corrected CP-5521.", "Ignore the revised CP-5521, the original stands.", "We cancelled the revised CP-5521.",
    "Extra work added after the revised CP-5521.", "This is in addition to the corrected CP-5521.", "Here is the second half, billed per the revised CP-5521 schedule.",
    "Still unpaid: corrected CP-5521 and new charges.", "I'll send a revised CP-5521 next week.", "Do you have the corrected CP-5521 yet.",
    "Corrected CP-5521 to follow.", "Revised CP-5521 is coming tomorrow.", "Attached is the revised CP-5521, please ignore it.", "Corrected CP-5521 attached?",
    "Revised CP-5521 attached was sent in error, please pay the first one.", "Revised CP-5521 attached by mistake.",
    "Corrected CP-5521 is what I sent last week. This is a second charge for extra work.",
    "Corrected CP-5521 attached to my last email has been paid; this is the second half.",
    "Here is the revised CP-5521 schedule of values for the second draw.",
    "Revised CP-5521 cancelled.", "Please void the corrected CP-5521 attached.",
])
def test_a_corrected_one_that_is_only_spoken_of_takes_nothing_off(store, settings, words):
    first = read(store, settings, "a")
    read(store, settings, "b", hours=5, body=f"{words}\nInvoice number: CP-5521\nAmount due: $950.00\nDue date: October 15, 2026\n")
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$2,150.00"] and rows[first]["counted"] and "different amount" in rows[first]["note"]


@pytest.mark.parametrize("words", [
    "Corrected CP-5521.", "Attached is the revised CP-5521.", "Here's our amended CP-5521.", "Hi Dana, corrected CP-5521 attached.",
])
def test_the_words_that_present_the_corrected_one(store, settings, words):
    first = read(store, settings, "a")
    read(store, settings, "b", hours=5, body=f"{words}\nInvoice number: CP-5521\nAmount due: $950.00\nDue date: October 15, 2026\n")
    found, rows = _bills(store, settings)
    assert found["totals"] == ["$950.00"] and not rows[first]["counted"]
