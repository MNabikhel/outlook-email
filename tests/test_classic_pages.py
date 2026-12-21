"""What the classic pages say and count, without a browser: Done and what an Undo puts back, one number for what needs
you, "Find in this file", and plain words for what the local model did."""

from __future__ import annotations

import re
import threading
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from controller_inbox import documents, later, services, web
from controller_inbox.digest import build_digest
from controller_inbox.models import AttachmentRecord, DocumentType
from helpers import PAGE

TODAY = date(2026, 9, 22)


@pytest.fixture
def client(settings, loaded):
    app = web.create_app(settings, loaded)
    with TestClient(app, headers=PAGE, follow_redirects=False) as client:
        yield client


def _page(client, path):
    """A page's text as it is read: its apostrophes and quotes unescaped."""
    return client.get(path).text.replace("&#39;", "'").replace("&#34;", '"')


def _statuses(store, email_id):
    return [action.status.value for action in store.get_email(email_id).actions]


# Done, and what Undo puts back ----------------------------------------------------------------------------------


def test_done_goes_back_saying_how_many_tasks_were_closed_with_the_email(client, loaded):
    tasks = _statuses(loaded, "demo-tax").count("open")
    assert tasks > 1
    done = client.post("/inbox/demo-tax/done?next=/folder/important%3Flimit%3D400%23mail-demo-pbc")
    assert done.headers["location"] == f"/folder/important?limit=400&closed={tasks}#mail-demo-pbc"
    # Said once: a form on the page that says it doesn't carry it on, and undoing it says nothing of the kind.
    page = client.get(f"/folder/important?closed={tasks}").text
    assert "closed=" not in page
    undone = client.post(f"/inbox/demo-tax/done?undo=1&next=/folder/important%3Fclosed%3D{tasks}")
    assert undone.headers["location"] == "/folder/important"
    assert client.post("/inbox/demo-newsletter/done?next=/").headers["location"] == "/", "it had no open task"


def test_undo_puts_an_email_back_where_done_took_it_from(client, loaded):
    # Put away until a day, then marked done from Bills to pay or its own page: Undo puts it away again.
    later.put_away(loaded, "demo-tax", "2026-09-28", TODAY)
    before = _statuses(loaded, "demo-tax")
    client.post("/inbox/demo-tax/done?next=/bills")
    assert loaded.later_day("demo-tax") == "" and set(_statuses(loaded, "demo-tax")) == {"done"}
    client.post("/inbox/demo-tax/done?undo=1&next=/bills")
    assert not loaded.is_done("demo-tax") and loaded.later_day("demo-tax") == "2026-09-28"
    assert _statuses(loaded, "demo-tax") == before
    # One that had come back says so on Today again, and one that was never put away isn't.
    loaded.set_later("demo-tax", "", back="2026-09-22")
    loaded.set_done("demo-tax", True)
    loaded.set_done("demo-tax", False)
    assert loaded.back_days()["demo-tax"] == "2026-09-22" and loaded.later_day("demo-tax") == ""
    loaded.set_done("demo-pbc", True)
    loaded.set_done("demo-pbc", False)
    assert loaded.later_day("demo-pbc") == "" and "demo-pbc" not in loaded.back_days()


def test_show_200_more_goes_on_from_the_last_row_shown(client, loaded):
    base = replace(loaded.get_email("demo-newsletter"), folder="important", attachments=[], actions=[])
    for i in range(230):
        loaded.upsert_email(replace(base, id=f"row-{i:03}", subject=f"Row {i:03}", importance_score=99 - i // 3))
    page = client.get("/folder/important?notice=corrected").text
    last = re.findall(r'<tr [^>]*id="(mail-[^"]+)"', page)[-1]
    more = re.search(r'<a href="([^"]+)">Show 200 more', page).group(1)
    assert more == f"/folder/important?limit=400#{last}"
    assert f'id="{last}"' in client.get("/folder/important?limit=400").text


# Find in this file --------------------------------------------------------------------------------------------------


# What is typed, and the lines it finds. The workspace's reader finds the same (test_classic_pages_browser.py).
LINES = [
    "Total 12,850.00 due", "Total 12850", "Total $12,850.75", "112,850.00", "INV-128501", "12.850,00 EUR",
    "net terms 30 days", "Terms: Net 30", "harbor | packaging", "-450.5", "450.50", "450.55", "c++ (beta)",
]
FINDS = [
    ("12850", True, [0, 1, 2, 4, 5]),  # figures alone: also part of an invoice's number
    ("12,850", True, [0, 1, 2, 5]),
    ("$12,850.00", True, [0, 1, 5]),
    ("12850.00", True, [0, 1, 5]),
    ("net 30", True, [7]),  # as typed, before every word of it
    ("days net", False, [6]),
    ("HARBOR  packaging", True, [8]),
    ("(450.50)", True, [9, 10]),
    ("C++ (", True, [12]),
    ("part 3", True, [2]),  # a section's name
    ("3", True, [6, 7]),  # but figures alone aren't its name
    ("remittance", True, []),
    ("no such words", False, []),
]


@pytest.mark.parametrize("typed, whole, hits", FINDS)
def test_find_in_a_file_finds_what_was_typed_and_nothing_else(typed, whole, hits):
    parts = [documents.Part(f"part {i}", line) for i, line in enumerate(LINES, start=1)]
    found = documents.find_in_parts(parts, typed)
    assert (found.whole, found.hits) == (whole, hits)
    assert all("".join(piece for piece, _ in found.pieces(line)) == line for line in LINES)


def test_nothing_typed_finds_nothing():
    assert documents.find_in_parts([documents.Part("part 1", "text")], "  ") is None


@pytest.mark.parametrize(
    "note",
    [
        documents.STOPPED, "[240 more rows not shown; ask for a range such as rows 1001–1200.]", "[More slides not shown.]",
        "[The workbook has 44 sheets; CloseDesk read the first 40.]", "[CloseDesk read the first 300 of 412 pages.]",
        documents._columns_left_out(61, 80), documents._columns_left_out(61, 80, workbook=False),
    ],
)
def test_a_file_not_read_to_its_end_says_so(note):
    assert documents.read_in_part(f"[page 1]\nInvoice\n{note}\n")
    assert not documents.read_in_part("[page 1]\nInvoice [see 3 more rows not shown]\n")


def _with_file(store, text, name="ledger.csv", id="demo-newsletter"):
    att = AttachmentRecord(id=f"{id}:{name}", email_id=id, filename=name, content_type="text/csv", size_bytes=2_000, extracted_text=text, sha256="b" * 64, document_type=DocumentType.OTHER, document_confidence=0.5)
    store.upsert_email(replace(store.get_email(id), attachments=[att]))


def test_the_file_page_counts_every_section_and_marks_what_it_found(client, loaded):
    pages = [f"[page {i}]\nLedger page {i}\n" + ("Harbor 12,850.00\n" if i % 2 else "Other 77.10\n") for i in range(1, 41)]
    _with_file(loaded, "\n".join(pages), name="ledger.pdf")
    page = _page(client, "/inbox/demo-newsletter/files/1?q=12850")
    assert "“12850” is in 20 of 40 sections, marked below." in page
    assert page.count(">12,850.00</mark>") == 20 and page.count('id="found"') == 1
    assert page.count('class="panel file-part hit"') == 20
    # A find, not a search by meaning: a word of what was typed isn't enough.
    assert "“12850 remittance” isn't in this file." in _page(client, "/inbox/demo-newsletter/files/1?q=12850+remittance")
    assert "No section has “12,850 harbor” as you typed it. 20 of 40 have all its words" in client.get("/inbox/demo-newsletter/files/1?q=12%2C850+harbor").text
    assert "wasn't read to its end" not in page
    # What is marked is what the file says, never markup of its own.
    _with_file(loaded, "[page 1]\n<b>Harbor</b> & co\n")
    assert '&lt;b&gt;<mark class="found" id="found">Harbor</mark>&lt;/b&gt; &amp; co' in _page(client, "/inbox/demo-newsletter/files/1?q=harbor")


def test_a_find_in_a_file_read_in_part_says_there_may_be_more(client, loaded):
    _with_file(loaded, f'[sheet "GL" A1:C4000]\nA1: Harbor\n[3000 more rows not shown; ask for a range such as rows 1001–1200.]\n{documents.STOPPED}')
    found = _page(client, "/inbox/demo-newsletter/files/1?q=harbor")
    assert "is in this file, marked below. This file wasn't read to its end" in found
    missed = _page(client, "/inbox/demo-newsletter/files/1?q=zenith")
    assert "isn't in the part of this file CloseDesk read. This file wasn't read to its end" in missed
    assert client.get("/api/mail/demo-newsletter/files/1").json()["in_part"] is True
