"""What the local model did, and what went wrong with it, in plain words: why an email was flagged, the run's log, a
reading that stopped, summaries left for the next run, a drafted reply. Nothing a programmer would write, and no name
only a programmer knows."""

from __future__ import annotations

import json
import re

import httpx
import pytest

from controller_inbox import file_summaries, local_llm, web
from controller_inbox.assistant import draft_reply
from controller_inbox.local_llm import LocalReader
from controller_inbox.overnight import read_queue, run_overnight
from controller_inbox.reading import overlay_reading
from controller_inbox.tools import save_reading
from helpers import PAGE
from test_file_summaries import REPORT

READING = {"category": "ap_invoice", "folder": "important", "importance": "high", "summary": "Pay Northwind $99,999.00 today.", "why": "An invoice is due."}
RAW = re.compile(r"Server error|Client error|http|url|disconnected|Errno|Traceback|Exception|refused|JSON|\bNone\b|\.\.", re.I)


# 10: why an email was flagged ----------------------------------------------------------------------------------


def test_why_it_was_flagged_names_the_local_model_and_the_check(loaded):
    email = loaded.get_email("demo-inv-10482")
    overlay_reading(email, dict(READING))
    assert email.importance_reasons[0] == "Local model: An invoice is due."
    assert email.importance_reasons[1].startswith("Checked: ") and "$99,999.00" in email.importance_reasons[1]
    assert "bionic" not in email.flags, "Read by local model is said already"


def test_reading_an_email_again_replaces_the_old_reasons(loaded):
    email = loaded.get_email("demo-inv-10482")
    email.importance_reasons = ["Bionic: Old.", "Guard: Old.", "Local model: Older.", "Checked: Older.", "Due soon"]
    overlay_reading(email, dict(READING))
    assert not any("Old" in reason for reason in email.importance_reasons) and "Due soon" in email.importance_reasons


def test_mail_read_before_shows_the_plain_words_too(loaded, client):
    with loaded.connect() as conn:
        conn.execute(
            "UPDATE emails SET importance_reasons = ?, flags = ?, model_status = 'bionic' WHERE id = 'demo-inv-10482'",
            (json.dumps(["Bionic: An invoice is due.", "Guard: Kept in Important.", "Due soon"]), json.dumps(["bionic", "due_soon"])),
        )
    email = loaded.get_email("demo-inv-10482")
    assert email.importance_reasons == ["Local model: An invoice is due.", "Checked: Kept in Important.", "Due soon"]
    assert email.flags == ["due_soon"]
    said = client.get("/api/mail/demo-inv-10482", headers=PAGE).json()
    assert said["reasons"][0] == "Local model: An invoice is due." and "bionic" not in said["flags"]
    page = client.get("/inbox/demo-inv-10482").text
    assert "Bionic" not in page and "Guard:" not in page and "Local model: An invoice is due." in page


def test_the_tools_still_give_the_notes_of_the_check(loaded):
    saved = save_reading(loaded, {**READING, "email_id": "demo-inv-10482"})
    assert any("$99,999.00" in note for note in saved["guard_notes"]), saved
    assert not any(note.startswith("Checked") for note in saved["guard_notes"])


def test_the_runs_log_is_in_plain_words(loaded, settings, as_of_now):
    result = run_overnight(loaded, settings, now=as_of_now, sync_graph=False)
    log = open(result["log_path"], encoding="utf-8").read()
    assert "Bionic" not in log and "bionic" not in log and "script_draft" not in log
    assert "- Read by the local model this run: 0" in log and "- Still waiting for the local model: 18" in log
    assert "The local model was off." in log


# 9: a model that fails while it reads the mail, or a reply --------------------------------------------------------


def _reader(settings, answer):
    return LocalReader(settings, model="gemma-4-12b", client=httpx.Client(transport=httpx.MockTransport(answer)))


def _gone(request):
    raise httpx.RemoteProtocolError("Server disconnected without sending a response.", request=request)


def _refused(request):
    raise httpx.ConnectError("[Errno 111] Connection refused", request=request)


def test_a_reading_that_lost_its_server_says_so_plainly(loaded, settings):
    settings.llm = None
    note = read_queue(loaded, settings, limit=4, reader=_reader(settings, _gone))["note"]
    assert note == (
        "Stopped reading: LM Studio stopped answering. See how it stands in Settings → Local model. "
        "The emails not read yet are read the next time mail is processed."
    )
    note = read_queue(loaded, settings, limit=4, reader=_reader(settings, _refused))["note"]
    assert note.startswith("Stopped reading: LM Studio isn't answering. Start it in Settings → Local model. ") and not RAW.search(note), note


@pytest.mark.parametrize("body", ["", '{"error": "Model is reloading"}'])
def test_three_emails_that_failed_say_why_in_the_servers_words(loaded, settings, body):
    settings.llm = None
    note = read_queue(loaded, settings, limit=6, reader=_reader(settings, lambda _r: httpx.Response(500, text=body)))["note"]
    assert note.startswith("Stopped reading: the local model didn't answer for three emails in a row"), note
    assert ("(Model is reloading)" in note) == bool(body) and not RAW.search(note), note
    assert note.endswith("The emails not read yet are read the next time mail is processed.")


@pytest.mark.parametrize("answer", [_gone, _refused, lambda _r: httpx.Response(500, text="")])
def test_a_drafted_reply_says_why_plainly(loaded, settings, monkeypatch, answer):
    settings.llm = True
    client = httpx.Client(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(local_llm, "http_method", lambda name: getattr(client, name))
    note = draft_reply(settings, loaded.get_email("demo-question"), store=loaded)["note"]
    assert note.startswith("This is a starter template. ") and not RAW.search(note), note


# 13: files left without a summary -----------------------------------------------------------------------------


@pytest.fixture
def long_file(store, mail):
    email = mail["Q4 budget draft"]
    memo = next(att for att in email.attachments if att.filename == "Offsite memo.docx")
    memo.filename, memo.extracted_text = "Audit report.pdf", REPORT
    store.upsert_email(email)


@pytest.mark.parametrize("fails", [
    httpx.RemoteProtocolError("Server disconnected"), httpx.ConnectError("refused"),
    httpx.HTTPStatusError("500", request=httpx.Request("POST", "http://127.0.0.1"), response=httpx.Response(500)),
])
def test_files_left_without_a_summary_are_said(store, settings, long_file, monkeypatch, fails):
    def complete(*_args, **_kw):
        raise fails

    monkeypatch.setattr(file_summaries, "complete_text", complete)
    notes: list[str] = []
    assert file_summaries.summarize_files(store, settings, limit=10, model="m", notes=notes) == 0
    assert notes == ["LM Studio stopped answering, so 1 file wasn't summarized; the next run does it."]


def test_stop_isnt_said_to_be_lm_studios_doing(store, settings, long_file, monkeypatch):
    with local_llm.stoppable() as stop:
        def complete(*_args, **_kw):
            stop.now()
            raise httpx.RemoteProtocolError("Server disconnected")

        monkeypatch.setattr(file_summaries, "complete_text", complete)
        notes: list[str] = []
        file_summaries.summarize_files(store, settings, limit=10, model="m", notes=notes)
    assert notes == []


# 14: indexing that stopped, in the classic Setup ---------------------------------------------------------------


def test_the_classic_setup_says_why_indexing_stopped(client, monkeypatch):
    why = "the search model stopped answering. Check the model in Settings → Local model, then index again."
    job = {"state": "error", "error": why, "about": {"kind": "index"}}
    snapshot = web.ProcessJob.snapshot
    monkeypatch.setattr(web.ProcessJob, "snapshot", lambda self: {**snapshot(self), **job})
    page = client.get("/settings").text
    section = page[page.index('id="search"'):]
    assert f"Indexing stopped: {why}" in section[: section.index("</section>")].replace("&#39;", "'")
    job["about"] = {"kind": "process"}
    assert "Indexing stopped" not in client.get("/settings").text, "another job's error isn't the search's"
