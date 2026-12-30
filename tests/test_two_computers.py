"""Two computers using one CloseDesk folder (a network share, or a synced folder): warned about, and refused while
another computer has it open."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from controller_inbox import shared_folder as sf

pytestmark = pytest.mark.opens_for_real  # about the database's files, or how it is opened (conftest.py)


class Clock:
    """Time that passes only when waited for, with something to do on each wait (the other computer)."""

    def __init__(self, each=None):
        self.now, self.each, self.waits = 0.0, each, 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.waits += 1
        if self.each:
            self.each(self)


def _computer(monkeypatch, tmp_path, name, home=None, card=None):
    # Each computer has its own network card; a second person on one computer shares it.
    number = card or sum(map(ord, (home or name).split(".")[0].lower()))
    monkeypatch.setattr(sf.uuid, "getnode", lambda: number)
    monkeypatch.setattr(sf.socket, "gethostname", lambda: name)
    monkeypatch.setenv("CLOSEDESK_SHORTCUT_DIR", str(tmp_path / f"own-{home or name}"))


def _mark_of(monkeypatch, tmp_path, name, data):
    _computer(monkeypatch, tmp_path, name)
    mark = sf.Mark(data)
    mark.beat()
    return mark


def _held(data, **kw):
    clock = Clock(kw.pop("each", None))
    return sf.held_elsewhere(data, sleep=clock.sleep, clock=clock, **kw), clock


def test_another_computer_that_is_there_now_is_named(monkeypatch, tmp_path):
    other = _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")

    def beats(clock):
        if clock.waits % 10 == 0:
            _computer(monkeypatch, tmp_path, "OFFICE-PC")
            other.beat()
            _computer(monkeypatch, tmp_path, "HOME-LAPTOP")

    name, clock = _held(tmp_path, each=beats)
    assert name == "OFFICE-PC"
    assert clock.now < sf.WATCH


@pytest.mark.parametrize("their_time", [0, 4_000_000_000, "not a time"])
def test_a_mark_that_stands_still_locks_nobody_out_whatever_its_clock_says(monkeypatch, tmp_path, their_time):
    """A crash, a power cut or a laptop asleep leaves the mark as it was; the other computer's clock may be years out."""
    _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    path = tmp_path / sf.MARK_NAME
    path.write_text(json.dumps({**json.loads(path.read_text()), "time": their_time}))
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    name, clock = _held(tmp_path)
    assert name == ""
    assert sf.WATCH <= clock.now < sf.WATCH + 2


OFFICE_CARD = sum(map(ord, "office-pc"))


@pytest.mark.parametrize(
    "name, home, card",
    [("OFFICE-PC", None, None), ("office-pc.lan", None, None), ("Renamed-PC", "OFFICE-PC", None), ("OFFICE-PC", "second-user", OFFICE_CARD),
     ("OFFICE-PC", "OFFICE-PC", 77)],  # the last: the same person, another network card read (a VPN)
)
def test_the_same_computer_is_never_refused_nor_kept_waiting(monkeypatch, tmp_path, name, home, card):
    _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _computer(monkeypatch, tmp_path, name, home, card)
    held, clock = _held(tmp_path)
    assert held == "" and clock.waits == 0


@pytest.mark.parametrize("name, home", [("OFFICE-PC", "another"), ("Ann-new-laptop", "OFFICE-PC")])
def test_two_computers_with_one_name_or_set_up_as_copies_are_two(monkeypatch, tmp_path, name, home):
    other = _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _computer(monkeypatch, tmp_path, name, home, card=99)

    def beats(clock):
        _computer(monkeypatch, tmp_path, "OFFICE-PC")
        other.beat()
        _computer(monkeypatch, tmp_path, name, home, card=99)

    assert _held(tmp_path, each=beats)[0] == "OFFICE-PC"


def test_closing_takes_the_mark_away_and_another_computers_is_left(monkeypatch, tmp_path):
    mine = _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    mine.stop()
    assert not (tmp_path / sf.MARK_NAME).exists()
    first = _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _mark_of(monkeypatch, tmp_path, "HOME-LAPTOP", tmp_path)
    first.stop()
    assert sf.read_mark(tmp_path)["computer"] == "HOME-LAPTOP"


def test_once_a_left_mark_is_found_still_the_next_start_does_not_watch_it_again(monkeypatch, tmp_path):
    _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    sf.take_over(tmp_path)
    held, clock = _held(tmp_path)
    assert held == "" and clock.waits == 0


def test_a_second_start_here_that_ends_leaves_the_open_one_marked(monkeypatch, tmp_path):
    _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    second = _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)  # a status check, a second double-click
    second.stop()
    assert sf.read_mark(tmp_path)["computer"] == "OFFICE-PC"


def test_a_taken_over_mark_is_removed_by_the_start_that_follows(monkeypatch, tmp_path):
    _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    sf.take_over(tmp_path)
    mine = sf.Mark(tmp_path)
    mine.beat()
    mine.stop()
    assert not (tmp_path / sf.MARK_NAME).exists()


def test_a_mark_that_goes_or_cannot_be_read_refuses_nobody(monkeypatch, tmp_path):
    _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    name, clock = _held(tmp_path, each=lambda c: (tmp_path / sf.MARK_NAME).unlink(missing_ok=True))
    assert name == "" and clock.now < 2
    (tmp_path / sf.MARK_NAME).write_text('{"comp')
    assert _held(tmp_path)[0] == ""
    (tmp_path / sf.MARK_NAME).write_text('[1]')
    assert _held(tmp_path)[0] == ""


def test_a_mark_nested_too_deep_to_read_stops_no_start(monkeypatch, tmp_path):
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    (tmp_path / sf.MARK_NAME).write_text("[" * 200_000)
    held, clock = _held(tmp_path)
    assert held == "" and clock.now <= sf.POLL


def test_a_laptop_that_wakes_and_finds_another_computer_there_says_so_until_it_is_gone(monkeypatch, tmp_path):
    laptop = _mark_of(monkeypatch, tmp_path, "HOME-LAPTOP", tmp_path)
    office = _mark_of(monkeypatch, tmp_path, "OFFICE-PC", tmp_path)  # opened while the laptop slept
    assert office.other == ""
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    laptop.beat()
    assert laptop.other == "OFFICE-PC"
    _computer(monkeypatch, tmp_path, "OFFICE-PC")
    office.beat()
    assert office.other == "HOME-LAPTOP"
    office.stop()
    _computer(monkeypatch, tmp_path, "HOME-LAPTOP")
    for _ in range(sf.QUIET + 1):
        laptop.beat()
    assert laptop.other == ""


@pytest.mark.parametrize(
    "folder, platform, extra, where",
    [
        ("/home/ann/OneDrive/CloseDesk", "linux", {}, "OneDrive"),
        ("/home/ann/OneDrive - Taz Ltd/Documents/CloseDesk", "linux", {}, "OneDrive"),
        ("/home/ann/Dropbox (Taz)/CloseDesk", "linux", {}, "Dropbox"),
        ("/home/ann/Google Drive/CloseDesk", "linux", {}, "Google Drive"),
        ("/home/ann/iCloudDrive/CloseDesk", "linux", {}, "iCloud"),
        ("/home/ann/Library/Mobile Documents/com~apple~CloudDocs/CloseDesk", "darwin", {}, "iCloud"),
        ("/home/ann/Library/CloudStorage/OneDrive-Taz/CloseDesk", "darwin", {}, "OneDrive"),
        ("/home/ann/Library/CloudStorage/GoogleDrive-a@b.com/My Drive/CloseDesk", "darwin", {}, "Google Drive"),
        ("/data/work/CloseDesk", "linux", {"OneDriveCommercial": "/data/work"}, "OneDrive"),
    ],
)
def test_a_synced_folder_is_warned_about(folder, platform, extra, where):
    said = sf.place_warning(PurePosixPath(folder), platform=platform, env=extra, home=PurePosixPath("/home/ann"), mounts="")
    assert where in said and "move" in said


@pytest.mark.parametrize(
    "folder",
    [
        "/home/ann/OneDrive notes/CloseDesk",
        "/home/ann/Documents/OneDrive/CloseDesk",
        "/home/ann/My Dropbox export/CloseDesk",
        "/home/ann/Scans/Dropbox",
        "/home/ann/CloseDesk",
        "/home/ann/iCloud photos/CloseDesk",
    ],
)
def test_a_folder_that_only_sounds_like_one_is_not(folder):
    assert sf.place_warning(PurePosixPath(folder), platform="linux", env={"OneDrive": ""}, home=PurePosixPath("/home/ann"), mounts="") == ""


def test_a_dropbox_kept_somewhere_else_is_known_by_its_own_note(tmp_path):
    home = tmp_path / "home"
    (home / ".dropbox").mkdir(parents=True)
    (home / ".dropbox" / "info.json").write_text(json.dumps({"business": {"path": str(tmp_path / "Team files")}}))
    platform = "win32" if os.name == "nt" else "linux"
    said = sf.place_warning(tmp_path / "Team files" / "CloseDesk", platform=platform, env={}, home=home, mounts="", drive_type=lambda root: 3)
    assert "Dropbox" in said


MOUNTS = "/dev/sda1 / ext4 rw 0 0\n//srv/acc /mnt/acc\\040team cifs rw 0 0\nnas:/x /mnt/nfs nfs4 rw 0 0\n/dev/sdb1 /mnt/nfs-notes ext4 rw 0 0\n"
MAC_MOUNTS = "/dev/disk3s1 on / (apfs, local)\n//ann@srv/acc on /Volumes/Acc Team (smbfs, nodev)\n/dev/disk4 on /Volumes/USB (msdos, local)\n"


@pytest.mark.parametrize(
    "folder, platform, mounts, network",
    [
        ("/mnt/acc team/CloseDesk", "linux", MOUNTS, True),
        ("/mnt/nfs/CloseDesk", "linux", MOUNTS, True),
        ("/mnt/nfs-notes/CloseDesk", "linux", MOUNTS, False),
        ("/home/ann/CloseDesk", "linux", MOUNTS, False),
        ("/Volumes/Acc Team/CloseDesk", "darwin", MAC_MOUNTS, True),
        ("/Volumes/USB/CloseDesk", "darwin", MAC_MOUNTS, False),
    ],
)
def test_a_network_drive_is_warned_about_on_mac_and_linux(folder, platform, mounts, network):
    said = sf.place_warning(PurePosixPath(folder), platform=platform, env={}, home=PurePosixPath("/home/ann"), mounts=mounts)
    assert ("network drive" in said) is network


@pytest.mark.parametrize(
    "folder, kind, network",
    [
        ("\\\\server\\share\\CloseDesk", 0, True),
        ("\\\\?\\UNC\\server\\share\\CloseDesk", 0, True),
        ("Z:\\CloseDesk", 4, True),
        ("C:\\CloseDesk", 3, False),
        ("\\\\?\\C:\\CloseDesk", 3, False),
    ],
)
def test_a_network_drive_is_warned_about_on_windows(folder, kind, network):
    said = sf.place_warning(folder, platform="win32", env={}, home="C:\\Users\\ann", drive_type=lambda root: kind)
    assert ("network drive" in said) is network


@pytest.mark.parametrize("folder, synced", [("G:\\My Drive\\CloseDesk", True), ("G:\\Shared drives\\Acc\\CloseDesk", True), ("C:\\My Drive\\CloseDesk", False), ("D:\\Work\\My Drive\\CloseDesk", False)])
def test_google_drive_on_windows_is_a_drive_of_its_own(folder, synced):
    said = sf.place_warning(folder, platform="win32", env={}, home="C:\\Users\\ann", drive_type=lambda root: 3)
    assert ("Google Drive" in said) is synced


def test_windows_onedrive_is_matched_whatever_the_capitals():
    said = sf.place_warning(
        "c:\\users\\ann\\onedrive - taz\\CloseDesk", platform="win32", env={}, home="C:\\Users\\Ann", drive_type=lambda root: 3
    )
    assert "OneDrive" in said


# --- every way in ------------------------------------------------------------------------------------------------

RUN = """
import socket, sys
socket.gethostname = lambda: sys.argv[1]
from controller_inbox import shared_folder
shared_folder.WATCH = 3.0
shared_folder.BEAT = 0.3
from controller_inbox.cli import main
raise SystemExit(main(sys.argv[2:]))
"""

OTHER = """
import socket, sys, time
socket.gethostname = lambda: "OFFICE-PC"
from controller_inbox import shared_folder
shared_folder.BEAT = 0.3
mark = shared_folder.Mark(sys.argv[1])
mark.start()
print("open", flush=True)
time.sleep(120)
"""


def _env(tmp_path, who):
    return {
        **os.environ,
        "PYTHONPATH": str(Path(sf.__file__).resolve().parents[1]),  # this tree's CloseDesk, installed or not
        "CONTROLLER_INBOX_DATA_DIR": str(tmp_path / "data"),
        "CONTROLLER_INBOX_INBOX_DIR": str(tmp_path / "inbox"),
        "CONTROLLER_INBOX_LLM": "false",
        "CLOSEDESK_SHORTCUT_DIR": str(tmp_path / f"own-{who}"),
    }


def _cli(tmp_path, *args):
    return subprocess.run(
        [sys.executable, "-c", RUN, "HOME-LAPTOP", *args], env=_env(tmp_path, "home"), cwd=tmp_path,
        capture_output=True, text=True, timeout=90,
    )


def test_every_way_in_is_refused_while_another_computer_has_it_open(tmp_path):
    (tmp_path / "data").mkdir()
    other = subprocess.Popen(
        [sys.executable, "-c", OTHER, str(tmp_path / "data")], env=_env(tmp_path, "office"), stdout=subprocess.PIPE, text=True
    )
    try:
        assert other.stdout.readline().strip() == "open"
        for args in (["run", "--no-serve"], ["serve", "--port", "9731"], ["overnight"]):
            done = _cli(tmp_path, *args)
            assert done.returncode == 1, (args, done.stdout, done.stderr)
            assert "open on another computer (OFFICE-PC)" in done.stdout
            assert not (tmp_path / "data" / "closedesk.db").exists()  # nothing of the data was touched
    finally:
        other.kill()
        other.wait()
    done = _cli(tmp_path, "run", "--no-serve")  # it crashed: its mark is left, and locks nobody out
    assert done.returncode == 0, (done.stdout, done.stderr)
    assert not (tmp_path / "data" / sf.MARK_NAME).exists()


@pytest.mark.parametrize("module", ["app_window", "shared_folder", "shortcut", "cli", "doctor", "web"])
def test_each_way_in_can_be_loaded_first(module):
    env = {**os.environ, "PYTHONPATH": str(Path(sf.__file__).resolve().parents[1])}
    done = subprocess.run([sys.executable, "-c", f"import controller_inbox.{module}"], env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr


def test_the_window_says_so_and_opens_nothing(monkeypatch, tmp_path):
    from argparse import Namespace

    from controller_inbox import app_window

    said = []
    monkeypatch.setenv("CONTROLLER_INBOX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CONTROLLER_INBOX_INBOX_DIR", str(tmp_path / "inbox"))
    monkeypatch.setattr(app_window, "tell", said.append)
    monkeypatch.setattr(app_window.shared_folder, "held_elsewhere", lambda *a, **k: "OFFICE-PC")
    assert app_window.prepare(Namespace(host=None, port=9732), webview=None) is None
    assert "OFFICE-PC" in said[0]


def test_the_pages_show_the_warnings(settings_in_onedrive):
    from fastapi.testclient import TestClient

    from controller_inbox.web import create_app

    app = create_app(settings_in_onedrive)
    client = TestClient(app, base_url="http://127.0.0.1")
    for url in ("/", "/settings", "/app"):
        page = client.get(url)
        assert page.status_code == 200 and "is in OneDrive" in page.text, url
    app.state.mark = sf.Mark(settings_in_onedrive.data_dir)
    app.state.mark.other = "OFFICE-PC"
    assert "OFFICE-PC" in client.get("/settings").text


@pytest.fixture
def settings_in_onedrive(tmp_path, monkeypatch):
    from controller_inbox.config import Settings

    monkeypatch.setenv("OneDrive", str(tmp_path / "cloud"))
    return Settings(data_dir=tmp_path / "cloud" / "data", inbox_dir=tmp_path / "cloud" / "inbox", llm=False)


def test_a_local_folder_shows_no_warning(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from controller_inbox.config import Settings
    from controller_inbox.web import create_app

    monkeypatch.delenv("OneDrive", raising=False)
    settings = Settings(data_dir=tmp_path / "OneDrive notes" / "data", inbox_dir=tmp_path / "inbox", llm=False)
    page = TestClient(create_app(settings), base_url="http://127.0.0.1").get("/settings").text
    assert "folder-warning" not in page


def test_the_self_check_leaves_the_database_alone_while_another_computer_has_it(tmp_path, monkeypatch):
    from controller_inbox import doctor
    from controller_inbox.config import Settings

    settings = Settings(data_dir=tmp_path / "data", inbox_dir=tmp_path / "inbox", llm=False)
    monkeypatch.setattr(doctor.shared_folder, "held_elsewhere", lambda *a, **k: "OFFICE-PC")
    monkeypatch.setattr(doctor.sys, "platform", "win32")  # classic Outlook's check reads the database too
    monkeypatch.setattr("controller_inbox.outlook_desktop.available", lambda: "")
    found = doctor.checks(port=False, settings=settings)
    assert any(c.state == doctor.PROBLEM and "OFFICE-PC" in c.text for c in found)
    assert not settings.db_path.exists()


def test_an_empty_note_of_this_computer_is_written_again(tmp_path, monkeypatch):
    """A power cut can leave the file empty: it stayed so for good, and a renamed computer had nothing else to go by."""
    from controller_inbox import shortcut

    monkeypatch.setattr(shortcut, "user_dir", lambda: tmp_path)
    (tmp_path / "computer-id").write_text("", encoding="utf-8")
    first = sf.computer_id()
    assert first and sf.computer_id() == first
