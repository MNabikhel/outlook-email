"""What conftest.py does once for many tests, to save their time, must not change what a test sees."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing

import pytest
from openpyxl import load_workbook

import conftest
from controller_inbox import cost_codes
from controller_inbox.backups import Gone
from controller_inbox.store import Store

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
