"""The first start, before CloseDesk's page opens: the steps and the sign of life in the launcher's window, how CloseDesk's
parts are installed, and what is said when a company's network or the folder stands in the way."""

from __future__ import annotations

import io
import subprocess
import sys
import time
from pathlib import Path

import pytest
import test_launch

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
