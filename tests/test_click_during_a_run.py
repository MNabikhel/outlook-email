"""What the user clicks while CloseDesk is reading, filing or checking mail stays: a run saves what it worked out only on
the email as it was when it began, and otherwise works it out again."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from controller_inbox import cost_codes, fraud, learn, overnight, pipeline, services, teach
from controller_inbox.fraud import attachments_locked
from controller_inbox.models import Changed, RawAttachment
from controller_inbox.reading import apply_bionic_reading
from helpers import PAGE
from test_undo_as_it_was import ASKS, BILL, NOW, READING, _mail, _open


def _meanwhile(monkeypatch, module, name, click):
    """The first time ``module.name`` is called, ``click`` happens before it answers."""
    real, clicked = getattr(module, name), []

    def slow(*args, **kwargs):
        out = real(*args, **kwargs)
        if not clicked:
            clicked.append(1)
            click()
        return out

    monkeypatch.setattr(module, name, slow)
    return clicked


def _codes(settings, *more):
    book = Workbook()
    book.active.append(["Cost Code", "Description"])
    for row in [*((f"50{n:02d}.100", f"Material group {n} steel concrete {n * 7}") for n in range(20)), *more]:
        book.active.append(list(row))
    path = cost_codes.workbook_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    cost_codes._cache.clear()


def _bill(store, settings, n):
    text = f"VENDOR {n} STEEL\nINVOICE\nInvoice Number: RS-{4000 + n}\nRebar and steel for Reno\nTotal $1,2{n + 10}.00\n".encode()
    file = RawAttachment(id="a1", filename=f"RS-{n}.txt", content_type="text/plain", size_bytes=len(text), content=text)
    return _mail(store, settings, f"m{n}", f"Invoice RS-{4000 + n}", "Please find our invoice attached.", sender=f"ar@v{n}.com", files=[file])


def test_a_cost_code_chosen_while_the_codes_are_checked_stays(store, settings, monkeypatch):
    _codes(settings)
    for n in range(3):
        _bill(store, settings, n)
    _codes(settings, ("9999.001", "New one steel"))
    ids = store.ap_invoice_ids(unconfirmed=True)
    assert len(ids) == 3
    _meanwhile(monkeypatch, cost_codes, "suggest", lambda: services.code_invoice(store, settings, ids[-1], ["5000.100"]))
    cost_codes.refresh_if_changed(store, settings)
    coding = store.cost_coding(ids[-1])
    assert coding["status"] == "confirmed" and [item["code"] for item in coding["codes"]] == ["5000.100"] and coding["decided_at"]


def test_an_invoice_reported_while_its_code_is_worked_out_gets_none(store, settings, monkeypatch):
    _codes(settings)
    _bill(store, settings, 1)
    _codes(settings, ("9999.001", "New one steel"))
    _meanwhile(monkeypatch, cost_codes, "suggest", lambda: services.fraud_verdict(store, settings, "m1", "fraud", now=NOW))
    cost_codes.refresh_if_changed(store, settings)
    assert attachments_locked(store.get_email("m1")) and store.cost_coding("m1") is None


def test_confirm_confirms_the_code_the_page_showed(client, loaded, settings):
    """The check can suggest another code between the page being drawn and the press on Confirm."""
    _codes(settings)
    _bill(loaded, settings, 1)
    code = lambda number: {"code": number, "description": "", "source": "", "where": "", "evidence": ""}  # noqa: E731
    for press in (lambda: client.post("/api/mail/m1/coding", json={"shown": ["5003.100"]}, headers=PAGE),
                  lambda: client.post("/inbox/m1/coding/confirm", data={"shown": "5003.100"}, follow_redirects=False)):
        with loaded.connect() as conn:
            conn.execute("DELETE FROM cost_codings")
        loaded.save_cost_coding("m1", status="suggested", codes=[code("5007.100")], signature="x")
        assert press().status_code in (200, 303)
        coding = loaded.cost_coding("m1")
        assert coding["status"] == "confirmed" and [item["code"] for item in coding["codes"]] == ["5003.100"]


def test_a_category_corrected_while_the_senders_mail_is_filed_again_stays(store, settings, monkeypatch):
    _mail(store, settings, "a", sender="dana@vendor.com")
    services.fraud_verdict(store, settings, "a", "fraud", now=NOW)
    clicked = _meanwhile(
        monkeypatch, pipeline, "_classify", lambda: services.correct_category(store, settings, "a", "newsletter", "It is a newsletter", now=NOW)
    )
    fraud.set_domain_trust(store, settings, "vendor.com", now=NOW)
    services.fraud_verdict(store, settings, "a", "safe", now=NOW)
    email = store.get_email("a")
    assert clicked and email.category.value == "newsletter" and email.model_status == "corrected"


def test_an_email_reported_while_its_caution_is_worked_out_stays_held(store, settings, monkeypatch):
    email = _mail(store, settings, "a", "Invoice RS-4001", BILL.format("4001", "October 20, 2026"), sender="ar@redline.com")
    _meanwhile(monkeypatch, pipeline, "_classify", lambda: services.fraud_verdict(store, settings, "a", "fraud", now=NOW))
    fraud.refile_checked(store, settings, email, now=NOW)
    now = store.get_email("a")
    assert attachments_locked(now) and "fraud_confirmed" in now.flags and store.fraud_check("a")["level"] == "high"


@pytest.mark.parametrize("click", ["corrected", "reported"])
def test_a_reading_that_ends_as_you_click_doesnt_undo_the_click(store, settings, monkeypatch, click):
    """Process new mail checks the email again after the model answered; a click between that and the save was lost."""
    _mail(store, settings, "a")

    class Reader:
        model, stopped = "m", False
        stats = SimpleNamespace(typical_seconds=1.0, read=0, failed=0, stopped_reason="", last_error="", too_slow=False, none_read=lambda settings: "")

        def read(self, packet):
            return READING

    def act():
        if click == "corrected":
            services.correct_category(store, settings, "a", "newsletter", "It is a newsletter", now=NOW)
        else:
            services.fraud_verdict(store, settings, "a", "fraud", now=NOW)

    clicked = _meanwhile(monkeypatch, overnight, "overlay_reading", act)
    result = overnight.read_queue(store, settings.model_copy(update={"llm_mode": "off"}), now=NOW, reader=Reader())
    email = store.get_email("a")
    assert clicked and result["read_ids"] == []
    assert (email.category.value, email.model_status) == ("newsletter", "corrected") if click == "corrected" else attachments_locked(email)


def test_a_verdict_given_while_a_reading_is_saved_keeps_both(store, settings, monkeypatch):
    _mail(store, settings, "a")
    _meanwhile(monkeypatch, fraud, "trust_context", lambda: apply_bionic_reading(store, "a", READING, settings.tz))
    services.fraud_verdict(store, settings, "a", "safe", now=NOW)
    email = store.get_email("a")
    assert "fraud_cleared" in email.flags and email.model_status == "bionic" and email.summary.startswith("Dana asks you")


def test_a_correction_given_while_the_email_is_filed_again_is_saved_once(store, settings, monkeypatch):
    _mail(store, settings, "a")
    _meanwhile(monkeypatch, learn, "extract_actions", lambda: apply_bionic_reading(store, "a", READING, settings.tz))
    services.correct_category(store, settings, "a", "payment_instruction_change", "It asks for new bank details", now=NOW)
    email = store.get_email("a")
    assert attachments_locked(email) and email.model_status == "corrected"
    assert len(store.list_corrections()) == 1 and len(store.fraud_log(events=("marked_fraud",))) == 1


def test_an_email_reported_while_a_field_is_shown_on_its_page_stays_held(store, settings):
    """Teach a field reads the page first, which can take a while, and then saved the email as it was before."""
    text = b"REDLINE STEEL\nINVOICE\nInvoice Number: RS-4001\nContract total $9,999.00\nNow asked $1,234.00\nDue Date: 10/20/2026\n"
    file = RawAttachment(id="a1", filename="RS-4001.txt", content_type="text/plain", size_bytes=len(text), content=text)
    before = _mail(store, settings, "a", "Invoice RS-4001", "Please find our invoice attached.", sender="ar@redline.com", files=[file])
    services.fraud_verdict(store, settings, "a", "fraud", now=NOW)
    teach.teach_file(store, settings, before, 1, "total", "1234.00", label="Now asked")
    email = store.get_email("a")
    assert attachments_locked(email) and "fraud_confirmed" in email.flags
    assert email.extracted.primary_amount == 1234.0, "and the field is taught"


def test_a_category_corrected_while_another_copy_is_read_stays(store, settings, monkeypatch):
    _mail(store, settings, "a")
    _meanwhile(monkeypatch, pipeline, "_classify", lambda: services.correct_category(store, settings, "a", "newsletter", "It is a newsletter", now=NOW))
    _mail(store, settings, "a", body=ASKS + "\n")
    email = store.get_email("a")
    assert (email.category.value, email.model_status) == ("newsletter", "corrected")


@pytest.mark.parametrize("status", ["done", "open"])
def test_a_task_ticked_or_opened_while_its_email_is_read_stays_so(store, settings, status):
    email = _mail(store, settings, "a")
    task = email.actions[0]
    if status == "open":
        services.set_task_status(store, settings, task.id, "done", NOW.date())
        email = store.get_email("a")
    services.set_task_status(store, settings, task.id, status, NOW.date())
    store.upsert_email(email)  # as it was read before the click
    assert next(item for item in store.get_email("a").actions if item.id == task.id).status.value == status


def test_an_email_brought_back_while_it_is_read_has_its_tasks_open(store, settings):
    _mail(store, settings, "a")
    open_before = _open(store, "a")
    store.set_later("a", "2026-09-28")
    email = store.get_email("a")
    store.set_later("a", "")
    store.upsert_email(email)
    assert _open(store, "a") == open_before


def test_a_save_that_would_undo_a_click_is_refused_and_changes_nothing(store, settings):
    email = _mail(store, settings, "a")
    services.fraud_verdict(store, settings, "a", "fraud", now=NOW)
    now = store.get_email("a")
    with pytest.raises(Changed):
        store.upsert_email(email, unless_changed=True)
    assert store.get_email("a") == now
    now.flags.append("x")
    store.upsert_email(now, unless_changed=True)
    now.flags.append("y")
    store.upsert_email(now, unless_changed=True)  # saved by its own hand since: not a change by another
    assert store.get_email("a").flags[-2:] == ["x", "y"]


def test_confirming_a_code_no_longer_in_the_workbook_says_so(client, loaded, settings):
    """The workbook was changed since the page was drawn: the code shown is neither confirmed nor swapped for another."""
    _codes(settings)
    _bill(loaded, settings, 1)
    before = loaded.cost_coding("m1")
    said = client.post("/api/mail/m1/coding", json={"shown": ["7777.700"]}, headers=PAGE)
    assert said.status_code == 400 and "7777.700" in said.text
    assert loaded.cost_coding("m1") == before and before["status"] != "confirmed"
