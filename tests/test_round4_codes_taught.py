"""What a box shown on a file's page teaches the sender's later invoices: a slip or an older lesson must not give an
honest one a wrong due day or total."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from controller_inbox import teach, web
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.models import ExtractedFields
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


def _lesson(now: str, label: str, *, vendor: str = "", **more) -> dict:
    """A taught field as it is kept, for reading the lessons back."""
    anchor = {"label": label, "position": "right" if label else "", "value": "1", **({"vendor": vendor} if vendor else {}), **more}
    return {"kind": "field", "now": now, "anchor": anchor, "attachment_id": "a", "sha256": "s"}


def _labels(*lessons: dict) -> list[str]:
    """The labels in use after these lessons, given oldest first."""
    kept = list(reversed(lessons))
    store = type("Kept", (), {"sender_fixes": lambda self, *a, **k: kept})()
    return [template["label"] for template in teach.templates(store, SENDER)]


def test_a_slip_that_was_itself_put_right_drops_no_good_lesson():
    good = _lesson("total", "Total Due:", vendor="pinehollow")
    slip = _lesson("total", "Deposit:", vendor="pinehollow", overrules="Total Due:", on="pinehollow")
    righted = _lesson("total", "", overrules="Deposit:", on="pinehollow")
    assert _labels(good, slip) == ["Deposit:"]
    assert _labels(good, slip, righted) == ["Total Due:"]


def test_putting_one_vendors_bill_right_keeps_what_another_vendors_taught():
    pine = _lesson("total", "Amount Due", vendor="pinehollow")
    righted = _lesson("total", "", overrules="Amount Due", on="cedarworks")
    assert _labels(pine, righted) == ["Amount Due"]
    same = _lesson("total", "", overrules="Amount Due", on="pinehollow")
    assert _labels(pine, same) == []
    assert _labels(pine, _lesson("total", "", overrules="Amount Due")) == [], "no name at the top to tell by"


def test_the_correction_notes_whose_file_it_was_made_on():
    fields = teach.with_taught(ExtractedFields(), "total", "100.0", by="learnt", label="Deposit:")
    att = type("File", (), {"extracted_fields": fields, "extracted_text": "Pine Hollow Supply LLC\nTotal Due: $700.00"})()
    fix = teach.overruling({"now": "total", "anchor": {"label": "", "value": "700.0"}}, att)
    assert fix["anchor"]["overrules"] == "Deposit:"
    assert fix["anchor"]["on"] == teach.letterhead(att.extracted_text) != ""


@pytest.mark.parametrize("label", ["Tax date:", "Tax point", "Date of issue", "Date of invoice:", "Rechnungsdatum:", "Date de facture :", "Fecha:", "Factuurdatum"])
def test_other_ways_of_saying_when_a_file_was_written(label):
    assert teach.day_written("due_date", label)


@pytest.mark.parametrize("label", ["Date of payment", "Fälligkeitsdatum:", "Date d'échéance", "Fecha de vencimiento", "Vervaldatum", "Tax due date"])
def test_due_date_labels_in_other_words_still_teach(label):
    assert not teach.day_written("due_date", label)
