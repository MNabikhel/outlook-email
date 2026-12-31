"""What CloseDesk.command and CloseDesk.bat run on every start: check that CloseDesk is set up here, put right
whatever isn't, then start it. Only the standard library is used, so it runs before anything is installed.

On a start it checks, in order:
- that it runs inside the folder's own environment (``.venv``), creating it when it isn't there;
- that every package pyproject.toml asks for is installed and new enough (an update can add or raise one);
- that the environment runs this folder's code, not that of a folder it was copied or moved from;
- the optional add-ons (the OCR reader, the second table reader), tried once per Python and kept where they install.
  One whose download was stopped (no internet, say) is fetched again beside CloseDesk, at the next start and then once a
  day at most, and put in from the disk at the start after that (``_add_on_again``): no start waits for a download.
Before that, an update that was stopped half way is undone (``undo_stopped_update``), and a start while another window
sets the folder up waits for that one (``only_one_sets_up``).

Then it starts CloseDesk. Two exit codes ask the launcher to do what a running Python can't do to itself:
``REBUILD`` (remove ``.venv`` and run this again), and CloseDesk's own ``UPDATE`` (Settings' Update button: run this
with ``--update``, then start CloseDesk again). CloseDesk is told a launcher started it (``CLOSEDESK_LAUNCHER``), so
it offers that button only then. Before the launcher removes a ``.venv`` whose Python doesn't run here, it asks ``--whose-environment``: one that another
person of this computer set up, in a folder both can write in, is left as it is (``OTHERS_ENVIRONMENT``).

A third, ``UPDATE_UNDER_WAY``, says an update runs in the folder now, which was
said, and nothing was started: the launcher's window stays open on it, with nothing more. A fourth, ``SAID_WHAT_TO_DO``:
this has said what stands in the way and the one thing to do about it (a folder that can't be written, no internet, a full
disk): the launcher doesn't suggest CloseDesk-Update as well, which wouldn't help. (The launcher's update after
Update now waits for that one instead, and CloseDesk opens again once it is done; when that one left CloseDesk as it
was, the update asked for runs then.)

The Python is whichever the launcher found on the computer; none is ever downloaded unasked. (The launcher's
``--get-python`` downloads one for CloseDesk alone, when the person asks for it.)

The CloseDesk app (``--app``, what the CloseDesk shortcut runs with pythonw, no console window) sets up the same way,
without a word on screen: what it says goes to its log (``app_log_path``), nothing it runs opens a console window
(CREATE_NO_WINDOW), and what goes wrong is said in a message box. Then it opens the CloseDesk window
(``controller_inbox app``, app_window.py), which handles ``UPDATE`` itself; ``REBUILD`` is left to the double-click
launcher, opened in its window, since a Python running from ``.venv`` can't remove it. On a Mac, Python is started
through the link in CloseDesk.app (shortcut.py), so the Dock and the menu bar say CloseDesk, not Python.

On a Mac with Apple's processor, an environment set up as the other kind (x86_64, from a Terminal opened under
Rosetta) is run as it was set up, whatever starts it (CloseDesk.app from the Dock runs as the Mac's own kind): its
compiled parts load only as that kind (``run_as_set_up``).

    launch.py                 set up if needed, then run CloseDesk
    launch.py --app           the same, silently, then open the CloseDesk window
    launch.py --shortcut      set up if needed, then add the CloseDesk shortcut again (Desktop and Start menu; Applications)
    launch.py --check         set up if needed, then say what is and isn't in order (no dashboard)
    launch.py --update        fetch the newest CloseDesk, keeping mail and settings, then check it
    launch.py --whose-environment  say so, and end with OTHERS_ENVIRONMENT, when .venv is another person's
    launch.py --fetch-add-on  started by launch.py itself, beside CloseDesk: download an add-on, and only that
    launch.py --command NAME  set up if needed, then run that command (``overnight`` for the scheduler)
"""

from __future__ import annotations

import sys

if sys.version_info < (3, 11):  # before anything newer is imported
    sys.stderr.write("CloseDesk needs Python 3.11 or newer; this is Python %d.%d.\n" % sys.version_info[:2])
    sys.exit(1)

import errno
import filecmp
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sysconfig
import tempfile
import threading
import time
import tomllib
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_deps  # noqa: E402  (beside this file)

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
STATE = VENV / "closedesk-setup.json"
LOG = VENV / "closedesk-setup.log"

# The exit codes the launchers act on (see the module docstring). UPDATE is controller_inbox.updates.UPDATE_AND_RESTART.
REBUILD = 76
UPDATE = 75
UPDATE_UNDER_WAY = 77
OTHERS_ENVIRONMENT = 78
SAID_WHAT_TO_DO = 79
CANT_WRITE_HERE = -1  # ``ensure_packages``'s own, never an exit code: CloseDesk's folder takes no new files, as said

WINDOWS = os.name == "nt"
# The app (``--app``): set for what it runs, so none of it opens a console window. The names are
# controller_inbox.updates' APP_ENV and APP_LOG_ENV.
APP_ENV = "CLOSEDESK_APP"
APP_LOG_ENV = "CLOSEDESK_APP_LOG"
# A console program started without this flashes a console window up from the app on Windows (0 elsewhere).
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Windows and macOS open the app with no console (the shortcut, the Dock): what it says goes to its log there. On
# Linux, where only a developer runs --app, the terminal shows it.
APP_LOGS = sys.platform in ("win32", "darwin")
APP_LOG_LIMIT = 2_000_000  # a log grown past this starts afresh (the one before is kept as .old)
INSTALLING = "CloseDesk is installing what it needs. This takes a minute or two; it opens by itself when it is done."
# Another start sets the folder up now (it holds SETUP_LOCK): this one waits for it, looking this often.
SETUP_LOCK = ".closedesk-setup.lock"
SETUP_EVERY = 0.5
SETTING_UP_ELSEWHERE = "CloseDesk is being set up in another window just now. This one goes on by itself once that is done."
CANT_WRITE = (
    "CloseDesk can't write in its folder ({folder}). Move the whole CloseDesk folder to your own user folder ({home}), "
    "and open it again from there."
)
SEPARATOR_SHOWN = {":": "a slash (/)" if sys.platform == "darwin" else "a colon (:)", ";": "a semicolon (;)"}
SEPARATOR_IN_NAME = (
    "CloseDesk can't be set up in a folder with {sign} in its name, or inside one: {folder}. Rename that folder "
    "without it, then open CloseDesk again."
)
UPDATING_NOW = "CloseDesk is being updated just now. Open it again in a minute or two, once the update is done."
# Update now, from CloseDesk a launcher started, while another update runs in the folder (CloseDesk-Update, double-clicked
# meanwhile): that one is waited for, looked at this often, and then the launcher opens CloseDesk again.
OTHER_UPDATE = "Another update is running in CloseDesk's folder (CloseDesk-Update, say). CloseDesk opens again by itself once it is done."
OTHER_DONE = "That update is done: CloseDesk opens again."
# That one ended with CloseDesk as it was (its download failed, say): the update asked for runs now, as asked.
OTHER_FAILED = "That update didn't finish, so the update you asked for runs now."
OTHER_UPDATE_EVERY = 3
# Set by the launchers for the update after Update now (and for the start after it): CloseDesk opens again after it,
# in the page that asked, which reloads itself.
REOPEN_ENV = "CLOSEDESK_REOPEN"
# The window's process ended with an error before it could say anything itself (a part of Python that won't load, say).
CANT_OPEN = (
    "CloseDesk couldn't open. What went wrong is written in {log}. Double-click {launcher} in CloseDesk's folder to "
    "open it in your browser instead: its window shows what goes wrong. If that doesn't open it either, double-click "
    "CloseDesk-Update there: it gets the newest version, and your mail and settings are kept."
)
# How the window's process ends when it has said why it can't open itself (a message box of its own): not said again.
# (app_window.SAID)
SAID = 4
# Said as CloseDesk is set up with the Microsoft Store's Python (``store_python``).
STORE_PYTHON = (
    "This Python is the Microsoft Store's. CloseDesk works with it, but Windows keeps what it writes in your AppData "
    "folder to that Python alone: the CloseDesk shortcut can't be put in your Start menu (the one on your Desktop "
    "works), and CloseDesk's log is kept in that Python's own folder (in %LOCALAPPDATA%\\Packages). For all of it, "
    "install Python from python.org (Install for me only needs no admin rights), then delete the .venv folder in "
    "CloseDesk's folder and double-click CloseDesk.bat again."
)
SETUP_FAILED = "CloseDesk couldn't install what it needs. {why} What went wrong is written in {log}."
# The first start's steps, numbered in the launcher's window. (The last one adds what ADD_ONS names.)
STEPS = 3
FIRST_TIME = (
    "This is done once, and takes a minute or two (longer on a slow connection). Leave this window open: CloseDesk opens "
    "by itself."
)
# CloseDesk's environment is made again, once: the first one couldn't be finished (``REBUILD``).
STARTING_OVER = (
    "The set-up couldn't be finished as it was, so CloseDesk starts it over, once. Leave this window open: CloseDesk opens "
    "by itself."
)
ADD_ONS = {"ocr": "a reader for scanned pages and pictures", "tables": "a second reader for tables in PDFs", "window": "CloseDesk's own window"}
# How often a long step's line is written again in the window, and how often a line is added where it goes to a file.
SIGN_EVERY = 1.0
PLAIN_SIGN_EVERY = 30.0
NO_DOWNLOAD = "Most often the internet connection (or a company proxy) stopped a download: try again when it is back."
# The internet is there, and what is between refuses: a company proxy that wants a name and password or keeps a list of
# sites, or one whose certificate Python doesn't know. Trying again later doesn't help.
REFUSED_DOWNLOAD = (
    "Something between this computer and the internet, most often the company's proxy or security program, refused the "
    "download. Ask your IT team to let this computer download from pypi.org and files.pythonhosted.org, or open CloseDesk "
    "once from another network, such as at home: it needs the download only once."
)
# Opened inside a ZIP by a program that unpacks it all to a folder it deletes afterwards (WinRAR, 7-Zip; File Explorer
# takes out only the launcher, which says so itself).
IN_A_ZIP = re.compile(r"Rar\$|7z[OE][0-9A-F]{6}|Temp\d+_.*\.zip")
OPENED_IN_A_ZIP = (
    "CloseDesk was opened inside the ZIP it was downloaded in, from a folder that is deleted afterwards, your mail with "
    "it. Right-click the ZIP, choose Extract All, then open CloseDesk from the extracted folder."
)
IN_ONEDRIVE = (
    "This folder is in OneDrive, which copies what is in it to the cloud, your mail too, and can damage CloseDesk's "
    "database. Better: close this window, move the whole CloseDesk folder to your own user folder ({home}), and open "
    "CloseDesk there."
)
ONEDRIVE_ANYWAY = "To set CloseDesk up here all the same, type Y and press Enter. To close, just press Enter."
# Windows makes no file whose whole name passes about 260 characters, and what is installed goes some 150 deeper.
DEEPEST_FOLDER = 110
PATH_TOO_LONG = (
    "The folder's path is very long ({length} characters), and Windows can't make files that deep inside it. Move the "
    "CloseDesk folder to a shorter place, such as C:\\Users\\you\\CloseDesk, and open it there. If it still stops there, "
    "check the internet connection."
)

# The disk is full: closing windows or waiting for the internet doesn't help (it said so before).
NO_ROOM = (
    "This computer's disk is full. Free some space (empty the Recycle Bin or the Trash, say; 1 GB is plenty), then try "
    "again."
)

# CloseDesk.app on a Mac (controller_inbox/shortcut.py): where it is kept for the tests and the launcher check, and the
# link in it to the Python that runs CloseDesk. MAC_APP_PATH (app_window's) says where that Python was started from,
# which macOS reads first for the app a program belongs to.
DIR_ENV = "CLOSEDESK_SHORTCUT_DIR"
LINKED_PYTHON = "CloseDesk-python"
MAC_APP_PATH = "CFProcessPath"
# CloseDesk.app's id (app_window.BUNDLE_ID), and where its script says it was opened from: the person can move it (to
# /Applications, say). That one's link is tried first, and it is recorded (shortcut.json, shortcut.APPS_KEY), so that
# CloseDesk keeps it up to date and points it at a moved folder.
BUNDLE_ID = "io.github.mnabikhel.closedesk"
APP_BUNDLE_ENV = "CLOSEDESK_APP_BUNDLE"
APPS_KEY = "apps"
# CI's check of the real window (app_window's SMOKE_ENV): no message box waits there for a click no one makes.
SMOKE_ENV = "CLOSEDESK_APP_SMOKE"
# macOS: the kind of processor the environment was set up for, recorded in STATE ("arm64", or "x86_64": an Intel Mac, or
# a Terminal opened under Rosetta on Apple's). CloseDesk.app, opened from the Dock, runs as the Mac's own kind; an
# environment set up as the other is run as it was set up (``ARCH`` -x86_64, say), which ARCH_ENV says from then on.
MACHINE_KEY = "machine"
ARCH = "/usr/bin/arch"
ARCH_ENV = "CLOSEDESK_ARCH"
# A Mach-O file's processor (mach/machine.h: CPU_TYPE_X86_64, CPU_TYPE_ARM64).
MACH_O = {0x01000007: "x86_64", 0x0100000C: "arm64"}

REPO = "MNabikhel/outlook-email"
BRANCH = "main"
OTHERS_SET_UP = (
    "CloseDesk in this folder is set up for another person who uses this computer, so it was left as it is. Get a "
    f"CloseDesk of your own: on github.com/{REPO} click Code, then Download ZIP, unzip it into your own home folder, "
    "and open CloseDesk from there."
)
# What an update never touches: the mail, the settings and the environment. (Anything else the new version
# doesn't have, such as a folder you made, is left alone too.)
KEPT = {"data", "inbox", ".env", ".venv", "AP cost codes", ".previous", ".git", "kept from updates"}
# The files an update replaces are kept in here until the next one. While they are being replaced, a file in it says so
# (UNFINISHED): found by a later start, that update was stopped half way, and what is kept goes back.
PREVIOUS = ".previous"
UNFINISHED = ".closedesk-unfinished"
# The file that says which version this is: replaced last, once all the rest is that version.
VERSION_FILE = ".git_archival.txt"
# Windows: a file an antivirus or OneDrive looks at is let go within moments, so it is tried again after these.
HELD_WAITS = (0.2, 0.5, 1.0, 2.0, 4.0) if WINDOWS else ()
# An update says it is under way (its program, since when, its download folder) in this file in CloseDesk's folder, from
# its start to the end of the check after it: the CloseDesk app doesn't open meanwhile. One older than this is stale.
UPDATING_MARK = ".closedesk-updating"
UPDATE_LONGEST = 30 * 60
# Set by the update for the check after it, which the update's own mark doesn't stop. (The name stays: the update a
# copy runs hands over to the newest launch.py's check with it.)
AFTER_UPDATE_ENV = "CLOSEDESK_AFTER_UPDATE"
# Set for the start whose environment this launch.py has just set up (the first start, or the environment made again:
# an update by hand, the folders swapped; its Python removed). Meanwhile Windows offered to delete the CloseDesk shortcut,
# whose pythonw.exe was gone: CloseDesk puts it back (controller_inbox.shortcut.NEW_ENVIRONMENT_ENV).
NEW_ENVIRONMENT_ENV = "CLOSEDESK_NEW_ENVIRONMENT"
# An update that found this copy the newest already says so here (in .venv), for the next start: nothing went wrong.
# (controller_inbox.updates.NEWEST_NOTE)
NEWEST_NOTE = "closedesk-newest.txt"
# The version CloseDesk was when it stopped to update, said in this file in .venv (controller_inbox.updates.STOPPED_NOTE),
# heeded for this long after: CloseDesk-Update can have replaced the folder's files under the CloseDesk that stopped,
# which is then opened as the version there, with nothing downloaded again.
STOPPED_NOTE = "closedesk-stopped-as.txt"
STOPPED_FRESH = 10 * 60
UPDATED_UNDER = (
    "CloseDesk-Update had already updated CloseDesk's folder while CloseDesk was open, so nothing is downloaded again: "
    "CloseDesk opens as the new version now."
)
# The CloseDesk window's own part, where it didn't install: tried again from the shortcut once in this long, for this long
# at most (without the internet, or behind a proxy that never answers, each opening waited for it with nothing on screen).
WINDOW_AGAIN = 24 * 3600
WINDOW_AGAIN_LONGEST = 60
WINDOW_TRIED_KEY = "window_tried"
# An add-on whose download was stopped: in STATE, when it was last tried (0: at the first start, so the next one tries).
# It is downloaded beside CloseDesk into this folder in .venv, once in so long, for so long at most.
AGAIN_KEY = "again"
ADD_ON_AGAIN = 24 * 3600
ADD_ON_LONGEST = 20 * 60
FETCHED = "closedesk-add-ons"
# The longest a download of the update may take, and how slow it may be for how long: a connection that stays open
# and sends nothing (a proxy holding it) ends instead of keeping the update, and the window, waiting.
DOWNLOAD_LONGEST = 15 * 60
SLOWEST = ("1024", "60")  # bytes a second, for that many seconds


def say(text: str = "") -> None:
    print(text, flush=True)


def _flush() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (AttributeError, OSError, ValueError):  # no console (pythonw): nothing to flush
            pass


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if WINDOWS else "bin/python")


def app_python() -> Path:
    """The Python the CloseDesk window runs on: Windows' pythonw, which has no console window, where the environment
    has it."""
    if WINDOWS:
        windowless = VENV / "Scripts" / "pythonw.exe"
        if windowless.exists():
            return windowless
    return venv_python()


def mac_interpreter(sys_module=None, config_var=None) -> Path | None:
    """The program that really runs this Python (shortcut.mac_interpreter's copy: CloseDesk isn't importable here yet).
    A framework's (python.org's, Homebrew's) is Python.app's program; any other is the file behind the links."""
    import sysconfig

    sys_module = sys_module or sys
    config_var = config_var or sysconfig.get_config_var
    framework = config_var("PYTHONFRAMEWORK") or ""
    if framework:
        path = Path(sys_module.base_prefix) / "Resources" / "Python.app" / "Contents" / "MacOS" / framework
    else:
        path = Path(os.path.realpath(getattr(sys_module, "_base_executable", "") or sys_module.executable))
    return path if path.is_file() else None


def opened_from() -> Path | None:
    """macOS: the CloseDesk.app the app was opened from, as its script says (``APP_BUNDLE_ENV``), when it is
    CloseDesk's own."""
    named = os.environ.get(APP_BUNDLE_ENV, "")
    if not named:
        return None
    app = Path(named)
    try:
        import plistlib

        with (app / "Contents" / "Info.plist").open("rb") as handle:
            info = plistlib.load(handle)
    except Exception:  # not there, or not an app's
        return None
    return app if isinstance(info, dict) and info.get("CFBundleIdentifier") == BUNDLE_ID else None


def remember_opened_from(app: Path) -> None:
    """Record the CloseDesk.app the app was opened from (once), with what the shortcut keeps (shortcut.py)."""
    record = Path(os.environ.get(DIR_ENV) or tools_dir()) / "shortcut.json"
    try:
        saved = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    saved = saved if isinstance(saved, dict) else {}
    apps = [str(item) for item in saved.get(APPS_KEY) or [] if isinstance(item, str)] if isinstance(saved.get(APPS_KEY), list) else []
    if str(app) in apps:
        return
    saved[APPS_KEY] = [*apps, str(app)][-5:]
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(json.dumps(saved), encoding="utf-8")
    except OSError:
        pass


def linked_python(*, platform: str = "") -> Path | None:
    """macOS: CloseDesk.app's link to the Python that runs CloseDesk, when it leads to this environment's. Python started
    through it is CloseDesk.app to macOS: the Dock and the menu bar say CloseDesk, with CloseDesk's icon. The app it was
    opened from first, wherever the person keeps it."""
    if (platform or sys.platform) != "darwin":
        return None
    wanted = mac_interpreter()
    if wanted is None:
        return None
    named = os.environ.get(DIR_ENV, "")
    apps = [Path(named) / "CloseDesk.app"] if named else [Path.home() / "Applications" / "CloseDesk.app", ROOT / "CloseDesk.app"]
    opened = opened_from()
    if opened is not None:
        apps.insert(0, opened)
    for app in apps:
        link = app / "Contents" / "MacOS" / LINKED_PYTHON
        try:
            if link.is_symlink() and os.path.realpath(link) == os.path.realpath(wanted):
                return link
        except OSError:
            continue
    return None


def _runs_as_app(link: Path) -> bool:
    """Whether Python started through CloseDesk.app's link finds this environment: tried before the window depends on
    it (a quick start, with nothing on screen)."""
    try:
        # A part that is compiled (pydantic's), as the window loads first: one built for another kind of processor than
        # this Python runs as is found here, not after the window's start.
        done = subprocess.run(
            _as_set_up([str(link), "-c", "import controller_inbox.config"]), cwd=ROOT,
            env={**os.environ, "__PYVENV_LAUNCHER__": str(venv_python())}, stdin=subprocess.DEVNULL, capture_output=True,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _machine_here() -> str:
    """The kind of processor this Python runs as ("x86_64" under Rosetta)."""
    return os.uname().machine


def _compiled_for() -> str:
    """macOS: the kind of processor the environment's compiled packages are for, as pydantic's compiled part says (it
    has no build for both kinds); "" when it can't be told, or it is built for both."""
    if sys.platform != "darwin":
        return ""
    try:
        spec = importlib.util.find_spec("pydantic_core")
    except (ImportError, ValueError):
        return ""
    for place in list(getattr(spec, "submodule_search_locations", None) or []):
        for path in sorted(Path(place).glob("_pydantic_core*.so")):
            try:
                with path.open("rb") as handle:
                    head = handle.read(8)
            except OSError:
                continue
            if head[:4] == b"\xcf\xfa\xed\xfe":  # one kind (64-bit Mach-O); a universal file starts otherwise
                return MACH_O.get(int.from_bytes(head[4:8], "little"), "")
            return ""
    return ""


def set_up_for() -> str:
    """macOS: the kind of processor the environment was set up for, as recorded when it was set up, or else as its
    compiled parts say (an environment set up before that was recorded). "" when it can't be told."""
    return str(read_state().get(MACHINE_KEY) or "") or _compiled_for()


def _loads_as(machine: str) -> bool:
    """Whether the environment's CloseDesk loads, compiled parts and all, run as ``machine`` (Rosetta, for x86_64)."""
    try:
        done = subprocess.run(
            [ARCH, f"-{machine}", sys.executable, "-c", "import controller_inbox.config"], cwd=ROOT,
            stdin=subprocess.DEVNULL, capture_output=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _as_set_up(cmd: list[str]) -> list[str]:
    """``cmd``, run as the kind of processor the environment was set up for, once this was started that way
    (``ARCH_ENV``). arch keeps the program's number and the path it was started by (the Dock's CloseDesk.app)."""
    machine = os.environ.get(ARCH_ENV, "")
    if sys.platform == "darwin" and machine in MACH_O.values() and cmd[:1] != [ARCH]:
        return [ARCH, f"-{machine}", *cmd]
    return cmd


def run_as_set_up(argv: list[str]) -> int | None:
    """macOS: an environment set up for the other kind of processor than this runs as (from a Terminal opened under
    Rosetta, then CloseDesk.app opened from the Dock; or the other way round) won't load its compiled parts here, and
    CloseDesk couldn't open, every time. This launcher starts again as the environment was set up, and so does what it
    runs. None: carry on here (the same kind, not a Mac, or this Mac can't run it as set up: as before, which says what
    goes wrong)."""
    if sys.platform != "darwin":
        return None
    wanted, here = set_up_for(), _machine_here()
    if not wanted or wanted == here:
        return None
    if os.environ.get(ARCH_ENV) == wanted:  # started that way already, and still not: arch couldn't
        say(f"CloseDesk's environment was set up for {wanted}, and couldn't be run that way here (as {here}).")
        return None
    if not _loads_as(wanted):
        say(f"CloseDesk's environment was set up for {wanted} (in a Terminal opened under Rosetta, say), and this runs "
            f"as {here}; it doesn't load as {wanted} either, so it is started as it is.")
        return None
    say(f"CloseDesk's environment was set up for {wanted} (in a Terminal opened under Rosetta, say), and this runs as "
        f"{here}: CloseDesk runs as {wanted}, as it was set up.")
    os.environ[ARCH_ENV] = wanted
    if _after_update:
        os.environ[AFTER_UPDATE_ENV] = "1"  # still the check after the update, which the update's mark doesn't stop
    return _hand_over([sys.executable, str(Path(__file__).resolve()), *argv])


def in_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == VENV.resolve()
    except OSError:
        return False


def tools_dir() -> Path:
    """Where the launchers keep ``uv`` for this user (no admin rights needed): the same folder they use."""
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "CloseDesk"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "CloseDesk"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "CloseDesk"


def app_mode() -> bool:
    return os.environ.get(APP_ENV) == "1"


def store_python() -> bool:
    """Whether this is the Microsoft Store's Python (controller_inbox.app_log.store_python has the same): what it
    writes in AppData only it sees, in a folder of its own."""
    if not WINDOWS:
        return False
    places = [getattr(sys, name, "") for name in ("_base_executable", "base_prefix", "executable")]
    return any("\\windowsapps\\" in str(place or "").lower() for place in places)


def shown(file: Path, *, realpath=os.path.realpath) -> Path:
    """Where a person finds ``file``, which CloseDesk wrote (controller_inbox.app_log.shown): with the Store's
    Python, a file written in AppData is in that Python's own folder, which ``realpath`` says."""
    if not store_python():
        return Path(file)
    try:
        return Path(realpath(file))
    except (OSError, ValueError):
        return Path(file)


def app_log_path() -> Path:
    """The app's log: in this person's own folder, kept through updates and a new environment."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Logs" / "CloseDesk" / "CloseDesk-app.log"
    return tools_dir() / "CloseDesk-app.log"


_app_log = None


def use_app_log(*, rotate: bool = True) -> None:
    """What the app says goes to its log (there is no console; under pythonw print and flush would fail), added at its
    end. ``rotate``: a log grown long is started afresh, unless an open CloseDesk holds it (Windows can't rename an
    open file): then it is added to, never left for nowhere."""
    global _app_log
    path = Path(os.environ.get(APP_LOG_ENV) or app_log_path())
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if rotate:
        try:
            if path.exists() and path.stat().st_size > APP_LOG_LIMIT:
                path.replace(path.with_name(path.name + ".old"))
        except OSError:
            pass  # in use by an open CloseDesk: started afresh another time
    try:
        _app_log = open(path, "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115 (kept open)
    except OSError:
        _app_log = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    sys.stdout = sys.stderr = _app_log


def _quiet() -> dict:
    """In the app: no console window for a program it runs, and no console to read from."""
    if not app_mode():
        return {}
    return {"creationflags": NO_WINDOW, "stdin": subprocess.DEVNULL}


def _output() -> dict:
    """In the app, where a program it hands over to writes: its log (a Python file object isn't passed on by itself)."""
    if app_mode() and _app_log is not None:
        return {"stdout": _app_log, "stderr": subprocess.STDOUT}
    return {}


def tell(text: str, *, platform: str = "") -> None:
    """Say ``text`` where a person sees it with no console: a message box (Windows), an alert (macOS). Also logged."""
    say(text)
    platform = platform or sys.platform
    if os.environ.get(SMOKE_ENV):
        return
    try:
        if platform == "win32":
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, "CloseDesk", 0x30 | 0x10000)  # a warning, brought to the front
        elif platform == "darwin":
            # The words are passed as they are, never written into the script.
            subprocess.run(
                ["/usr/bin/osascript", "-e", "on run argv", "-e", "display alert (item 1 of argv) message (item 2 of argv)",
                 "-e", "end run", "CloseDesk", text],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=3600,
            )
    except (OSError, AttributeError, ValueError, subprocess.SubprocessError):
        pass


def notice(text: str, *, platform: str = "") -> None:
    """Say ``text`` without waiting for an answer, while the app carries on (installing): a notification on macOS, a
    message box on Windows that stays until it is closed."""
    say(text)
    platform = platform or sys.platform
    if os.environ.get(SMOKE_ENV):
        return
    try:
        if platform == "win32":
            import ctypes

            threading.Thread(
                target=ctypes.windll.user32.MessageBoxW, args=(None, text, "CloseDesk", 0x40 | 0x10000), daemon=True
            ).start()
        elif platform == "darwin":
            subprocess.Popen(
                ["/usr/bin/osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "CloseDesk"',
                 "-e", "end run", text],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
    except (OSError, AttributeError, ValueError):
        pass


def open_launcher() -> None:
    """Open the double-click launcher in its window (CloseDesk.bat; CloseDesk.command in Terminal), as if it were
    double-clicked: what the app can't do (make the environment again) is done there, as it goes, then CloseDesk
    opens."""
    for name in (APP_ENV, APP_LOG_ENV, "CLOSEDESK_LAUNCHER", APP_BUNDLE_ENV):
        os.environ.pop(name, None)
    try:
        if WINDOWS:
            os.startfile(str(ROOT / "CloseDesk.bat"))  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["/usr/bin/open", "-a", "Terminal", str(ROOT / "CloseDesk.command")], stdin=subprocess.DEVNULL)
        else:
            say(f"Run {ROOT / 'CloseDesk.command'} to set CloseDesk up again.")
    except OSError as exc:
        tell(f"CloseDesk has to set itself up again. Double-click {'CloseDesk.bat' if WINDOWS else 'CloseDesk.command'} in {ROOT} ({exc}).")


def find_uv() -> str:
    named = os.environ.get("CLOSEDESK_UV", "")
    if named and Path(named).is_file():
        return named
    kept = tools_dir() / ("uv.exe" if os.name == "nt" else "uv")
    if kept.is_file():
        return str(kept)
    return shutil.which("uv") or ""


def _note(text: str) -> None:
    """Keep ``text`` in the set-up log, for whoever helps: error words aren't shown in the window."""
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8", errors="replace") as log:
            log.write(text + "\n")
    except OSError:
        pass


def _lasted(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes} min {seconds} s" if minutes else f"{seconds} s"


# When the step under way began (``_step``); None outside the first start's steps.
_step_began: float | None = None


def _step(number: int, text: str) -> None:
    global _step_began
    _step_began = time.monotonic()
    say(f"Step {number} of {STEPS}: {text}")


def _step_done() -> None:
    global _step_began
    if _step_began is not None:
        say(f"  Done in {_lasted(time.monotonic() - _step_began)}.")
    _step_began = None


def _how_far(said: str) -> str:
    """How far an install is, in the words for the window, from what uv or pip has said so far (the set-up log)."""
    placing = re.search(r"^Installing collected packages: (.+)$", said, re.MULTILINE)
    if placing:
        return f"Putting {placing[1].count(',') + 1} parts in place"
    prepared = re.search(r"^Prepared (\d+) package", said, re.MULTILINE)
    if prepared:
        return f"Putting {prepared[1]} parts in place"
    resolved = re.search(r"^Resolved (\d+) package", said, re.MULTILINE)
    if resolved:  # uv names only the big ones as it fetches them
        return f"Downloading: {resolved[1]} parts in all"
    found = len(set(re.findall(r"^Collecting ([\w.-]+)", said, re.MULTILINE)))
    # (A part's description, .metadata, is fetched to find what it needs; the part itself comes later.)
    fetched = re.findall(r"^\s*(?:Downloading|Using cached) (\S+\.(?:whl|tar\.gz|zip))(?= |$)", said, re.MULTILINE)
    if any(name.endswith(".whl") for name in fetched):
        return f"Downloading: {min(len(set(fetched)), found)} of the {found} parts found so far"
    return f"Finding the parts: {found} so far" if found else "Working"


class _SignOfLife:
    """While a set-up command runs, the launcher's window says how far it is and how long it has taken: one line, written
    over itself in a window, or a plain line now and then where the output goes to a file. In the app, nothing."""

    def __init__(self, begins: int) -> None:
        self.begins = begins  # where this command's words begin in the set-up log
        self.done = threading.Event()
        self.thread = None if app_mode() else threading.Thread(target=self._show, daemon=True)

    def __enter__(self) -> None:
        if self.thread is not None:
            self.thread.start()

    def __exit__(self, *_exc) -> None:
        self.done.set()
        if self.thread is not None:
            self.thread.join()

    def _show(self) -> None:
        began = _step_began if _step_began is not None else time.monotonic()
        out, width = sys.stdout, 0
        try:
            window = out.isatty()
            while not self.done.wait(SIGN_EVERY if window else PLAIN_SIGN_EVERY):
                line = f"  {self._far()} ({_lasted(time.monotonic() - began)})"
                if window:
                    # Back to the line's start, and over what was there: every window does that, Windows' old one too.
                    out.write("\r" + line.ljust(width))
                    width = len(line)
                else:
                    out.write(line + "\n")
                out.flush()
            if width:
                out.write("\r" + " " * width + "\r")
                out.flush()
        except (AttributeError, OSError, ValueError):  # no window, or it was closed: the command goes on without
            pass

    def _far(self) -> str:
        try:
            with LOG.open("rb") as log:
                log.seek(self.begins)
                return _how_far(log.read().decode("utf-8", "replace").replace("\r\n", "\n"))
        except OSError:
            return "Working"


def _run(cmd: list[str], *, quiet: bool = True, until: float | None = None, env: dict | None = None) -> bool:
    """Run a set-up command. Its output goes to the set-up log (shown when a step fails), not the window, which shows
    that it goes on (``_SignOfLife``). ``until`` (time.monotonic): stopped then, as one that failed. ``env``: set for it,
    beside what is set already."""
    global _met_full_disk, _met_held_file, _met_refusal, _met_no_internet
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8", errors="replace") as log:
            log.write(f"\n$ {' '.join(cmd)}\n")
            log.flush()
            begins = log.tell()
            with _SignOfLife(begins):
                done = subprocess.run(
                    cmd, cwd=ROOT, stdout=log if quiet else None, stderr=subprocess.STDOUT if quiet else None, **_quiet(),
                    timeout=None if until is None else max(1.0, until - time.monotonic()), env={**os.environ, **(env or {})},
                )
        if done.returncode != 0:
            with LOG.open("rb") as log:
                log.seek(begins)
                said = log.read().decode("utf-8", "replace")
            _met_full_disk |= bool(FULL_IN_WORDS.search(said))
            _met_held_file |= WINDOWS and bool(HELD_IN_WORDS.search(said))
            _met_refusal |= bool(REFUSED_IN_WORDS.search(said))
            _met_no_internet |= bool(OUT_OF_REACH_IN_WORDS.search(said))
        return done.returncode == 0
    except subprocess.TimeoutExpired:
        say(f"{cmd[0]} took too long: it was stopped.")
        return False
    except OSError as exc:
        _met_full_disk |= _no_room(exc)  # the log itself can't be written
        say(f"Couldn't run {cmd[0]}: {exc}")
        return False


def _no_room(exc: BaseException) -> bool:
    """Whether the disk (or this person's share of it) is full."""
    full = (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))
    return isinstance(exc, OSError) and (exc.errno in full or getattr(exc, "winerror", None) in (39, 112))


FULL_IN_WORDS = re.compile(r"No space left on device|not enough space on the disk|os error 112|quota exceeded", re.IGNORECASE)
# Less than this left, and nothing CloseDesk needs can be installed.
NO_ROOM_LEFT = 20_000_000
# Windows: what uv and pip say when another program, most often an antivirus, holds or blocks a file they write.
HELD_IN_WORDS = re.compile(r"being used by another process|Access is denied|contains a virus|(os error|WinError) (5|32|225)\b", re.IGNORECASE)
HELD_FILE = (
    "Another program, most often an antivirus, kept CloseDesk from writing one of its files. Restart the computer, then "
    "open CloseDesk again."
)
# What uv and pip say when a proxy refuses the download, or its certificate isn't trusted; and when nothing answers at all.
REFUSED_IN_WORDS = re.compile(
    r"Tunnel connection failed: 4\d\d|tunnel error: (unsuccessful|proxy authori[sz]ation required)|\b(401|403|407|451) Client Error|"
    r"HTTP error (401|403|407|451)|client error \((401|403|407|451)|certificate.verify.failed|invalid peer certificate|"
    r"problem confirming the ssl certificate", re.IGNORECASE)
OUT_OF_REACH_IN_WORDS = re.compile(
    r"Failed to establish a new connection|NameResolutionError|ConnectTimeout|dns error|tcp connect error|"
    r"tunnel error: failed to create underlying connection|error sending request for url|"
    # Lost half way, or a proxy that answers nothing.
    r"Max retries exceeded with url|Cannot connect to proxy|Read timed out|ReadTimeout|Connection broken|IncompleteRead|"
    r"ConnectionResetError|Connection aborted|RemoteDisconnected|connection closed before message completed|"
    r"error decoding response body|request or response body error|operation timed out", re.IGNORECASE)
# Whether a command of the last ``install`` met a full disk, a file it was kept from, a proxy that refused it, or no
# internet (``_run``).
_met_full_disk = False
_met_held_file = False
_met_refusal = False
_met_no_internet = False


def _installing_met_a_full_disk() -> bool:
    """Whether the last ``install`` failed for a full disk: uv or pip said so, or it is as good as full now (then the
    set-up log can't be written either, and says nothing)."""
    if _met_full_disk:
        return True
    try:
        return shutil.disk_usage(ROOT).free < NO_ROOM_LEFT
    except OSError:
        return False


# Whether what stands in the way was said with the one thing to do about it, which no update would change (``start``).
_said_what_to_do = False


def _nothing_an_update_changes() -> None:
    global _said_what_to_do
    _said_what_to_do = True


def _why_install_failed() -> str:
    if _met_held_file:
        return HELD_FILE
    if _met_refusal:
        return REFUSED_DOWNLOAD
    if _met_no_internet:
        return NO_DOWNLOAD
    if WINDOWS and len(str(ROOT)) > DEEPEST_FOLDER:
        return PATH_TOO_LONG.format(length=len(str(ROOT)))
    return NO_DOWNLOAD


def _console_python(executable: str | None = None) -> str:
    """The Python to install with: this one, or under the app (pythonw, no console) the python.exe beside it. uv and pip
    run the Python they are given and read what it prints; started from the app, it opens no console window."""
    executable = executable or sys.executable
    path = Path(executable)
    if path.name.lower() == "pythonw.exe" and path.with_name("python.exe").exists():
        return str(path.with_name("python.exe"))
    return executable


def _uv_env() -> dict:
    """For uv: the computer's own certificates, so a company proxy's is trusted as it is by the browser (its own list
    otherwise; the second name is an older uv's)."""
    return {"UV_SYSTEM_CERTS": "1", "UV_NATIVE_TLS": "1"}


def _pip_env() -> dict:
    """For pip: it says what it does (for ``_how_far``) where there is a window to show it in. It leaves compiling Python's
    files to their first use, as uv does: a third of the set-up went into it, most of it for files never used. And the
    computer's certificates, as for uv: pip uses them by itself from 24.2 on, and when asked from 23.3 on (Python 3.11
    comes with 24.0 or older)."""
    env = {"PIP_COMPILE": "0"}
    if not app_mode():
        # One --quiet and one verbose: as neither. (No bars: they aren't plain text.)
        env.update({"PIP_VERBOSE": "1", "PIP_PROGRESS_BAR": "off"})
    try:
        version = tuple(int(part) for part in re.findall(r"\d+", importlib.metadata.version("pip"))[:2])
    except importlib.metadata.PackageNotFoundError:
        version = ()
    if (23, 3) <= version < (24, 2) and "PIP_USE_FEATURE" not in os.environ:
        env["PIP_USE_FEATURE"] = "truststore"
    return env


def install(*what: str, longest: float | None = None) -> bool:
    """Install into this environment: with ``uv`` when the launcher has it (much faster, and it keeps what it
    downloaded for the next set-up), else with pip. ``longest``: given up on after that many seconds."""
    global _met_full_disk, _met_held_file, _met_refusal, _met_no_internet
    _met_full_disk = _met_held_file = _met_refusal = _met_no_internet = False
    until = None if longest is None else time.monotonic() + longest
    python = _console_python()
    if sys.platform == "darwin" and _machine_here() == "x86_64":
        # cryptography has had no ready-made file for an Intel Mac since version 49, and building one needs a compiler
        # most people don't have: the newest that has a file is taken.
        what = ("--only-binary", "cryptography", *what)
    uv = find_uv()
    if uv and _run([uv, "pip", "install", "--python", python, *what], until=until, env=_uv_env()):
        return True
    if importlib.util.find_spec("pip") is None and not _run([python, "-m", "ensurepip", "--upgrade"], until=until):
        return False
    return _run([python, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *what], until=until, env=_pip_env())


def runs_this_folder() -> bool:
    """Whether the environment's CloseDesk is this folder's. One copied from, or left behind by, another folder
    would run that folder's code (or none, once it is deleted)."""
    try:
        spec = importlib.util.find_spec("controller_inbox")
    except (ImportError, ValueError):
        return False
    if spec is None or not spec.origin:
        return False
    try:
        return Path(spec.origin).resolve().is_relative_to((ROOT / "src").resolve())
    except OSError:
        return False


def point_at_this_folder() -> bool:
    """Point the environment at this folder's code, without a download. Installed from a folder, a package is one line
    in the environment that names the folder (setuptools' ``__editable__`` .pth file): installing it again to change
    that line fetches setuptools each time, which fails without the internet. The line says where src is from the file
    itself, so it stays right wherever the folder goes next (and holds no name an older Python would misread). False:
    there is no such line, or it didn't do."""
    try:
        site = Path(sysconfig.get_path("purelib"))
        src = os.path.join(*[os.pardir] * (len(site.relative_to(sys.prefix).parts) + 1), "src")
        pointers = sorted(site.glob("__editable__.controller_inbox-*.pth"))
        for pointer in pointers:
            # A new file in its place: uv shares one file between its cache and the environments it makes.
            new = pointer.with_name(pointer.name + ".new")
            new.write_text(src + "\n", encoding="utf-8")
            os.replace(new, pointer)
        if not pointers:
            return False
        # Asked of a new Python: this one read the line when it started.
        look = (
            "import importlib.util, pathlib, sys; spec = importlib.util.find_spec('controller_inbox'); "
            "raise SystemExit(not (spec and spec.origin and pathlib.Path(spec.origin).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())))"
        )
        done = subprocess.run(
            [_console_python(), "-c", look, str(ROOT / "src")], cwd=ROOT, capture_output=True, timeout=120,
            **{"stdin": subprocess.DEVNULL, **_quiet()},
        )
        return done.returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def read_state() -> dict:
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(state: dict) -> None:
    try:
        STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    except OSError:
        pass


def _applies(requirements: list[str]) -> list[str]:
    """The requirements that apply to this Python and system (an add-on can be for older Pythons only)."""
    return [req for req in requirements if check_deps.applies_here(req)]


def _tried_key(requirements: list[str]) -> str:
    """Changes when the add-on's packages or the Python do: then it is worth one more try."""
    text = "\n".join(sorted(requirements)) + f"\npython {sys.version_info[0]}.{sys.version_info[1]}"
    return hashlib.sha256(text.encode()).hexdigest()[:16]


# Whether this start's environment had nothing set up in it (``ensure_packages``): it was just made.
_new_environment = False


def ensure_packages() -> int:
    """Install what is missing or too old. Returns 0, or the exit code to leave with."""
    global _new_environment
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    state = read_state()
    first = not state
    _new_environment = first
    wrong = [found for found in map(check_deps.problem, project["project"]["dependencies"]) if found]
    here = runs_this_folder()
    installed = noticed = False
    moved = "This folder is new to its set-up (moved, renamed or replaced): putting that right..."
    if not here and not wrong:
        say(moved)
        here = point_at_this_folder()
    if (wrong or not here) and cant_write():
        # Nothing installs there: said as it is, not as the internet's doing, and the environment is left alone.
        (tell if app_mode() else say)(CANT_WRITE.format(folder=ROOT, home=Path.home()))
        _nothing_an_update_changes()
        return CANT_WRITE_HERE
    if wrong or not here:
        installed = True
        if app_mode() and not _after_update:
            # Nothing else is on screen until the window opens. (The check after the window's update: the window says
            # CloseDesk is updating already.)
            notice(INSTALLING)
            noticed = True
        if first:
            _step(2, "downloading and installing what CloseDesk needs.")
        elif wrong:
            say("Installing what this update needs..." if here else moved)
        if not install("-e", "."):
            # Made again only where a package is missing or too old: something in the environment may be in the way. With
            # all it needs there, a download that failed is no reason to remove it: without the internet, nothing could
            # take its place. Nor is a full disk, or a download that never came: the new one wouldn't get it either.
            full = _installing_met_a_full_disk()
            if wrong and not full and not (_met_refusal or _met_no_internet) and not os.environ.get("CLOSEDESK_REBUILT") and not another_persons_environment():
                return REBUILD
            say()
            say("CloseDesk couldn't install what it needs.")
            if full:
                say(NO_ROOM)
                _nothing_an_update_changes()
                return 1
            why = _why_install_failed()
            say(why)
            if why != NO_DOWNLOAD or _met_no_internet:  # known, not only likely
                _nothing_an_update_changes()
            say(f"(For whoever helps you, the details are in {LOG})")
            if why == NO_DOWNLOAD and not _met_no_internet and sys.version_info[:2] > (3, 12):
                say(f"If this Python ({sys.version_info[0]}.{sys.version_info[1]}) is very new, a package may not be built for it yet: Python 3.12 is the safe choice.")
            return 1
        _step_done()
    extras = project["project"].get("optional-dependencies", {})
    tried = dict(state.get("extras") or {})
    try:
        window_tried = float(state.get(WINDOW_TRIED_KEY) or 0)
    except (TypeError, ValueError):
        window_tried = 0.0
    kept = state.get(AGAIN_KEY)
    # Set up by an older CloseDesk, which didn't keep why an add-on isn't there: each is tried once more.
    stopped = dict(kept) if isinstance(kept, dict) else dict.fromkeys(tried, 0)
    again: dict[str, float] = {}
    fetch: dict[str, list[str]] = {}
    listed = {extra: extras.get(extra, []) for extra in check_deps.LAUNCHER_EXTRAS}
    adding = [ADD_ONS[extra] for extra, wanted in listed.items() if _applies(wanted) and not check_deps.extra_installed(wanted)]
    if first and adding:
        *others, last = adding
        _step(3, f"adding {', '.join(others)}{' and ' if others else ''}{last}.")
    for extra in check_deps.LAUNCHER_EXTRAS:
        wanted = _applies(extras.get(extra, []))
        if not wanted:
            continue  # not for this Python
        key = _tried_key(wanted)
        if check_deps.extra_installed(extras.get(extra, [])):
            if any(check_deps.problem(req) for req in wanted):
                install(*wanted)
        else:
            # Optional: installed where it can be, tried once where it can't (an older Mac has no build of it). The
            # window's is tried again from the app, once a day, until it installs: without it the app is the browser.
            new = tried.get(extra) != key
            window_again = extra == "window" and app_mode() and not 0 <= time.time() - window_tried < WINDOW_AGAIN
            if new or window_again:
                if app_mode() and not _after_update and not noticed:
                    notice(INSTALLING)
                    noticed = True
                there = install(*wanted) if new else install(*wanted, longest=WINDOW_AGAIN_LONGEST)
                if not there and _download_was_stopped():
                    again[extra] = 0 if new else time.time()
                if new and first and not there:
                    say(f"  Not added{' yet' if extra in again else ''}: {ADD_ONS[extra]}. CloseDesk works without it"
                        f"{', and gets it by itself one of the next times you open it' if extra in again else ''}.")
                if extra == "window" and app_mode():
                    window_tried = time.time()
            elif extra in stopped:
                last_tried = _add_on_again(extra, key, wanted, stopped[extra], fetch)
                if last_tried is not None:
                    again[extra] = last_tried
        tried[extra] = key
    write_state({
        "extras": tried,
        AGAIN_KEY: again,
        **({WINDOW_TRIED_KEY: window_tried} if window_tried else {}),
        "python": ".".join(map(str, sys.version_info[:3])),
        # As it was set up, kept: a start as the other kind (CloseDesk.app from the Dock) runs as this (run_as_set_up).
        MACHINE_KEY: set_up_for() or platform.machine(),
    })
    if not again:
        shutil.rmtree(VENV / FETCHED, ignore_errors=True)
    if fetch and read_state().get(AGAIN_KEY) == again:  # kept: a folder that can't be written would fetch at every start
        _fetch_beside(fetch)
    if first and (installed or adding):
        _step_done()
        say("Setup finished.")
    return 0


# Add-ons whose download was stopped ----------------------------------------------------------------------


def _download_was_stopped() -> bool:
    """Whether the last ``install`` failed for something that passes (no internet, a proxy that refused, a full disk, a
    file held by an antivirus): not because there is no such part for this computer."""
    return _met_no_internet or _met_refusal or _met_held_file or _installing_met_a_full_disk()


def _add_on_again(extra: str, key: str, wanted: list[str], last_tried: object, fetch: dict[str, list[str]]) -> float | None:
    """An add-on whose download was stopped. Fetched since, beside CloseDesk: put in now, from the disk. Not fetched: put
    into ``fetch`` when it is time to try again. Returns when it was last tried; None: there is nothing more to try."""
    folder = VENV / FETCHED / extra
    try:
        last = float(last_tried)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        last = 0.0
    try:
        found = json.loads((folder / "fetched.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found = None
    if isinstance(found, dict) and found.get("key") == key:
        there = False
        if found.get("ok"):
            text = f"CloseDesk adds {ADD_ONS[extra]}, downloaded since the last time. It opens by itself in a moment."
            (notice if app_mode() and not _after_update else say)(text)
            there = install("--no-index", "--find-links", str(folder), *wanted)
        never = bool(found.get("never")) or (bool(found.get("ok")) and not there and not _download_was_stopped())
        shutil.rmtree(folder, ignore_errors=True)
        if there or never:
            return None
        return last
    if 0 <= time.time() - last < ADD_ON_AGAIN:
        return last
    fetch[extra] = [key, *wanted]
    return time.time()


def _fetch_beside(fetch: dict[str, list[str]]) -> None:
    """Start the download of add-ons in a program of its own, which nothing waits for: it goes on beside CloseDesk, and
    after it. It runs on the Python the environment was made with, not the environment's own, and outside CloseDesk's
    folder: on Windows a program holds both, and the folder couldn't be moved meanwhile."""
    pip = importlib.util.find_spec("pip")
    if pip is None or not pip.origin:
        return
    python = getattr(sys, "_base_executable", "") or sys.executable
    path = Path(python)
    if path.name.lower() == "pythonw.exe" and path.with_name("python.exe").exists():
        python = str(path.with_name("python.exe"))
    cmd = _as_set_up([python, str(Path(__file__).resolve()), "--fetch-add-on", str(Path(pip.origin).parent), json.dumps(fetch)])
    env = {name: value for name, value in os.environ.items() if name not in (APP_LOG_ENV, "__PYVENV_LAUNCHER__")}
    try:
        subprocess.Popen(
            cmd, cwd=tempfile.gettempdir(), env={**env, **_pip_env()}, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, **({"creationflags": NO_WINDOW} if WINDOWS else {"start_new_session": True}),
        )
    except (OSError, ValueError):
        pass  # tried again another day


def fetch_add_ons(pip: str, asked: str) -> int:
    """``--fetch-add-on``: download each add-on ({name: [key, requirement, ...]}) into a folder of its own in .venv,
    with the environment's pip (its folder). The environment itself isn't touched, since CloseDesk runs from it now: the
    next start puts in what came (``_add_on_again``). What is kept beside it says whether it came, or that there is none
    for this computer."""
    until = time.monotonic() + ADD_ON_LONGEST
    for extra, (key, *wanted) in json.loads(asked).items():
        if extra not in ADD_ONS or not VENV.is_dir():
            continue
        folder, coming = VENV / FETCHED / extra, VENV / FETCHED / f"{extra}.coming"
        shutil.rmtree(coming, ignore_errors=True)
        try:
            coming.mkdir(parents=True)
            done = subprocess.run(
                [sys.executable, pip, "download", "--disable-pip-version-check", "--no-input", "--only-binary", ":all:",
                 "--dest", str(coming), *wanted],
                cwd=tempfile.gettempdir(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=NO_WINDOW, timeout=max(1.0, until - time.monotonic()),
            )
            said = done.stdout.decode("utf-8", "replace")
            ok = done.returncode == 0
            if not ok and VENV.is_dir():
                _note(f"\nDownloading {extra} beside CloseDesk:\n{said[-2000:]}")
            passes = any(words.search(said) for words in (OUT_OF_REACH_IN_WORDS, REFUSED_IN_WORDS, FULL_IN_WORDS, HELD_IN_WORDS))
            never = not ok and not passes and "No matching distribution found" in said
            if ok or never:
                (coming / "fetched.json").write_text(json.dumps({"key": key, "ok": ok, "never": never}), encoding="utf-8")
                shutil.rmtree(folder, ignore_errors=True)
                os.replace(coming, folder)
        except (OSError, subprocess.SubprocessError):
            pass  # tried again another day
        shutil.rmtree(coming, ignore_errors=True)
    return 0


_setup_lock = None


def _lock(handle) -> None:
    """Hold ``handle``'s file until it is closed; refused at once (OSError) while another program holds it."""
    try:
        import msvcrt
    except ImportError:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    else:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)


def only_one_sets_up(argv: list[str]) -> int | None:
    """Two starts at once (a second double-click while the first still installs) never set the folder up together: one
    holds ``SETUP_LOCK``, which the system lets go of when its program ends, however it ends. None: this one holds it (or
    the folder's disk has no such locks), until ``_hand_over``. Else the other was waited for, and this launch.py was run
    again: what the other installed is there for a Python started since."""
    global _setup_lock
    if _setup_lock is not None:
        return None
    waited = False
    while True:
        try:
            handle = open(ROOT / SETUP_LOCK, "a+b")  # noqa: SIM115 (held)
        except OSError:
            return None  # can't be written: said where it matters
        try:
            _lock(handle)
        except OSError as exc:
            handle.close()
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK):
                return None
            if not waited:
                (notice if app_mode() else say)(SETTING_UP_ELSEWHERE)
            waited = True
            time.sleep(SETUP_EVERY)
            continue
        _setup_lock = handle
        return _start_again(argv) if waited else None


def _locked_elsewhere() -> bool:
    """Whether another program holds ``SETUP_LOCK`` now: an update does from its start to the end of the check after it."""
    if _setup_lock is not None:
        return False  # this one holds it
    try:
        with open(ROOT / SETUP_LOCK, "r+b") as handle:  # not there: nothing was set up here
            try:
                _lock(handle)
            except OSError as exc:
                return exc.errno in (errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK)
    except OSError:
        pass
    return False


def _start_again(argv: list[str]) -> int:
    """This launch.py, as the folder has it now, in this one's place."""
    if _after_update:
        os.environ[AFTER_UPDATE_ENV] = "1"  # still the check after the update, which the update's mark doesn't stop
    return _hand_over([sys.executable, str(Path(__file__).resolve()), *argv])


def _let_others_set_up() -> None:
    global _setup_lock
    if _setup_lock is not None:
        _setup_lock.close()  # which lets go of it
        _setup_lock = None


def cant_write() -> bool:
    """Whether CloseDesk's folder refuses new files (Program Files, a read-only share, another person's folder)."""
    probe = ROOT / ".closedesk-write-test"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS)
    return False


def _folder_named_with(sign: str) -> str:
    """The folder in CloseDesk's path (CloseDesk's own, or one it is in) with ``sign`` in its name, as Finder shows it."""
    parts = ROOT.parts[1:] if ROOT.anchor else ROOT.parts
    name = next((part for part in reversed(parts) if sign in part), ROOT.name)
    return name.replace(":", "/") if sys.platform == "darwin" else name


def _made_just_now() -> bool:
    """Whether another start made the environment while this one was on its way here (it found none), and it runs."""
    try:
        if not 0 <= time.time() - (VENV / "pyvenv.cfg").stat().st_mtime < 600:
            return False
        done = subprocess.run(
            [str(venv_python()), "-c", "import os, sys; raise SystemExit(not os.path.samefile(sys.prefix, sys.argv[1]))", str(VENV)],
            capture_output=True, timeout=60, **{"stdin": subprocess.DEVNULL, **_quiet()},
        )
        return done.returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def another_persons_environment() -> bool:
    """Whether ``.venv`` is another person's of this computer: making it again would take theirs from them. On a Mac and
    Linux, its folder is someone else's. On Windows, the Python it was made with is in another person's folder."""
    try:
        if not VENV.is_dir():
            return False
        if not WINDOWS:
            return VENV.stat().st_uid != os.getuid()
        mine = Path(os.environ["USERPROFILE"])
        lines = (VENV / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
        home = next(value.strip() for key, _, value in (line.partition("=") for line in lines) if key.strip() == "home")
        name = Path(home).relative_to(mine.parent).parts[0]
        theirs = mine.parent / name
        # "Public" and "Default" are nobody's. A short name (ALICE~1) can be this person's own folder.
        return name.lower() not in ("public", "default") and theirs.is_dir() and not os.path.samefile(theirs, mine)
    except (OSError, ValueError, KeyError, IndexError, StopIteration):
        return False


def _in_onedrive() -> bool:
    """Whether CloseDesk's folder is in OneDrive, as OneDrive says itself. (CloseDesk looks closer as it opens, and at
    the other such services: controller_inbox.shared_folder.)"""
    for name in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        try:
            if os.environ.get(name) and ROOT.resolve().is_relative_to(Path(os.environ[name]).resolve()):
                return True
        except OSError:
            continue
    return False


def _here_all_the_same() -> bool:
    """CloseDesk's folder is in OneDrive: said, and asked in the launcher's window before anything is put there. With no
    window to answer in, the set-up goes on, as said."""
    say(IN_ONEDRIVE.format(home=Path.home()))
    try:
        if app_mode() or not sys.stdin.isatty():
            return True
        say()
        say(ONEDRIVE_ANYWAY)
        return sys.stdin.readline().strip().lower() in ("y", "yes")
    except (AttributeError, OSError, ValueError):
        return True


def create_environment(args: list[str]) -> int:
    """Running on a Python outside ``.venv`` (the computer's): make the environment with it, then carry on inside it."""
    version = sys.version_info[:2]
    here = [str(venv_python()), str(Path(__file__).resolve()), *args]
    why = ""
    if os.pathsep in str(ROOT):  # Python makes no environment there
        why = SEPARATOR_IN_NAME.format(sign=SEPARATOR_SHOWN.get(os.pathsep, os.pathsep), folder=_folder_named_with(os.pathsep))
    elif WINDOWS and any(IN_A_ZIP.match(part) for part in ROOT.parts):
        why = OPENED_IN_A_ZIP
    elif cant_write():
        why = CANT_WRITE.format(folder=ROOT, home=Path.home())
    if why:
        (tell if app_mode() else say)(why)
        _nothing_an_update_changes()
        return 1
    if _made_just_now():
        return _hand_over(here)
    if another_persons_environment():
        (tell if app_mode() else say)(OTHERS_SET_UP)
        _nothing_an_update_changes()
        return 1
    if os.environ.get("CLOSEDESK_REBUILT"):
        say(STARTING_OVER)
    elif os.environ.get("CLOSEDESK_AGAIN"):
        say("Setting CloseDesk up again: the Python it was set up with is gone or was changed.")
    else:
        say(f"First run: setting up CloseDesk with Python {version[0]}.{version[1]}.")
        if _in_onedrive() and not _here_all_the_same():
            return 130  # closed, as asked: the launchers end without a word more
        say(FIRST_TIME)
    if store_python():
        say(STORE_PYTHON)
    # An environment without its pyvenv.cfg still starts its Python (a link to the computer's), and the launcher used
    # it: the one it links to makes the environment again, as the link goes with the folder.
    python = sys.executable
    if Path(python).parent.resolve().is_relative_to(VENV.resolve()):
        python = os.path.realpath(python)
    _step(1, "making room for CloseDesk's parts in its folder.")
    shutil.rmtree(VENV, ignore_errors=True)
    made = subprocess.run([python, "-m", "venv", str(VENV)], cwd=ROOT, capture_output=True, text=True, **_quiet())
    if made.returncode != 0 or not venv_python().exists():
        shutil.rmtree(VENV, ignore_errors=True)
        said = (made.stdout + made.stderr).strip()
        known = NO_ROOM if FULL_IN_WORDS.search(said) else HELD_FILE if WINDOWS and HELD_IN_WORDS.search(said) else ""
        if not known and _why_install_failed() != NO_DOWNLOAD:
            known = _why_install_failed()
        if not known:
            say(said[-800:])
        say(f"Python {version[0]}.{version[1]} couldn't make CloseDesk's environment.{'' if known else ' The lines above say why.'}")
        if known:
            say(known)
        elif sys.platform.startswith("linux"):
            say("(On Debian and Ubuntu, Python comes without that part: install the python3-venv package.)")
        else:
            say("Install Python 3.12 from https://www.python.org/downloads/release/python-31210/, then open CloseDesk again.")
        _nothing_an_update_changes()
        return 1
    _step_done()
    return _hand_over(here)


def _hand_over(cmd: list[str]) -> int:
    """Run ``cmd`` in this one's place (its exit code is this one's), as the environment was set up (``_as_set_up``)."""
    cmd = _as_set_up(cmd)
    _flush()
    _let_others_set_up()
    if WINDOWS:  # no exec that waits on Windows
        # Ctrl+C reaches the program too, which ends by itself (what it was writing is saved): this one only waits for it.
        # Stopped by Ctrl+C itself, it would end the program at once.
        before = None
        try:
            before = signal.signal(signal.SIGINT, lambda *_: None)
        except ValueError:  # not the main thread
            pass
        try:
            return subprocess.call(cmd, cwd=ROOT, **_quiet(), **_output())
        except KeyboardInterrupt:
            return 130
        finally:
            if before is not None:
                signal.signal(signal.SIGINT, before)
    os.chdir(ROOT)
    if app_mode() and _app_log is not None:
        # What runs next writes where this one did: the log.
        for fd in (1, 2):
            os.dup2(_app_log.fileno(), fd)
    os.execv(cmd[0], cmd)
    return 1  # pragma: no cover


# Updating -------------------------------------------------------------------------------------------------


# What the server answered when it refused the last download (GitHub's "404"), "" when it wasn't reached: then it is
# the internet (or a proxy) that stopped it.
_refused = ""


def _fetch(url: str, dest: Path) -> bool:
    """Download with curl (it trusts what the computer trusts, a company proxy's certificate included), else
    with Python. Both together within ``DOWNLOAD_LONGEST``: one that stalls is given up on. When the server answered
    with an error, ``_refused`` says which. A full disk is raised (``_no_room``)."""
    global _refused
    _refused = ""
    until = time.monotonic() + DOWNLOAD_LONGEST
    longest = f"{DOWNLOAD_LONGEST / 60:g} minutes"
    curl = shutil.which("curl")
    if curl:
        cmd = [curl, "-fsSL", "--retry", "2", "--connect-timeout", "30", "--speed-limit", SLOWEST[0], "--speed-time",
               SLOWEST[1], "--max-time", str(max(1, int(DOWNLOAD_LONGEST))), "-o", str(dest), url]
        try:
            done = subprocess.run(
                cmd, capture_output=True, text=True, errors="replace", timeout=DOWNLOAD_LONGEST + 60, **_quiet()
            )
        except subprocess.TimeoutExpired:
            say(f"The download of {url} took longer than {longest}: it was stopped.")
            return False
        if done.returncode == 0:
            return True
        if done.returncode == 22:  # -f: the server answered with an error ("returned error: 404")
            found = re.search(r"error: (\d{3})", str(done.stderr or ""))
            _refused = found.group(1) if found else "an error"
    try:
        import ssl
        import urllib.error
        import urllib.request

        try:
            import certifi

            context = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            context = ssl.create_default_context()
        with urllib.request.urlopen(url, timeout=60, context=context) as reply, dest.open("wb") as out:  # noqa: S310
            while True:
                if time.monotonic() > until:
                    raise TimeoutError(f"it took longer than {longest}")
                chunk = reply.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
        return True
    except Exception as exc:
        if _no_room(exc):
            raise
        if isinstance(exc, urllib.error.HTTPError):
            _refused = str(exc.code)
        _note(f"Couldn't download {url}: {exc}")
        return False


def installed_commit() -> str:
    """The commit this copy was downloaded at (GitHub writes it into the ZIP), or "" for a developer's checkout."""
    try:
        for line in (ROOT / ".git_archival.txt").read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition(":")
            if name.strip() == "commit" and "$" not in value:
                return value.strip()
    except OSError:
        pass
    return ""


def stopped_as() -> str:
    """The version CloseDesk was when it stopped to update just now (``STOPPED_NOTE``), "" when it didn't say."""
    try:
        said = json.loads((VENV / STOPPED_NOTE).read_text(encoding="utf-8"))
        commit, at = str(said.get("commit") or ""), float(said.get("at") or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return ""
    return commit if commit and 0 <= time.time() - at < STOPPED_FRESH else ""


def forget_stopped() -> None:
    """``STOPPED_NOTE`` is for the one update that follows the stop: CloseDesk-Update, double-clicked after it because the
    new version doesn't open, looks for a newer one."""
    try:
        (VENV / STOPPED_NOTE).unlink()
    except OSError:
        pass


def _real_folder(path: Path) -> bool:
    return path.is_dir() and not path.is_symlink()


def _move(source: Path, target: Path) -> None:
    """Rename, or fail with everything where it was. (shutil.move copies a folder that can't be renamed and then deletes
    it file by file up to the one that is open: half of CloseDesk was gone.)"""
    for wait in HELD_WAITS:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(source, target)


def _put_file(new: Path, target: Path, kept: Path) -> None:
    """``new`` in ``target``'s place in one step, so there is a file at each moment; the one it replaces copied to
    ``kept`` first."""
    kept.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        part = kept.with_name(kept.name + ".part")
        shutil.copyfile(target, part)
        with part.open("rb+") as handle:
            os.fsync(handle.fileno())
        if not WINDOWS:  # still opened by a double-click, should this stop here. (Windows' "read-only" isn't passed on.)
            shutil.copymode(target, part)
            shutil.copymode(target, new)
        os.replace(part, kept)
    _over(new, target)


def _over(source: Path, target: Path) -> None:
    if WINDOWS and target.exists() and not target.stat().st_mode & stat.S_IWRITE:
        os.chmod(target, stat.S_IWRITE)  # Windows replaces no file marked read-only
    _move(source, target)


def _file_back(kept: Path, target: Path) -> None:
    """The file ``kept`` in its own place again. One that was never replaced (it was open) is left as it is there."""
    if not (target.is_file() and filecmp.cmp(kept, target, shallow=False)):
        _over(kept, target)


def _put_in_place(new: Path, previous: Path, added: list[Path]) -> None:
    """Every item of ``new`` into CloseDesk's folder, what it replaces into ``previous``. A folder goes as a whole; the
    scripts file by file, so that the launcher finds scripts/launch.py whenever this stops. ``added``: what is new here."""
    items = [item for item in new.iterdir() if item.name not in KEPT]
    for item in sorted(items, key=lambda item: (item.name == VERSION_FILE, item.name == "scripts", item.name)):
        target, kept = ROOT / item.name, previous / item.name
        there = target.exists() or target.is_symlink()
        if item.name == "scripts" and _real_folder(item) and _real_folder(target):
            for file in sorted(path for path in item.rglob("*") if path.is_file()):
                part = file.relative_to(item)
                if not (target / part).exists():
                    added.append(target / part)
                (target / part).parent.mkdir(parents=True, exist_ok=True)
                _put_file(file, target / part, kept / part)
            wanted = {path.relative_to(target).as_posix() for path in added if path.is_relative_to(target)}
            for file in sorted(path for path in target.rglob("*") if path.is_file() and "__pycache__" not in path.parts):
                part = file.relative_to(target)
                if not (kept / part).exists() and part.as_posix() not in wanted:  # not in the new version
                    (kept / part).parent.mkdir(parents=True, exist_ok=True)
                    _move(file, kept / part)
        elif _real_folder(item) or _real_folder(target):
            if there:
                _move(target, kept)
            else:
                added.append(target)
            _move(item, target)
        else:
            if not there:
                added.append(target)
            _put_file(item, target, kept)


def _put_back(previous: Path, aside: Path, added: tuple[Path, ...] | list[Path] = ()) -> dict[str, OSError]:
    """CloseDesk's files as they were before an update: what is in ``previous`` goes back, and what the update put there
    goes to ``aside``. Stopped or refused half way, it can be done again: a file leaves ``previous`` only for its own
    place. What couldn't go back yet, and why; none: the update is undone, and ``previous`` is gone."""
    failed: dict[str, OSError] = {}
    aside.mkdir(parents=True, exist_ok=True)
    for path in added:
        try:
            if path.exists() or path.is_symlink():
                _move(path, aside / f"added-{len(list(aside.iterdir()))}")
        except OSError:
            pass  # a file more than before does no harm
    for kept in sorted(previous.iterdir()):
        if kept.name == UNFINISHED or kept.name.endswith(".part"):
            continue
        target = ROOT / kept.name
        try:
            if kept.name == "scripts" and _real_folder(kept) and _real_folder(target):
                for file in sorted(path for path in kept.rglob("*") if path.is_file() and not path.name.endswith(".part")):
                    place = target / file.relative_to(kept)
                    place.parent.mkdir(parents=True, exist_ok=True)
                    _file_back(file, place)
            elif _real_folder(kept) or _real_folder(target):
                if target.exists() or target.is_symlink():
                    _move(target, aside / kept.name)
                _move(kept, target)
            else:
                _file_back(kept, target)
        except OSError as exc:
            failed[kept.name] = exc
    if not failed:
        try:
            (previous / UNFINISHED).unlink(missing_ok=True)
        except OSError as exc:
            return {previous.name: exc}
        shutil.rmtree(previous, ignore_errors=True)
    return failed


def _held(exc: OSError) -> str:
    """The file in CloseDesk's folder that is open in another program, which refused ``exc``: "docs/guide.pptx", or the
    folder it is in when the file can't be told. "" when it was refused for something else."""
    if not WINDOWS or not isinstance(exc, PermissionError):
        return ""  # a Mac and Linux move an open file as any other
    for name in filter(None, (exc.filename, exc.filename2)):
        path = Path(name)
        if path.is_relative_to(ROOT) and not path.relative_to(ROOT).parts[0].startswith((".update-", PREVIOUS)):
            break
    else:
        return ""
    if path.is_dir():
        for file in sorted(path.rglob("*"), key=lambda file: (file.name.startswith("~$"), str(file))):
            if file.is_file():
                try:
                    os.replace(file, file)  # onto itself: nothing changes, and Windows refuses it for a file that is open
                except OSError:
                    return str(file.relative_to(ROOT))
    return str(path.relative_to(ROOT))


def _why_not_in_place(exc: OSError) -> str:
    if _no_room(exc):
        return f"The update couldn't be put in place. {NO_ROOM}"
    held = _held(exc)
    if not held:
        return f"The update couldn't be put in place ({exc}). Close any other CloseDesk window, then try again."
    if (ROOT / held).is_dir():
        held = f"something in the {held} folder"
    return (f"The update couldn't be put in place: {held} is open in another program, or Windows doesn't let it be changed. "
            "Close it there, then update again.")


NOT_ALL_BACK = (
    "Not everything of the version before could be put back yet: {names}. Close the programs that have CloseDesk's files "
    "open, then open CloseDesk again: it puts the rest back by itself."
)


def _stopped_update() -> Path | None:
    """Where an update that was stopped half way keeps the files it replaced (the computer switched off, its window
    closed); None: there is none."""
    for folder in sorted(ROOT.glob(PREVIOUS + "*")):
        if (folder / UNFINISHED).is_file():
            return folder
    # An older CloseDesk's update says nothing in there: with its src moved away and no new one, it was stopped too.
    folder = ROOT / PREVIOUS
    if (folder / "src" / "controller_inbox").is_dir() and not (ROOT / "src" / "controller_inbox").is_dir():
        return folder
    return None


def undo_stopped_update(argv: list[str]) -> int | None:
    """An update that was stopped half way: CloseDesk's files are put back as they were before it, and that version's
    launch.py runs in this one's place. None: carry on here (there is none, or only something CloseDesk opens without
    couldn't go back yet)."""
    folder = _stopped_update()
    if folder is None:
        return None
    say("The last update was stopped before it was done: putting CloseDesk back as it was before it...")
    try:
        with tempfile.TemporaryDirectory(prefix=".update-", dir=ROOT, ignore_cleanup_errors=True) as tmp:
            failed = _put_back(folder, Path(tmp) / "aside")
    except OSError as exc:
        failed = {"src": exc}
    if failed:
        words = NOT_ALL_BACK.format(names=", ".join(_held(exc) or f"{name} ({exc})" for name, exc in failed.items()))
        if {"src", "scripts", "pyproject.toml"} & set(failed) or "--update" in argv:
            (tell if app_mode() else say)(words)
            _nothing_an_update_changes()
            return 1
        say(words)
        return None
    say("CloseDesk is the version it was before that update. To have the newest one, update it again.")
    return _start_again(argv)


# Where a file of the person's own goes before the .previous that holds it is deleted.
OWN_FILES = "kept from updates"
# What a Mac or Windows puts in folders by itself (besides a Mac's "._" files): nobody's own.
LEFT_BY_THE_COMPUTER = {".ds_store", "thumbs.db", "desktop.ini"}


def _keep_their_own(old: Path) -> bool:
    """A file a person saved in one of CloseDesk's folders went to ``old`` with an update. One CloseDesk has nothing by
    that name for, and that isn't program code, is moved out to ``OWN_FILES`` before ``old`` is deleted. False when one
    couldn't be: ``old`` isn't deleted then."""
    all_out = True
    for file in sorted(path for path in old.rglob("*") if path.is_file() and not path.is_symlink()):
        part = file.relative_to(old)
        code = part.parts[0] in ("src", "tests", ".github") or "__pycache__" in part.parts
        if code or file.suffix in (".py", ".pyc", ".part") or file.name == UNFINISHED or (ROOT / part).exists():
            continue
        if file.name.lower() in LEFT_BY_THE_COMPUTER or file.name.startswith("._"):
            continue
        place = ROOT / OWN_FILES / part
        for number in range(2, 100):
            if not place.exists():
                break
            place = place.with_name(f"{file.stem} ({number}){file.suffix}")
        try:
            place.parent.mkdir(parents=True, exist_ok=True)
            _move(file, place)
        except OSError:  # open in another program, a path too long for Windows: it stays where it is
            all_out = False
    return all_out


def _room_for_previous() -> Path:
    """An empty folder for the files an update replaces: ``.previous``, or one beside it when something in the one from
    before can't be deleted yet (a file that is open). What older ones left goes when it can."""
    for old in ROOT.glob(PREVIOUS + "*"):
        if _real_folder(old) and _keep_their_own(old):
            shutil.rmtree(old, ignore_errors=True)
    for number in range(1, 100):
        folder = ROOT / (PREVIOUS if number == 1 else f"{PREVIOUS}-{number}")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            continue
    raise OSError(f"the {PREVIOUS} folders can't be deleted")


def update(stopped: str = "") -> int:
    """Replace CloseDesk's own files with the newest ones, keeping the mail, the settings and the environment.
    The files replaced are kept in ``.previous`` until the next update. One that can't be put in place, a file of the
    folder being open in another program say, leaves CloseDesk as it was. ``stopped``: the version CloseDesk was when
    it stopped for this update; the folder already another one (CloseDesk-Update put it there meanwhile) is opened
    as it is."""
    if (ROOT / ".git").exists() and not os.environ.get("CLOSEDESK_UPDATE_URL"):
        say("This folder is a git checkout: update it with git (git pull), not with this.")
        return 1
    there = installed_commit()
    if stopped and there and there.lower() != stopped.lower():
        say(UPDATED_UNDER)
        return 0
    if cant_write():
        say(CANT_WRITE.format(folder=ROOT, home=Path.home()))
        return 1
    url = os.environ.get("CLOSEDESK_UPDATE_URL") or f"https://github.com/{REPO}/archive/refs/heads/{BRANCH}.zip"
    say("Looking for the newest CloseDesk...")
    try:
        (VENV / NEWEST_NOTE).unlink()
    except OSError:
        pass
    with tempfile.TemporaryDirectory(prefix=".update-", dir=ROOT, ignore_cleanup_errors=True) as tmp:
        _mark_update(folder=Path(tmp).name)  # removed with what the update leaves, if it is stopped
        archive = Path(tmp) / "closedesk.zip"
        if not _fetch(url, archive):
            if _refused:
                say(f"The update couldn't be downloaded: GitHub answered with an error ({_refused}), so the internet works "
                    "but the download isn't there just now. Nothing was changed; try again later.")
            else:
                say("The update couldn't be downloaded. Nothing was changed; try again when the internet is back.")
            return 1
        try:
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
                top = {name.split("/", 1)[0] for name in names if name.strip("/")}
                unsafe = [name for name in names if name.startswith(("/", "\\")) or ".." in Path(name).parts]
                if len(top) != 1 or unsafe:
                    raise ValueError("not a CloseDesk download")
                bundle.extractall(Path(tmp) / "new")
        except (zipfile.BadZipFile, zlib.error, ValueError) as exc:
            say(f"The download isn't a CloseDesk update ({exc}). Nothing was changed.")
            return 1
        except OSError as exc:  # this computer's doing (an antivirus, a path too long for Windows), not the download's
            if _no_room(exc):
                raise
            say(f"The update couldn't be unpacked in CloseDesk's folder ({exc}). Nothing was changed; try again. If it "
                "happens again, move the CloseDesk folder somewhere with a shorter path, such as your home folder.")
            return 1
        new = Path(tmp) / "new" / top.pop()
        try:
            name = tomllib.loads((new / "pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
        except (OSError, ValueError, KeyError):
            name = ""
        if name != "controller-inbox" or not (new / "scripts" / "launch.py").is_file():
            say("The download isn't a CloseDesk update. Nothing was changed.")
            return 1
        before = installed_commit()
        after = ""
        try:
            for line in (new / ".git_archival.txt").read_text(encoding="utf-8").splitlines():
                if line.startswith("commit:") and "$" not in line:
                    after = line.partition(":")[2].strip()
        except OSError:
            pass
        if before and before == after:
            say("CloseDesk is already the newest version.")
            try:
                (VENV / NEWEST_NOTE).write_text(before + "\n", encoding="utf-8")  # the next start: nothing went wrong
            except OSError:
                pass
            return 0
        added: list[Path] = []
        previous = None
        try:
            previous = _room_for_previous()
            (previous / UNFINISHED).write_text("CloseDesk is being updated: the files in here are the version before.\n", encoding="utf-8")
            _put_in_place(new, previous, added)
            _move(previous / UNFINISHED, Path(tmp) / UNFINISHED)
        except (OSError, KeyboardInterrupt) as exc:
            why = _why_not_in_place(exc) if isinstance(exc, OSError) else ""  # before the files move again
            failed = _put_back(previous, Path(tmp) / "aside", added) if previous is not None else {}
            if why:
                say(why)
            say("CloseDesk is as it was." if not failed else NOT_ALL_BACK.format(names=", ".join(_held(e) or n for n, e in failed.items())))
            if isinstance(exc, KeyboardInterrupt):
                raise
            return 1
    if os.name != "nt":
        for script in ("CloseDesk.command", "CloseDesk-Update.command", "scripts/overnight.sh", "scripts/install.sh"):
            try:
                (ROOT / script).chmod(0o755)
            except OSError:
                pass
    say(f"CloseDesk was updated. Your mail and settings are as they were; the files it replaced are in {previous.name}.")
    return 0


# ----------------------------------------------------------------------------------------------------------


_marked: dict = {}
# This run is the check after an update (``AFTER_UPDATE_ENV``, read once as it starts).
_after_update = False


def _me() -> str:
    """Who runs this, as a fingerprint: controller_inbox.version.whose()'s "user". An update's mark says whose it is."""
    if os.name != "nt":
        text = f"uid {os.getuid()}"
    else:
        import getpass

        try:
            name = getpass.getuser()
        except Exception:  # no name to be found
            name = os.environ.get("USERPROFILE", "")
        text = f"{os.environ.get('USERDOMAIN', '')}\\{name}".lower()
    return hashlib.sha256(f"closedesk\n{text}".encode("utf-8", "replace")).hexdigest()[:16]


def _mark_update(**more) -> None:
    """Say in CloseDesk's folder that an update runs (this program, since when, whose, and ``more``)."""
    _marked.setdefault("pid", os.getpid())
    _marked.setdefault("started", time.time())
    _marked.setdefault("user", _me())
    _marked.update(more)
    try:
        (ROOT / UPDATING_MARK).write_text(json.dumps(_marked), encoding="utf-8")
    except OSError:
        pass


def _end_update() -> None:
    try:
        said = json.loads((ROOT / UPDATING_MARK).read_text(encoding="utf-8"))
        if said.get("pid") == os.getpid():
            (ROOT / UPDATING_MARK).unlink()
    except (OSError, ValueError, AttributeError):
        pass
    _marked.clear()


def _alive(pid: int, started: float = 0.0, *, mine: bool = False) -> bool:
    """Whether the program ``pid`` that said at ``started`` it was updating still runs. One started after that isn't
    it: the computer gave the number to another program since (on a Mac or Linux the update becomes the check after
    it, which leaves the mark behind when it ends). ``mine``: this person's update, whose program they can always ask
    about: one they may not ask about is another program, given the number since."""
    if pid == os.getpid():
        return True
    if WINDOWS:
        return _windows_alive(pid, started, mine=mine)
    try:
        os.kill(pid, 0)  # asks, sends nothing
    except ProcessLookupError:
        return False
    except PermissionError:  # there, another user's: when it started says whether it is the update
        if mine:
            return False  # this person's update is theirs to ask about: another program has its number
    except OSError:
        return False
    began = _started_at(pid) if started else None
    return began is None or began <= started + 5


def _started_at(pid: int) -> float | None:
    """When the program ``pid`` started (seconds since 1970), as ps says (Mac, Linux); None when it can't be told."""
    try:
        done = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL,
            env={**os.environ, "LC_ALL": "C", "LANG": "C"},
        )
        text = " ".join(done.stdout.split())
        return time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")) if done.returncode == 0 and text else None
    except (OSError, ValueError, subprocess.SubprocessError, OverflowError):
        return None


def _windows_alive(pid: int, started: float, *, mine: bool = False) -> bool:
    """Windows: asked of Windows (os.kill would end the program). A program started after the update said it was
    running isn't it: Windows gave the number to another one since. Refused (a SYSTEM program, another person's), it
    isn't this person's update (``mine``), which they can always ask about: only another person's may be it."""
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5 and not mine  # access denied: there, a SYSTEM program or another user's
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:  # STILL_ACTIVE
            return False
        created, ended, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if started and kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in (created, ended, kernel, user))):
            when = ((created.dwHighDateTime << 32) | created.dwLowDateTime) / 1e7 - 11_644_473_600
            if when > started + 5:
                return False
        return True
    finally:
        kernel32.CloseHandle(handle)


def update_under_way() -> bool:
    """Whether an update runs in this folder now, from its start to the end of the check after it (it says so in
    ``UPDATING_MARK``). One whose program is gone (stopped: its window closed, the battery ran out) doesn't count, and
    the download it left goes with what it said."""
    mark = ROOT / UPDATING_MARK
    try:
        said = json.loads(mark.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        said = {}
    said = said if isinstance(said, dict) else {}
    try:
        pid, started = int(said.get("pid") or 0), float(said.get("started") or 0)
    except (TypeError, ValueError):
        pid, started = 0, 0.0
    # Whose update it was: this person's unless another person's mark says so (an older CloseDesk's doesn't say).
    mine = str(said.get("user") or _me()) == _me()
    # Older than an update takes (or from a clock since set back), it still counts while the set-up's lock is held: a
    # laptop that slept in the middle goes on with it.
    if pid and (0 <= time.time() - started < UPDATE_LONGEST or _locked_elsewhere()) and _alive(pid, started, mine=mine):
        return True
    left = Path(str(said.get("folder") or "")).name
    if left.startswith(".update-"):
        shutil.rmtree(ROOT / left, ignore_errors=True)
    try:
        mark.unlink()
    except OSError:
        pass
    return False


def wait_for_other_update(stopped: str = "") -> bool:
    """Update now, from CloseDesk a launcher started, while another update runs in the folder (CloseDesk-Update,
    double-clicked meanwhile): that one is waited for, not given up on. True when it did what Update now asked (this
    copy was updated, or it found this copy the newest already): the launcher opens CloseDesk again, as the page that
    asked says it will. False when it left CloseDesk as it was (its download failed, say): the update asked for runs
    then. ``update_under_way`` stops counting one older than ``UPDATE_LONGEST``, so this never waits for good.
    ``stopped``: the version CloseDesk was when it stopped (the folder's may be newer already: that update was
    nearly done), compared with the folder's once that update is done."""
    before = stopped or installed_commit()
    say(OTHER_UPDATE)
    while update_under_way():
        time.sleep(OTHER_UPDATE_EVERY)
    after = installed_commit()
    try:
        newest = (VENV / NEWEST_NOTE).read_text(encoding="utf-8").strip().lower()
    except OSError:
        newest = ""
    if not after or after.lower() != before.lower() or newest == after.lower():
        say(OTHER_DONE)
        return True
    say(OTHER_FAILED)
    return False


def app(args: list[str]) -> int:
    """``--app``: set up as every start does, silently, then open the CloseDesk window."""
    os.environ[APP_ENV] = "1"
    if APP_LOGS or sys.stdout is None:
        os.environ[APP_LOG_ENV] = str(app_log_path())
        use_app_log()
    say(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} CloseDesk opening (the app), in {ROOT}")
    if update_under_way():
        # The window was closed during an update, which finishes by itself: started now, CloseDesk would run from a
        # folder half replaced.
        tell(UPDATING_NOW)
        return 0
    for step in (only_one_sets_up, undo_stopped_update):
        started = step(["--app", *args])
        if started is not None:
            return started
    if not in_venv():
        return create_environment(["--app", *args])
    started = run_as_set_up(["--app", *args])
    if started is not None:
        return started
    code = ensure_packages()
    if code == REBUILD:
        say("CloseDesk's environment has to be made again: the double-click launcher does that, in its window.")
        open_launcher()
        return 0
    if code == CANT_WRITE_HERE:  # said already
        return 1
    if code:
        tell(f"CloseDesk couldn't install what it needs. {NO_ROOM}" if _installing_met_a_full_disk() else SETUP_FAILED.format(why=_why_install_failed(), log=LOG))
        return code
    # The window acts on CloseDesk's UPDATE exit code itself, so CloseDesk offers its Update button.
    os.environ["CLOSEDESK_LAUNCHER"] = "1"
    _say_new_environment()
    return _after_window(_open_window(args))


def _say_new_environment() -> None:
    """Tell the CloseDesk this starts whether its environment was just set up (``NEW_ENVIRONMENT_ENV``)."""
    if _new_environment:
        os.environ[NEW_ENVIRONMENT_ENV] = "1"


def _after_window(code: int) -> int:
    """The window's process has ended (Windows: it ran beside this one). With an error it didn't explain itself (it
    ended before it could: a part of Python that won't load, say), the person is told, or they would see nothing at
    all."""
    if code not in (0, SAID, 130):
        say(f"The CloseDesk window's program ended with exit code {code}.")
        if not os.environ.get(SMOKE_ENV):
            launcher = "CloseDesk.bat" if WINDOWS else "CloseDesk.command"
            tell(CANT_OPEN.format(log=shown(app_log_path()), launcher=launcher))
    return code


def _open_window(args: list[str]) -> int:
    window = ["-m", "controller_inbox", "app", *args]
    opened = opened_from() if sys.platform == "darwin" else None
    if opened is not None:
        remember_opened_from(opened)
    linked = linked_python()
    os.environ.pop(APP_BUNDLE_ENV, None)  # for this start only
    if linked is not None and not _runs_as_app(linked):
        say(f"Python started as CloseDesk.app ({linked}) didn't find CloseDesk: the Dock shows the window as Python's.")
        linked = None
    if linked is not None:
        say(f"The window opens as CloseDesk.app ({linked}).")
        # As python3.x tells the program it starts: this environment is the one to run.
        os.environ["__PYVENV_LAUNCHER__"] = str(venv_python())
        # And where it was started from, said outright: macOS reads this before the path itself, so the Dock says
        # CloseDesk however the link is resolved. (The window doesn't pass it on to what it starts.)
        os.environ[MAC_APP_PATH] = str(linked)
        try:
            return _hand_over([str(linked), *window])
        except OSError as exc:
            say(f"Python couldn't be started as CloseDesk.app ({exc}): the Dock shows the window as Python's.")
            os.environ.pop("__PYVENV_LAUNCHER__", None)
            os.environ.pop(MAC_APP_PATH, None)
    return _hand_over([str(app_python()), *window])


def start(argv: list[str]) -> int:
    """``main``, and what the launcher's window adds to it: with ``SAID_WHAT_TO_DO`` nothing. (Only for an ordinary start:
    the launchers suggest an update after no other.)"""
    code = main(argv)
    return SAID_WHAT_TO_DO if code == 1 and _said_what_to_do and not argv else code


def main(argv: list[str]) -> int:
    args = list(argv)
    if args[:1] == ["--whose-environment"]:  # asked by a launcher, before it removes .venv: nothing else is done
        if not another_persons_environment():
            return 0
        say()
        say(OTHERS_SET_UP)
        return OTHERS_ENVIRONMENT
    if args[:1] == ["--fetch-add-on"]:
        return fetch_add_ons(*args[1:]) if len(args) == 3 else 1
    # Only this launch.py's own set-up says the environment is new, never what started it.
    os.environ.pop(NEW_ENVIRONMENT_ENV, None)
    global _new_environment
    _new_environment = False
    if "--app" in args:
        args.remove("--app")
        return app(args)
    if app_mode() and os.environ.get(APP_LOG_ENV) and (WINDOWS or sys.stdout is None):
        # Started by the CloseDesk window (the update, its check) with the app's log as its output: opened again here,
        # for adding at its end (Windows passes on the file, not the way it was opened: written as passed on, it
        # would write over another CloseDesk window's lines).
        use_app_log(rotate=False)
    if "--update" in args:
        args.remove("--update")
        stopped = stopped_as()  # the version CloseDesk was when it stopped for this update
        while update_under_way():  # another update (the window's, carrying on after it closed): not two at once
            if os.environ.get(REOPEN_ENV) != "1":
                say(UPDATING_NOW)
                return UPDATE_UNDER_WAY
            if wait_for_other_update(stopped):
                forget_stopped()
                return 0
        for step in (only_one_sets_up, undo_stopped_update):  # before the mark, which the run after either would heed
            started = step(["--update", *args])
            if started is not None:
                return started
        _mark_update()
        forget_stopped()
        try:
            code = update(stopped)
            if code:
                return code
            # The newest launch.py checks the newest set-up (this one is the old file, already in memory). (Outside
            # Windows it takes this program's place, and what it said about the update with it: stale once it ends.)
            os.environ[AFTER_UPDATE_ENV] = "1"
            return _hand_over([sys.executable, str(Path(__file__).resolve()), "--check", *args])
        except OSError as exc:
            if not _no_room(exc):
                raise
            say(f"The update couldn't be downloaded, and nothing was changed. {NO_ROOM}")
            return 1
        finally:
            os.environ.pop(AFTER_UPDATE_ENV, None)
            _end_update()
    global _after_update
    _after_update = os.environ.pop(AFTER_UPDATE_ENV, "") == "1"
    if not _after_update and update_under_way():
        # An update runs (the window's, which carries on after the window is closed): started now, CloseDesk would
        # run from a folder being replaced. Said in the launcher's window, which stays open on it.
        say(UPDATING_NOW)
        return UPDATE_UNDER_WAY
    for step in (only_one_sets_up, undo_stopped_update):
        started = step(args)
        if started is not None:
            return started
    if not in_venv():
        return create_environment(args)
    started = run_as_set_up(args)
    if started is not None:
        return started
    code = ensure_packages()
    if code:
        return 1 if code == CANT_WRITE_HERE else code
    module = [sys.executable, "-m", "controller_inbox"]
    if "--check" in args:
        return _hand_over([*module, "doctor"])
    if "--shortcut" in args:
        return _hand_over([*module, "shortcut"])
    if "--command" in args:
        at = args.index("--command")
        return _hand_over([*module, *args[at + 1 :]])
    # The launcher acts on CloseDesk's UPDATE exit code: CloseDesk offers its Update button only when one started it.
    os.environ["CLOSEDESK_LAUNCHER"] = "1"
    _say_new_environment()
    if _new_environment:
        say("Opening CloseDesk. The first time takes a few seconds longer.")
    return _hand_over([*module, "run", *args])


if __name__ == "__main__":
    try:
        sys.exit(start(sys.argv[1:]))
    except KeyboardInterrupt:  # Ctrl+C while it sets up or updates: the next start does what is left
        say("\nStopped.")
        sys.exit(130)
