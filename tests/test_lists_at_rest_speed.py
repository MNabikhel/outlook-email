"""Opening CloseDesk, and a list or a search opened again with nothing changed: what was worked out is used again, and is
worked out anew right after every change. Work is counted rather than timed."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import controller_inbox
from controller_inbox import cost_codes, patterns, services, store as store_module
from controller_inbox.pipeline import ingest_demo
from controller_inbox.store import Store
from controller_inbox.web import create_app


@pytest.fixture
def filled(store, settings):
    ingest_demo(store, settings)
    return store


def _count(monkeypatch, name: str) -> list:
    calls, real = [], getattr(Store, name)

    def counted(self, *args, **kwargs):
        calls.append(args)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Store, name, counted)
    return calls


def test_a_search_looks_the_mail_through_once(filled, settings, monkeypatch):
    client = TestClient(create_app(settings, filled), base_url="http://127.0.0.1:8765")
    looked = []
    real = store_module._word_clause
    monkeypatch.setattr(store_module, "_word_clause", lambda word, match: looked.append(word) or real(word, match))
    ask = lambda: client.get("/api/mail", params={"q": "invoice"}, headers={"X-CloseDesk": "1"}).json()  # noqa: E731
    first = ask()
    assert first["total"] and looked == ["invoice"]
    assert ask() == first and looked == ["invoice"]


def test_a_search_sees_every_change_at_once(filled):
    def found(q="zzyzx"):
        return [email.id for email in filled.list_emails(q=q)], filled.quick_counts(q=q)["all"]

    one, two = [email.id for email in filled.list_emails(limit=2)]
    assert found() == ([], 0)
    with filled.connect() as conn:
        conn.execute("UPDATE emails SET subject = 'About Zzyzx Road' WHERE id = ?", (one,))
    assert found() == ([one], 1)
    # Another program, or another Store on the same database, changes it too.
    with sqlite3.connect(filled.path) as conn:
        conn.execute("UPDATE emails SET body_text = 'See ZZYZX' WHERE id = ?", (two,))
    assert set(found()[0]) == {one, two} and found()[1] == 2
    filled.set_done(one, True)
    assert [email.id for email in filled.list_emails(q="zzyzx", done=False)] == [two]
    assert filled.quick_counts(q="zzyzx", done=False)["all"] == 1
    with sqlite3.connect(filled.path) as conn:
        conn.execute("DELETE FROM emails WHERE id = ?", (two,))
    assert found() == ([one], 1)


def test_counts_and_marks_are_worked_out_again_after_a_change_only(filled, monkeypatch):
    counted, marked = _count(monkeypatch, "_counts"), _count(monkeypatch, "_mail_marker")
    before, mark = filled.counts(), filled.marker()
    assert filled.counts() == before and filled.marker() == mark and len(counted) == len(marked) == 1
    before["total"] = -1  # the caller's own
    assert filled.counts() != before

    one = filled.list_emails(done=False, limit=1)[0].id
    assert one not in filled.done_ids()
    filled.done_ids().add("made up")
    assert "made up" not in filled.done_ids()
    filled.set_done(one, True)
    assert one in filled.done_ids() and filled.marker() != mark and filled.counts() == filled._counts()
    # A mark made on Month-end isn't among what gives the database another word: it is read each time.
    mark = filled.marker()
    with filled.connect() as conn:
        columns = [row for row in conn.execute("PRAGMA table_info(month_marks)")]
        values = [0 if (row["type"] or "").upper().startswith("INT") else "x" for row in columns]
        conn.execute(f"INSERT INTO month_marks VALUES ({', '.join('?' * len(values))})", values)
    assert filled.marker() != mark


TEXTS = [
    None, "", "Harbor Steel", "HARBOR", "Müller GmbH", "MU\u0308LLER", "don\u2019t", "don't", "two\r\nlines here", "two lines", "100% paid", "a_b", "axb", "a\\b",
    "\u212aelvin", "kelvin", "\u0130stanbul", "istanbul", "nul\x00harbor", "harbors", "harborside", "(harbor)", "INV-1,200.00", "1200", "stra\u00dfe", "strasse", "\u017fteel",
]
TERMS = ["har", "harbor", "muller", "müller", "don't", "two lines", "100%", "%", "_", "a_b", "a\\b", "kelvin", "istanbul", "strasse", "steel", "1200", "1,200", '"', "s"]


def test_plain_text_looked_through_by_the_database_itself_finds_the_same(store):
    like = store_module._LIKE
    with store.connect() as conn:
        conn.execute("CREATE TEMP TABLE t (n INTEGER PRIMARY KEY, x TEXT)")
        conn.executemany("INSERT INTO t (x) VALUES (?)", [(text,) for text in TEXTS])
        for typed in TERMS:
            term = store_module._fold(typed)
            spelled = [store_module._contains(one).replace(" ", "_") for one in store_module.amount_spellings(term)]
            plain = [row[0] for row in conn.execute(f"SELECT n FROM t WHERE {' OR '.join([f'fold(x) {like}'] * len(spelled))}", spelled)]
            clause, params = store_module._word_clause(term, f"fold(x) {like}")
            assert [row[0] for row in conn.execute(f"SELECT n FROM t WHERE {clause}", params)] == plain, typed
            whole = [row[0] for row in conn.execute("SELECT n FROM t WHERE has_word(x, ?)", (term,))]
            clause, params = store_module._word_in("has_word(x, ?)", term)
            assert [row[0] for row in conn.execute(f"SELECT n FROM t WHERE {clause}", params)] == whole, typed


def test_a_package_put_off_is_loaded_whole_by_whoever_asks_first(tmp_path, monkeypatch):
    (tmp_path / "put_off_here.py").write_text("import time\nfirst = 1\ntime.sleep(0.2)\nlast = 2\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    module = patterns.module_when_used("put_off_here")
    assert "put_off_here" not in sys.modules
    found = []
    threads = [threading.Thread(target=lambda: found.append((module.first, module.last))) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert found == [(1, 2)] * 6
    with pytest.MonkeyPatch.context() as patch:  # as the tests replace names of msal and requests
        patch.setattr(module, "last", 3)
        assert sys.modules["put_off_here"].last == 3
    assert module.last == 2
    sys.modules.pop("put_off_here")


def test_opening_closedesk_loads_no_package_only_some_pages_need():
    said = subprocess.run(
        [sys.executable, "-c", "import sys, controller_inbox.cli, controller_inbox.web; print([m for m in ('numpy', 'msal', 'requests', 'openpyxl') if m in sys.modules])"],
        capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(Path(controller_inbox.__file__).parents[1])}, check=True,
    )
    assert said.stdout.strip() == "[]"


def test_a_workbook_without_codes_is_read_once_and_again_when_it_changes(store, settings, monkeypatch):
    from openpyxl import load_workbook

    path = cost_codes.ensure_workbook(settings)
    read, real = [], cost_codes._read_workbook
    monkeypatch.setattr(cost_codes, "_read_workbook", lambda *args: read.append(1) or real(*args))
    assert services.coding_counts(store, settings)["waiting"] is True and len(read) == 1
    cost_codes._cache.clear()  # CloseDesk was closed and opened again
    assert services.coding_counts(store, settings)["waiting"] is True and len(read) == 1

    book = load_workbook(path)
    book["Cost codes"].append(["Office supplies", "1100.6110.100"])
    book.save(path)
    assert services.coding_counts(store, settings)["waiting"] is False and len(read) == 2
    path.write_bytes(b"not a workbook")  # damaged: said so on the page, never taken for one without codes
    for _ in range(2):
        cost_codes._cache.clear()
        assert services.coding_counts(store, settings)["waiting"] is False
