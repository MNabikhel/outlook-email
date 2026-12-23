"""What the server gives the workspace's lists: amounts typed any way, quick filters and counts over a whole list, and
a version that changes with what is in the lists."""

import pytest
from fastapi.testclient import TestClient

from controller_inbox import web
from controller_inbox.models import DocumentType, ExtractedFields
from controller_inbox.store import QUICK_FILTERS, amount_spellings


@pytest.fixture
def client(settings, loaded):
    return TestClient(web.create_app(settings, loaded), headers={"X-CloseDesk": "1"})


@pytest.mark.parametrize(("typed", "looked_for"), [
    ("8400", ["8400", "8,400"]), ("8,400", ["8400", "8,400"]), ("$8,400.00", ["8400", "8,400"]), ("8400.5", ["8400.5", "8,400.5"]),
    ("1234567.89", ["1234567.89", "1,234,567.89"]), ("€8400", ["8400", "8,400"]),
    # Not an amount: looked for as typed.
    ("inv-10482", ["inv-10482"]), ("840", ["840"]), ("8,40", ["8,40"]), ("harbor", ["harbor"]), ("10/04/2026", ["10/04/2026"]),
    ("0012345", ["0012345"]),
])
def test_the_ways_an_amount_is_written(typed, looked_for):
    assert amount_spellings(typed) == looked_for


@pytest.mark.parametrize("typed", ["8400", "8400.00", "8,400", "$8,400.00", "$8400"])
def test_an_amount_is_found_however_it_is_typed(client, loaded, typed):
    found = client.get("/api/mail", params={"q": typed}).json()
    assert "Please wire $8,400.00 to Lakeside Tooling — invoice INV-3310" in {row["subject"] for row in found["items"]}
    assert found["total"] == loaded.count_emails(q="8,400")


@pytest.mark.parametrize("only", QUICK_FILTERS)
def test_a_long_list_is_counted_and_filtered_whole(client, loaded, only):
    page = client.get("/api/mail", params={"limit": 2}).json()
    assert page["filters"]["all"] == page["total"] == loaded.count_emails() > 2
    kept = client.get("/api/mail", params={"only": only}).json()
    assert kept["total"] == len(kept["items"]) == page["filters"][only] == kept["filters"][only]
    assert kept["filters"]["all"] == page["total"], "the counts are of the whole list, whichever filter is on"


def test_a_list_sent_whole_or_an_unknown_filter_changes_nothing(client):
    everything = client.get("/api/mail").json()
    assert "filters" not in everything
    assert client.get("/api/mail", params={"only": "1=1; DROP TABLE emails"}).json()["total"] == everything["total"]


def test_the_version_changes_when_one_task_is_done_and_another_opened_again(client, loaded):
    tasks = [task.id for task, _ in loaded.list_actions()]
    loaded.set_action_status(tasks[0], "done")
    before = client.get("/api/state").json()
    loaded.set_action_status(tasks[0], "open")
    loaded.set_action_status(tasks[1], "done")
    after = client.get("/api/state").json()
    assert after["counts"] == before["counts"] and after["version"] != before["version"]
    assert client.get("/api/state").json()["version"] == after["version"], "and stays while nothing changes"


def test_flagged_mail_is_counted_by_what_it_still_needs(client, loaded):
    before = client.get("/api/fraud").json()["counts"]
    held = next(email.id for email in loaded.list_emails(held=True))
    assert client.post(f"/api/mail/{held}/fraud", json={"choice": "safe:email", "release": True}).status_code == 200
    after = client.get("/api/fraud").json()
    assert after["counts"] == {**before, "held": before["held"] - 1, "cleared": before["cleared"] + 1}
    assert after["flagged"][-1]["id"] == held, "cleared mail comes last"


def test_amounts_keeps_only_the_mail_that_shows_one(client, loaded):
    """A figure beside several invoices it may be only one of, or one that couldn't be told apart, isn't shown: the
    Amounts filter and its count leave those out, as the page does with the rows it has."""
    first, second, third, taught = [email.id for email in loaded.list_emails(only="money", limit=4)]

    def asks(email):
        email.category = DocumentType.REPLY_NEEDED
        email.extracted = ExtractedFields(invoice_numbers=["20001", "30001"], amounts=[850.0])

    def unsure(email):
        email.extracted = ExtractedFields(amounts=[1.0, 2.0], amount_unsure=True)

    def paid(email):  # what a customer writes they paid for them is known, and shown
        email.category = DocumentType.REMITTANCE_ADVICE
        email.extracted = ExtractedFields(invoice_numbers=["20001", "30001"], amounts=[850.0])

    def said(email):
        email.category = DocumentType.REPLY_NEEDED
        email.extracted = ExtractedFields(invoice_numbers=["20001", "30001"], taught={"total": {"value": "850.00", "by": "you"}})

    for email_id, change in ((first, asks), (second, unsure), (third, paid), (taught, said)):
        loaded.change_email(email_id, change)
    everything = client.get("/api/mail").json()
    shown = {row["id"] for row in everything["items"] if row["amount"] is not None}
    assert {third, taught} <= shown and not {first, second} & shown
    kept = client.get("/api/mail", params={"only": "money"}).json()
    assert {row["id"] for row in kept["items"]} == shown
    assert client.get("/api/mail", params={"limit": 2}).json()["filters"]["money"] == kept["total"] == len(shown)
