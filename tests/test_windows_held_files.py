"""What Windows refuses (a file another program has open can't be deleted or moved), made to happen here."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from controller_inbox import backups

ROOT = Path(__file__).resolve().parent.parent


def held(monkeypatch, names):
    """Deleting a file whose name ``names`` accepts is refused, as Windows refuses one that is open."""
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if names(self.name) and self.exists():
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


def test_an_old_copy_that_is_open_doesnt_stop_the_others_going(tmp_path, monkeypatch, settings):
    made = tmp_path / "closedesk-2026-09-30.db"
    others = [tmp_path / f"closedesk-2026-09-{day:02}.db" for day in range(20, 0, -1)]
    for path in others:
        path.write_bytes(b"x")
    monkeypatch.setattr(backups, "copies", lambda settings: [made, *others])
    monkeypatch.setattr(backups, "_mail_in", lambda path: 1)
    old = others[backups.KEEP - 1 :]
    held(monkeypatch, lambda name: name == old[0].name)

    backups._push_out(settings, made)

    assert [path for path in old if path.exists()] == [old[0]]


def test_the_database_that_cant_be_swapped_leaves_no_note_when_its_second_name_is_held(tmp_path, monkeypatch):
    database, ready, aside = tmp_path / "closedesk.db", tmp_path / "closedesk.db.part", tmp_path / "closedesk-damaged-1.db"
    database.write_bytes(b"old")
    ready.write_bytes(b"new")

    def refused(source, target):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(os, "replace", refused)
    # Windows holds a file under every name it has.
    held(monkeypatch, lambda name: name == aside.name)

    with pytest.raises(PermissionError, match="in use$"):
        backups._take_its_place(ready, database, aside)

    assert database.read_bytes() == b"old"
    assert not (tmp_path / ("closedesk.db" + backups.SWAPPING)).exists()


@pytest.fixture
def launch(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("launch_held_files", ROOT / "scripts" / "launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    return module


def test_a_file_of_your_own_that_cant_be_moved_out_isnt_deleted(tmp_path, launch, monkeypatch):
    mine = tmp_path / ".previous" / "docs" / "my notes.txt"
    mine.parent.mkdir(parents=True)
    mine.write_text("mine", encoding="utf-8")

    def refused(source, target):  # a path too long for Windows, say
        raise OSError(2, "The system cannot find the path specified")

    monkeypatch.setattr(launch, "_move", refused)

    room = launch._room_for_previous()

    assert mine.read_text(encoding="utf-8") == "mine"
    assert room != tmp_path / ".previous" and not list(room.iterdir())


def test_what_the_computer_leaves_in_folders_by_itself_isnt_kept_as_yours(tmp_path, launch):
    docs = tmp_path / ".previous" / "docs"
    docs.mkdir(parents=True)
    for name in (".DS_Store", "._SETUP.md", "Thumbs.db", "desktop.ini"):
        (docs / name).write_bytes(b"x")

    launch._room_for_previous()

    assert not (tmp_path / launch.OWN_FILES).exists()


def test_a_backup_is_made_though_its_working_copy_is_still_held(monkeypatch, store, settings):
    """An antivirus can still be reading the database copy that went into the zip."""
    from controller_inbox.pipeline import ingest_demo

    ingest_demo(store, settings)
    held(monkeypatch, lambda name: name.endswith(".part"))

    target, said = backups.make_zip(store, settings)

    assert target.is_file() and "is made" in said
