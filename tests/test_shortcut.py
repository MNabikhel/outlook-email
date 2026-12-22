"""The CloseDesk shortcut (shortcut.py): what opens CloseDesk in its window with a double-click. On Windows, CloseDesk.lnk
on the Desktop and in the Start menu, running the environment's pythonw on launch.py --app, with CloseDesk's icon and
the taskbar id its window gives itself; on macOS, CloseDesk.app in the Applications folder of the person's own folder.
Made once, the first time a launcher starts CloseDesk; kept pointing at the folder when it moves; never put back once
the person deleted it, unless they ask (Settings, launch.py --shortcut).

Windows' and macOS's parts are run here with stand-ins (a fake pywin32, a fake lsregister); the Mac app's script is run
for real with bash. The real thing runs in CI on Windows and macOS (tests/launcher_smoke.py, and the Windows-only test
at the end)."""

from __future__ import annotations

import hashlib
import html
import importlib.util
import json
import os
import plistlib
import stat
import subprocess
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from controller_inbox import app_window, shortcut

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "src" / "controller_inbox" / "static"


def _closedesk(folder: Path) -> Path:
    """A CloseDesk folder, as far as the shortcut can tell (its launch.py, and its environment's pythonw)."""
    (folder / "scripts").mkdir(parents=True)
    (folder / "scripts" / "launch.py").write_text("", encoding="utf-8")
    (folder / "CloseDesk.command").write_text("", encoding="utf-8")
    return folder


# Windows ------------------------------------------------------------------------------------------------------------


class Links:
    """Windows' .lnk files, standing in: what each holds, and what was written."""

    def __init__(self) -> None:
        self.files: dict[Path, dict] = {}
        self.written: list[Path] = []
        self.refuse: dict[Path, Exception] = {}
        self.unreadable: dict[Path, Exception] = {}

    def read(self, path: Path) -> dict | None:
        if Path(path) in self.unreadable:
            raise self.unreadable[Path(path)]
        found = self.files.get(Path(path))
        return dict(found) if found is not None else None

    def write(self, path: Path, fields: dict) -> None:
        path = Path(path)
        if path in self.refuse:
            raise self.refuse[path]
        self.files[path] = dict(fields)
        self.written.append(path)


@pytest.fixture
def windows(tmp_path):
    """CloseDesk on a Windows computer: its folder, the person's Desktop and Start menu, and its own folder."""
    root = _closedesk(tmp_path / "Close Desk")
    places = {"Desktop": tmp_path / "OneDrive - Firm" / "Desktop", "Start menu": tmp_path / "Start Menu" / "Programs"}
    links = Links()
    system = shortcut.Windows(root, links=links, folders=lambda: dict(places), icon_dir=tmp_path / "LocalAppData" / "CloseDesk")
    return SimpleNamespace(
        root=root, places=places, links=links, system=system, record=tmp_path / "LocalAppData" / "CloseDesk" / "shortcut.json",
        desktop=places["Desktop"] / "CloseDesk.lnk", start=places["Start menu"] / "CloseDesk.lnk", tmp=tmp_path,
    )


def _upkeep(w):
    return shortcut.upkeep(w.system, record=w.record)


def _make(w):
    return shortcut.make(w.system, record=w.record)


def test_the_first_launcher_start_puts_the_shortcut_on_the_desktop_and_in_the_start_menu(windows):
    said = _upkeep(windows)
    assert said.ok and set(windows.links.written) == {windows.desktop, windows.start}
    link = windows.links.files[windows.desktop]
    root = windows.root
    # pythonw: no console window; the folder as its working folder (CloseDesk reads its .env there).
    assert link["target"] == str(root / ".venv" / "Scripts" / "pythonw.exe")
    assert link["arguments"] == f'"{root / "scripts" / "launch.py"}" --app'
    assert link["folder"] == str(root)
    # The taskbar groups the window under the shortcut, and pinning it pins the shortcut: the window's own id.
    assert link["app_id"] == app_window.APP_ID == "CloseDesk.CloseDesk"
    assert link["description"] == "CloseDesk"
    assert windows.links.files[windows.start] == link
    assert "Desktop" in said.message and "Start menu" in said.message and "window of its own" in said.message
    assert json.loads(windows.record.read_text(encoding="utf-8"))["folder"] == str(root)


def test_the_shortcuts_icon_is_a_copy_of_closedesks_kept_in_the_persons_own_folder(windows):
    _upkeep(windows)
    icon = Path(windows.links.files[windows.desktop]["icon"])
    data = (STATIC / "closedesk.ico").read_bytes()
    # Outside the CloseDesk folder (an update replaces that; OneDrive may keep it online only), and named for what it
    # holds, so Windows doesn't show an old picture it kept of an icon with the same name.
    assert icon.parent == windows.tmp / "LocalAppData" / "CloseDesk"
    assert icon.name == f"closedesk-{hashlib.sha256(data).hexdigest()[:8]}.ico" and icon.read_bytes() == data
    assert windows.links.files[windows.desktop]["icon_index"] == 0


def _store_python(windows):
    """CloseDesk run by the Microsoft Store's Python: what it writes in AppData Windows keeps in that Python's own
    folder (os.path.realpath says where), seen by it alone."""
    private = windows.tmp / "LocalAppData" / "Packages" / "PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0" / "LocalCache"

    def realpath(path):
        path = Path(path)
        try:
            return str(private / "Local" / path.relative_to(windows.tmp / "LocalAppData"))
        except ValueError:
            return str(path)

    places = dict(windows.places, Taskbar=windows.tmp / "Roaming" / "Taskbar")
    return shortcut.Windows(
        windows.root, links=windows.links, folders=lambda: dict(places), icon_dir=windows.tmp / "LocalAppData" / "CloseDesk",
        store=True, realpath=realpath,
    ), private


def test_with_the_store_python_the_shortcut_shows_closedesks_icon_and_says_there_is_none_in_the_start_menu(windows):
    # Python from the Microsoft Store (typing python in a Command Prompt offers it; no admin rights needed). The icon
    # CloseDesk copied to AppData was kept in that Python's own folder, so the Desktop shortcut named a file Explorer
    # couldn't find and showed Python's icon; the Start menu shortcut went there too, so none appeared in the Start
    # menu, and CloseDesk said it had added one.
    system, private = _store_python(windows)
    said = shortcut.upkeep(system, record=windows.record)
    assert said.ok and windows.links.written == [windows.desktop], "nothing written where only that Python sees it"
    icon = Path(windows.links.files[windows.desktop]["icon"])
    assert icon.is_relative_to(private), "the copy Explorer can read"
    assert "Added the CloseDesk shortcut on your Desktop" in said.message and "Start menu" in said.message
    assert shortcut.STORE_START_MENU in said.message and "python.org" in shortcut.STORE_START_MENU
    # Asked for again (Settings): said again; not at a start with nothing to do.
    assert shortcut.STORE_START_MENU in shortcut.make(system, record=windows.record).message
    assert shortcut.upkeep(system, record=windows.record).message == ""
    assert "Start menu" not in shortcut.offer(platform="win32", store=True)["help"]


def test_the_store_python_is_told_by_where_it_is(tmp_path):
    from controller_inbox import app_log

    store = SimpleNamespace(
        platform="win32", executable=r"C:\Users\ana\CloseDesk\.venv\Scripts\python.exe",
        _base_executable=r"C:\Users\ana\AppData\Local\Microsoft\WindowsApps\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\python.exe",
        base_prefix=r"C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0",
    )
    assert app_log.store_python(store) is True
    # python.org's, and the Python install manager's (its runtimes aren't packaged), are not.
    for base in (r"C:\Users\ana\AppData\Local\Programs\Python\Python312", r"C:\Users\ana\AppData\Local\Python\pythoncore-3.14-64"):
        other = SimpleNamespace(platform="win32", executable=base + r"\python.exe", _base_executable=base + r"\python.exe", base_prefix=base)
        assert app_log.store_python(other) is False
    assert app_log.store_python(SimpleNamespace(platform="darwin", base_prefix="/WindowsApps/")) is False
    log = tmp_path / "CloseDesk-app.log"
    assert app_log.shown(log, store=False, realpath=lambda path: "elsewhere") == log
    assert app_log.shown(log, store=True, realpath=lambda path: str(tmp_path / "private.log")) == tmp_path / "private.log"


def test_a_shortcut_that_is_right_is_left_as_it_is(windows):
    # Rewritten at every start, a Desktop that OneDrive keeps in step between two computers fills with conflict copies.
    _upkeep(windows)
    windows.links.written.clear()
    said = _upkeep(windows)
    assert said.ok and said.message == "" and windows.links.written == []


def test_a_shortcut_the_person_deleted_isnt_put_back_at_the_next_start(windows):
    _upkeep(windows)
    del windows.links.files[windows.desktop]
    windows.links.written.clear()
    said = _upkeep(windows)
    assert windows.desktop not in windows.links.files and windows.links.written == [] and said.message == ""


def test_asking_for_it_again_makes_it_again(windows):
    _upkeep(windows)
    del windows.links.files[windows.desktop]
    del windows.links.files[windows.start]
    said = _make(windows)
    assert said.ok and set(windows.links.files) == {windows.desktop, windows.start}
    assert "Desktop" in said.message and "Start menu" in said.message


def test_asking_when_the_shortcut_is_there_says_where_it_is(windows):
    _upkeep(windows)
    windows.links.written.clear()
    said = _make(windows)
    assert said.ok and windows.links.written == []
    assert "Desktop" in said.message and "Start menu" in said.message


def test_a_moved_folder_is_found_again_by_its_shortcuts_at_the_next_start(windows, tmp_path):
    _upkeep(windows)
    moved = tmp_path / "Somewhere else" / "CloseDesk"
    moved.parent.mkdir()
    windows.root.rename(moved)
    system = shortcut.Windows(moved, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)
    said = shortcut.upkeep(system, record=windows.record)
    for path in (windows.desktop, windows.start):
        link = windows.links.files[path]
        assert link["folder"] == str(moved) and link["target"] == str(moved / ".venv" / "Scripts" / "pythonw.exe"), path
    assert said.ok and "moved" in said.message


def test_moved_twice_the_shortcut_follows_each_time(windows, tmp_path):
    _upkeep(windows)
    root = windows.root
    for name in ("Second place", "Third place"):
        moved = tmp_path / name / "CloseDesk"
        moved.parent.mkdir()
        root.rename(moved)
        root = moved
        system = shortcut.Windows(moved, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)
        assert "moved" in shortcut.upkeep(system, record=windows.record).message
        assert windows.links.files[windows.desktop]["folder"] == str(moved)


def test_a_shortcut_another_computer_pointed_at_its_folder_is_left_alone(windows):
    # A Desktop OneDrive keeps in step between two computers, CloseDesk in a different folder on each: were each to
    # point the shared shortcut at its own folder, they would rewrite it in turn at every start.
    _upkeep(windows)
    elsewhere = r"D:\Work\CloseDesk"
    for path in (windows.desktop, windows.start):
        windows.links.files[path]["folder"] = elsewhere
    windows.links.written.clear()
    assert _upkeep(windows).message == "" and windows.links.written == []
    # Asked for, it opens this computer's CloseDesk.
    _make(windows)
    assert windows.links.files[windows.desktop]["folder"] == str(windows.root)


def test_a_desktop_shared_by_two_computers_keeps_the_first_computers_shortcut(tmp_path):
    # One person, OneDrive keeping the Desktop in step between two PCs, CloseDesk in a different folder on each. The
    # second PC's first start finds the first PC's shortcut there, naming a folder this PC hasn't got: it isn't this
    # PC's moved folder (this PC never made it), so it is left for the first PC, and the second PC's own goes in its
    # Start menu, which isn't shared, with a line saying why.
    links = Links()
    desktop = tmp_path / "OneDrive - Firm" / "Desktop"

    def computer(name: str):
        root = _closedesk(tmp_path / name / "CloseDesk")
        places = {"Desktop": desktop, "Start menu": tmp_path / name / "Start Menu"}
        system = shortcut.Windows(root, links=links, folders=lambda: dict(places), icon_dir=tmp_path / name / "LocalAppData")
        return SimpleNamespace(root=root, system=system, record=tmp_path / name / "LocalAppData" / "shortcut.json",
                               start=places["Start menu"] / "CloseDesk.lnk", hidden=tmp_path / name / "elsewhere")

    first, second = computer("PC1"), computer("PC2")

    def on(pc):
        # Only this computer's CloseDesk folder is there: the other computer's isn't on this one.
        for other in (first, second):
            if other is not pc and other.root.exists():
                other.root.rename(other.hidden)
            elif other is pc and not other.root.exists():
                other.hidden.rename(other.root)
        return shortcut.upkeep(pc.system, record=pc.record)

    on(first)
    shared = desktop / "CloseDesk.lnk"
    assert links.files[shared]["folder"] == str(first.root)
    said = on(second)
    assert links.files[shared]["folder"] == str(first.root), "the second computer took the first one's Desktop shortcut"
    assert links.files[second.start]["folder"] == str(second.root)
    assert "moved" not in said.message
    assert "another computer" in said.message and "Start menu" in said.message, said.message
    # The first computer's next start: its Desktop shortcut is still its own, and nothing is said.
    links.written.clear()
    said = on(first)
    assert links.files[shared]["folder"] == str(first.root) and links.written == [] and said.message == ""
    # And the second computer's next start says nothing more about it.
    assert on(second).message == "" and links.files[shared]["folder"] == str(first.root)


def test_with_every_shortcut_another_computers_the_first_start_says_what_opens_closedesk_here(windows):
    # A roaming profile shares the Start menu too: nothing is taken from the other computer, and the line says how
    # CloseDesk opens here.
    elsewhere = {**{key: "" for key in ("target", "arguments", "icon", "description")}, "icon_index": 0,
                 "folder": r"D:\Work\CloseDesk", "app_id": app_window.APP_ID}
    for path in (windows.desktop, windows.start):
        windows.links.files[path] = dict(elsewhere)
    said = _upkeep(windows)
    assert windows.links.written == [] and "another computer's" in said.message and "CloseDesk.bat" in said.message
    # Said once.
    assert _upkeep(windows).message == "" and windows.links.written == []


def test_after_a_move_a_shortcut_deleted_from_windows_problem_with_shortcut_is_put_back(windows, tmp_path):
    # Moved, the folder isn't where the shortcut opens it, and Windows offers to delete the shortcut: many click Yes.
    # The next start from the new place (CloseDesk.bat, as the guide says) puts back what the move cost.
    _upkeep(windows)
    moved = tmp_path / "Somewhere else" / "CloseDesk"
    moved.parent.mkdir()
    windows.root.rename(moved)
    del windows.links.files[windows.desktop]
    system = shortcut.Windows(moved, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)
    said = shortcut.upkeep(system, record=windows.record)
    for path in (windows.desktop, windows.start):
        assert windows.links.files[path]["folder"] == str(moved), path
    assert said.ok and "Desktop" in said.message and "moved" in said.message, said.message
    assert json.loads(windows.record.read_text(encoding="utf-8"))["folder"] == str(moved)
    # From then on, one deleted where the folder stays is left deleted again.
    del windows.links.files[windows.desktop]
    assert shortcut.upkeep(system, record=windows.record).message == "" and windows.desktop not in windows.links.files


def _moved(windows, tmp_path, name: str = "Somewhere else"):
    moved = tmp_path / name / "CloseDesk"
    moved.parent.mkdir()
    windows.root.rename(moved)
    return moved, shortcut.Windows(moved, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)


def test_after_a_move_the_shortcut_pinned_to_the_taskbar_follows_the_folder_too(windows, tmp_path):
    # Pin to taskbar (as the guide says) copies the Start menu shortcut into the taskbar's own folder: after a move the
    # Desktop and Start menu ones followed, and the pinned button still ran the old folder's pythonw.exe ("Can't open
    # this item").
    taskbar = tmp_path / "Roaming" / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar"
    windows.places["Taskbar"] = taskbar
    pinned = taskbar / "CloseDesk.lnk"
    said = _upkeep(windows)
    assert pinned not in windows.links.files and "taskbar" not in said.message, "only Windows pins it"
    windows.links.files[pinned] = dict(windows.links.files[windows.start])  # the person pins the open window
    moved, system = _moved(windows, tmp_path)
    said = shortcut.upkeep(system, record=windows.record)
    link = windows.links.files[pinned]
    assert link["folder"] == str(moved) and link["target"] == str(moved / ".venv" / "Scripts" / "pythonw.exe")
    assert link["app_id"] == app_window.APP_ID
    assert "taskbar" in said.message and "moved" in said.message, said.message


def test_a_taskbar_shortcut_is_never_made_or_taken(windows, tmp_path):
    taskbar = tmp_path / "TaskBar"
    windows.places["Taskbar"] = taskbar
    pinned = taskbar / "CloseDesk.lnk"
    _make(windows)
    assert pinned not in windows.links.files, "asked for, the shortcut is made again on the Desktop and in the Start menu only"
    # Unpinned (deleted) before a move: not put back with what the move cost.
    moved, system = _moved(windows, tmp_path)
    del windows.links.files[windows.desktop]
    shortcut.upkeep(system, record=windows.record)
    assert pinned not in windows.links.files and windows.desktop in windows.links.files
    # Someone else's pinned CloseDesk, and one for another CloseDesk folder still there, are left as they are.
    theirs = {"target": r"C:\Tools\CloseDesk.exe", "arguments": "", "folder": r"C:\Tools", "icon": "", "icon_index": 0,
              "description": "", "app_id": ""}
    windows.links.files[pinned] = dict(theirs)
    said = shortcut.make(system, record=windows.record)
    assert windows.links.files[pinned] == theirs and "taskbar" not in said.message
    copy = _closedesk(tmp_path / "CloseDesk copy")
    windows.links.files[pinned] = {**windows.links.files[windows.start], "folder": str(copy)}
    shortcut.make(system, record=windows.record)
    assert windows.links.files[pinned]["folder"] == str(copy)


def test_after_a_move_a_shared_desktop_shortcut_this_computer_never_had_isnt_put_back(windows, tmp_path):
    # Two PCs share a Desktop through OneDrive. This one found the other's shortcut there and left it, making its own in
    # the Start menu. The other PC's person deleted theirs; then this one's folder moved: the next start put a shortcut
    # back on the shared Desktop (said as this computer's, which it never was), and the other PC got back one it deleted.
    elsewhere = {**{key: "" for key in ("target", "arguments", "icon", "description")}, "icon_index": 0,
                 "folder": r"D:\Work\CloseDesk", "app_id": app_window.APP_ID}
    windows.links.files[windows.desktop] = dict(elsewhere)
    _upkeep(windows)
    assert windows.links.files[windows.desktop] == elsewhere and windows.start in windows.links.files
    del windows.links.files[windows.desktop]  # deleted on the other PC, and so here too
    moved, system = _moved(windows, tmp_path)
    said = shortcut.upkeep(system, record=windows.record)
    assert windows.desktop not in windows.links.files, "put back on a Desktop this computer never had it on"
    assert windows.links.files[windows.start]["folder"] == str(moved)
    assert "Desktop" not in said.message and "Start menu" in said.message, said.message


def test_a_shortcut_deleted_where_the_folder_stayed_isnt_put_back_after_a_later_move(windows, tmp_path):
    _upkeep(windows)
    del windows.links.files[windows.desktop]
    _upkeep(windows)  # deleted on purpose: this computer has the Start menu one only now
    moved, system = _moved(windows, tmp_path)
    said = shortcut.upkeep(system, record=windows.record)
    assert windows.desktop not in windows.links.files and windows.links.files[windows.start]["folder"] == str(moved)
    assert "Desktop" not in said.message


def test_a_shortcut_deleted_when_another_copy_starts_stays_deleted(windows, tmp_path):
    # A second copy of CloseDesk, the first still where it was: that isn't a move.
    _upkeep(windows)
    del windows.links.files[windows.desktop]
    other = _closedesk(tmp_path / "CloseDesk copy")
    system = shortcut.Windows(other, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)
    assert shortcut.upkeep(system, record=windows.record).message == ""
    assert windows.desktop not in windows.links.files


def test_a_shortcut_to_another_closedesk_folder_that_is_still_there_is_left_alone(windows, tmp_path):
    # Two copies of CloseDesk: the shortcut opens the one it was made for.
    _upkeep(windows)
    other = _closedesk(tmp_path / "CloseDesk copy")
    system = shortcut.Windows(other, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)
    windows.links.written.clear()
    said = shortcut.upkeep(system, record=windows.record)
    assert windows.links.written == [] and said.message == ""
    assert windows.links.files[windows.desktop]["folder"] == str(windows.root)
    # Asked for from the copy, it opens the copy.
    shortcut.make(system, record=windows.record)
    assert windows.links.files[windows.desktop]["folder"] == str(other)


def _copy(windows, tmp_path, name: str = "CloseDesk copy"):
    other = _closedesk(tmp_path / name)
    return other, shortcut.Windows(other, links=windows.links, folders=lambda: dict(windows.places), icon_dir=windows.system.icon_dir)


def test_a_second_copy_started_once_doesnt_stop_the_shortcut_following_the_first_once_it_is_deleted(windows, tmp_path):
    # A new download unzipped beside the old folder, started once: both shortcuts still open the old folder. That start
    # recorded the new copy as this computer's shortcut folder, with no shortcuts; once the old folder was deleted (the
    # update done by hand), both shortcuts opened a folder that was gone, taken for another computer's, for good.
    _upkeep(windows)
    other, system = _copy(windows, tmp_path)
    assert shortcut.upkeep(system, record=windows.record).message == ""
    assert windows.links.files[windows.desktop]["folder"] == str(windows.root)
    import shutil

    shutil.rmtree(windows.root)
    said = shortcut.upkeep(system, record=windows.record)
    for path in (windows.desktop, windows.start):
        assert windows.links.files[path]["folder"] == str(other), path
    assert said.ok and "moved" in said.message, said.message


def test_a_second_copy_started_once_with_a_shortcut_it_cant_read_leaves_the_record_to_the_first(windows, tmp_path):
    # The Desktop one online only (OneDrive not running) at the copy's start: it may well be the first folder's too.
    _upkeep(windows)
    other, system = _copy(windows, tmp_path)
    windows.links.unreadable[windows.desktop] = ComError(-2147024514, "The cloud file provider is not running.", None, None)
    shortcut.upkeep(system, record=windows.record)
    windows.links.unreadable.clear()
    import shutil

    shutil.rmtree(windows.root)
    shortcut.upkeep(system, record=windows.record)
    for path in (windows.desktop, windows.start):
        assert windows.links.files[path]["folder"] == str(other), path


def test_a_second_copy_started_once_doesnt_stop_the_shortcut_following_the_first_when_it_moves(windows, tmp_path):
    _upkeep(windows)
    _, system = _copy(windows, tmp_path)
    shortcut.upkeep(system, record=windows.record)
    moved, system = _moved(windows, tmp_path)
    said = shortcut.upkeep(system, record=windows.record)
    for path in (windows.desktop, windows.start):
        assert windows.links.files[path]["folder"] == str(moved), path
    assert "moved" in said.message, said.message


@pytest.mark.parametrize("how", ["unread", "unwritten"])
def test_a_shortcut_that_couldnt_be_read_or_written_as_the_folder_moved_follows_it_the_next_start(windows, tmp_path, how):
    # Moved, and at the first start in the new place the Desktop's CloseDesk.lnk couldn't be read (OneDrive not running)
    # or written: the Start menu's followed, and the record took the new folder. At the next start the Desktop's opened
    # the old one, gone, which was then taken for another computer's: left broken for good, with nothing said.
    _upkeep(windows)
    moved, system = _moved(windows, tmp_path)
    if how == "unread":
        windows.links.unreadable[windows.desktop] = ComError(-2147024514, "The cloud file provider is not running.", None, None)
    else:
        windows.links.refuse[windows.desktop] = PermissionError(13, "Access is denied")
    said = shortcut.upkeep(system, record=windows.record)
    assert windows.links.files[windows.start]["folder"] == str(moved)
    assert windows.links.files[windows.desktop]["folder"] == str(windows.root) and "couldn't" in said.message
    windows.links.unreadable.clear()
    windows.links.refuse.clear()
    said = shortcut.upkeep(system, record=windows.record)
    assert windows.links.files[windows.desktop]["folder"] == str(moved)
    assert "Desktop" in said.message and "moved" in said.message, said.message
    # Followed: from then on nothing more is said, and the old folder is forgotten.
    windows.links.written.clear()
    assert shortcut.upkeep(system, record=windows.record).message == "" and windows.links.written == []
    assert "before" not in json.loads(windows.record.read_text(encoding="utf-8"))


def test_a_new_environment_puts_back_the_shortcut_windows_offered_to_delete_meanwhile(windows):
    # An update by hand (the folders swapped) leaves the folder without its environment: the Desktop shortcut's
    # pythonw.exe is gone, Windows offers to delete it, and the person says Yes. CloseDesk.bat then sets the folder up
    # again, in the same place: that start puts it back, as after a move.
    _upkeep(windows)
    del windows.links.files[windows.desktop]
    said = shortcut.upkeep(windows.system, record=windows.record, new_environment=True)
    assert windows.links.files[windows.desktop]["folder"] == str(windows.root)
    assert said.ok and "Desktop" in said.message and "put back" in said.message, said.message
    assert set(json.loads(windows.record.read_text(encoding="utf-8"))["places"]) == {"Desktop", "Start menu"}
    # An environment that was there all along: one deleted stays deleted.
    del windows.links.files[windows.desktop]
    assert _upkeep(windows).message == "" and windows.desktop not in windows.links.files


def test_a_new_environment_puts_back_only_what_this_computer_had(windows):
    _upkeep(windows)
    del windows.links.files[windows.desktop]
    _upkeep(windows)  # deleted on purpose
    said = shortcut.upkeep(windows.system, record=windows.record, new_environment=True)
    assert windows.desktop not in windows.links.files and said.message == ""


def test_on_a_mac_a_new_environment_doesnt_put_back_a_deleted_app(mac):
    # CloseDesk.app opens CloseDesk.command while the environment is being made: macOS offers nothing to delete.
    shortcut.upkeep(mac.system, record=mac.record)
    import shutil

    shutil.rmtree(mac.app)
    assert shortcut.upkeep(mac.system, record=mac.record, new_environment=True).message == ""
    assert not mac.app.exists()


def test_a_closedesk_shortcut_the_person_made_is_left_alone_unless_they_ask(windows):
    # Their own shortcut named CloseDesk (to CloseDesk.bat, say) has no CloseDesk taskbar id.
    theirs = {"target": str(windows.root / "CloseDesk.bat"), "arguments": "", "folder": str(windows.root), "icon": "",
              "icon_index": 0, "description": "", "app_id": ""}
    windows.links.files[windows.desktop] = dict(theirs)
    said = _upkeep(windows)
    assert windows.links.files[windows.desktop] == theirs and windows.links.written == [windows.start]
    assert said.ok and "Start menu" in said.message
    _make(windows)
    assert windows.links.files[windows.desktop]["app_id"] == app_window.APP_ID


def test_a_desktop_that_cant_be_written_is_said_and_the_start_menu_still_gets_it(windows):
    # Controlled Folder Access, or a policy: one plain line, and CloseDesk carries on.
    windows.links.refuse[windows.desktop] = PermissionError(13, "Access is denied")
    said = _upkeep(windows)
    assert said.ok and windows.links.written == [windows.start]
    assert "Desktop" in said.message and "Access is denied" in said.message
    assert windows.record.exists()


class ComError(Exception):
    """pywin32's com_error: (its number, Windows' words, more)."""


def test_a_desktop_shortcut_that_cant_be_read_leaves_the_start_menu_its_own(windows):
    # The Desktop is in OneDrive, and the CloseDesk.lnk on it came from another computer: online only, with OneDrive
    # not running (or the laptop offline), Windows can't read it. Looked at outside the try for each place, that one
    # shortcut stopped the Start menu's being made at every start, and nothing was recorded.
    windows.links.unreadable[windows.desktop] = ComError(-2147024514, "The cloud file provider is not running.", None, None)
    said = _upkeep(windows)
    assert said.ok and windows.links.written == [windows.start]
    assert "Start menu" in said.message
    assert "Desktop" in said.message and "The cloud file provider is not running" in said.message
    assert said.message.count("couldn't") == 1, "only the place that failed is said to have failed"
    assert "CloseDesk.bat" not in said.message, "the Start menu shortcut opens it"
    saved = json.loads(windows.record.read_text(encoding="utf-8"))
    assert saved["folder"] == str(windows.root) and set(saved["places"]) == {"Desktop", "Start menu"}
    # Readable again (OneDrive running): kept right, and nothing more is said.
    del windows.links.unreadable[windows.desktop]
    windows.links.written.clear()
    assert _upkeep(windows).ok


def test_settings_add_the_shortcut_again_still_makes_it_where_it_can_when_one_cant_be_read(windows):
    # A damaged or empty CloseDesk.lnk on the Desktop: Settings' button made nothing at all, though the Start menu was
    # there to be written.
    _upkeep(windows)
    windows.links.unreadable[windows.desktop] = OSError(22, "The file or directory is corrupted and unreadable")
    del windows.links.files[windows.start]
    windows.links.written.clear()
    said = _make(windows)
    assert said.ok and windows.links.written == [windows.start]
    assert "corrupted" in said.message and said.message.count("couldn't") == 1


def test_a_taskbar_shortcut_that_cant_be_read_doesnt_stop_the_others(windows, tmp_path):
    windows.places["Taskbar"] = tmp_path / "Taskbar"
    windows.system.pinned = "Taskbar"
    windows.links.unreadable[windows.places["Taskbar"] / "CloseDesk.lnk"] = ComError(-2147024891, "Access is denied.", None, None)
    said = _upkeep(windows)
    assert said.ok and set(windows.links.written) == {windows.desktop, windows.start}


def test_when_no_shortcut_could_be_made_it_is_tried_again_next_start(windows):
    for path in (windows.desktop, windows.start):
        windows.links.refuse[path] = OSError("The device is not ready")
    said = _upkeep(windows)
    assert not said.ok and "couldn't" in said.message and "CloseDesk.bat" in said.message
    assert not windows.record.exists()
    windows.links.refuse.clear()
    assert _upkeep(windows).ok and set(windows.links.files) == {windows.desktop, windows.start}


def test_after_an_update_with_a_new_icon_the_shortcut_shows_it(windows, monkeypatch, tmp_path):
    _upkeep(windows)
    before = windows.links.files[windows.desktop]["icon"]
    new_icon = tmp_path / "new.ico"
    new_icon.write_bytes(b"\x00\x00\x01\x00 a new picture")
    monkeypatch.setattr(windows.system, "icon_source", new_icon)
    said = _upkeep(windows)
    after = windows.links.files[windows.desktop]["icon"]
    assert after != before and Path(after).read_bytes() == new_icon.read_bytes()
    assert said.ok and set(windows.links.written[-2:]) == {windows.desktop, windows.start}


def test_closedesk_started_twice_at_once_makes_the_shortcut_once(windows):
    # Two quick double-clicks: both CloseDesks keep the shortcut as they start.
    threads = [threading.Thread(target=_upkeep, args=(windows,)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert set(windows.links.files) == {windows.desktop, windows.start}


# The shortcut, written with pywin32 (Windows' own IShellLink), with a stand-in pywin32 -------------------------------


class _Com:
    """pywin32's COM objects, standing in: every call made, in order."""

    VT_LPWSTR = 31
    CLSCTX_INPROC_SERVER = 1
    IID_IPersistFile = "IPersistFile"

    def __init__(self, existing=None) -> None:
        self.calls: list[tuple] = []
        self.existing = existing or {}
        self.threads: list[str] = []

    # pythoncom
    def CoInitialize(self):
        self.calls.append(("CoInitialize",))
        self.threads.append(threading.current_thread().name)

    def CoUninitialize(self):
        self.calls.append(("CoUninitialize",))

    def CoCreateInstance(self, clsid, outer, context, iid):
        self.calls.append(("CoCreateInstance", clsid, iid))
        return _Link(self)


class _Link:
    def __init__(self, com: _Com) -> None:
        self.com = com
        self.values = dict(com.existing)

    def __getattr__(self, name):
        def call(*args):
            self.com.calls.append((name, *args))
            getter = {
                "GetPath": (self.values.get("target", ""), None),
                "GetArguments": self.values.get("arguments", ""),
                "GetWorkingDirectory": self.values.get("folder", ""),
                "GetIconLocation": (self.values.get("icon", ""), self.values.get("icon_index", 0)),
                "GetDescription": self.values.get("description", ""),
                "GetFlags": self.values.get("flags", 0),
                "GetValue": SimpleNamespace(GetValue=lambda: self.values.get("app_id")),
            }
            if name == "QueryInterface":
                return self
            return getter.get(name)

        return call


@pytest.fixture
def pywin32(monkeypatch):
    """A stand-in pywin32 in sys.modules, as the Windows writer imports it."""
    com = _Com()
    pythoncom = types.ModuleType("pythoncom")
    for name in ("CoInitialize", "CoUninitialize", "CoCreateInstance"):
        setattr(pythoncom, name, getattr(com, name))
    pythoncom.VT_LPWSTR, pythoncom.CLSCTX_INPROC_SERVER, pythoncom.IID_IPersistFile = 31, 1, "IPersistFile"
    shell = SimpleNamespace(
        CLSID_ShellLink="ShellLink", IID_IShellLink="IShellLink", IID_IShellLinkDataList="IShellLinkDataList",
        FOLDERID_Desktop="Desktop", FOLDERID_Programs="Programs", FOLDERID_RoamingAppData="RoamingAppData",
        SHGetKnownFolderPath=lambda fid, flags=0, token=None: {"Desktop": r"C:\Users\ana\OneDrive - Firm\Desktop",
                                                               "Programs": r"C:\Users\ana\AppData\Roaming\Microsoft\Windows\Start Menu\Programs",
                                                               "RoamingAppData": r"C:\Users\ana\AppData\Roaming"}[fid],
        SHChangeNotify=lambda *args: com.calls.append(("SHChangeNotify", *args)),
    )
    shellcon = SimpleNamespace(SHCNE_UPDATEITEM=0x2000, SHCNF_PATHW=5)
    propsys = SimpleNamespace(IID_IPropertyStore="IPropertyStore", PROPVARIANTType=lambda value, vt: ("PROPVARIANT", value, vt))
    pscon = SimpleNamespace(PKEY_AppUserModel_ID="PKEY_AppUserModel_ID")
    win32com = types.ModuleType("win32com")
    shell_package = types.ModuleType("win32com.shell")
    shell_package.shell, shell_package.shellcon = shell, shellcon
    propsys_package = types.ModuleType("win32com.propsys")
    propsys_package.propsys, propsys_package.pscon = propsys, pscon
    for name, module in (("pythoncom", pythoncom), ("win32com", win32com), ("win32com.shell", shell_package),
                         ("win32com.propsys", propsys_package)):
        monkeypatch.setitem(sys.modules, name, module)
    return com


def test_the_shortcut_is_written_as_windows_documents_it(pywin32, tmp_path):
    path = tmp_path / "Desktop" / "CloseDesk.lnk"
    fields = {"target": r"C:\CloseDesk\.venv\Scripts\pythonw.exe", "arguments": r'"C:\CloseDesk\scripts\launch.py" --app',
              "folder": r"C:\CloseDesk", "icon": r"C:\Users\ana\AppData\Local\CloseDesk\closedesk-1234abcd.ico",
              "icon_index": 0, "description": "CloseDesk", "app_id": app_window.APP_ID}
    shortcut.WinLinks().write(path, fields)
    calls = [call for call in pywin32.calls if call[0] not in ("QueryInterface",)]
    names = [call[0] for call in calls]
    assert names[0] == "CoInitialize" and names[-1] == "CoUninitialize", "COM is started in the thread that writes"
    assert ("CoCreateInstance", "ShellLink", "IShellLink") in calls
    assert ("SetPath", fields["target"]) in calls and ("SetArguments", fields["arguments"]) in calls
    assert ("SetWorkingDirectory", fields["folder"]) in calls and ("SetIconLocation", fields["icon"], 0) in calls
    assert ("SetDescription", "CloseDesk") in calls and ("SetShowCmd", 1) in calls
    # A moved folder: Windows' own "Problem with Shortcut", not a search that could find some other pythonw.exe.
    assert ("SetFlags", 0x100 | 0x40000) in calls
    # The taskbar id, set after the rest (as Microsoft says), then saved.
    id_set = calls.index(("SetValue", "PKEY_AppUserModel_ID", ("PROPVARIANT", "CloseDesk.CloseDesk", 31)))
    assert id_set > names.index("SetShowCmd") and names[id_set + 1] == "Commit"
    assert names.index("Save") > id_set and ("Save", str(path), 0) in calls
    assert path.parent.is_dir()


def test_a_shortcut_is_read_back_with_its_taskbar_id(pywin32, tmp_path):
    path = tmp_path / "CloseDesk.lnk"
    path.write_bytes(b"L")
    pywin32.existing = {"target": r"C:\CloseDesk\.venv\Scripts\pythonw.exe", "arguments": "--app", "folder": r"C:\CloseDesk",
                        "icon": r"C:\x.ico", "icon_index": 0, "description": "CloseDesk", "app_id": "CloseDesk.CloseDesk",
                        "flags": 0x40100}
    found = shortcut.WinLinks().read(path)
    assert found["app_id"] == "CloseDesk.CloseDesk" and found["folder"] == r"C:\CloseDesk" and found["flags"] == 0x40100
    assert ("Load", str(path), 0) in pywin32.calls
    assert shortcut.WinLinks().read(tmp_path / "none.lnk") is None


def test_a_shortcut_with_no_taskbar_id_reads_as_someone_elses(pywin32, tmp_path):
    path = tmp_path / "CloseDesk.lnk"
    path.write_bytes(b"L")
    pywin32.existing = {"target": r"C:\CloseDesk\CloseDesk.bat"}
    assert shortcut.WinLinks().read(path)["app_id"] == ""


def test_the_desktop_and_start_menu_are_windows_known_folders(pywin32, monkeypatch):
    # A Desktop moved into OneDrive is where Windows says, never %USERPROFILE%\Desktop built by hand.
    monkeypatch.delenv(shortcut.DIR_ENV, raising=False)
    places = shortcut.known_folders()
    assert places["Desktop"] == Path(r"C:\Users\ana\OneDrive - Firm\Desktop")
    assert places["Start menu"] == Path(r"C:\Users\ana\AppData\Roaming\Microsoft\Windows\Start Menu\Programs")
    # Where Windows keeps what is pinned to the taskbar: a copy of the Start menu shortcut, followed after a move.
    assert places["Taskbar"] == Path(r"C:\Users\ana\AppData\Roaming") / "Microsoft" / "Internet Explorer" / "Quick Launch" / "User Pinned" / "TaskBar"


def test_a_shortcut_folder_named_for_the_check_keeps_it_off_the_desktop(monkeypatch, tmp_path):
    # The tests and the launcher check (CI) never put a shortcut on the computer's Desktop.
    monkeypatch.setenv(shortcut.DIR_ENV, str(tmp_path / "shortcuts"))
    places = shortcut.known_folders()
    assert places == {"Desktop": tmp_path / "shortcuts" / "Desktop", "Start menu": tmp_path / "shortcuts" / "Start menu",
                      "Taskbar": tmp_path / "shortcuts" / "Taskbar"}
    assert shortcut.user_dir() == tmp_path / "shortcuts"


def test_the_tests_never_reach_the_computers_desktop():
    # conftest names a folder of its own for every test session.
    assert os.environ.get(shortcut.DIR_ENV)


def test_the_guide_says_what_to_do_when_the_python_the_shortcut_runs_is_gone():
    # The shortcut runs the environment's pythonw.exe, which only starts the Python CloseDesk was set up with. With that
    # one uninstalled, Windows' own box says "Python venv launcher is sorry to say ... did not find executable", and
    # nothing of CloseDesk runs to put it right: CloseDesk.bat does.
    guide = (ROOT / "docs" / "SETUP.md").read_text(encoding="utf-8")
    row = next((line for line in guide.splitlines() if "venv launcher is sorry to say" in line), "")
    assert row.startswith("| Windows:") and "CloseDesk.bat" in row, row
    every_start = next(line for line in guide.splitlines() if line.startswith("After CloseDesk-Update or an update by hand"))
    assert "CloseDesk.bat" in every_start and "removed" in every_start, "the guide says the shortcut repairs a Python that went"
    # Swapped by hand, the new folder has no environment yet: the shortcut can't start it either.
    assert "folders swapped" in every_start and "puts it back" in every_start, every_start


# macOS --------------------------------------------------------------------------------------------------------------

# CloseDesk.app is made on a Mac only: its files' modes, its link to Python and its script (run here with bash) mean
# nothing on Windows, where CI's pytest runs too. (CI's macOS pytest runs these for real.)
MAC_FILES = pytest.mark.skipif(os.name == "nt", reason="CloseDesk.app is made on a Mac: file modes, links and bash")


@pytest.fixture
def mac(tmp_path):
    if os.name == "nt":
        pytest.skip("CloseDesk.app is made on a Mac: file modes, links and bash")
    root = _closedesk(tmp_path / "home" / "Close Desk's mail")
    python = tmp_path / "Python.framework" / "Versions" / "3.12" / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    python.parent.mkdir(parents=True)
    python.write_text("", encoding="utf-8")
    registered: list[Path] = []
    apps = tmp_path / "home" / "Applications"
    system = shortcut.Mac(root, apps=apps, home=tmp_path / "home", macos=(15, 6), interpreter=python, register=registered.append)
    return SimpleNamespace(root=root, apps=apps, app=apps / "CloseDesk.app", python=python, registered=registered, system=system,
                           record=tmp_path / "support" / "shortcut.json", tmp=tmp_path)


def _plist(app: Path) -> dict:
    with (app / "Contents" / "Info.plist").open("rb") as handle:
        return plistlib.load(handle)


def test_the_first_launcher_start_puts_closedesk_in_applications(mac):
    said = shortcut.upkeep(mac.system, record=mac.record)
    assert said.ok and "Applications" in said.message
    info = _plist(mac.app)
    # The name the Dock, Spotlight and the menu bar show; one id, kept for good (macOS keys what it remembers to it).
    assert info["CFBundleName"] == info["CFBundleDisplayName"] == "CloseDesk"
    assert info["CFBundleIdentifier"] == shortcut.BUNDLE_ID
    assert info["CFBundleExecutable"] == "CloseDesk" and info["CFBundlePackageType"] == "APPL"
    assert info["CFBundleIconFile"] == "CloseDesk.icns"
    assert info["NSHighResolutionCapable"] is True, "without it the window is blurry on a Retina screen"
    assert info["CloseDeskFolder"] == str(mac.root)
    # Not LSMultipleInstancesProhibited: it refuses CloseDesk to a second person on the Mac (switching users) while the
    # first has it open, saying nothing CloseDesk can show. A second click in one session brings the open one forward
    # without it.
    assert "LSMultipleInstancesProhibited" not in info
    script = mac.app / "Contents" / "MacOS" / "CloseDesk"
    assert script.stat().st_mode & stat.S_IXUSR
    assert (mac.app / "Contents" / "Resources" / "CloseDesk.icns").read_bytes() == (STATIC / "closedesk.icns").read_bytes()
    # The Python that runs CloseDesk, as the app's own: started through this, the Dock says CloseDesk, not Python.
    link = mac.app / "Contents" / "MacOS" / "CloseDesk-python"
    assert link.is_symlink() and os.readlink(link) == str(mac.python)
    assert mac.registered == [mac.app], "Launch Services is told, so Spotlight and the Dock know it at once"
    assert mac.app.is_dir() and not mac.app.is_symlink(), "Spotlight doesn't index an app that is a link"


def test_an_app_made_refusing_a_second_person_is_put_right_at_the_next_start(mac):
    # CloseDesk.app as the last version made it: the next start rewrites its Info.plist and tells Launch Services.
    shortcut.upkeep(mac.system, record=mac.record)
    info = _plist(mac.app)
    info["LSMultipleInstancesProhibited"] = True
    (mac.app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(info, sort_keys=True))
    mac.registered.clear()
    assert shortcut.upkeep(mac.system, record=mac.record).ok
    assert "LSMultipleInstancesProhibited" not in _plist(mac.app) and mac.registered == [mac.app]


def test_macos_26_gets_the_icon_filled_to_its_edges(mac):
    # macOS 26 rounds an app's icon itself, and shrinks one with clear edges onto a grey tile.
    system = shortcut.Mac(mac.root, apps=mac.apps, home=mac.tmp / "home", macos=(26, 1), interpreter=mac.python, register=mac.registered.append)
    shortcut.upkeep(system, record=mac.record)
    icon = (mac.app / "Contents" / "Resources" / "CloseDesk.icns").read_bytes()
    assert icon == (STATIC / "closedesk-full.icns").read_bytes()


def test_nothing_signed_is_copied_into_the_app(mac):
    shortcut.upkeep(mac.system, record=mac.record)
    files = [path for path in mac.app.rglob("*") if path.is_file() and not path.is_symlink()]
    assert sorted(path.name for path in files) == ["CloseDesk", "CloseDesk.icns", "Info.plist", "PkgInfo"]
    assert (mac.app / "Contents" / "MacOS" / "CloseDesk").read_bytes().startswith(b"#!/bin/bash\n")


def test_the_apps_script_opens_closedesk_in_its_window_from_its_folder(mac, tmp_path):
    # Run for real (bash is here too), with a stand-in for the environment's Python that says what it was asked.
    shortcut.upkeep(mac.system, record=mac.record)
    told = tmp_path / "told.txt"
    python = mac.root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/bash\nprintf "%s\\n" "$PWD" "$PATH" "$@" > {told}\n', encoding="utf-8")
    python.chmod(0o755)
    done = subprocess.run(["/bin/bash", str(mac.app / "Contents" / "MacOS" / "CloseDesk")], env={"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done
    folder, path, *args = told.read_text(encoding="utf-8").splitlines()
    assert args == [str(mac.root / "scripts" / "launch.py"), "--app"] and folder == str(mac.root)
    # Opened from the Dock, an app's PATH is only the system's: Homebrew's Tesseract (the OCR) is added.
    assert "/opt/homebrew/bin" in path.split(":")
    log = tmp_path / "home" / "Library" / "Logs" / "CloseDesk" / "CloseDesk-app.log"
    assert log.exists(), "what it says goes to the app's log, as launch.py --app's does"
    # And on which kind of processor it runs (arm64, or x86_64 under Rosetta, where the environment set up for arm64
    # wouldn't load): said in the log, which CI's window check reads.
    assert f"CloseDesk.app opened ({os.uname().machine})" in log.read_text(encoding="utf-8")


def test_the_apps_script_says_when_the_folder_is_gone(mac, tmp_path):
    shortcut.upkeep(mac.system, record=mac.record)
    script = (mac.app / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    assert "can't find its folder" in script and "CloseDesk.command" in script
    # Run with a stand-in for macOS's alert that says what it was asked: the real one would wait for a click (on CI's
    # Mac, for the rest of the job).
    told = tmp_path / "alert.txt"
    alert = tmp_path / "osascript"
    alert.write_text(f'#!/bin/bash\nprintf "%s\\n" "$@" > "{told}"\n', encoding="utf-8")
    alert.chmod(0o755)
    assert script.count("/usr/bin/osascript") == 1
    stood_in = tmp_path / "CloseDesk-script"
    stood_in.write_text(script.replace("/usr/bin/osascript", str(alert)), encoding="utf-8")
    os.rename(mac.root, tmp_path / "gone")
    done = subprocess.run(["/bin/bash", str(stood_in)], env={"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True, timeout=30)
    assert done.returncode == 1
    said = told.read_text(encoding="utf-8")
    assert "CloseDesk can't find its folder" in said and str(mac.root) in said and "CloseDesk.command" in said


def test_without_its_environment_the_app_sets_closedesk_up_in_terminal(mac):
    shortcut.upkeep(mac.system, record=mac.record)
    script = (mac.app / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    assert '/usr/bin/open -a Terminal "$ROOT/CloseDesk.command"' in script


def test_a_folder_name_with_quotes_and_spaces_is_kept_whole_in_the_script(mac):
    shortcut.upkeep(mac.system, record=mac.record)
    script = (mac.app / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    line = next(line for line in script.splitlines() if line.startswith("ROOT="))
    done = subprocess.run(["/bin/bash", "-c", f'{line}\nprintf "%s" "$ROOT"'], capture_output=True, text=True, timeout=10)
    assert done.stdout == str(mac.root)


@pytest.mark.parametrize("where", ["Documents", "Desktop", "Downloads", "Library/Mobile Documents/com~apple~CloudDocs"])
def test_in_a_folder_macos_guards_the_app_opens_closedesk_command_in_terminal(where, tmp_path):
    # An app whose main program is a script, opening files in Documents, Desktop, Downloads or iCloud Drive, runs into
    # macOS's privacy checks; Terminal asks for them as it should. CloseDesk opens from there in the browser, as before.
    home = tmp_path / "home"
    root = _closedesk(home / where / "CloseDesk")
    system = shortcut.Mac(root, apps=home / "Applications", home=home, macos=(15, 0), interpreter=None, register=lambda app: None)
    said = shortcut.upkeep(system, record=tmp_path / "shortcut.json")
    script = (home / "Applications" / "CloseDesk.app" / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    assert script.rstrip().endswith('exec /usr/bin/open -a Terminal "$ROOT/CloseDesk.command"')
    assert "launch.py" not in script.split("ROOT=", 1)[1].split("\n", 1)[1]
    assert "home folder" in said.message, "it says how to get the window: the folder in the home folder"


@pytest.mark.parametrize("setting, where", [
    ("CONTROLLER_INBOX_COST_CODES_DIR", "Library/CloudStorage/OneDrive-Firm/Finance/AP cost codes"),
    ("CONTROLLER_INBOX_INBOX_DIR", "Documents/CloseDesk inbox"),
    ("CONTROLLER_INBOX_DATA_DIR", "Desktop/CloseDesk data"),
])
def test_a_folder_the_settings_put_where_macos_guards_has_the_app_open_closedesk_command_too(setting, where, tmp_path, monkeypatch):
    # The .env can put the data, the mail drop or the AP cost codes elsewhere. CloseDesk started by CloseDesk.app reads
    # them as CloseDesk.app, whose program is a script: macOS asks each time, or says no without a word, and the cost
    # codes or the mail drop read as empty. Through Terminal they work, as they do for CloseDesk.command.
    home = tmp_path / "home"
    root = _closedesk(home / "CloseDesk")
    monkeypatch.setenv(setting, str(home / where))
    system = shortcut.Mac(root, apps=home / "Applications", home=home, macos=(15, 0), interpreter=None, register=lambda app: None)
    said = shortcut.upkeep(system, record=tmp_path / "shortcut.json")
    script = (home / "Applications" / "CloseDesk.app" / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    assert script.rstrip().endswith('exec /usr/bin/open -a Terminal "$ROOT/CloseDesk.command"')
    assert str(home / where) in said.message and setting in said.message, said.message
    # Moved out again (the .env changed): the next start gives the app its window back.
    monkeypatch.setenv(setting, str(home / "CloseDesk folders" / "x"))
    system = shortcut.Mac(root, apps=home / "Applications", home=home, macos=(15, 0), interpreter=None, register=lambda app: None)
    shortcut.upkeep(system, record=tmp_path / "shortcut.json")
    script = (home / "Applications" / "CloseDesk.app" / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    assert script.rstrip().endswith("--app")


def test_the_folders_the_settings_leave_in_closedesks_folder_are_closedesks_folders(tmp_path, monkeypatch):
    home = tmp_path / "home"
    root = _closedesk(home / "CloseDesk")
    for name in ("CONTROLLER_INBOX_COST_CODES_DIR", "CONTROLLER_INBOX_INBOX_DIR", "CONTROLLER_INBOX_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(root)
    system = shortcut.Mac(root, apps=home / "Applications", home=home, macos=(15, 0), interpreter=None, register=lambda app: None)
    assert system.guarded == ""
    assert {folder for _, folder, _ in system.folders} == {root / "data", root / "inbox", root / "AP cost codes"}


def test_a_mac_app_that_is_right_isnt_written_again(mac):
    shortcut.upkeep(mac.system, record=mac.record)
    before = {path: path.lstat().st_mtime_ns for path in mac.app.rglob("*")}
    mac.registered.clear()
    said = shortcut.upkeep(mac.system, record=mac.record)
    assert said.message == "" and mac.registered == []
    assert {path: path.lstat().st_mtime_ns for path in mac.app.rglob("*")} == before


def test_a_deleted_mac_app_isnt_put_back_unless_asked(mac):
    import shutil

    shortcut.upkeep(mac.system, record=mac.record)
    shutil.rmtree(mac.app)
    assert shortcut.upkeep(mac.system, record=mac.record).message == "" and not mac.app.exists()
    said = shortcut.make(mac.system, record=mac.record)
    assert said.ok and _plist(mac.app)["CloseDeskFolder"] == str(mac.root)


def test_a_moved_folder_is_found_again_by_the_mac_app(mac, tmp_path):
    shortcut.upkeep(mac.system, record=mac.record)
    moved = tmp_path / "home" / "CloseDesk"
    mac.root.rename(moved)
    system = shortcut.Mac(moved, apps=mac.apps, home=tmp_path / "home", macos=(15, 6), interpreter=mac.python, register=mac.registered.append)
    said = shortcut.upkeep(system, record=mac.record)
    assert said.ok and "moved" in said.message
    assert _plist(mac.app)["CloseDeskFolder"] == str(moved)
    assert str(moved) in (mac.app / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")


def _bundle_elsewhere(mac, where: Path) -> Path:
    """CloseDesk.app as the person moved it out of ~/Applications (to /Applications, say), and opened from there:
    launch.py --app records where it was opened from."""
    import shutil

    shortcut.upkeep(mac.system, record=mac.record)
    where.mkdir(parents=True, exist_ok=True)
    app = where / "CloseDesk.app"
    shutil.move(str(mac.app), str(app))
    record = json.loads(mac.record.read_text(encoding="utf-8"))
    mac.record.write_text(json.dumps({**record, "apps": [str(app)]}), encoding="utf-8")
    return app


def test_closedesk_app_moved_out_of_applications_is_kept_up_to_date(mac, tmp_path):
    app = _bundle_elsewhere(mac, tmp_path / "Applications")
    newer = tmp_path / "python3.13"
    newer.write_text("", encoding="utf-8")
    system = shortcut.Mac(mac.root, apps=mac.apps, home=tmp_path / "home", macos=(26, 1), interpreter=newer, register=mac.registered.append)
    mac.registered.clear()
    said = shortcut.upkeep(system, record=mac.record)
    assert os.readlink(app / "Contents" / "MacOS" / "CloseDesk-python") == str(newer)
    assert (app / "Contents" / "Resources" / "CloseDesk.icns").read_bytes() == (STATIC / "closedesk-full.icns").read_bytes()
    assert mac.registered == [app] and not mac.app.exists(), "not made again in ~/Applications"
    assert "up to date" in said.message and str(tmp_path / "Applications") in said.message, said.message


def test_closedesk_app_moved_out_of_applications_follows_a_moved_folder(mac, tmp_path):
    # Kept in the Dock from /Applications: after a folder move its alert says one CloseDesk.command start puts it right;
    # that start made a second CloseDesk.app in ~/Applications instead, and the one in the Dock stayed broken.
    app = _bundle_elsewhere(mac, tmp_path / "Applications")
    shortcut.upkeep(mac.system, record=mac.record)  # opened from there: this Mac's CloseDesk.app is that one
    moved = tmp_path / "home" / "CloseDesk"
    mac.root.rename(moved)
    system = shortcut.Mac(moved, apps=mac.apps, home=tmp_path / "home", macos=(15, 6), interpreter=mac.python, register=mac.registered.append)
    said = shortcut.upkeep(system, record=mac.record)
    assert _plist(app)["CloseDeskFolder"] == str(moved)
    assert str(moved) in (app / "Contents" / "MacOS" / "CloseDesk").read_text(encoding="utf-8")
    assert not mac.app.exists(), "a second CloseDesk.app, made in ~/Applications"
    assert "moved" in said.message and str(tmp_path / "Applications") in said.message, said.message


def test_a_recorded_app_that_isnt_closedesks_or_is_gone_is_left_alone(mac, tmp_path):
    app = _bundle_elsewhere(mac, tmp_path / "Applications")
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": "com.example.other"}))
    shortcut.upkeep(mac.system, record=mac.record)
    assert _plist(app) == {"CFBundleIdentifier": "com.example.other"}
    import shutil

    shutil.rmtree(app)
    said = shortcut.make(mac.system, record=mac.record)
    assert not app.exists() and mac.app.exists() and said.ok


@MAC_FILES
def test_the_apps_script_says_where_the_app_was_opened_from(mac, tmp_path):
    # Wherever the person keeps it (/Applications, the Dock's copy): launch.py --app starts Python through that app's
    # link, so the Dock says CloseDesk, and records it, so it is kept up to date and follows a moved folder.
    shortcut.upkeep(mac.system, record=mac.record)
    told = tmp_path / "told.txt"
    python = mac.root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text(f'#!/bin/bash\nprintf "%s\\n" "$CLOSEDESK_APP_BUNDLE" > {told}\n', encoding="utf-8")
    python.chmod(0o755)
    import shutil

    elsewhere = tmp_path / "Applications with a space" / "CloseDesk.app"
    elsewhere.parent.mkdir()
    shutil.copytree(mac.app, elsewhere, symlinks=True)
    done = subprocess.run(["/bin/bash", str(elsewhere / "Contents" / "MacOS" / "CloseDesk")],
                          env={"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done
    assert told.read_text(encoding="utf-8").strip() == os.path.realpath(elsewhere)


def test_a_new_python_is_linked_in_its_place(mac, tmp_path):
    # The environment made again with another Python (the old one was removed): the app runs the new one.
    shortcut.upkeep(mac.system, record=mac.record)
    newer = tmp_path / "python3.13"
    newer.write_text("", encoding="utf-8")
    system = shortcut.Mac(mac.root, apps=mac.apps, home=tmp_path / "home", macos=(15, 6), interpreter=newer, register=mac.registered.append)
    shortcut.upkeep(system, record=mac.record)
    assert os.readlink(mac.app / "Contents" / "MacOS" / "CloseDesk-python") == str(newer)


def test_without_rights_to_applications_the_app_is_made_in_closedesks_folder(mac):
    # Some Macs have an ~/Applications owned by the system (here: one that can't hold a folder at all).
    mac.apps.parent.mkdir(parents=True, exist_ok=True)
    mac.apps.write_text("not a folder", encoding="utf-8")
    said = shortcut.upkeep(mac.system, record=mac.record)
    in_folder = mac.root / "CloseDesk.app"
    assert said.ok and _plist(in_folder)["CloseDeskFolder"] == str(mac.root)
    assert "CloseDesk's folder" in said.message and "Dock" in said.message
    assert mac.record.exists()
    # Kept there from then on: the folder moved, the app in it opens it where it went.
    mac.registered.clear()
    assert shortcut.upkeep(mac.system, record=mac.record).message == "" and mac.registered == []


@MAC_FILES
def test_the_interpreter_linked_is_the_one_that_really_runs(tmp_path):
    # python.org's and Homebrew's Python (a framework): bin/python3.12 only starts Python.app's program, by its own path
    # (the Dock would say Python), so the link is to that program. uv's Python: the real file behind the links.
    prefix = tmp_path / "Python.framework" / "Versions" / "3.12"
    program = prefix / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    program.parent.mkdir(parents=True)
    program.write_text("", encoding="utf-8")
    framework = SimpleNamespace(base_prefix=str(prefix), _base_executable=str(prefix / "bin" / "python3.12"), executable="x")
    assert shortcut.mac_interpreter(framework, {"PYTHONFRAMEWORK": "Python"}.get) == program
    real = tmp_path / "uv" / "cpython-3.12" / "bin" / "python3.12"
    real.parent.mkdir(parents=True)
    real.write_text("", encoding="utf-8")
    (real.parent / "python3").symlink_to(real)
    standalone = SimpleNamespace(base_prefix=str(real.parent.parent), _base_executable=str(real.parent / "python3"), executable="x")
    assert shortcut.mac_interpreter(standalone, {"PYTHONFRAMEWORK": ""}.get) == real
    gone = SimpleNamespace(base_prefix=str(tmp_path / "nowhere"), _base_executable=str(tmp_path / "nowhere" / "python"), executable="x")
    assert shortcut.mac_interpreter(gone, {"PYTHONFRAMEWORK": "Python"}.get) is None


def test_launch_py_finds_the_same_interpreter_as_the_app_links_to(tmp_path):
    # launch.py (only the standard library, before CloseDesk is importable) checks the app's link with its own copy.
    spec = importlib.util.spec_from_file_location("launch_mac_python", ROOT / "scripts" / "launch.py")
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    prefix = tmp_path / "Versions" / "3.12"
    program = prefix / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    program.parent.mkdir(parents=True)
    program.write_text("", encoding="utf-8")
    for fake, config in (
        (SimpleNamespace(base_prefix=str(prefix), _base_executable="", executable="x"), {"PYTHONFRAMEWORK": "Python"}),
        (SimpleNamespace(base_prefix=str(prefix), _base_executable=str(program), executable="x"), {"PYTHONFRAMEWORK": ""}),
    ):
        assert launch.mac_interpreter(fake, config.get) == shortcut.mac_interpreter(fake, config.get) == program
    assert launch.DIR_ENV == shortcut.DIR_ENV and launch.LINKED_PYTHON == shortcut.LINKED_PYTHON


# Where it is offered, and from where it is kept --------------------------------------------------------------------


def test_linux_has_no_shortcut(tmp_path):
    assert shortcut.system_here(platform="linux") is None
    assert shortcut.upkeep(None, record=tmp_path / "x.json").message == ""
    said = shortcut.make(None, record=tmp_path / "x.json")
    # Said, and nothing went wrong: launch.py --shortcut ends with 0 there.
    assert said.ok is True and "no CloseDesk shortcut on Linux" in said.message and "CloseDesk.command" in said.message
    assert shortcut.offer(platform="linux")["offered"] is False


def test_settings_offers_it_on_windows_and_macos():
    windows, mac = shortcut.offer(platform="win32"), shortcut.offer(platform="darwin")
    assert windows["offered"] and windows["label"] == "Add the CloseDesk shortcut again"
    assert "Desktop" in windows["help"] and "Start menu" in windows["help"]
    assert mac["offered"] and "Applications" in mac["help"]


def test_upkeep_in_the_background_says_what_it_did(monkeypatch, capsys):
    monkeypatch.setattr(shortcut, "upkeep", lambda *a, **k: shortcut.Said(True, "Added the CloseDesk shortcut."))
    thread = shortcut.upkeep_soon()
    thread.join(5)
    assert "Added the CloseDesk shortcut." in capsys.readouterr().out


def test_upkeep_in_the_background_never_stops_closedesk(monkeypatch, capsys):
    def broken(*a, **k):
        raise RuntimeError("pywin32 is broken")

    monkeypatch.setattr(shortcut, "upkeep", broken)
    thread = shortcut.upkeep_soon()
    thread.join(5)
    assert not thread.is_alive()


# From CloseDesk's start, and asked for -------------------------------------------------------------------------------


def _start_closedesk(settings, store, monkeypatch) -> list:
    """cli._serve with the server faked; what it asked of the shortcut."""
    from controller_inbox import cli, updates

    def refuse(url, timeout=None):
        raise OSError("no GitHub in the tests")

    monkeypatch.setattr(updates, "_ask_github", refuse)
    monkeypatch.setattr(updates, "start_checking", lambda *a: None)
    monkeypatch.setattr(cli, "_link_stored_mail", lambda *a: None)
    monkeypatch.setattr(cli, "_run_server", lambda app, *, host, port: None)
    kept: list = []
    monkeypatch.setattr(shortcut, "upkeep_soon", lambda new_environment=False, heard=None: kept.append("new" if new_environment else "kept"))
    assert cli._serve(settings, store, host="127.0.0.1", port=8765) == 0
    return kept


def test_closedesk_started_by_a_launcher_keeps_the_shortcut(settings, store, monkeypatch):
    # Every launcher start: the double-click launchers and the window (which starts CloseDesk as they do).
    monkeypatch.setenv("CLOSEDESK_LAUNCHER", "1")
    assert _start_closedesk(settings, store, monkeypatch) == ["kept"]


def test_a_start_whose_environment_launch_py_just_made_says_so_to_the_shortcut_once(settings, store, monkeypatch):
    monkeypatch.setenv("CLOSEDESK_LAUNCHER", "1")
    monkeypatch.setenv(shortcut.NEW_ENVIRONMENT_ENV, "1")
    assert _start_closedesk(settings, store, monkeypatch) == ["new"]
    # What this CloseDesk starts (an update, the start after it) isn't told it again.
    assert shortcut.NEW_ENVIRONMENT_ENV not in os.environ
    assert _start_closedesk(settings, store, monkeypatch) == ["kept"]


def test_closedesk_started_by_hand_leaves_the_shortcut_alone(settings, store, monkeypatch):
    # A developer's python -m controller_inbox run, or the tests: no shortcut made for a folder that may be anywhere.
    monkeypatch.setenv("CLOSEDESK_LAUNCHER", "")
    monkeypatch.delenv("CLOSEDESK_LAUNCHER")
    assert _start_closedesk(settings, store, monkeypatch) == []


def test_the_shortcut_command_makes_it_again_and_says_so(monkeypatch, capsys):
    from controller_inbox import cli

    monkeypatch.setattr(shortcut, "make", lambda *a, **k: shortcut.Said(True, "Added the CloseDesk shortcut on your Desktop."))
    assert cli.main(["shortcut"]) == 0
    assert "Added the CloseDesk shortcut" in capsys.readouterr().out
    monkeypatch.setattr(shortcut, "make", lambda *a, **k: shortcut.Said(False, "CloseDesk couldn't put its shortcut on your Desktop."))
    assert cli.main(["shortcut"]) == 1


# The real thing, on Windows (CI) -------------------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' own shortcuts")
def test_a_real_shortcut_is_written_and_read_back_on_windows(tmp_path):
    root = _closedesk(tmp_path / "Close Desk")
    places = {"Desktop": tmp_path / "Desktop", "Start menu": tmp_path / "Programs"}
    system = shortcut.Windows(root, folders=lambda: dict(places), icon_dir=tmp_path / "icons")
    said = shortcut.upkeep(system, record=tmp_path / "shortcut.json")
    assert said.ok, said.message
    link = shortcut.read_link(places["Desktop"] / "CloseDesk.lnk")
    assert link["app_id"] == "CloseDesk.CloseDesk"
    assert Path(link["target"]) == root / ".venv" / "Scripts" / "pythonw.exe"
    assert link["arguments"] == f'"{root / "scripts" / "launch.py"}" --app' and Path(link["folder"]) == root
    assert Path(link["icon"]).parent == tmp_path / "icons" and link["flags"] & 0x40100 == 0x40100
    modified = (places["Desktop"] / "CloseDesk.lnk").stat().st_mtime_ns
    assert shortcut.upkeep(system, record=tmp_path / "shortcut.json").message == ""
    assert (places["Desktop"] / "CloseDesk.lnk").stat().st_mtime_ns == modified, "a shortcut that is right isn't written again"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' taskbar id")
def test_the_window_takes_the_shortcuts_taskbar_id_on_windows():
    import ctypes

    app_window.set_app_id()
    found = ctypes.c_wchar_p()
    shell32 = ctypes.windll.shell32
    shell32.GetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.POINTER(ctypes.c_wchar_p)]
    assert shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(found)) == 0
    try:
        assert found.value == "CloseDesk.CloseDesk"
    finally:
        ctypes.windll.ole32.CoTaskMemFree(found)


def test_an_app_in_the_tests_folder_isnt_registered_with_launch_services(monkeypatch, tmp_path):
    # Spotlight would offer a CloseDesk.app that is gone once the tests (or the launcher check) end.
    ran: list = []
    monkeypatch.setattr(shortcut.subprocess, "run", lambda cmd, **options: ran.append(cmd))
    monkeypatch.setenv(shortcut.DIR_ENV, str(tmp_path))
    shortcut._lsregister(tmp_path / "CloseDesk.app")
    assert ran == []
    monkeypatch.delenv(shortcut.DIR_ENV)
    shortcut._lsregister(tmp_path / "CloseDesk.app")
    assert ran == [[shortcut.LSREGISTER, "-f", str(tmp_path / "CloseDesk.app")]]


# Settings: "Add the CloseDesk shortcut again", in both UIs ------------------------------------------------------------

WINDOWS_OFFER = shortcut.offer(platform="win32")
ADDED = "Added the CloseDesk shortcut on your Desktop and in your Start menu: it opens CloseDesk in a window of its own."
REFUSED = "CloseDesk couldn't put its shortcut on your Desktop (Access is denied). CloseDesk.bat in CloseDesk's folder still opens it."


@pytest.fixture
def on_windows(monkeypatch):
    """Settings as on Windows, with the shortcut's making standing in: what was asked, and what it says."""
    monkeypatch.setattr(shortcut, "offer", lambda **k: WINDOWS_OFFER)
    asked: list = []
    said = {"now": shortcut.Said(True, ADDED)}
    monkeypatch.setattr(shortcut, "make", lambda *a, **k: asked.append(1) or said["now"])
    return SimpleNamespace(asked=asked, said=said)


def test_settings_offers_to_add_the_shortcut_again(settings, store, on_windows):
    from fastapi.testclient import TestClient

    from controller_inbox import web
    from helpers import PAGE

    client = TestClient(web.create_app(settings, store))
    assert client.get("/api/settings", headers=PAGE).json()["about"]["shortcut"] == WINDOWS_OFFER
    reply = client.post("/api/settings/shortcut", headers=PAGE, json={})
    assert reply.status_code == 200 and reply.json() == {"ok": True, "message": ADDED} and on_windows.asked == [1]
    on_windows.said["now"] = shortcut.Said(False, REFUSED)
    reply = client.post("/api/settings/shortcut", headers=PAGE, json={})
    assert reply.status_code == 409 and reply.json()["detail"] == REFUSED
    assert client.post("/api/settings/shortcut", json={}).status_code == 403, "only CloseDesk's own page may ask"


def test_on_linux_settings_has_no_shortcut_button(settings, store, monkeypatch):
    from fastapi.testclient import TestClient

    from controller_inbox import web
    from helpers import PAGE

    monkeypatch.setattr(shortcut, "offer", lambda **k: {"offered": False, "label": "", "help": ""})
    client = TestClient(web.create_app(settings, store))
    assert client.get("/api/settings", headers=PAGE).json()["about"]["shortcut"]["offered"] is False
    assert WINDOWS_OFFER["label"] not in client.get("/settings").text


def test_classic_setup_adds_the_shortcut_again_and_says_what_it_did(settings, store, on_windows):
    from fastapi.testclient import TestClient

    from controller_inbox import web

    client = TestClient(web.create_app(settings, store))
    page = html.unescape(client.get("/settings").text)
    assert 'action="/settings/shortcut"' in page and WINDOWS_OFFER["label"] in page and WINDOWS_OFFER["help"] in page
    same = {"origin": "http://testserver"}
    reply = client.post("/settings/shortcut", headers=same, follow_redirects=False)
    assert reply.status_code == 303 and reply.headers["location"] == "/settings?notice=shortcut#update"
    assert ADDED in html.unescape(client.get(reply.headers["location"]).text) and on_windows.asked == [1]
    on_windows.said["now"] = shortcut.Said(False, REFUSED)
    reply = client.post("/settings/shortcut", headers=same)
    assert "Access is denied" in reply.text
    assert client.post("/settings/shortcut", headers={"origin": "http://elsewhere.example"}).status_code == 403


def test_settings_add_the_shortcut_again_in_the_workspace(site, page, on_windows):
    page.goto(f"{site}/app/settings#set-about")
    button = page.locator("#set-about button:has-text('Add the CloseDesk shortcut again')")
    button.wait_for()
    assert WINDOWS_OFFER["help"] in page.locator("#set-about").inner_text()
    button.click()
    page.wait_for_selector("#set-about [data-status='shortcut'].ok")
    assert ADDED in page.locator("#set-about [data-status='shortcut']").inner_text()
    assert on_windows.asked == [1]
    on_windows.said["now"] = shortcut.Said(False, REFUSED)
    page.locator("#set-about button:has-text('Add the CloseDesk shortcut again')").click()
    page.wait_for_selector("#set-about [data-status='shortcut'].error")
    assert "Access is denied" in page.locator("#set-about [data-status='shortcut']").inner_text()


def test_settings_add_the_shortcut_again_on_the_classic_page(site, page, on_windows):
    page.goto(f"{site}/settings")
    with page.expect_navigation(url="**/settings*#update"):
        page.click("#update button:has-text('Add the CloseDesk shortcut again')")
    assert ADDED in page.locator("#update").inner_text() and on_windows.asked == [1]


def test_a_file_that_is_right_isnt_written_again_whatever_windows_says_its_mode_is(monkeypatch, tmp_path):
    # Windows has no 0o644: its files read as 0o666, and an icon Explorer is reading can't be replaced.
    path = tmp_path / "closedesk-1234abcd.ico"
    assert shortcut._write(path, b"icon", 0o644) is True
    path.chmod(0o666)
    monkeypatch.setattr(shortcut.os, "name", "nt")
    assert shortcut._write(path, b"icon", 0o644) is False
    monkeypatch.setattr(shortcut.os, "name", "posix")
    assert shortcut._write(path, b"icon", 0o644) is True, "on a Mac the program must be runnable: its mode counts"


# Missed the first time ----------------------------------------------------------------------------------------------


def test_a_shortcut_windows_refused_is_tried_again_at_each_start(windows):
    # Controlled folder access refused the Desktop the first time. The start after took the missing shortcut for one
    # the person had deleted: never made, and nothing more said.
    windows.links.refuse[windows.desktop] = PermissionError(13, "Access is denied")
    first = _upkeep(windows)
    assert first.page and "Access is denied" in first.message
    again = _upkeep(windows)
    assert "Access is denied" in again.message and not again.page, "said on the page once, in the launcher's window each time"
    windows.links.refuse.clear()
    said = _upkeep(windows)
    assert windows.desktop in windows.links.files and "Added the CloseDesk shortcut on your Desktop" in said.message and said.page
    assert "owed" not in json.loads(windows.record.read_text(encoding="utf-8"))
    # And from then on it is the person's to delete.
    del windows.links.files[windows.desktop]
    assert _upkeep(windows).message == "" and windows.desktop not in windows.links.files


def test_the_page_says_once_that_the_shortcut_was_added(settings, store):
    from fastapi.testclient import TestClient

    from controller_inbox import web
    from helpers import PAGE

    app = web.create_app(settings, store)
    client = TestClient(app)
    app.state.shortcut_note.put(shortcut.Said(True, "The CloseDesk shortcut on your Desktop was brought up to date."))
    assert client.get("/api/state", headers=PAGE).json()["shortcut_note"] == "", "nothing the person needs to know"
    app.state.shortcut_note.put(shortcut.Said(True, ADDED, page=True))
    client.get("/chat/window")  # a page that doesn't show it leaves it for one that does
    assert ADDED in html.unescape(client.get("/settings").text)
    assert ADDED not in html.unescape(client.get("/settings").text)
    app.state.shortcut_note.put(shortcut.Said(True, ADDED, page=True))
    assert client.get("/api/state", headers=PAGE).json()["shortcut_note"] == ADDED
    assert client.get("/api/state", headers=PAGE).json()["shortcut_note"] == ""


def test_the_workspace_says_that_the_shortcut_was_added(settings, loaded, page):
    from controller_inbox import web
    from liveserver import serving

    app = web.create_app(settings, loaded)
    app.state.shortcut_note.put(shortcut.Said(True, ADDED, page=True))
    with serving(app) as base:
        page.goto(f"{base}/app")
        page.wait_for_selector(".toast")
        assert ADDED in page.locator(".toast").inner_text()


# CloseDesk already open ---------------------------------------------------------------------------------------------


def _start_beside(monkeypatch, settings, store, health: dict, *, launcher: bool = True) -> list:
    """A launcher's start that finds a CloseDesk open: what it did about the shortcut."""
    from controller_inbox import cli, doctor

    kept: list = []
    monkeypatch.setattr(cli, "_port_to_use", lambda host, port: (port, True))
    monkeypatch.setattr(doctor, "health_on", lambda host, port: health)
    monkeypatch.setattr(shortcut, "upkeep", lambda **k: kept.append(k) or shortcut.Said(True, ADDED, page=True))
    monkeypatch.setenv("CLOSEDESK_LAUNCHER", "1") if launcher else monkeypatch.delenv("CLOSEDESK_LAUNCHER", raising=False)
    args = SimpleNamespace(no_serve=False, host=None, port=8765, no_browser=True, limit=None)
    assert cli._run(settings, store, args) == 0
    return kept


def test_a_start_that_finds_an_older_closedesk_open_still_makes_the_shortcut_and_says_which_it_shows(
    settings, store, monkeypatch, capsys
):
    # As a user met it: CloseDesk-Update ran while CloseDesk was open. CloseDesk.bat then showed the open one, which was
    # still the version before shortcuts, on every start: no shortcut, and nothing said.
    from controller_inbox import version

    monkeypatch.setattr(version, "installed", lambda: ("b" * 40, "2026-11-25"))
    health = {"ok": True, "app": "closedesk", "commit": "a" * 40, "version": "CloseDesk 2026.11.16 (aaaaaaa)"}
    assert len(_start_beside(monkeypatch, settings, store, health)) == 1
    out = " ".join(capsys.readouterr().out.split())
    assert "already open in another window" in out and ADDED in out
    assert "still CloseDesk 2026.11.16 (aaaaaaa), from before the update" in out and "then open CloseDesk again" in out


def test_a_start_that_finds_the_same_closedesk_open_says_nothing_of_versions(settings, store, monkeypatch, capsys):
    from controller_inbox import version

    monkeypatch.setattr(version, "installed", lambda: ("b" * 40, "2026-11-25"))
    health = {"ok": True, "app": "closedesk", "commit": "b" * 40, "version": "CloseDesk 2026.11.25 (bbbbbbb)"}
    assert len(_start_beside(monkeypatch, settings, store, health)) == 1
    assert "before the update" not in capsys.readouterr().out
    # Started by hand (a developer's python -m controller_inbox run): no shortcut is made, as where it starts one.
    assert _start_beside(monkeypatch, settings, store, health, launcher=False) == []
