"""The first start, before CloseDesk's page opens: the steps and the sign of life in the launcher's window, how CloseDesk's
parts are installed, and what is said when a company's network or the folder stands in the way."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_launch

from controller_inbox import ocr

launch = test_launch.launch  # the fixture


class Window(io.StringIO):
    """The launcher's window: what is written to it, as a terminal."""

    def isatty(self) -> bool:
        return True


PIP = """
$ python -m pip install --quiet -e .
Obtaining file:///C:/Users/dana/CloseDesk
  Installing build dependencies: started
Collecting httpx<1,>=0.27 (from controller-inbox==0.1.0)
  Downloading httpx-0.29.0-py3-none-any.whl.metadata (7.1 kB)
Collecting olefile==0.47 (from extract-msg)
  Using cached olefile-0.47-py2.py3-none-any.whl.metadata (9.7 kB)
Collecting red-black-tree-mod<=1.23 (from extract-msg)
  Downloading red-black-tree-mod-1.22.tar.gz (34 kB)
"""
PIP_FETCHES = PIP + "Downloading httpx-0.29.0-py3-none-any.whl (75 kB)\n"
PIP_PLACES = PIP_FETCHES + "Using cached olefile-0.47-py2.py3-none-any.whl (114 kB)\nInstalling collected packages: httpx, olefile, red-black-tree-mod\n"
UV = "\n$ uv pip install -e .\nUsing Python 3.12.3 environment at: .venv\nResolved 62 packages in 1.30s\n"
UV_PLACES = UV + "Downloading pillow (6.6MiB)\n Downloaded pillow\nPrepared 62 packages in 1.34s\n"


@pytest.mark.parametrize(("said", "shown"), [
    ("", "Working"),
    ("\n$ pip\nObtaining file:///x\n", "Working"),
    (PIP, "Finding the parts: 3 so far"),
    (PIP_FETCHES, "Downloading: 2 of the 3 parts found so far"),
    (PIP_PLACES, "Putting 3 parts in place"),
    (UV, "Downloading: 62 parts in all"),
    (UV_PLACES, "Putting 62 parts in place"),
])
def test_how_far_an_install_is_comes_from_what_pip_or_uv_says(launch, said, shown):
    assert launch._how_far(said) == shown


def _slow_install(launch, monkeypatch, *, seconds: float = 0.6, said: str = PIP):
    def run(cmd, stdout=None, **_options):
        stdout.write(said)
        stdout.flush()
        time.sleep(seconds)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(launch.subprocess, "run", run)


def test_a_long_step_shows_in_the_window_that_it_goes_on(launch, monkeypatch):
    window = Window()
    monkeypatch.setattr(sys, "stdout", window)
    monkeypatch.setattr(launch, "SIGN_EVERY", 0.1)
    _slow_install(launch, monkeypatch)
    assert launch._run(["pip"]) is True
    out = window.getvalue()
    assert "Finding the parts: 3 so far (" in out and "\r" in out
    assert out.isascii() and "\x1b" not in out, "a Windows window shows it as it is"
    assert all(len(line) < 80 for line in out.split("\r")), "a longer line wraps, and can't be written over"
    assert out.endswith("\r") and not out.split("\r")[-2].strip(), "the line is cleared for what is said next"


def test_written_to_a_file_the_sign_of_life_is_a_few_plain_lines(launch, monkeypatch, capsys):
    monkeypatch.setattr(launch, "SIGN_EVERY", 0.05)
    monkeypatch.setattr(launch, "PLAIN_SIGN_EVERY", 0.25)
    _slow_install(launch, monkeypatch, seconds=0.6)
    launch._run(["pip"])
    out = capsys.readouterr().out
    assert "\r" not in out and 1 <= out.count("Finding the parts: 3 so far") <= 3, out


def test_the_app_shows_no_sign_of_life(launch, monkeypatch):
    window = Window()
    monkeypatch.setattr(sys, "stdout", window)
    monkeypatch.setenv("CLOSEDESK_APP", "1")
    monkeypatch.setattr(launch, "SIGN_EVERY", 0.05)
    _slow_install(launch, monkeypatch, seconds=0.3)
    launch._run(["pip"])
    assert window.getvalue() == ""


def test_the_first_start_says_its_steps_and_a_later_one_none(launch, monkeypatch, capsys):
    monkeypatch.setattr(launch, "runs_this_folder", lambda: False)
    assert launch.ensure_packages() == 0
    out = capsys.readouterr().out
    assert out.index("Step 2 of 3") < out.index("Step 3 of 3") < out.index("Setup finished."), out
    assert "scanned" in out and "tables" in out and "rapidocr" not in out and "surely-not" not in out, out
    monkeypatch.setattr(launch, "runs_this_folder", lambda: True)
    assert launch.ensure_packages() == 0
    assert "Step" not in capsys.readouterr().out


def test_the_first_step_says_how_long_it_takes_and_to_leave_the_window_open(launch, monkeypatch, capsys):
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: 0)
    launch.create_environment([])
    out = capsys.readouterr().out
    assert "Leave this window open" in out and "Step 1 of 3" in out, out


def _env_of_each_install(launch, monkeypatch, *, uv: str) -> list[dict]:
    envs: list[dict] = []

    def run(cmd, env=None, **_options):
        envs.append(env or {})
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(launch, "find_uv", lambda: uv)
    monkeypatch.setattr(launch.importlib.util, "find_spec", lambda name: name)  # pip is there (an environment uv made has none)
    monkeypatch.setattr(launch.subprocess, "run", run)
    launch.really_install("x")
    return envs


@pytest.mark.parametrize(("pip", "asked"), [("23.2.1", None), ("24.0", "truststore"), ("24.1.2", "truststore"), ("24.2", None), ("26.3", None)])
def test_what_the_computer_trusts_is_trusted_by_uv_and_by_pip(launch, monkeypatch, pip, asked):
    """A company proxy that inspects downloads signs them with a certificate only the computer trusts: uv refused it, and
    so did the pip that comes with Python 3.11, and CloseDesk couldn't be set up there."""
    monkeypatch.delenv("PIP_USE_FEATURE", raising=False)
    monkeypatch.setattr(launch.importlib.metadata, "version", lambda name: pip)
    by_uv, by_pip = _env_of_each_install(launch, monkeypatch, uv="uv")
    assert by_uv["UV_SYSTEM_CERTS"] == "1"
    assert by_pip.get("PIP_USE_FEATURE") == asked


def test_pip_leaves_compiling_to_the_first_use_and_only_says_what_it_does_to_the_window(launch, monkeypatch):
    env, = _env_of_each_install(launch, monkeypatch, uv="")
    assert env["PIP_COMPILE"] == "0" and env["PIP_VERBOSE"] == "1" and env["PIP_PROGRESS_BAR"] == "off"
    monkeypatch.setenv("CLOSEDESK_APP", "1")
    env, = _env_of_each_install(launch, monkeypatch, uv="")
    assert "PIP_VERBOSE" not in env


# What stands in the way ----------------------------------------------------------------------------------------------

REFUSED = [
    "Tunnel connection failed: 403 Forbidden",
    "Tunnel connection failed: 407 Proxy Authentication Required",
    "  Caused by: tunnel error: unsuccessful",
    "  Caused by: tunnel error: proxy authorization required",
    "SSLCertVerificationError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate in certificate chain')",
    "  Caused by: invalid peer certificate: UnknownIssuer",
    "ERROR: HTTP error 403 while getting https://files.pythonhosted.org/packages/x.whl",
    "ERROR: 403 Client Error: Forbidden for url: https://pypi.org/simple/x/",
    "error: HTTP status client error (403 Forbidden) for url (https://pypi.org/simple/x/)",
]
OUT_OF_REACH = [
    "ProxyError('Cannot connect to proxy.', NewConnectionError('Failed to establish a new connection: [Errno 111] Connection refused'))",
    "Failed to establish a new connection: [Errno 11001] getaddrinfo failed",
    "  Caused by: tunnel error: failed to create underlying connection",
    "  Caused by: dns error: failed to lookup address information",
]


def _fails_with(launch, monkeypatch, line: str) -> None:
    text = (launch.ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (launch.ROOT / "pyproject.toml").write_text(text.replace('"fastapi>=0.1"', '"surely-new-package>=1"'), encoding="utf-8")
    monkeypatch.setattr(launch, "install", launch.really_install)
    monkeypatch.setattr(launch, "find_uv", lambda: "")

    def run(cmd, stdout=None, **_options):
        stdout.write(line + "\n")
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(launch.subprocess, "run", run)


@pytest.mark.parametrize("line", REFUSED)
def test_a_company_proxy_that_refuses_says_whom_to_ask_and_for_what(launch, monkeypatch, capsys, line):
    """"Try again when it is back" never helped: the internet was there, and the proxy refused each time."""
    _fails_with(launch, monkeypatch, line)
    assert launch.ensure_packages() == 1, "the set-up isn't made twice over: the second one is refused as well"
    out = capsys.readouterr().out
    assert "IT team" in out and "pypi.org" in out and "files.pythonhosted.org" in out, out
    assert "when it is back" not in out and "403" not in out and "407" not in out and "SSL" not in out, out


@pytest.mark.parametrize("line", OUT_OF_REACH)
def test_without_the_internet_the_set_up_isnt_made_twice_over(launch, monkeypatch, capsys, line):
    _fails_with(launch, monkeypatch, line)
    assert launch.ensure_packages() == 1
    out = capsys.readouterr().out
    assert "try again when it is back" in out and "IT team" not in out, out


@pytest.mark.parametrize("name", ["Rar$DIa9132.4711", "7zO4C8A1F07", "Temp1_outlook-email-main.zip"])
def test_opened_inside_a_zip_program_nothing_is_set_up_in_its_temporary_folder(launch, monkeypatch, capsys, name):
    """The folder a ZIP program opens a file from is deleted afterwards, and the mail in it would go too."""
    root = Path("/Users/dana/AppData/Local/Temp") / name / "outlook-email-main"
    monkeypatch.setattr(launch, "WINDOWS", True)
    monkeypatch.setattr(launch, "ROOT", root)
    monkeypatch.setattr(launch.subprocess, "run", lambda *a, **k: pytest.fail("nothing is tried"))
    assert launch.create_environment([]) == 1
    out = capsys.readouterr().out
    assert "Extract All" in out and "First run" not in out, out


def test_a_folder_merely_named_after_a_zip_program_is_no_temporary_one(launch):
    assert not any(launch.IN_A_ZIP.match(name) for name in ("7zip", "7zo", "Rare books", "Temp", "outlook-email-main.zip"))


def test_a_folder_in_onedrive_is_said_before_the_set_up_fills_it(launch, monkeypatch, capsys):
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: 0)
    monkeypatch.setenv("OneDrive", str(launch.ROOT.parent))
    launch.create_environment([])
    out = capsys.readouterr().out
    assert out.index("OneDrive") < out.index("Step 1 of 3"), out
    monkeypatch.setenv("OneDrive", str(launch.ROOT.parent / "OneDrive"))
    launch.create_environment([])
    assert "OneDrive" not in capsys.readouterr().out


@pytest.mark.parametrize(("line", "said"), [
    ("OSError: [Errno 28] No space left on device", "disk is full"),
    ("PermissionError: [WinError 5] Access is denied", "antivirus"),
])
def test_an_environment_that_cant_be_made_shows_no_error_lines_where_the_reason_is_known(launch, monkeypatch, capsys, line, said):
    monkeypatch.setattr(launch, "WINDOWS", True)
    monkeypatch.setattr(launch.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", f"Traceback\n{line}"))
    assert launch.create_environment([]) == 1
    out = capsys.readouterr().out
    assert said in out and "Traceback" not in out and "Errno" not in out and "WinError" not in out and "lines above" not in out, out


# What could go wrong and is put right by itself ------------------------------------------------------------------------

LOST_HALF_WAY = [
    "Max retries exceeded with url: /simple/x/ (Caused by ProxyError('Cannot connect to proxy.', RemoteDisconnected('Remote end closed connection without response')))",
    "HTTPSConnectionPool(host='files.pythonhosted.org', port=443): Read timed out.",
    "('Connection broken: IncompleteRead(8192 bytes read, 100 more expected)', IncompleteRead(8192 bytes read, 100 more expected))",
    "ConnectionResetError(10054, 'An existing connection was forcibly closed by the remote host', None, 10054, None)",
]


@pytest.mark.parametrize("line", LOST_HALF_WAY)
def test_the_internet_lost_half_way_doesnt_start_the_set_up_over(launch, monkeypatch, capsys, line):
    _fails_with(launch, monkeypatch, line)
    assert launch.ensure_packages() == 1
    assert "try again when it is back" in capsys.readouterr().out


def test_a_set_up_made_again_says_it_starts_over_not_that_it_is_the_first_run(launch, monkeypatch, capsys):
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: 0)
    monkeypatch.setenv("CLOSEDESK_REBUILT", "1")
    monkeypatch.setenv("OneDrive", str(launch.ROOT.parent))
    launch.create_environment([])
    out = capsys.readouterr().out
    assert "starts it over, once" in out and "First run" not in out and "done once" not in out and "OneDrive" not in out, out


def _stopped(launch, monkeypatch, *, stopped: bool = True) -> list:
    """Every install fails, for want of the internet or for good; what is fetched beside CloseDesk is only listed."""
    fetched: list = []
    launch.install_works = False
    monkeypatch.setattr(launch, "_download_was_stopped", lambda: stopped)
    monkeypatch.setattr(launch, "_fetch_beside", fetched.append)
    return fetched


def _came(launch, extra: str, **said) -> Path:
    folder = launch.VENV / launch.FETCHED / extra
    folder.mkdir(parents=True)
    key = launch.read_state()["extras"][extra]
    (folder / "fetched.json").write_text(json.dumps({"key": key, "ok": True, "never": False, **said}), encoding="utf-8")
    return folder


def test_an_add_on_whose_download_was_stopped_is_fetched_again_beside_closedesk(launch, monkeypatch, capsys):
    """It was taken for one that can't be had here, and never tried again: scanned pages stayed unread for good."""
    fetched = _stopped(launch, monkeypatch)
    assert launch.ensure_packages() == 0
    out = capsys.readouterr().out
    assert "Not added yet: a reader for scanned pages" in out and "by itself" in out and fetched == [], out
    launch.installs.clear()
    assert launch.ensure_packages() == 0
    assert launch.installs == [], "the start itself waits for no download"
    assert set(fetched[0]) == {"ocr", "tables"} and fetched[0]["ocr"][1:] == ["surely-not-installed-ocr>=1"]
    for _ in range(3):  # offline for long: not at every start
        launch.ensure_packages()
    assert len(fetched) == 1
    now = time.time()
    monkeypatch.setattr(launch.time, "time", lambda: now + launch.ADD_ON_AGAIN + 5)
    launch.ensure_packages()
    launch.ensure_packages()
    assert len(fetched) == 2, "once a day"


def test_what_was_fetched_is_put_in_from_the_disk_at_the_next_start(launch, monkeypatch, capsys):
    fetched = _stopped(launch, monkeypatch)
    launch.ensure_packages()
    launch.ensure_packages()
    folder = _came(launch, "ocr")
    launch.installs.clear()
    capsys.readouterr()
    launch.install_works = True
    launch.ensure_packages()
    assert launch.installs == [("--no-index", "--find-links", str(folder), "surely-not-installed-ocr>=1")]
    assert "a reader for scanned pages" in capsys.readouterr().out and not folder.exists()
    assert set(launch.read_state()["again"]) == {"tables"} and len(fetched) == 1


def test_an_add_on_there_is_none_of_for_this_computer_is_given_up(launch, monkeypatch, capsys):
    fetched = _stopped(launch, monkeypatch, stopped=False)
    launch.ensure_packages()
    assert "Not added: a reader for scanned pages" in capsys.readouterr().out
    launch.ensure_packages()
    assert fetched == [] and launch.read_state()["again"] == {}
    # Found out only as it was fetched again: the first time there was no internet to say so.
    launch.write_state({**launch.read_state(), "again": {"ocr": time.time()}})
    _came(launch, "ocr", ok=False, never=True)
    launch.installs.clear()
    launch.ensure_packages()
    assert launch.installs == [] and launch.read_state()["again"] == {} and not (launch.VENV / launch.FETCHED).exists()


def test_a_set_up_by_an_older_closedesk_tries_a_missing_add_on_once_more(launch, monkeypatch):
    """It kept only that it was tried, not why it failed."""
    fetched = _stopped(launch, monkeypatch, stopped=False)
    launch.ensure_packages()
    state = launch.read_state()
    del state["again"]
    launch.write_state(state)
    launch.ensure_packages()
    launch.ensure_packages()
    assert [set(each) for each in fetched] == [{"ocr", "tables"}]


def test_where_nothing_can_be_kept_nothing_is_fetched_at_every_start(launch, monkeypatch):
    fetched = _stopped(launch, monkeypatch)
    launch.ensure_packages()
    monkeypatch.setattr(launch, "write_state", lambda state: None)  # another person's folder
    launch.ensure_packages()
    assert fetched == []


def test_the_download_beside_closedesk_leaves_the_environment_alone(launch, monkeypatch):
    commands = []

    def run(cmd, stdout=None, **options):
        commands.append((cmd, options))
        return subprocess.CompletedProcess(cmd, code, said.encode())

    monkeypatch.setattr(launch.subprocess, "run", run)
    done = launch.VENV / launch.FETCHED / "ocr" / "fetched.json"
    asked = json.dumps({"ocr": ["k", "x>=1"]})
    code, said = 1, "Retrying: Failed to establish a new connection\nERROR: No matching distribution found for x>=1"
    assert launch.main(["--fetch-add-on", "pip", asked]) == 0
    assert not done.exists(), "without the internet pip says there is none, too"
    code, said = 1, "ERROR: No matching distribution found for x>=1"
    launch.main(["--fetch-add-on", "pip", asked])
    assert json.loads(done.read_text()) == {"key": "k", "ok": False, "never": True}
    code, said = 0, ""
    launch.main(["--fetch-add-on", "pip", asked])
    assert json.loads(done.read_text())["ok"] is True
    assert all(cmd[2] == "download" and "timeout" in options and Path(options["cwd"]) != launch.ROOT for cmd, options in commands)


def test_fetching_doesnt_hold_the_start_up_nor_closedesks_folder(launch, monkeypatch):
    started = []
    monkeypatch.setattr(launch.importlib.util, "find_spec", lambda name: SimpleNamespace(origin="/env/pip/__init__.py"))
    monkeypatch.setattr(launch.subprocess, "Popen", lambda cmd, **options: started.append((cmd, options)))
    monkeypatch.setattr(launch.sys, "_base_executable", "/usr/bin/python3")
    launch._fetch_beside({"ocr": ["k", "x"]})
    (cmd, options), = started
    assert cmd[0] == "/usr/bin/python3" and cmd[2:4] == ["--fetch-add-on", str(Path("/env/pip"))]
    assert not Path(options["cwd"]).is_relative_to(launch.ROOT) and options["stdout"] == subprocess.DEVNULL


def test_closed_during_the_last_step_the_next_start_says_what_it_does(launch, monkeypatch, capsys):
    assert launch.ensure_packages() == 0  # what CloseDesk needs is in; the add-ons aren't, and nothing was kept
    out = capsys.readouterr().out
    assert "Step 3 of 3" in out and "Setup finished." in out, out


def test_settings_and_the_check_say_a_stopped_download_is_tried_again(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr.sys, "prefix", str(tmp_path))
    assert "couldn't be added" in ocr.missing_note((3, 12))
    (tmp_path / "closedesk-setup.json").write_text('{"again": {"ocr": 0}}', encoding="utf-8")
    assert "by itself" in ocr.missing_note((3, 12)) and ".venv" not in ocr.missing_note((3, 12))
    (tmp_path / "closedesk-setup.json").write_text('{"again": {}}', encoding="utf-8")
    assert "couldn't be added" in ocr.missing_note((3, 12))


# OneDrive: asked before anything is put there --------------------------------------------------------------------------


@pytest.mark.parametrize(("typed", "goes_on"), [("\n", False), ("y\n", True)])
def test_in_onedrive_nothing_is_set_up_before_a_yes(launch, monkeypatch, capsys, typed, goes_on):
    """"Leave this window open" stood right over "Better: close this window", and the set-up went on meanwhile."""
    window = Window(typed)
    monkeypatch.setattr(sys, "stdin", window)
    monkeypatch.setenv("OneDrive", str(launch.ROOT.parent))
    monkeypatch.setattr(launch, "_hand_over", lambda cmd: 0)
    assert launch.create_environment([]) == (0 if goes_on else 130)
    out = capsys.readouterr().out
    assert ("Step 1 of 3" in out) is ("Leave this window open" in out) is goes_on, out
    if goes_on:
        assert out.index("type Y") < out.index("Leave this window open") < out.index("Step 1 of 3")


# CloseDesk-Update isn't suggested where it can't help -------------------------------------------------------------------


@pytest.mark.parametrize(("line", "helps"), [(REFUSED[0], False), (OUT_OF_REACH[0], False), (LOST_HALF_WAY[1], False),
                                             ("No space left on device", False), ("error: something else", True)])
def test_a_reason_that_is_known_ends_with_a_code_of_its_own(launch, monkeypatch, line, helps):
    _fails_with(launch, monkeypatch, line)
    monkeypatch.setenv("CLOSEDESK_REBUILT", "1")
    monkeypatch.setattr(launch, "in_venv", lambda: True)
    monkeypatch.setattr(launch, "run_as_set_up", lambda argv: None)
    monkeypatch.setattr(launch, "only_one_sets_up", lambda argv: None)
    assert launch.start([]) == (1 if helps else launch.SAID_WHAT_TO_DO)
    assert launch.start(["--check"]) == 1


def test_the_launchers_dont_suggest_an_update_after_that_code(launch, tmp_path):
    root = test_launch.ROOT
    if sys.platform != "win32":
        shutil.copy(root / "CloseDesk.command", tmp_path)
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "launch.py").write_text(f"raise SystemExit({launch.SAID_WHAT_TO_DO})\n", encoding="utf-8")
        done = subprocess.run(["bash", str(tmp_path / "CloseDesk.command")], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        assert done.returncode == 1 and "says what to do" in done.stdout and "CloseDesk-Update" not in done.stdout, done
    bat = (root / "CloseDesk.bat").read_text(encoding="utf-8")
    assert f'if "%CODE%"=="{launch.SAID_WHAT_TO_DO}" goto :said' in bat
    said = bat.split("\n:said\n")[1].split("\nexit /b 1")[0]
    assert "CloseDesk-Update" not in said and "pause" in said and "popd" in said
