"""LM Studio on this computer: whether it is here, whether it runs, opening it, and starting its server.

Nothing here decides anything: ``model_ready.py`` does, and says it to the person. What is run is fixed: LM Studio's own
program with nothing asked of it, and its command-line tool ``lms`` with the few words below. No word a person typed or
an email holds is ever in a command (the port is a number), and LM Studio's own files are never read or written.

The order matters. ``lms server start`` alone starts LM Studio hidden, and its window can then not be opened: only the
Task Manager shows it. So its own program is opened first, as a person opens it, and ``lms`` is asked for the server
only once ``lms daemon status`` sees it running.
"""

from __future__ import annotations

import errno
import functools
import json
import logging
import ntpath
import os
import platform
import posixpath
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from controller_inbox.local_llm import THIS_COMPUTER

log = logging.getLogger(__name__)

DOWNLOAD_PAGE = "https://lmstudio.ai/download"
USUAL_PORT = 1234  # LM Studio's own
OLLAMA_PORT = 11434  # Ollama's own: the model there isn't LM Studio's to start
STATUS_SECONDS = 10.0  # the longest ``lms daemon status`` is waited for
WINDOWS_PROGRAM = "LM Studio.exe"
MAC_PROGRAM = "LM Studio.app"
NOT_INSTALLED = ("/.Trash/", "/Volumes/", "/Downloads/")  # thrown away, on the installer's disk, or only downloaded
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# A program of its own, that stays when CloseDesk ends. Never NO_WINDOW for LM Studio itself: it can hide its window.
ON_ITS_OWN = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
# Not handed to LM Studio: the first two would run it as a plain Node.js without a window, the third breaks lms, and the
# rest is CloseDesk's own (its settings and keys, its Python).
KEPT_BACK = ("ELECTRON_RUN_AS_NODE", "NODE_OPTIONS", "BUN_OPTIONS", "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "OPENAI_API_KEY", "__CFBUNDLEIDENTIFIER")
NOT_WHOLE = (errno.ENOEXEC, getattr(errno, "ETXTBSY", errno.ENOEXEC))  # not a program (yet), or still written to
HELD = (32, 33)  # Windows: another program has the file open
KEPT_BACK_STARTS = ("CONTROLLER_INBOX_", "CLOSEDESK_", "AZURE_")


@dataclass(frozen=True)
class Place:
    """LM Studio on this computer. ``program``: its own program ("" when it isn't where it is usually put);
    ``lms``: its command-line tool ("" until LM Studio has been opened once, which puts it there)."""

    program: str = ""
    lms: str = ""

    @property
    def state(self) -> str:
        """"here", "unopened" (installed, and never opened), or "none"."""
        return "here" if self.lms else "unopened" if self.program else "none"


@dataclass(frozen=True)
class Asked:
    """What came of running ``lms``: ``ok``; ``refused``: this computer didn't let it run; ``late``: it didn't end in
    time (LM Studio may still be starting); ``half``: it isn't whole yet, or is held by the program that writes or
    checks it; ``said``: its last line."""

    ok: bool = False
    refused: bool = False
    late: bool = False
    half: bool = False
    said: str = ""


class Refused(Exception):
    """This computer didn't let LM Studio's program run (a security setting, a company's policy)."""


# ---- where it is: only looks whether files exist ----------------------------------------


def _system() -> str:
    return "windows" if os.name == "nt" else "mac" if sys.platform == "darwin" else "linux"


def _on_path(name: str, environ, system: str) -> list[str]:
    """``name`` in each folder of PATH: whole paths only, so nothing is ever run from the folder CloseDesk is in."""
    path = ntpath if system == "windows" else posixpath
    folders = str(environ.get("PATH") or environ.get("Path") or "").split(";" if system == "windows" else ":")
    return [path.join(folder, name) for folder in (folder.strip('"') for folder in folders) if path.isabs(folder)]


def _registered() -> list[str]:
    """LM Studio's program as Windows itself knows it, for one installed in an unusual folder: the program its links
    open, and the list of installed programs. [] on other systems."""
    try:
        import winreg
    except ImportError:
        return []
    found: list[str] = []

    def value(root, key: str, name: str) -> str:
        try:
            with winreg.OpenKey(root, key) as opened:
                return str(winreg.QueryValueEx(opened, name)[0])
        except OSError:
            return ""

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        found.append(value(root, r"Software\Classes\lmstudio\shell\open\command", ""))
        listed = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
        try:
            with winreg.OpenKey(root, listed) as programs:
                names = [winreg.EnumKey(programs, index) for index in range(winreg.QueryInfoKey(programs)[0])]
        except OSError:
            continue
        for name in names:
            key = f"{listed}\\{name}"
            if value(root, key, "DisplayName").lower().startswith("lm studio"):
                folder = value(root, key, "InstallLocation").strip('"')
                found += [value(root, key, "DisplayIcon"), ntpath.join(folder, WINDOWS_PROGRAM) if folder else ""]
    return [path for text in found if (path := program_in(text))]


def program_in(text: str) -> str:
    """The path of LM Studio's program in a line of the registry ('"C:\\...\\LM Studio.exe" "%1"', or with ",0" after
    it), or "": nothing but a whole path that ends in its own name."""
    end = text.lower().find(WINDOWS_PROGRAM.lower())
    if end < 0:
        return ""
    path = text[: end + len(WINDOWS_PROGRAM)].lstrip('" ')
    return path if ntpath.isabs(path) and '"' not in path and ntpath.basename(path).lower() == WINDOWS_PROGRAM.lower() else ""


@functools.lru_cache(maxsize=2)
def _spotlight(_minute: int) -> list[str]:
    """Where macOS says LM Studio is, for one kept outside Applications (asked once a minute at most)."""
    try:
        done = subprocess.run(["/usr/bin/mdfind", f"kMDItemFSName == '{MAC_PROGRAM}'"], capture_output=True, text=True, timeout=5, check=False, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    return [line for line in done.stdout.splitlines() if line.startswith("/") and line.endswith("/" + MAC_PROGRAM) and not any(folder in line for folder in NOT_INSTALLED)]


def _elsewhere(system: str) -> list[str]:
    """Where the computer itself says LM Studio is, when it is in none of its usual folders."""
    return _registered() if system == "windows" else _spotlight(int(time.monotonic() // 60)) if system == "mac" else []


def look(*, system: str = "", home: str = "", environ=None, there: Callable[[str], bool] = os.path.exists,
         elsewhere: Callable[[str], list[str]] | None = None) -> Place:
    """LM Studio on this computer, found without starting anything."""
    system, home, environ = system or _system(), home or str(Path.home()), os.environ if environ is None else environ
    join = ntpath.join if system == "windows" else posixpath.join
    if system == "windows":
        own = environ.get("LOCALAPPDATA") or join(home, "AppData", "Local")
        usual = [join(own, "Programs", "LM Studio", WINDOWS_PROGRAM), join(own, "Programs", "LM-Studio", WINDOWS_PROGRAM), join(own, "LM-Studio", WINDOWS_PROGRAM)]
        usual += [join(folder, "LM Studio", WINDOWS_PROGRAM) for name in ("ProgramFiles", "ProgramW6432") if (folder := environ.get(name))]
    elif system == "mac":
        usual = [f"/Applications/{MAC_PROGRAM}", join(home, "Applications", MAC_PROGRAM)]
    else:
        usual = ["/opt/LM Studio/lm-studio", "/usr/bin/lm-studio"]
    program = next((path for path in usual if there(path)), "")
    if not program:
        program = next((path for path in (elsewhere or _elsewhere)(system) if there(path)), "")
    tool = "lms.exe" if system == "windows" else "lms"
    tools = [join(home, ".lmstudio", "bin", tool), join(home, ".cache", "lm-studio", "bin", tool), *_on_path(tool, environ, system)]
    return Place(program, next((path for path in tools if there(path)), ""))


def cannot_run() -> str:
    """Why LM Studio doesn't run on this computer, in a sentence, or ""."""
    if _system() != "mac":
        return ""
    from controller_inbox import model_roles

    if not model_roles._apple_silicon():
        return "LM Studio doesn't run on a Mac with an Intel chip."
    release = platform.release().split(".")[0]  # 23 is macOS 14
    if release.isdecimal() and int(release) < 23:
        return "LM Studio needs macOS 14 or newer, and this Mac has an older one."
    return ""


# ---- the model's address -------------------------------------------------------------------


def port_here(base_url: str) -> int:
    """The port of the model's address when it is on this computer and may be LM Studio's; else 0."""
    try:
        parts = urlparse(base_url)
        port = parts.port or 80
    except ValueError:
        return 0
    return port if parts.scheme == "http" and (parts.hostname or "") in THIS_COMPUTER and port != OLLAMA_PORT else 0


def listening(base_url: str) -> bool:
    """Something takes connections at the model's address: also while it is too busy to answer. Windows takes about two
    seconds to refuse a port nobody listens on."""
    try:
        parts = urlparse(base_url)
        host = parts.hostname or ""
        with socket.create_connection(("127.0.0.1" if host == "0.0.0.0" else host, parts.port or 80), timeout=2.5):
            return True
    except (OSError, ValueError):
        return False


# ---- running it ----------------------------------------------------------------------------


def _environment() -> dict[str, str]:
    """What LM Studio is started with: this computer's own surroundings, without CloseDesk's settings and keys."""
    return {
        name: value for name, value in os.environ.items()
        if name.upper() not in KEPT_BACK and not name.upper().startswith(KEPT_BACK_STARTS)
    }


def _lms(lms: str, args: tuple[str, ...], seconds: float) -> Asked:
    """Run ``lms`` and wait for it to end, for ``seconds`` at most. What it says goes to a file, not a pipe: the LM
    Studio it may start would hold a pipe open, and CloseDesk would wait for it for as long as LM Studio is open."""
    try:
        with tempfile.TemporaryFile() as out:
            running = subprocess.Popen(
                [lms, *args], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=_environment(),
                creationflags=NO_WINDOW, start_new_session=os.name != "nt",
            )
            try:
                code = running.wait(max(1.0, seconds))
            except subprocess.TimeoutExpired:
                running.kill()  # lms alone: an LM Studio that is starting goes on
                running.wait(5)
                return Asked(late=True)
            out.seek(0)
            said = out.read(20000).decode("utf-8", "replace").strip()
    except subprocess.TimeoutExpired:
        return Asked(late=True)
    except OSError as exc:
        # Not there after all is no refusal, nor is a file still being written. A policy of Windows' comes as an error
        # of its own number.
        half = exc.errno in NOT_WHOLE or getattr(exc, "winerror", 0) in HELD
        return Asked(refused=not half and not isinstance(exc, FileNotFoundError), half=half)
    return Asked(ok=code == 0, said=said)


def runs(lms: str) -> str:
    """Whether LM Studio runs, with its server or without: "open", "closed", "refused" (this computer doesn't let
    ``lms`` run), "half" (``lms`` is only being put in place), "late" (no answer in time: a slow computer, most likely one where LM Studio is just starting), or
    "unknown" (an older ``lms`` that can't say). The one question that starts nothing."""
    asked = _lms(lms, ("daemon", "status", "--json"), STATUS_SECONDS)
    if asked.refused:
        return "refused"
    if asked.half:
        return "half"
    if asked.late:
        return "late"
    text = asked.said
    try:
        answer = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:  # an older lms says it doesn't know the words
        return "unknown"
    if isinstance(answer, dict):
        return {"running": "open", "not-running": "closed"}.get(str(answer.get("status")), "unknown")
    return "unknown"


def start_server(lms: str, port: int, seconds: float) -> Asked:
    """Have LM Studio start its server on ``port``. With no LM Studio running, this starts a hidden one."""
    return _lms(lms, ("server", "start", "--port", str(int(port))), seconds)


def stop_download(lms: str, model: str, seconds: float = 40.0) -> None:
    """Have LM Studio give up downloading ``model`` (an id of ``model_choice.SUGGESTED``, never a typed one) and delete
    what it has of it. Its server has no such request, so ``lms get`` is joined to the download, interrupted as Ctrl+C
    does, and answered "N" when it asks whether to go on in the background. Whether it worked is for the caller to ask.
    Not on Windows, where a program without a window can't be interrupted that way."""
    if os.name == "nt":
        return
    until = time.monotonic() + seconds
    try:
        with tempfile.TemporaryFile() as out:
            running = subprocess.Popen(
                [lms, "get", model, "--yes"], stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
                env=_environment(), start_new_session=True,
            )

            def says(words: bytes, wait: float) -> bool:
                """It said ``words`` before it ended, within ``wait`` seconds."""
                end = min(until, time.monotonic() + wait)
                while time.monotonic() < end:
                    ended = running.poll() is not None
                    if words in os.pread(out.fileno(), 1_000_000, 0):
                        return True
                    if ended:
                        return False
                    time.sleep(0.1)
                return False

            try:
                says(b"%", 15)
                if running.poll() is None:
                    running.send_signal(signal.SIGINT)
                    if says(b"Y/N", 10):
                        running.stdin.write(b"N\n")
                        running.stdin.flush()
                running.wait(max(1.0, until - time.monotonic()))
            finally:
                if running.poll() is None:
                    running.kill()
                running.wait(5)
                running.stdin.close()
    except (OSError, subprocess.SubprocessError):
        log.warning("LM Studio wasn't asked to stop its download", exc_info=True)


def open_program(program: str) -> subprocess.Popen:
    """Open LM Studio as a person does: with its window, in its own folder, to stay open when CloseDesk closes. Raises
    ``Refused`` when this computer doesn't let it run, and ``FileNotFoundError`` when it has gone."""
    on_mac = program.endswith(".app")
    options: dict = {"creationflags": ON_ITS_OWN} if os.name == "nt" else {"start_new_session": True}
    try:
        return subprocess.Popen(
            ["/usr/bin/open", program] if on_mac else [program], cwd=os.path.dirname(program), env=_environment(),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options,
        )
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise Refused() from exc


def free_space() -> int | None:
    """Free space where LM Studio usually keeps its models (the person's own folder), in bytes; None when not told."""
    try:
        return shutil.disk_usage(Path.home()).free
    except OSError:
        return None
