"""What is said of an unusual amount is kept between two looks (usual.py): it is never older than what it was made from,
and it goes by what other parts of CloseDesk read of a bill: several invoices in one email, sums in dinars, copies and
corrected bills."""

from __future__ import annotations

from datetime import timedelta

import pytest

from controller_inbox import bills, memo, outlook_sync, services, usual
from test_usual import SUMMIT, months
from test_vendors import TODAY, mail, ours, rows  # noqa: F401 (a fixture)


def everything(store, settings, day=TODAY):
    found = [bill for group in bills.board(store, settings, day)["groups"] for bill in group["bills"]]
    usual.attach(store, settings, found, day)
    return ({(bill["id"], bill["key"]): bill["unusual"] for bill in found}, usual.picture(store, settings, SUMMIT, day),
            [usual.charged(store, settings, key) for key in sorted({bill["vendor_key"] for bill in found} | {SUMMIT})])


def as_new(store, settings, day=TODAY):
    """What the pages say now, which has to be what they say with nothing kept."""
    kept = everything(store, settings, day)
    memo.clear_all()
    assert kept == everything(store, settings, day)
    return {number: note and note["line"] for (email_id, _key), note in kept[0].items() for number in [email_id.split("-ar@")[0].removeprefix("v-")]}


def two(number, other, sums=("1,200.00", "1,200.00"), days=1, **more):
    return dict(number=f"{number}+{other}", days=days, subject="Two invoices", body=f"Invoice {number} for ${sums[0]} is due 10/05/2026.\nInvoice {other} for ${sums[1]} is due 10/05/2026.", **more)


def test_no_note_outlives_what_it_was_made_from(store, ours):  # noqa: F811
    months(store, ours, 6)
    far = mail(store, ours, "SE-2240", "4,900.00")
    line = "$4,900.00. The last six were all $1,200.00."
    assert as_new(store, ours)["SE-2240"] == line
    key = bills.of_one(store, ours, far, TODAY)[0]["key"]

    services.mark_paying(store, ours, far.id, key, "hold", TODAY, who="Dana Reyes", reason="Wrong rate")
    assert as_new(store, ours)["SE-2240"] == line and rows(store, ours)[0]["group"] == "hold"
    services.mark_paying(store, ours, far.id, key, "lifted", TODAY)
    assert as_new(store, ours)["SE-2240"] == line

    one = next(one for one in usual.charged(store, ours, SUMMIT) if one.number == "SE-1003")
    services.mark_bill(store, ours, one.id, one.key, "not_bill", TODAY)
    assert as_new(store, ours)["SE-2240"] == "$4,900.00. The last five were all $1,200.00."
    services.mark_bill(store, ours, one.id, one.key, "", TODAY)
    store.set_done(one.id, True)
    assert as_new(store, ours)["SE-2240"] == line

    store.set_done(mail(store, ours, "SE-1900", "1,300.00", days=4).id, True)
    assert as_new(store, ours)["SE-2240"] == "$4,900.00. The last seven were between $1,200.00 and $1,300.00."

    services.fraud_verdict(store, ours, one.id, "fraud")
    assert as_new(store, ours)["SE-2240"] == "$4,900.00. The last six were between $1,200.00 and $1,300.00."
    services.fraud_verdict(store, ours, one.id, "safe")
    assert "seven" in as_new(store, ours)["SE-2240"]

    store.set_done(far.id, True)
    assert "SE-2240" not in as_new(store, ours)
    store.set_done(far.id, False)
    assert "seven" in as_new(store, ours)["SE-2240"]
    as_new(store, ours, TODAY + timedelta(days=100))


def test_an_account_opened_in_outlook_says_who_is_a_colleague_at_once(store, settings):
    """Whose bills count goes by which mailbox is yours, which no email says."""
    blank = settings.model_copy(update={"mailbox": ""})
    for n in range(6):
        store.set_done(mail(store, blank, f"SE-{1000 + n}", days=30 * (6 - n)).id, True)
    mail(store, blank, "SE-2240", "4,900.00")
    assert as_new(store, blank)["SE-2240"]
    store.set_state(outlook_sync.ACCOUNT_KEY, "ar@summitelectric.com")
    as_new(store, blank)
    store.set_state(outlook_sync.ACCOUNT_KEY, "")
    assert as_new(store, blank)["SE-2240"]


def test_a_time_zone_chosen_since_is_gone_by(store, ours):  # noqa: F811
    months(store, ours, 6)
    mail(store, ours, "SE-2240", "4,900.00")
    as_new(store, ours)
    for zone in ("Pacific/Kiritimati", "Pacific/Pago_Pago"):
        ours.timezone = zone
        as_new(store, ours)


def test_each_invoice_of_an_email_with_several_is_compared_by_itself(store, ours):  # noqa: F811
    for n in range(3):
        store.set_done(mail(store, ours, **two(f"SE-10{n}1", f"SE-10{n}2", days=30 * (3 - n))).id, True)
    late = mail(store, ours, **two("SE-2240", "SE-2241", ("1,200.00", "14,900.00")))
    found = {bill["invoice"]: bill for bill in rows(store, ours)}
    usual.attach(store, ours, list(found.values()), TODAY)
    assert found["SE-2240"]["unusual"] is None
    assert found["SE-2241"]["unusual"]["line"] == "$14,900.00. The last six were all $1,200.00."
    assert usual.picture(store, ours, SUMMIT, TODAY)["line"].startswith("8 bills")

    services.mark_bill(store, ours, late.id, found["SE-2241"]["key"], "not_bill", TODAY)
    as_new(store, ours)
    assert usual.picture(store, ours, SUMMIT, TODAY)["line"].startswith("7 bills"), "the other one of that email stays"
    services.mark_bill(store, ours, late.id, found["SE-2241"]["key"], "", TODAY)
    as_new(store, ours)
    assert usual.picture(store, ours, SUMMIT, TODAY)["line"].startswith("8 bills")


def test_a_bill_that_names_others_isnt_called_unusual(store, ours):  # noqa: F811
    """Its sum may be for all of them, and the page says to open it."""
    months(store, ours, 6)
    mail(store, ours, "SE-2242", body="Invoice SE-2240\nTotal: $2,450.00\n\nInvoice SE-2241\nTotal: $2,450.00\n\nInvoice SE-2242\nTotal: $4,900.00")
    found = rows(store, ours)
    usual.attach(store, ours, found, TODAY)
    assert "names more than one invoice" in found[0]["note"] and found[0]["amount"] == 4900.0 and found[0]["unusual"] is None


def dinars(store, settings, number, amount, days=1, more=""):
    return mail(store, settings, number, days=days, body=f"Invoice number: {number}\n{more}Total due: KWD {amount}\nDue date: 10/05/2026")


def test_bills_in_dinars_are_compared_to_the_thousandth(store, ours):  # noqa: F811
    for n in range(6):
        store.set_done(dinars(store, ours, f"SE-{1000 + n}", f"1,250.{500 + n}", days=30 * (6 - n)).id, True)
    mail(store, ours, "SE-2239", "4,900.00")
    dinars(store, ours, "SE-2240", "4,900.125")
    found = as_new(store, ours)
    assert found["SE-2240"] == "KWD 4,900.125. The last six like it were between KWD 1,250.500 and KWD 1,250.505."
    assert found["SE-2239"] is None, "dollars are not compared with dinars"


def test_what_a_bill_in_dinars_is_made_up_of_is_read_too(store, ours):  # noqa: F811
    for n in range(6):
        store.set_done(dinars(store, ours, f"SE-{1000 + n}", "1,250.500", days=30 * (6 - n)).id, True)
    dinars(store, ours, "SE-2240", "4,001.000", more="Monthly service KWD 1,250.500\nPanel swap KWD 2,750.500\n")
    dinars(store, ours, "SE-2241", "100.500", more="Total KWD 1,250.500\nPayment KWD 1,150.000\n")
    assert as_new(store, ours) == {"SE-2240": None, "SE-2241": None}, "each says itself why, as the same in dollars does"


def test_a_bill_that_came_twice_is_noted_once_and_counted_once(store, ours):  # noqa: F811
    months(store, ours, 6)
    mail(store, ours, "SE-2240", "4,900.00", days=3)
    again = mail(store, ours, "SE-2240", "4,900.00", days=1)
    found = {bill["id"]: bill for bill in rows(store, ours)}
    as_new(store, ours)
    usual.attach(store, ours, list(found.values()), TODAY)
    assert {email_id: bool(bill["unusual"]) for email_id, bill in found.items()} == {email_id: bill["counted"] for email_id, bill in found.items()}
    assert len(found) == 2 and sum(bill["counted"] for bill in found.values()) == 1 and again.id in found
    assert usual.picture(store, ours, SUMMIT, TODAY)["line"].startswith("7 bills")


def test_a_corrected_bill_takes_the_note_off_the_wrong_one(store, ours):  # noqa: F811
    months(store, ours, 6)
    mail(store, ours, "SE-2240", "12,000.00", days=3)
    assert as_new(store, ours)["SE-2240"] == "$12,000.00. The last six were all $1,200.00."
    mail(store, ours, "SE-2240", "1,200.00", days=1, subject="Corrected invoice SE-2240", top="Corrected invoice\n")
    as_new(store, ours)
    found = rows(store, ours)
    usual.attach(store, ours, found, TODAY)
    assert [bill["unusual"] for bill in found] == [None, None]
    assert usual.picture(store, ours, SUMMIT, TODAY)["top"] == 1200.0


def test_what_is_left_of_a_bill_and_names_no_number_is_no_unusual_bill(store, ours):  # noqa: F811
    months(store, ours, 6)
    mail(store, ours, "SE-2240", days=5)
    mail(store, ours, "rest", subject="Your account", body="Hi,\n\nThank you for your payment of $1,100.00. The remaining balance is $100.00. Please pay by 10/05/2026.\n\nThanks,\nSummit Electric")
    found = as_new(store, ours)
    assert "rest" in found and set(found.values()) == {None}


@pytest.mark.parametrize("change", ["done", "not_bill", "new mail"])
def test_the_page_never_shows_an_older_note(store, ours, change, monkeypatch):  # noqa: F811
    """Through the page itself, which is kept in memory too."""
    from fastapi.testclient import TestClient

    from controller_inbox import web
    from helpers import PAGE

    monkeypatch.setattr(services, "board_day", lambda *_a, **_k: TODAY)
    months(store, ours, 5)
    mail(store, ours, "SE-2240", "4,900.00")
    client = TestClient(web.create_app(ours, store), headers=PAGE)

    def said():
        return [bill["unusual"] and bill["unusual"]["line"] for group in client.get("/api/bills").json()["groups"] for bill in group["bills"] if bill["invoice"] == "SE-2240"]

    assert said() == said() == ["$4,900.00. The last five were all $1,200.00."]
    one = next(one for one in usual.charged(store, ours, SUMMIT) if one.number == "SE-1003")
    if change == "done":
        store.set_done(next(one for one in usual.charged(store, ours, SUMMIT) if one.number == "SE-2240").id, True)
        assert said() == []
    elif change == "not_bill":
        assert client.post("/api/bills/mark", json={"id": one.id, "bill": one.key, "mark": "not_bill"}).status_code == 200
        assert said() == ["$4,900.00. The last four were all $1,200.00."]
    else:
        store.set_done(mail(store, ours, "SE-1900", "1,300.00", days=4).id, True)
        assert said() == ["$4,900.00. The last six were between $1,200.00 and $1,300.00."]


def test_reading_ahead_waits_while_a_page_is_made(store, ours, monkeypatch):  # noqa: F811
    """The earlier bills of every vendor, read before anyone asks for them, are read between two pages, not beside one."""
    import threading
    import time

    from controller_inbox import pages_first

    for n in range(12):
        mail(store, ours, f"VN-{n}", sender=f"ar@vendor{n}.example", name=f"Vendor {n}")
    begun, read, whole = threading.Event(), [], usual._read

    def slowly(store, settings, email, *more):
        read.append(email.id)
        begun.set()
        time.sleep(0.05)
        return whole(store, settings, email, *more)

    monkeypatch.setattr(usual, "_read", slowly)
    beside = threading.Thread(target=usual.ready, args=(store, ours, TODAY))
    beside.start()
    begun.wait(30)
    made = pages_first.begin()
    try:
        time.sleep(0.4)  # the vendor in hand is finished
        before = len(read)
        time.sleep(0.6)
        assert len(read) == before < 12
    finally:
        made()
        beside.join(60)
    assert len(read) == 12
