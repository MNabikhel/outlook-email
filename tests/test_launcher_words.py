"""What a person reads when the launcher or a start can't go on: what happened and the one next thing to do, with no
command to type and no raw error lines."""

from __future__ import annotations

import errno
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest
import test_launch

from controller_inbox import cli, doctor, folder_mail, unread_files
from controller_inbox.store import Store

ROOT = test_launch.ROOT
launch = test_launch.launch  # the fixture

posix = pytest.mark.skipif(sys.platform == "win32", reason="CloseDesk.command is for a Mac and Linux")


def _without_python(tmp_path) -> tuple[Path, dict]:
    """CloseDesk.command in a folder of its own, on a computer where it finds no Python, with a stand-in uv."""
    folder = tmp_path / "Close Desk"
    (folder / "scripts").mkdir(parents=True)
    (folder / "scripts" / "launch.py").write_text("import sys; print('ran by', sys.prefix)\n", encoding="utf-8")
    text = (ROOT / "CloseDesk.command").read_text(encoding="utf-8")
    (folder / "CloseDesk.command").write_text(text.replace("\ntries=0\n", "\nfind_python() { return 1; }\ntries=0\n"), encoding="utf-8")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").write_text(
        f'#!/bin/sh\necho asked >> "{tmp_path}/uv-ran"\nfor last; do :; done\nexec "{sys.executable}" -m venv --without-pip "$last"\n',
        encoding="utf-8")
    (tools / "uv").chmod(0o755)
    return folder, {**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "HOME": str(tmp_path), "XDG_DATA_HOME": str(tmp_path)}


def _at_a_window(command: list[str], env: dict, typed: bytes) -> str:
    """Run ``command`` as a double-click does, in a window a person types in."""
    import pty
    import select

    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe(command[0], command, env)
    said, sent, until = b"", 0, time.monotonic() + 40
    while time.monotonic() < until:
        if select.select([fd], [], [], 0.2)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            said += chunk
        if sent == 0 and b"ress Enter" in said:
            os.write(fd, typed)
            sent = 1
        elif sent == 1 and b"Press Enter to close" in said:
            os.write(fd, b"\n")
            sent = 2
    if os.waitpid(pid, os.WNOHANG) == (0, 0):
        time.sleep(1)
        if os.waitpid(pid, os.WNOHANG) == (0, 0):
            os.kill(pid, 9)  # still waiting to be typed to
            os.waitpid(pid, 0)
    return said.decode("utf-8", "replace")


@posix
def test_with_no_python_nothing_is_to_be_typed_into_a_terminal(tmp_path):
    folder, env = _without_python(tmp_path)
    done = subprocess.run(["bash", str(folder / "CloseDesk.command")], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 1 and "needs Python 3.11 or newer" in done.stdout, done.stdout
    assert "Terminal" not in done.stdout and "bash " not in done.stdout and "--get-python" not in done.stdout, done.stdout
    assert not (tmp_path / "uv-ran").exists()


@posix
@pytest.mark.parametrize("typed", [b"\n", b"no\n"])
def test_with_no_python_nothing_is_downloaded_unless_the_person_says_yes(tmp_path, typed):
    folder, env = _without_python(tmp_path)
    said = _at_a_window(["bash", str(folder / "CloseDesk.command")], env, typed)
    assert "type Y and press Enter" in said and not (tmp_path / "uv-ran").exists(), said


@posix
def test_with_no_python_typing_y_gets_closedesk_one_of_its_own(tmp_path):
    folder, env = _without_python(tmp_path)
    said = _at_a_window(["bash", str(folder / "CloseDesk.command")], env, b"y\n")
    assert f"ran by {folder / '.venv'}" in said and (tmp_path / "uv-ran").exists(), said


def test_the_windows_launcher_has_no_command_to_type():
    text = (ROOT / "CloseDesk.bat").read_text(encoding="utf-8")
    shown = "\n".join(line for line in text.splitlines() if line.startswith("echo"))
    assert "Command Prompt" not in shown and "--get-python" not in shown and "--check" not in shown
    assert "press Y" in text and "choice /c YN" in text
    for launcher in ("CloseDesk.bat", "CloseDesk.command"):
        ends = [line for line in (ROOT / launcher).read_text(encoding="utf-8").splitlines() if "couldn't finish setting up" in line]
        assert ends and "--check" not in ends[0] and "CloseDesk-Update" in ends[0], ends


def _an_install_that_says(launch, monkeypatch, line: str):
    monkeypatch.setattr(launch, "install", launch.really_install)
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    monkeypatch.setattr(launch, "find_uv", lambda: "uv")
    monkeypatch.setattr(launch.importlib.util, "find_spec", lambda name: name)
    monkeypatch.setattr(launch.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10**12, 0, 10**12))

    def run(cmd, stdout=None, **_options):
        stdout.write(line + "\n")
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(launch.subprocess, "run", run)


def test_an_install_without_the_internet_shows_no_error_lines(launch, monkeypatch, capsys):
    _an_install_that_says(launch, monkeypatch, "Traceback (most recent call last): urllib3 NewConnectionError")
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "couldn't install what it needs" in out and "try again when it is back" in out and str(launch.LOG) in out
    assert "Traceback" not in out and "NewConnectionError" not in out and "lines above" not in out, out
    assert "Traceback" in launch.LOG.read_text(encoding="utf-8")


def test_a_file_an_antivirus_holds_is_not_blamed_on_the_internet(launch, monkeypatch, capsys):
    _an_install_that_says(launch, monkeypatch, "error: The process cannot access the file because it is being used by another process. (os error 32)")
    monkeypatch.setattr(launch, "WINDOWS", True)
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "antivirus" in out and "Restart the computer" in out and "internet" not in out, out


def test_an_update_without_the_internet_shows_no_error_line(launch, monkeypatch, capsys):
    monkeypatch.setenv("CLOSEDESK_UPDATE_URL", "http://127.0.0.1:9/none.zip")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    assert launch.update() == 1
    out = capsys.readouterr().out
    assert "try again when the internet is back" in out, out
    assert "Errno" not in out and "urlopen" not in out and "Couldn't download http" not in out, out


@pytest.fixture
def here(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in [name for name in os.environ if name.startswith("CONTROLLER_INBOX_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("CONTROLLER_INBOX_UPDATE_CHECK", "false")
    monkeypatch.setenv("CONTROLLER_INBOX_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    return tmp_path


def test_a_folder_that_cant_be_written_shows_no_error_code(here, monkeypatch):
    from controller_inbox.config import Settings

    def refuse(self, *args, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied", str(self))

    settings = Settings()
    monkeypatch.setattr(Path, "write_text", refuse)
    found = doctor._folders(settings)
    assert found.state == doctor.PROBLEM and "can't write" in found.text and "Errno" not in found.text, found.text


def test_a_database_that_cant_be_read_says_one_thing_to_do(here, monkeypatch):
    from controller_inbox import backups
    from controller_inbox.config import Settings

    def locked(settings):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(backups, "opens", locked)
    found = doctor._database(Settings())
    assert "database is locked" not in found.text and found.todo.startswith("Restart the computer"), found


def test_a_start_that_fails_unforeseen_shows_no_traceback(here, monkeypatch, capsys):
    def boom(*args):
        raise PermissionError(errno.EACCES, "Permission denied", "data/inbox.db")

    monkeypatch.setattr(cli, "_run", boom)
    assert cli.main(["run", "--no-browser"]) == 1
    out = capsys.readouterr().out
    assert "Open CloseDesk again" in out and "Errno" not in out and "Traceback" not in out, out
    log = here / "data" / "last-problem.log"
    assert str(log.resolve()) in out and "Permission denied" in log.read_text(encoding="utf-8")


def test_a_disk_that_fills_during_a_start_is_said(here, monkeypatch, capsys):
    def full(*args):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(cli, "_run", full)
    assert cli.main(["run", "--no-browser"]) == 1
    assert "disk is full" in capsys.readouterr().out


@posix
def test_an_environment_that_cant_be_removed_shows_no_error_lines(tmp_path):
    """Another person's folder, or a read-only one: "rm: cannot remove ..." came before the words that explain it."""
    folder, env = _without_python(tmp_path)
    shutil.copy(ROOT / "CloseDesk.command", folder)
    (folder / ".venv").mkdir()
    (tmp_path / "tools" / "rm").write_text("#!/bin/sh\necho 'rm: cannot remove: Permission denied' >&2\nexit 1\n", encoding="utf-8")
    (tmp_path / "tools" / "rm").chmod(0o755)
    done = subprocess.run(["bash", str(folder / "CloseDesk.command")], env={**env, "CLOSEDESK_PYTHON": sys.executable},
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and "cannot remove" not in done.stdout + done.stderr, done.stdout + done.stderr


@posix
@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="root writes in a read-only folder")
def test_a_read_only_folder_is_not_answered_with_an_update_as_well(tmp_path):
    """"Move the folder" was followed by "double-click CloseDesk-Update", which can't write there either."""
    folder, env = _without_python(tmp_path)
    shutil.copy(ROOT / "CloseDesk.command", folder)
    (folder / "scripts" / "launch.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / ".venv" / "bin" / "python").symlink_to(sys.executable)
    folder.chmod(0o555)
    try:
        done = subprocess.run(["bash", str(folder / "CloseDesk.command")], env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=120)
    finally:
        folder.chmod(0o755)
    assert "CloseDesk stopped" in done.stdout and "CloseDesk-Update" not in done.stdout, done.stdout


# A folder two people of one computer can both write in ----------------------------------------------------------


def _someone_elses_set_up(tmp_path) -> tuple[Path, dict]:
    """CloseDesk in a shared folder, set up by one person with a Python in their own folder, which the one starting it
    now can't run; the folder's ``.venv`` is not theirs (their Python says another number for them)."""
    folder, env = _without_python(tmp_path)
    shutil.copy(ROOT / "CloseDesk.command", folder)
    for name in ("launch.py", "check_deps.py"):
        shutil.copy(ROOT / "scripts" / name, folder / "scripts")
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / ".venv" / "bin" / "python").symlink_to(tmp_path / "their own folder" / "python3")
    (folder / ".venv" / "theirs.txt").write_text("the first person's set-up", encoding="utf-8")
    second = tmp_path / "second persons python"
    second.write_text(
        f'#!/bin/sh\n[ "$1" = -c ] && exec "{sys.executable}" "$@"\n'
        f'exec "{sys.executable}" -c \'import os, runpy, sys; os.getuid = lambda: {os.getuid() + 1}; sys.argv = sys.argv[1:]; '
        'sys.path.insert(0, os.path.dirname(sys.argv[0])); runpy.run_path(sys.argv[0], run_name="__main__")\' "$@"\n',
        encoding="utf-8")
    second.chmod(0o755)
    return folder, {**env, "CLOSEDESK_PYTHON": str(second)}


@posix
@pytest.mark.parametrize("args", [[], ["--update"]])
def test_a_second_person_leaves_the_first_ones_set_up_and_is_told_what_to_do(tmp_path, args):
    folder, env = _someone_elses_set_up(tmp_path)
    done = subprocess.run(["bash", str(folder / "CloseDesk.command"), *args], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=300)
    assert (folder / ".venv" / "theirs.txt").exists(), done.stdout + done.stderr
    assert (folder / ".venv" / "bin" / "python").is_symlink()
    assert done.returncode == 1 and "set up for another person" in done.stdout, done.stdout + done.stderr
    assert "Download ZIP" in done.stdout and "First run" not in done.stdout, done.stdout


@posix
def test_a_python_downloaded_by_a_second_person_doesnt_replace_the_first_ones_set_up(tmp_path):
    folder, env = _someone_elses_set_up(tmp_path)
    second = env["CLOSEDESK_PYTHON"]
    # The stand-in uv makes an environment whose Python is the second person's.
    (tmp_path / "tools" / "uv").write_text(
        f'#!/bin/sh\nfor last; do :; done\nmkdir -p "$last/bin" && cp "{second}" "$last/bin/python"\n', encoding="utf-8")
    done = subprocess.run(["bash", str(folder / "CloseDesk.command"), "--get-python"], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=300)
    assert (folder / ".venv" / "theirs.txt").exists(), done.stdout + done.stderr
    assert done.returncode == 1 and "set up for another person" in done.stdout, done.stdout + done.stderr


@posix
def test_with_no_python_of_their_own_a_second_person_removes_nothing(tmp_path):
    folder, env = _someone_elses_set_up(tmp_path)
    text = (folder / "CloseDesk.command").read_text(encoding="utf-8")
    (folder / "CloseDesk.command").write_text(text.replace("\ntries=0\n", "\nfind_python() { return 1; }\ntries=0\n"), encoding="utf-8")
    done = subprocess.run(["bash", str(folder / "CloseDesk.command")], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)
    assert (folder / ".venv" / "theirs.txt").exists(), done.stdout + done.stderr


def test_on_windows_a_set_up_whose_python_is_in_another_persons_folder_is_theirs(launch, monkeypatch, tmp_path):
    users = tmp_path / "Users"
    for name in ("alice", "bob"):
        (users / name).mkdir(parents=True)
    monkeypatch.setattr(launch, "WINDOWS", True)
    monkeypatch.setenv("USERPROFILE", str(users / "bob"))

    def made_with(home: Path) -> bool:
        (launch.VENV / "pyvenv.cfg").write_text(f"home = {home}\nversion = 3.12.1\n", encoding="utf-8")
        return launch.another_persons_environment()

    assert made_with(users / "alice" / "AppData" / "Python312")
    assert not made_with(users / "bob" / "AppData" / "Python312")  # their own
    assert not made_with(users / "carol" / "Python312")  # nobody here: a folder brought from another computer
    assert not made_with(tmp_path / "Program Files" / "Python312")


def test_another_persons_set_up_is_never_asked_to_be_made_again(launch, monkeypatch):
    monkeypatch.setattr(launch, "another_persons_environment", lambda: True, raising=False)
    project = launch.ROOT / "pyproject.toml"
    project.write_text(project.read_text(encoding="utf-8").replace("fastapi>=0.1", "surely-not-installed>=1"), encoding="utf-8")
    launch.install_works = False
    assert launch.ensure_packages() == 1


def test_the_launcher_window_shows_no_error_lines_of_a_file_it_couldnt_read(settings, monkeypatch, capsys, tmp_path):
    """A damaged .msg file printed fifty lines of Python into the window: the plain sentence stays, the rest is kept."""
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    settings.ensure_data_dir()
    bad = settings.inbox_incoming / "book.msg"
    bad.write_bytes(b"PK\x03\x04junk")
    os.utime(bad, (1, 1))
    logger = logging.getLogger("controller_inbox")
    before = list(logger.handlers)
    last = logging.lastResort
    assert cli.main(["run", "--no-serve", "--no-browser"]) == 0
    shown = capsys.readouterr()
    assert "Could not read book.msg" in shown.out
    assert "Traceback" not in shown.out + shown.err
    kept = (settings.data_dir / "problems.log").read_text(encoding="utf-8")
    assert "Couldn't read book.msg" in kept and "Traceback" in kept
    assert logger.handlers == before and logging.lastResort is last


def _refuse_moves_into(monkeypatch, *folders):
    """What a drop folder that is read-only, or a file another program holds, does to a move."""
    real = shutil.move

    def move(source, target):
        if any(Path(target).is_relative_to(folder) for folder in folders):
            raise PermissionError(errno.EACCES, "Permission denied", str(source))
        return real(source, target)

    monkeypatch.setattr(folder_mail.shutil, "move", move)


def _run_in_a_window(settings, monkeypatch, capsys) -> str:
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    assert cli.main(["run", "--no-serve", "--no-browser"]) == 0
    shown = capsys.readouterr()
    assert "Traceback" not in shown.out + shown.err
    return shown.out


def _drop_one(settings, name: str, data: bytes):
    settings.ensure_data_dir()
    path = settings.inbox_incoming / name
    path.write_bytes(data)
    os.utime(path, (1, 1))
    return path


NOTE = b"Subject: Budget\nFrom: Dana <dana@corp.example>\nDate: Tue, 22 Sep 2026 09:00:00 -0400\nMessage-ID: <%s@corp.example>\n\nNotes.\n"


def test_the_window_says_a_read_file_couldnt_be_moved(settings, monkeypatch, capsys):
    path = _drop_one(settings, "m1.eml", NOTE % b"m1")
    _refuse_moves_into(monkeypatch, settings.inbox_processed)
    for _run in range(2):  # it is said again for as long as the file stays
        shown = _run_in_a_window(settings, monkeypatch, capsys)
        assert "CloseDesk read m1.eml but couldn't move it out of the drop folder." in shown
        assert "read-only" in shown and str(settings.inbox_processed) in shown and "Errno" not in shown
        assert path.exists()
    assert "Couldn't move" in (settings.data_dir / "problems.log").read_text(encoding="utf-8")


def test_the_window_doesnt_say_moved_of_an_unreadable_file_that_wasnt(settings, monkeypatch, capsys):
    path = _drop_one(settings, "book.msg", b"PK\x03\x04junk")
    _refuse_moves_into(monkeypatch, settings.inbox_failed)
    shown = _run_in_a_window(settings, monkeypatch, capsys)
    assert "Could not read book.msg" in shown and "(moved to" not in shown
    assert "book.msg couldn't be read and couldn't be moved" in shown and "it is still in the drop folder" in shown
    assert "read-only" in shown and str(settings.inbox_failed) in shown and path.exists()
    log = sorted(settings.overnight_dir.glob("*.md"))[-1].read_text(encoding="utf-8")
    assert "moved to inbox/failed" not in log
    store = Store(settings.db_path)
    panel = unread_files.view(store, settings)
    assert "kept in" not in panel["text"] and "still in the drop folder" in panel["text"]


def test_the_window_says_moved_of_an_unreadable_file_that_was(settings, monkeypatch, capsys):
    path = _drop_one(settings, "book.msg", b"PK\x03\x04junk")
    shown = _run_in_a_window(settings, monkeypatch, capsys)
    assert "(moved to inbox/failed)" in shown and "couldn't be moved" not in shown and "couldn't move" not in shown
    assert not path.exists() and (settings.inbox_failed / "book.msg").exists()


def test_the_ingest_command_says_the_same_of_a_move_that_didnt_happen(settings, monkeypatch, capsys):
    _drop_one(settings, "book.msg", b"PK\x03\x04junk")
    _drop_one(settings, "m1.eml", NOTE % b"m1")
    _refuse_moves_into(monkeypatch, settings.inbox_failed, settings.inbox_processed)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)
    assert cli.main(["ingest"]) == 0
    shown = capsys.readouterr().out
    assert "Could not read book.msg" in shown and "(moved to" not in shown
    assert "CloseDesk read m1.eml but couldn't move it" in shown and "book.msg couldn't be read and couldn't be moved" in shown
