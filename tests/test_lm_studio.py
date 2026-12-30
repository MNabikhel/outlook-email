"""LM Studio on this computer (lm_studio.py): where it is found on each system, and exactly what is run.

The programs run here are small stand-ins in a made-up home folder with spaces in its name. The real LM Studio of the
computer that runs the tests is never looked for or started."""

from __future__ import annotations

import ast
import errno
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from controller_inbox import lm_studio

look = lm_studio.look  # before conftest puts "there is none" in its place
WIN = {"LOCALAPPDATA": r"C:\Users\Ann Lee\AppData\Local", "ProgramFiles": r"C:\Program Files"}
scripts = pytest.mark.skipif(os.name == "nt", reason="the stand-ins for LM Studio and lms are shell scripts")


def _at(system, *found, environ=None, elsewhere=()):
    home = r"C:\Users\Ann Lee" if system == "windows" else "/home/ann lee"
    return look(system=system, home=home, environ=environ if environ is not None else WIN if system == "windows" else {},
                there=lambda path: path in found, elsewhere=lambda _system: list(elsewhere))


@pytest.mark.parametrize("system, program", [
    ("windows", r"C:\Users\Ann Lee\AppData\Local\Programs\LM Studio\LM Studio.exe"),
    ("windows", r"C:\Program Files\LM Studio\LM Studio.exe"),
    ("windows", r"C:\Users\Ann Lee\AppData\Local\LM-Studio\LM Studio.exe"),
    ("mac", "/Applications/LM Studio.app"),
    ("mac", "/home/ann lee/Applications/LM Studio.app"),
    ("linux", "/opt/LM Studio/lm-studio"),
])
def test_where_lm_studio_puts_itself(system, program):
    assert _at(system, program) == lm_studio.Place(program, "") and _at(system, program).state == "unopened"


def test_nothing_there_and_lms_there():
    assert _at("windows").state == _at("mac").state == _at("linux").state == "none"
    lms = r"C:\Users\Ann Lee\.lmstudio\bin\lms.exe"
    assert _at("windows", lms).state == "here" and _at("windows", lms).lms == lms
    assert _at("mac", "/home/ann lee/.cache/lm-studio/bin/lms").state == "here"


def test_an_unusual_folder_is_found_as_windows_knows_it():
    own = r"D:\My Programs\LM Studio\LM Studio.exe"
    assert _at("windows", own, elsewhere=[own]).program == own
    assert _at("windows", elsewhere=[own]).program == "", "it was uninstalled since"
    assert lm_studio.program_in(f'"{own}" "%1"') == own == lm_studio.program_in(f"{own},0")
    for text in ("", "LM Studio.exe", r'"C:\Windows\cmd.exe" /c "C:\x\LM Studio.exe"', r"C:\x\Uninstall LM Studio.exe", r"..\LM Studio.exe"):
        assert lm_studio.program_in(text) == "", text


def test_lms_on_path_is_only_taken_from_whole_paths():
    assert _at("windows", r"E:\tools\lms.exe", environ={"PATH": r'.;;tools;"E:\tools"'}).lms == r"E:\tools\lms.exe"
    assert _at("windows", "lms.exe", r".\lms.exe", r"tools\lms.exe", environ={"PATH": ".;;tools"}).lms == ""


@pytest.mark.parametrize("url, port", [
    ("http://127.0.0.1:1234/v1", 1234), ("http://localhost:4321/v1", 4321), ("http://[::1]:1234/v1", 1234), ("http://127.0.0.1/v1", 80),
    ("http://192.168.1.20:1234/v1", 0), ("https://127.0.0.1:1234/v1", 0), ("http://127.0.0.1:11434/v1", 0),
    ("http://127.0.0.1.example.com:1234/v1", 0), ("http://127.0.0.1:nonsense/v1", 0), ("", 0),
])
def test_only_an_address_on_this_computer_is_lm_studios(url, port):
    assert lm_studio.port_here(url) == port


# What is run ---------------------------------------------------------------------------------------------------


def _ran(monkeypatch, system: str) -> list[tuple[list[str], dict]]:
    ran = []

    class Popen:
        def __init__(self, args, **options):
            ran.append((args, options))

        def wait(self, _seconds=None):
            return 0

        def poll(self):
            return None

    monkeypatch.setattr(lm_studio.subprocess, "Popen", Popen)
    monkeypatch.setattr(lm_studio, "os", _Os("nt" if system == "windows" else "posix"))
    monkeypatch.setattr(lm_studio, "ON_ITS_OWN", 0x208)
    monkeypatch.setattr(lm_studio, "NO_WINDOW", 0x08000000)
    return ran


class _Os:
    """``os`` as another system has it."""

    def __init__(self, name):
        self.name, self.environ, self.path = name, os.environ, os.path


@pytest.mark.parametrize("system", ["windows", "mac"])
def test_how_the_program_is_opened(monkeypatch, system):
    for name in ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "CONTROLLER_INBOX_LLM_API_KEY", "AZURE_CLIENT_SECRET", "CLOSEDESK_REOPEN"):
        monkeypatch.setenv(name, "made-up")
    monkeypatch.setenv("KEPT", "kept")
    ran = _ran(monkeypatch, system)
    program = "/x y/LM Studio.exe" if system == "windows" else "/Applications/LM Studio.app"
    lm_studio.open_program(program)
    (args, options), = ran
    assert args == ([program] if system == "windows" else ["/usr/bin/open", program]), "nothing is asked of it, above all not to run hidden"
    assert options["cwd"] == os.path.dirname(program) and not options.get("shell")
    if system == "windows":
        assert options["creationflags"] == 0x208, "on its own, and without the flag that hides its window"
        assert "startupinfo" not in options
    else:
        assert options["start_new_session"] is True
    env = options["env"]
    assert env["KEPT"] == "kept" and "made-up" not in env.values()


def test_what_lms_is_asked(monkeypatch):
    ran = _ran(monkeypatch, "windows")
    lm_studio.runs("/x/lms")
    lm_studio.start_server("/x/lms", 1234, 30)
    assert [args for args, _options in ran] == [["/x/lms", "daemon", "status", "--json"], ["/x/lms", "server", "start", "--port", "1234"]]
    assert all(options["creationflags"] == 0x08000000 and not options.get("shell") for _args, options in ran), "no black window flashes up"
    with pytest.raises(ValueError):
        lm_studio.start_server("/x/lms", "1234 & calc", 30)


def test_nothing_else_is_ever_run():
    """Each program lm_studio.py starts, by name: a new one is a decision, not a slip."""
    tree = ast.parse(Path(lm_studio.__file__).read_text(encoding="utf-8"))
    started = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("Popen", "run", "call", "check_output", "system", "startfile")]
    assert len(started) == 4, "mdfind, lms, lms to stop a download, and LM Studio itself"
    assert "shell=" not in Path(lm_studio.__file__).read_text(encoding="utf-8")


# Real small programs in its place ------------------------------------------------------------------------------


@pytest.fixture
def lms(tmp_path):
    def make(body: str) -> str:
        folder = tmp_path / "Ann Lee" / ".lmstudio" / "bin"
        folder.mkdir(parents=True, exist_ok=True)
        tool = folder / "lms"
        tool.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        tool.chmod(0o755)
        return str(tool)

    return make


@scripts
@pytest.mark.parametrize("said, runs", [
    ('{"status":"running","pid":12,"isDaemon":false}', "open"), ('{"status":"not-running"}', "closed"),
    ('{\n  "status": "not-running"\n}', "closed"), ("error: Not a valid subcommand name", "unknown"), ("", "unknown"), ('{"status": 7}', "unknown"),
])
def test_what_lms_says_of_lm_studio(lms, said, runs):
    assert lm_studio.runs(lms(f"cat <<'END'\n{said}\nEND")) == runs


@scripts
def test_an_lms_this_computer_refuses(lms, tmp_path):
    tool = lms("exit 0")
    os.chmod(tool, 0o644)
    assert lm_studio.runs(tool) == "refused"
    assert lm_studio.runs(str(tmp_path / "gone")) == "unknown"
    with pytest.raises(lm_studio.Refused):
        lm_studio.open_program(tool)


@scripts
def test_an_lms_still_being_written_is_no_refusal(lms):
    tool = lms('echo \'{"status":"running"}\'')
    with open(tool, "ab"):
        said = lm_studio.runs(tool)
    # macOS runs a file that is still open for writing.
    assert said == ("open" if sys.platform == "darwin" else "half") and lm_studio.runs(tool) == "open"
    with open(tool, "wb") as half:
        half.write(b"\x00\x01")
    assert lm_studio.runs(tool) in ("half", "unknown")


@pytest.mark.parametrize("winerror, runs", [(32, "half"), (193, "half"), (5, "refused"), (1260, "refused"), (4551, "refused")])
def test_what_windows_says_of_an_lms_it_does_not_run(monkeypatch, winerror, runs):
    """32: the file is held by the program that writes or checks it; 193: not a whole program; 5, 1260 and 4551: not
    allowed. As Windows' own errors come out of Popen: made up here, to be seen on a real one."""
    failed = PermissionError(errno.EACCES, "no") if winerror in (5, 32) else OSError(errno.ENOEXEC if winerror == 193 else errno.EINVAL, "no")
    failed.winerror = winerror

    def refuses(*_args, **_options):
        raise failed

    monkeypatch.setattr(lm_studio.subprocess, "Popen", refuses)
    assert lm_studio.runs("lms.exe") == runs


@scripts
def test_an_lm_studio_that_lms_starts_holds_nothing_up(lms):
    """lms ends, and what it started goes on with lms' output still open: CloseDesk waited for LM Studio to close."""
    tool = lms("sleep 30 &\necho started")
    begun = time.monotonic()
    asked = lm_studio.start_server(tool, 1234, 20)
    assert asked.ok and asked.said == "started" and time.monotonic() - begun < 10


@scripts
def test_an_lms_that_never_ends_is_given_up_on(lms):
    begun = time.monotonic()
    assert lm_studio.start_server(lms("sleep 30 & sleep 30"), 1234, 1).late and time.monotonic() - begun < 10


@scripts
def test_lm_studio_stays_open_when_closedesk_ends(tmp_path):
    folder = tmp_path / "My Programs"
    folder.mkdir()
    program = folder / "LM Studio"
    program.write_text(f"#!/bin/sh\npwd > '{tmp_path}/where'\necho $$ > '{tmp_path}/pid.part'\nmv '{tmp_path}/pid.part' '{tmp_path}/pid'\nexec sleep 60\n", encoding="utf-8")
    program.chmod(0o755)
    code = f"from controller_inbox import lm_studio; import json; lm_studio.open_program({json.dumps(str(program))}); import time; time.sleep(60)"
    closedesk = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    try:
        until = time.monotonic() + 30
        while not (tmp_path / "pid").exists() and time.monotonic() < until:
            time.sleep(0.05)
        pid = int((tmp_path / "pid").read_text())
        os.killpg(closedesk.pid, 9)  # with everything in its window, as closing a terminal does
        closedesk.wait(10)
        os.kill(pid, 0)  # still there
        assert Path((tmp_path / "where").read_text().strip()).resolve() == folder.resolve()
        os.kill(pid, 9)
    finally:
        if closedesk.poll() is None:
            closedesk.kill()


@scripts
@pytest.mark.parametrize("asks", ["trap 'echo \"Continue to download in the background? (Y/N)\"; read said; echo \"$said\" > \"$0.said\"; exit 1' INT", "trap 'exit 130' INT"])
def test_a_download_is_given_up_the_way_a_person_does_it(lms, asks):
    tool = lms(f'echo "$*" > "$0.asked"\n{asks}\necho "8.25% | 229.94 MB"\nfor i in 1 2 3 4 5 6 7 8 9 10; do sleep 1; done\necho whole > "$0.asked"')
    lm_studio.stop_download(tool, "made-up/small-4b")
    assert Path(tool + ".asked").read_text().strip() == "get made-up/small-4b --yes"
    if "Y/N" in asks:
        assert Path(tool + ".said").read_text().strip() == "N"


@scripts
def test_an_lms_that_does_not_give_up_is_not_waited_for(lms):
    began = time.monotonic()
    lm_studio.stop_download(lms("trap '' INT\necho 5%\nexec sleep 30"), "made-up/small-4b", 3)
    assert time.monotonic() - began < 15
