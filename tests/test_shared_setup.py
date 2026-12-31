"""What conftest.py does once for many tests, to save their time, must not change what a test sees."""

from __future__ import annotations

import gc
import os
import re
import sqlite3
import subprocess
import sys
import threading
import weakref
from contextlib import closing
from dataclasses import fields

import pytest
from fastapi import FastAPI, Query, routing
from fastapi._compat import ModelField
from fastapi.dependencies import utils
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import conftest
from controller_inbox import cost_codes
from controller_inbox import store as store_module
from controller_inbox.backups import Gone
from controller_inbox.store import Store
from controller_inbox.web import create_app

reused = pytest.mark.skipif(not conftest._REUSE, reason="here every connection is opened and closed for real")


@reused
def test_a_connection_is_used_again_and_sees_what_others_saved(store):
    with store.connect() as first:
        pass
    with closing(sqlite3.connect(store.path)) as other:
        other.execute("INSERT INTO sync_state (key, value) VALUES ('a', '1')")
        other.commit()
    assert store.get_state("a") == "1"
    with store.connect() as again:
        assert again is first


@pytest.mark.opens_for_real
def test_a_file_about_the_opening_itself_has_every_connection_closed(store):
    with store.connect() as conn:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        conn.execute("SELECT 1")


def test_what_went_wrong_half_way_is_not_saved_and_its_connection_not_used_again(store):
    with pytest.raises(RuntimeError), store.connect() as conn:
        conn.execute("INSERT INTO sync_state (key, value) VALUES ('half', '1')")
        raise RuntimeError("stopped half way")
    assert store.get_state("half") is None
    with store.connect() as after:
        assert after is not conn


def test_another_database_put_in_its_place_is_the_one_read(store, tmp_path):
    store.set_state("which", "old")
    new = Store(tmp_path / "other" / "new.db")
    new.set_state("which", "new")
    conftest._close_idle()
    store.get_state("which")  # leaves a connection to the old file
    if os.name == "nt":
        conftest._close_idle()
    os.replace(new.path, store.path)
    assert store.get_state("which") == "new"
    if os.name != "nt":
        store.path.unlink()
        with pytest.raises(Gone):
            store.get_state("which")


def test_the_way_a_test_opens_the_database_holds_from_its_next_question(store, monkeypatch):
    real = Store._opened
    store.set_state("a", "1")

    def read_only(self):
        conn = real(self)
        conn.execute("PRAGMA query_only = ON")
        return conn

    monkeypatch.setattr(Store, "_opened", read_only)
    with pytest.raises(sqlite3.OperationalError):
        store.set_state("a", "2")
    monkeypatch.undo()
    store.set_state("a", "3")
    assert store.get_state("a") == "3"


@pytest.mark.parametrize("again", [1, 2])
def test_the_blank_workbook_is_the_one_closedesk_makes_and_a_code_added_to_it_is_read(settings, tmp_path, again):
    path = cost_codes.ensure_workbook(settings)
    assert cost_codes.load(settings).codes == [] and cost_codes.load(settings).warnings == []
    conftest._blank._make(tmp_path / "made.xlsx")
    ours, theirs = load_workbook(path), load_workbook(tmp_path / "made.xlsx")
    assert ours.sheetnames == theirs.sheetnames
    assert [[cell.value for cell in row] for row in ours.active] == [[cell.value for cell in row] for row in theirs.active]
    ours.active["A2"], ours.active["B2"] = "Office supplies", "1100.6110"
    ours.save(path)
    assert [code.code for code in cost_codes.load(settings).codes] == ["1100.6110"]


def _all_of(path):
    """The tables, their rows, and how the file is kept."""
    with closing(sqlite3.connect(path)) as conn:
        made = conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid").fetchall()
        tables = [name for kind, name, _table, _sql in made if kind == "table"]
        return made, {name: conn.execute(f"SELECT * FROM {name}").fetchall() for name in tables}, conn.execute("PRAGMA journal_mode").fetchall()


def test_a_copied_new_database_is_the_one_closedesk_makes_with_words_of_its_own(tmp_path, monkeypatch):
    copies = [Store(tmp_path / name / "closedesk.db").path for name in ("one", "two", "three")]
    monkeypatch.setattr(conftest._blank_database, "really", True)
    copies.append(Store(tmp_path / "made" / "closedesk.db").path)
    found = [_all_of(path) for path in copies]
    words = [rows.pop("bills_word") for _, rows, _ in found]
    assert found[0] == found[1] == found[2] == found[3]
    assert len({word for [(_one, *both)] in words for word in both}) == 8, "each has two words nobody else has"


def test_a_database_already_there_is_brought_up_to_date_and_kept(tmp_path):
    path = tmp_path / "closedesk.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("CREATE TABLE sync_state (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO sync_state VALUES ('mine', 'kept')")
        conn.commit()
    store = Store(path)
    assert store.get_state("mine") == "kept" and store.get_email("none") is None


def _what_it_takes(app) -> list:
    """Every address with all FastAPI worked out about it; the functions by name, each app has its own."""

    def plain(found):
        if isinstance(found, ModelField):
            return found.name, found.mode, repr(found.field_info), type(found.field_info), conftest._as_written(found.field_info), found.default
        if isinstance(found, Dependant):
            return [plain(getattr(found, field.name)) for field in fields(found)]
        if isinstance(found, list):
            return [plain(one) for one in found]
        return getattr(found, "__qualname__", found)

    def walk(routes):
        for route in routes:
            if isinstance(route, APIRoute):
                body = route.body_field and route.body_field.field_info.annotation
                schema = body.model_json_schema() if hasattr(body, "model_json_schema") else body
                yield route.path, sorted(route.methods), plain(route.dependant), schema, type(route.body_field and route.body_field.field_info), route.response_model
                assert route.dependant.call is route.endpoint
            elif hasattr(route, "original_router"):
                yield from walk(route.original_router.routes)

    return list(walk(app.routes))


@pytest.mark.skipif(not conftest._routes.used, reason="FastAPI has other steps now: every app is worked out from nothing")
def test_an_app_given_its_addresses_as_read_before_has_the_ones_fastapi_works_out(settings, store, monkeypatch):
    create_app(settings, store)
    with_kept = create_app(settings, store)
    monkeypatch.setattr(utils, "get_dependant", conftest._routes._dependant)
    monkeypatch.setattr(routing, "get_dependant", conftest._routes._dependant)
    monkeypatch.setattr(routing, "_get_body_field", conftest._routes._body)
    if conftest._gives._really is not None:
        monkeypatch.setattr(routing, "get_typed_return_annotation", conftest._gives._really)
    ours, fastapis = _what_it_takes(with_kept), _what_it_takes(create_app(settings, store))
    assert len(ours) > 150
    for one, other in zip(ours, fastapis, strict=True):
        assert one == other


def test_an_address_that_takes_something_else_is_worked_out_again():
    def app_with(default, kind):
        app = FastAPI()

        def said(word=default):
            return {"word": word}

        said.__annotations__ = {"word": kind}
        app.get("/said")(said)
        return TestClient(app)

    assert app_with(Query("a"), str).get("/said").json() == {"word": "a"}
    assert app_with(Query("b"), str).get("/said").json() == {"word": "b"}
    assert app_with(Query("b", max_length=2), str).get("/said?word=long").status_code == 422
    assert app_with(Query(1), int).get("/said?word=2").json() == {"word": 2}
    assert app_with(1, int).get("/said?word=x").status_code == 422


def test_connections_kept_for_later_are_closed_before_a_file_is_moved_or_deleted(store, tmp_path):
    store.set_state("a", "1")
    others = tmp_path / "another"
    others.write_text("x")
    for do in (lambda: others.rename(tmp_path / "moved"), (tmp_path / "moved").unlink, lambda: subprocess.run([sys.executable, "-V"], check=True)):
        assert conftest._idle or not conftest._REUSE
        seen = []
        sys.addaudithook(lambda event, args: seen and (conftest._lets_go_before(event, args), seen.append(len(conftest._idle))))
        seen.append("on")
        do()
        assert seen[-1] == 0 and len(seen) > 1
        seen.clear()  # a hook can't be taken away again: it does nothing from now on
        assert store.get_state("a") == "1"


_app_before: list[weakref.ref] = []


@pytest.mark.parametrize("test", ["one", "the next"])
def test_an_app_is_gone_with_its_test(settings, store, test):
    gc.collect()
    assert all(app() is None for app in _app_before), "every test's app is kept in memory, and each test takes longer than the last"
    app = create_app(settings, store)
    TestClient(app).get("/health")
    _app_before.append(weakref.ref(app))


def test_four_threads_that_open_a_new_database_at_once_all_find_it_whole(tmp_path):
    Store(tmp_path / "made" / "closedesk.db")  # from here on there is a copy to give
    failed = []
    for turn in range(60):
        path, together = tmp_path / str(turn) / "closedesk.db", threading.Barrier(4)

        def use(name, path=path, together=together):
            together.wait()
            try:
                Store(path).set_state(name, "said")
            except Exception as error:
                failed.append(repr(error))

        threads = [threading.Thread(target=use, args=(f"thread {n}",)) for n in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        found = Store(path)
        failed += [f"thread {n}'s is lost" for n in range(4) if found.get_state(f"thread {n}") != "said"]
    assert not failed


@pytest.mark.opens_for_real
def test_a_new_database_is_there_whole_or_not_at_all(tmp_path, monkeypatch):
    """Another start in the middle of it must not find some of the tables: SQLite gives up when they change as it reads them."""
    path, found = tmp_path / "closedesk.db", []

    def look(conn, after):
        with closing(sqlite3.connect(path)) as other:
            found.append(other.execute("SELECT count(*) FROM sqlite_master").fetchone()[0])
        after(conn)

    for name in ("_migrate", "_watch_bills"):
        monkeypatch.setattr(store_module, name, lambda conn, after=getattr(store_module, name): look(conn, after))
    Store(path)
    assert found == [0, 0]
    with closing(sqlite3.connect(path)) as other:
        assert other.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 100


def test_changes_left_beside_a_database_that_is_gone_dont_get_into_the_new_one(tmp_path):
    path = tmp_path / "closedesk.db"
    beside = tmp_path / "closedesk.db-wal"
    Store(path)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("INSERT INTO sync_state VALUES ('old', 'x')")
        conn.commit()
        left = beside.read_bytes()
    conftest._close_idle()
    path.unlink()
    beside.write_bytes(left)
    assert left and Store(path).get_state("old") is None


def test_the_three_emails_read_once_are_the_ones_a_test_would_read(mail, store, settings, tmp_path):
    """The copy `mail` gives, beside the same three read afresh: the records, every row and every file."""
    others = conftest._test_settings(tmp_path / "afresh")
    others.trusted_domains = settings.trusted_domains
    afresh = conftest._read_three(Store(others.db_path), others)

    def slashes(text):  # Windows' paths have backslashes, and each is written as two, or four, inside another text
        return re.sub(r"\\+", "/", text)

    def said(root, of):  # without the moment, the ids made up for each task, and the folder
        return re.sub(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[\d.]*|(?<=')[0-9a-f-]{32,36}(?=')", "*", slashes(repr(of)).replace(slashes(str(root)), ""))

    def files(root):
        return sorted((path.relative_to(root).as_posix(), path.is_dir() or path.stat().st_size) for path in root.rglob("*")
                      if "afresh" not in path.parts[len(root.parts):] and not path.name.startswith(settings.db_path.name))

    assert said(others.data_dir, afresh) == said(settings.data_dir, mail)
    conftest._close_idle()
    (made, rows, _), (made_too, rows_too, _) = _all_of(settings.db_path), _all_of(others.db_path)
    assert made == made_too
    for name in rows | rows_too:
        ours, theirs = (sorted(said(root, row) for row in found[name]) for root, found in ((settings.data_dir, rows), (others.data_dir, rows_too)))
        assert ours == theirs, name
    assert files(settings.data_dir) == files(others.data_dir) and any(name.endswith(".msg") for name, _ in files(settings.data_dir))
    assert all(store.get_email(one.id).source_path == one.source_path for one in mail.values())


def test_the_three_emails_are_read_afresh_for_other_settings(settings, store, request, monkeypatch):
    monkeypatch.setattr(conftest, "_copy_reading", None)  # a copy would fail here
    settings.timezone = "Europe/London"
    assert set(request.getfixturevalue("mail")) == {"Q4 budget draft", "FW: Acme quote", "Updated remittance details"}
