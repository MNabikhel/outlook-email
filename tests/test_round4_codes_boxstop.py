"""A box with no label doesn't drop a good lesson, and Stop hangs up on a request the local model is stuck on."""

from __future__ import annotations

import threading
import time

import pytest

from controller_inbox import agent, local_llm, overnight, services, teach, vision, web
from controller_inbox.folder_mail import ingest_folder
from controller_inbox.web_common import NOTICES
from helpers import PAGE
from msgfactory import write_msg
from test_round4_codes_model_server import _server
from test_round4_codes_taught import _arrive, _first, _pdf, _second, _show, client  # noqa: F401
from test_teach_and_preview import _box, _region
from test_vision import _ingest_scan


def _no_label_box(client, email, words, monkeypatch):  # noqa: F811
    view = client.get(f"/api/mail/{email.id}/files/1/pages/1/regions", headers=PAGE).json()
    box = _box(_region(view, words))
    with monkeypatch.context() as patch:
        patch.setattr(teach, "_label", lambda *a: ("", ""))
        return _show(client, email, "total", words, box={**box, "x": box["x"] - 0.001})


def test_a_one_off_total_with_no_label_keeps_the_label_taught_before(client, settings, store, monkeypatch):  # noqa: F811
    first = _arrive(settings, store, 1001, _first())
    _show(client, first, "total", "$500.00")
    second = _arrive(settings, store, 1002, _pdf([("Invoice Number:", "PH-1002"), ("Deposit:", "$200.00"), ("Total Due:", "$700.00"), ("", "$630.00")]))
    assert second.extracted.taught["total"]["label"].startswith("Total Due")
    reply = _no_label_box(client, second, "$630.00", monkeypatch)
    assert "are still read after “Total Due" in reply["message"] and "isn't used" not in reply["message"], reply
    assert store.get_email(second.id).extracted.primary_amount == 630.0
    third = _arrive(settings, store, 1003, _pdf([("Invoice Number:", "PH-1003"), ("Deposit:", "$50.00"), ("Total Due:", "$900.00")]))
    assert third.extracted.taught["total"]["label"].startswith("Total Due") and third.extracted.primary_amount == 900.0


def _waiting(settings, store, count=2):
    settings.ensure_data_dir()
    for n in range(count):
        write_msg(settings.inbox_incoming / f"{n}.msg", f"Question {n}", "Can you approve the order by Friday?",
                  sender_email="pat@example.com", message_id=f"<{n}@example.com>")
    ingest_folder(store, settings)
    return [email.id for email in store.list_emails(model_status="script_draft")]


def _stuck(asked: threading.Event, closed: threading.Event, started: bool):
    def post(handler):
        if started:  # a reply begun and then nothing more
            handler.send_response(200)
            handler.send_header("Content-Type", "text/event-stream")
            handler.end_headers()
            handler.wfile.write(b'data: {"choices": [{"delta": {"content": "{"}}]}\n\n')
            handler.wfile.flush()
        asked.set()
        handler.connection.settimeout(20)
        try:
            hung_up = not handler.rfile.read(1)  # returns once CloseDesk closes the connection
        except ConnectionError:  # closed with some of the reply not read yet: Windows says "reset"
            hung_up = True
        if hung_up:
            closed.set()

    return post


def _wait_until(check, seconds=15):
    ends = time.monotonic() + seconds
    while not check() and time.monotonic() < ends:
        time.sleep(0.05)
    assert check()


@pytest.mark.parametrize("started", [False, True])
def test_stop_hangs_up_on_a_stuck_reading_and_the_email_waits(settings, store, started):
    ids = _waiting(settings, store)
    asked, closed, job = threading.Event(), threading.Event(), web.ProcessJob()
    with _server(settings, post=_stuck(asked, closed, started)):
        assert services.start_processing(store, settings, job) == "processing"
        assert asked.wait(15)
        assert job.snapshot()["stage"] == "reading" and job.snapshot()["can_stop"]
        assert services.stop_processing(job) == "stopping-model" and "next run" in NOTICES["stopping-model"]
        _wait_until(lambda: job.snapshot()["state"] != "running")
        assert closed.wait(5)
    result = job.snapshot()["result"]
    assert result["read_by_bionic"] == 0 and not result["model_note"] and not result["model_read_none"], result
    assert sorted(e.id for e in store.list_emails(model_status="script_draft")) == sorted(ids)
    assert not overnight._unread(store), "not held against the email: read in its turn next time"


def test_a_slow_reply_is_waited_for_when_nobody_presses_stop(settings, store):
    _waiting(settings, store, 1)
    job = web.ProcessJob()

    def post(handler):
        time.sleep(1.5)
        handler.send(200, {"choices": [{"message": {"content": '{"category":"fyi","folder":"informational","importance":"low","summary":"Read.","actions":[]}'},
                                        "finish_reason": "stop"}]})

    with _server(settings, post=post):
        services.start_processing(store, settings, job)
        _wait_until(lambda: job.snapshot()["state"] != "running")
    assert job.snapshot()["result"]["read_by_bionic"] == 1


def test_a_step_inside_a_chat_answer_leaves_its_stop_in_charge():
    answer = local_llm.HangUp()
    with local_llm.hanging_up(answer), local_llm.stoppable() as handle:
        assert handle is answer


def test_a_page_cut_off_by_stop_is_not_kept(settings, store, monkeypatch):
    """A server that ends its reply by closing: what had arrived when Stop closed it is half a page."""
    email = _ingest_scan(store, settings, monkeypatch)
    att = email.attachments[0]
    data = agent.original_file(settings, email, att).read_bytes()
    monkeypatch.setattr(vision, "reading_model", lambda _s: "stand-in")
    monkeypatch.setattr(vision, "load_for_reading", lambda *_a: "")
    asked, job = threading.Event(), web.ProcessJob()

    def post(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        handler.wfile.write(b'data: {"choices": [{"delta": {"content": "Balance sheet\\nCash 1,000\\n"}}]}\n\n')
        handler.wfile.flush()
        asked.set()
        handler.connection.settimeout(20)
        handler.rfile.read(1)

    got = []
    with _server(settings, post=post):
        assert job.start(lambda progress: got.append(vision.read_pages(store, settings, email, att, data, [1])))
        assert asked.wait(15)
        time.sleep(0.5)  # the first words have arrived
        job.request_stop()
        _wait_until(lambda: job.snapshot()["state"] != "running")
    assert got and got[0].stopped and not got[0].pages, got
    assert not store.page_readings(att.id, att.sha256)


@pytest.mark.parametrize("label,slip,total", [("Subtotal:", "$400.00", "Total:"), ("Deposit:", "$400.00", "Balance:")])
def test_a_slip_put_right_by_a_box_with_no_label_doesnt_move_later_totals(client, settings, store, monkeypatch, label, slip, total):  # noqa: F811
    first = _arrive(settings, store, 1001, _pdf([("Invoice Number:", "PH-1001"), (label, slip), ("Total Due:", "$440.00")]))
    _show(client, first, "total", slip)
    second = _arrive(settings, store, 1002, _pdf([("Invoice Number:", "PH-1002"), (label, "$600.00"), ("", "$660.00")]))
    reply = _no_label_box(client, second, "$660.00", monkeypatch)
    assert "isn't used for them any more" in reply["message"], reply
    third = _arrive(settings, store, 1003, _pdf([("Invoice Number:", "PH-1003"), (label, "$700.00"), (total, "$800.00")]))
    assert "total" not in third.extracted.taught and third.extracted.primary_amount != 700.0


@pytest.mark.parametrize("stage", ["updating", "importing", "scans", "rereading", "loading"])
def test_stop_before_the_reading_means_the_model_reads_none_of_this_run(settings, store, monkeypatch, stage):
    ids = _waiting(settings, store)
    write_msg(settings.inbox_incoming / "new.msg", "Question new", "Can you approve the order by Friday?",
              sender_email="pat@example.com", message_id="<new@example.com>")
    job, asked = web.ProcessJob(), []
    real_scans, real_reread, real_load = overnight._rest_of_scans, overnight.reread_attachments, overnight.model_choice.ready_to_read
    if stage in ("updating", "importing"):
        real = getattr(overnight, "list_rereads" if stage == "updating" else "ingest_folder")

        def stop_then(*args, **kwargs):
            job.request_stop()
            return real(*args, **kwargs)

        monkeypatch.setattr(overnight, "list_rereads" if stage == "updating" else "ingest_folder", stop_then)
    elif stage == "scans":
        monkeypatch.setattr(overnight, "_rest_of_scans", lambda *a: (job.request_stop(), real_scans(*a))[1])
    elif stage == "rereading":
        monkeypatch.setattr(overnight, "reread_attachments", lambda *a, **k: (job.request_stop(), real_reread(*a, **k))[1])
    else:
        monkeypatch.setattr(overnight.model_choice, "ready_to_read", lambda *a: (job.request_stop(), real_load(*a))[1])

    def post(handler):
        asked.append(handler.path)
        handler.send(200, {"choices": [{"message": {"content": '{"category":"fyi","folder":"informational","importance":"low","summary":"Read.","actions":[]}'},
                                        "finish_reason": "stop"}]})

    with _server(settings, post=post):
        assert services.start_processing(store, settings, job) == "processing"
        _wait_until(lambda: job.snapshot()["state"] != "running")
        result = job.snapshot()["result"]
        assert not job.snapshot()["error"] and not asked, (asked, job.snapshot())
        assert result["read_by_bionic"] == 0 and result["stop_note"].startswith("You clicked Stop."), result
        assert "didn't read" in result["stop_note"]
        assert set(ids) <= {e.id for e in store.list_emails(model_status="script_draft")}
        assert "local model was off" not in open(result["log_path"], encoding="utf-8").read()
        # Stop doesn't stick to the next run.
        monkeypatch.undo()
        assert services.start_processing(store, settings, job) == "processing"
        _wait_until(lambda: job.snapshot()["state"] != "running")
    result = job.snapshot()["result"]
    assert result["read_by_bionic"] == 3 and not result["stop_note"], result


def test_stop_during_a_sync_means_the_model_reads_nothing(settings, store, monkeypatch):
    _waiting(settings, store)
    monkeypatch.setattr(overnight, "_sync_outlook", lambda *a, **k: {"new": 2})
    monkeypatch.setattr("controller_inbox.outlook_sync.changed", lambda _report: True)
    asked = []
    with _server(settings, post=lambda handler: asked.append(handler.path)):
        result = overnight.outlook_run(store, settings, should_stop=lambda: True)
    assert not asked and result["read_by_bionic"] == 0 and "didn't read 2" in result["stop_note"], result
