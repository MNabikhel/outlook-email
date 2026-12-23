"""What a box shown on a file's page teaches the sender's later invoices: a slip or an older lesson must not give an
honest one a wrong due day or total."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import teach, web
from controller_inbox.folder_mail import ingest_folder
from helpers import PAGE
from pdffactory import Text, build_pdf
from msgfactory import PDF, write_msg
from test_teach_and_preview import _box, _region

SENDER = "ar@pinehollow.example"


def _pdf(rows: list[tuple[str, str]]) -> bytes:
    page = [Text(60, 60, "Pine Hollow Supply LLC", 14), Text(430, 60, "INVOICE", 14)]
    for at, (label, value) in enumerate(rows):
        page += [Text(60, 120 + 40 * at, label), Text(220, 120 + 40 * at, value)]
    return build_pdf([page])


def _first() -> bytes:
    return _pdf([("Invoice Number:", "PH-1001"), ("Date:", "11/02/2026"), ("Due Date:", "12/02/2026"), ("Deposit:", "$100.00"), ("Total Due:", "$500.00")])


def _second() -> bytes:
    return _pdf([("Invoice Number:", "PH-1002"), ("Date:", "11/18/2026"), ("Due Date:", "12/18/2026"), ("Deposit:", "$200.00"), ("Total Due:", "$700.00")])


@pytest.fixture
def client(settings, store):
    with TestClient(web.create_app(settings, store), headers={"host": "localhost"}) as test_client:
        yield test_client


def _arrive(settings, store, number, pdf):
    subject = f"Invoice PH-{number} from Pine Hollow"
    settings.ensure_data_dir()
    write_msg(settings.inbox_incoming / f"{number}.msg", subject, "Please see attached.", sender_name="Pine Hollow", sender_email=SENDER,
              attachments=[(f"PH-{number}.pdf", pdf, PDF)], message_id=f"<{number}@pinehollow.example>")
    ingest_folder(store, settings)
    return next(store.get_email(e.id) for e in store.list_emails() if e.subject == subject)


def _show(client, email, field, words, *, box=None):
    base = f"/api/mail/{email.id}/files/1/pages/1"
    if box is None:
        view = client.get(f"{base}/regions", headers=PAGE).json()
        box = _box(_region(view, words))
    reply = client.post(f"{base}/fixes", json={"kind": "field", "field": field, "box": box}, headers=PAGE)
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_the_invoice_date_shown_as_the_due_date_doesnt_move_the_next_bills_due_day(client, settings, store):
    first = _arrive(settings, store, 1001, _first())
    said = _show(client, first, "due_date", "11/02/2026")["message"]
    assert "keep their own" in said
    assert store.get_email(first.id).extracted.primary_due == "2026-11-02", "this file is as you showed it"
    after = _arrive(settings, store, 1002, _second())
    assert after.extracted.primary_due == "2026-12-18"
    assert "due_date" not in after.extracted.taught
    assert [a.due_date for a in after.actions if a.source == "invoice"] == ["2026-12-18"]


@pytest.mark.parametrize("label", ["Date", "Invoice date", "Inv. Date", "Dated", "Date issued"])
def test_which_labels_are_the_day_a_file_was_written(label):
    assert teach.day_written("due_date", label) is (label != "Date issued")
    assert not teach.day_written("invoice_date", label)


@pytest.mark.parametrize("label", ["Due date", "Pay by", "Please settle", "Payment date", "Debit date"])
def test_other_labels_still_teach_the_due_date(label):
    assert not teach.day_written("due_date", label)


def test_a_wrong_total_put_right_isnt_read_that_way_again(client, settings, store, monkeypatch):
    first = _arrive(settings, store, 1001, _first())
    _show(client, first, "total", "$100.00")  # the deposit, by a slip
    second = _arrive(settings, store, 1002, _second())
    assert second.extracted.primary_amount == 200.0, "read as the slip taught it"
    third = _arrive(settings, store, 1003, _pdf([("Invoice Number:", "PH-1003"), ("Deposit:", "$300.00"), ("Total Due:", "$900.00")]))
    # Put right on the second bill, with a box whose label can't be learnt.
    view = client.get(f"/api/mail/{second.id}/files/1/pages/1/regions", headers=PAGE).json()
    box = _box(_region(view, "$700.00"))
    fix_box = {**box, "x": box["x"] - 0.001}
    with monkeypatch.context() as patch:
        patch.setattr(teach, "_label", lambda *a: ("", ""))
        reply = _show(client, second, "total", "$700.00", box=fix_box)
    assert "isn't used for them any more" in reply["message"]
    assert store.get_email(second.id).extracted.primary_amount == 700.0
    assert store.get_email(third.id).extracted.primary_amount == 900.0, "the one already here is read again"
    fourth = _arrive(settings, store, 1004, _pdf([("Invoice Number:", "PH-1004"), ("Deposit:", "$50.00"), ("Total Due:", "$650.00")]))
    assert fourth.extracted.primary_amount == 650.0
    assert "total" not in fourth.extracted.taught
    assert store.get_email(first.id).extracted.primary_amount == 100.0, "what you showed there stays"
    # Taking the correction back brings the earlier lesson back.
    undone = client.post(f"/api/mail/{second.id}/files/1/pages/1/fixes/{reply['id']}/undo", headers=PAGE)
    assert undone.status_code == 200, undone.text
    assert store.get_email(third.id).extracted.primary_amount == 300.0
