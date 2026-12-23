"""Two computers and one CloseDesk folder (a network share, or a folder OneDrive, Dropbox, iCloud or Google Drive
keeps the same on both). The database can lose mail or be damaged that way, so:

- ``place_warning``: said when the folder is in a synced folder or on a network drive.
- ``Mark``: while CloseDesk works on a data folder, a small file there says which computer it is, written again every
  few seconds. ``held_elsewhere``: another computer's mark that is still being written means it has CloseDesk open now.

Clocks are never compared: two computers' clocks can disagree by hours. A mark is live only if it is seen to change.
One left by a crash, a power cut or a computer asleep stands still, and locks nobody out. A computer that wakes and
finds another has been at the folder says so on its pages (``Mark.other``).

Nothing of the user's is ever moved or removed; the mark is CloseDesk's own file.
"""

from __future__ import annotations

import json
import ntpath
import os
import posixpath
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from controller_inbox.patterns import when_used

MARK_NAME = "closedesk-open.json"
BEAT = 5.0  # seconds between writes of the mark
WATCH = 16.0  # how long another computer's mark is watched: three writes of it
POLL = 0.5
QUIET = 6  # writes of our own in a row, the other's mark not seen, before it is taken to be gone


# --- which computer --------------------------------------------------------------------------------------------------


def computer_name() -> str:
    return socket.gethostname().strip() or "another computer"


def _short(name: str) -> str:
    return name.split(".")[0].casefold()


def computer_id() -> str:
    """A number for this computer, kept in the person's own folder (not the shared one): a Mac's name can change with
    the network it is on. "" when it can't be kept."""
    from controller_inbox import shortcut  # here: it loads the window, which loads this

    path = shortcut.user_dir() / "computer-id"
    try:
        found = path.read_text(encoding="utf-8").strip()
        if found:
            return found
    except (OSError, UnicodeError):
        pass
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and not path.read_bytes().strip():
            path.unlink()  # left empty by a power cut: it is made again
        with open(path, "x", encoding="utf-8") as handle:
            handle.write(secrets.token_hex(12))
        return path.read_text(encoding="utf-8").strip()
    except FileExistsError:  # made a moment ago, by another CloseDesk here
        try:
            return path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return ""
    except OSError:
        return ""


def hardware() -> int:
    """The number of this computer's network card, or 0 when none can be read (Python then makes one up)."""
    node = uuid.getnode()
    return 0 if (node >> 40) & 1 else node


def _mine(mark: dict) -> bool:
    """Whether this computer wrote ``mark``. Two computers can have one name ("Mac"), and one can be set up as a copy of
    another, so its name or its number alone isn't enough when the network cards differ."""
    ours = computer_id()
    same_number = bool(ours and mark.get("id") == ours)
    same_name = _short(str(mark.get("computer", ""))) == _short(computer_name())
    card, theirs = hardware(), mark.get("card")
    known = bool(card and theirs)
    if same_name:
        return same_number or not known or card == theirs
    return same_number and (not known or card == theirs)  # renamed


# --- the mark --------------------------------------------------------------------------------------------------------


def read_mark(data_dir: Path) -> dict | None:
    try:
        found = json.loads((Path(data_dir) / MARK_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return found if isinstance(found, dict) and found.get("computer") else None


def held_elsewhere(data_dir: Path, *, sleep=time.sleep, clock=time.monotonic, on_wait=None) -> str:
    """The name of another computer that has CloseDesk open on ``data_dir`` now, or "". Answers at once unless another
    computer's mark is there, which is then watched for up to ``WATCH`` seconds."""
    first = read_mark(data_dir)
    if first is None and (Path(data_dir) / MARK_NAME).exists():
        sleep(POLL)  # met as it was being written
        first = read_mark(data_dir)
    if first is None or _mine(first):
        return ""
    if on_wait:
        on_wait(str(first["computer"]))
    start = clock()
    while clock() - start < WATCH:
        sleep(POLL)
        now = read_mark(data_dir)
        if now is None:
            if not (Path(data_dir) / MARK_NAME).exists():
                return ""  # closed meanwhile
            continue  # half written
        if not _mine(now) and (now.get("run"), now.get("beat")) != (first.get("run"), first.get("beat")):
            return str(now["computer"])
    return ""


def take_over(data_dir: Path) -> None:
    """Once another computer's mark has been found to stand still: ours in its place, so the CloseDesk started next
    doesn't watch it all over again."""
    found = read_mark(data_dir)
    if found is not None and not _mine(found):
        mark = Mark(data_dir)
        mark._left = True  # nobody keeps this one fresh: the CloseDesk started next takes it away as it closes
        mark.beat()


def refusal(name: str) -> str:
    return (
        f"CloseDesk is open on another computer ({name}), using this same folder. Only one computer can have it open "
        f"at a time, or mail can be lost. Close CloseDesk on {name} (its window, or the black window it runs in), then "
        f"open it here again. If {name} is off or asleep, or CloseDesk has stopped there, just open CloseDesk again here."
    )


def opened_elsewhere(name: str) -> str:
    return (
        f"Another computer ({name}) has opened CloseDesk's folder while it is open here. Close CloseDesk on one of the "
        "two now, or mail can be lost."
    )


class Mark:
    """This CloseDesk's mark on a data folder, kept fresh until ``stop``. A folder that can't be written has none."""

    def __init__(self, data_dir: Path) -> None:
        self.path = Path(data_dir) / MARK_NAME
        self.run = secrets.token_hex(8)
        self.other = ""  # another computer seen writing here since this one started
        self._count = 0
        self._quiet = 0
        self._beside = False  # whether a mark of this computer's was there first: another CloseDesk here may be open
        self._left = False
        self._over = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    def _write(self) -> None:
        self._count += 1
        said = {"computer": computer_name(), "id": computer_id(), "card": hardware(), "run": self.run, "beat": self._count, "time": time.time()}
        if self._left:
            said["left"] = True
        try:
            self.path.write_text(json.dumps(said), encoding="utf-8")
        except OSError:
            pass

    def beat(self) -> None:
        with self._lock:
            if self._over.is_set():
                return
            found = read_mark(self.path.parent)
            if not self._count:  # the first takes the place of what is there
                self._beside = found is not None and _mine(found) and not found.get("left")
                found = None
            if found is not None and not _mine(found):
                if not self.other:
                    print(opened_elsewhere(str(found["computer"])), file=sys.stderr, flush=True)
                self.other, self._quiet = str(found["computer"]), 0
            elif found is not None and self.other:
                self._quiet += 1
                if self._quiet >= QUIET:
                    self.other = ""
            self._write()

    def start(self) -> "Mark":
        self.beat()

        def keep() -> None:
            while not self._over.wait(BEAT):
                self.beat()

        self._thread = threading.Thread(target=keep, name="open-mark", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        with self._lock:
            self._over.set()
            found = read_mark(self.path.parent)
            # Left where it was here before we were: the one still open here would be unmarked until its next write.
            # (With none open it stands still, and locks nobody out.)
            if not self._beside and found is not None and found.get("run") == self.run:
                try:
                    self.path.unlink()
                except OSError:
                    pass


# --- where the folder is ---------------------------------------------------------------------------------------------

_SERVICES = (
    ("OneDrive", when_used(r"onedrive(personal)?( - .+)?", re.I)),
    ("Dropbox", when_used(r"dropbox( \(.+\))?", re.I)),
    ("Google Drive", when_used(r"google ?drive", re.I)),
    ("iCloud Drive", when_used(r"iclouddrive|icloud drive", re.I)),
)
_NETWORK_TYPES = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "afpfs", "webdav", "davfs", "fuse.sshfs"}


def place_warning(folder, *, what: str = "CloseDesk's folder", platform: str = "", env=None, home=None, mounts: str | None = None, drive_type=None) -> str:
    """What to say when ``folder`` is in a synced folder or on a network drive, or "" when it is on this computer."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    windows = platform == "win32"
    paths = ntpath if windows else posixpath
    given = str(folder)
    if windows and given.startswith("\\\\?\\"):
        given = "\\\\" + given[8:] if given[4:8].upper() == "UNC\\" else given[4:]
    if platform == sys.platform:
        given = os.path.realpath(given)
    full = paths.normpath(given)
    home = paths.normpath(str(home if home is not None else Path.home()))
    service = _synced(full, windows, env, home)
    if service:
        where = f"is in {service} ({full})"
        risk = f"{service}, or another computer it shares the folder with,"
    elif _on_network(full, platform, mounts, drive_type):
        where = f"is on a network drive ({full})"
        risk = "Another computer, or a dropped connection,"
    else:
        return ""
    return (
        f"{what} {where}. {risk} can change or damage its database while CloseDesk is using it, and mail can be lost. "
        "Close CloseDesk, then move its whole folder to one that stays on this computer only, and open it from there."
    )


def _synced(full: str, windows: bool, env, home: str) -> str:
    paths = ntpath if windows else posixpath
    fold = str.casefold if windows else str

    def inside(root: str) -> bool:
        root = fold(paths.normpath(root)).rstrip("/\\")
        return bool(root) and (fold(full) == root or fold(full).startswith(root + paths.sep))

    for name in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        if env.get(name) and inside(env[name]):
            return "OneDrive"
    for root in _dropbox_roots(windows, env, home):
        if inside(root):
            return "Dropbox"
    parts = [part for part in re.split(r"[\\/]+" if windows else r"/+", full) if part]
    lower = [part.casefold() for part in parts]
    for i in range(len(parts) - 1):
        if lower[i] == "library" and lower[i + 1] == "mobile documents":
            return "iCloud Drive"
        if lower[i] == "library" and lower[i + 1] == "cloudstorage" and i + 2 < len(parts):
            kind = lower[i + 2].replace(" ", "")
            return next((name for name, _ in _SERVICES if kind.startswith(name.split()[0].casefold())), "a synced folder")
    # Google Drive for desktop on Windows is a drive of its own, with these folders at its top.
    if windows and len(parts) > 1 and lower[0] != "c:" and lower[1] in ("my drive", "shared drives"):
        return "Google Drive"
    # By its name only where these services put their folder: straight in a person's own folder.
    own = [part.casefold() for part in re.split(r"[\\/]+", home) if part]
    for i, part in enumerate(parts):
        if lower[:i] == own or (i >= 2 and lower[i - 2] in ("users", "home")):
            for name, pattern in _SERVICES:
                if pattern.fullmatch(part):
                    return name
    return ""


def _dropbox_roots(windows: bool, env, home: str) -> list[str]:
    """Where Dropbox says its folders are: it keeps them in a note of its own, wherever they were moved to."""
    notes = [os.path.join(home, ".dropbox", "info.json")]
    notes += [os.path.join(env[name], "Dropbox", "info.json") for name in ("APPDATA", "LOCALAPPDATA") if windows and env.get(name)]
    roots: list[str] = []
    for note in notes:
        try:
            said = json.loads(Path(note).read_text(encoding="utf-8"))
            roots += [str(one["path"]) for one in said.values() if isinstance(one, dict) and one.get("path")]
        except (OSError, ValueError, AttributeError):
            continue
    return roots


def _on_network(full: str, platform: str, mounts: str | None, drive_type) -> bool:
    if platform == "win32":
        if full.startswith("\\\\"):
            return True
        drive = ntpath.splitdrive(full)[0]
        if not drive:
            return False
        try:
            if drive_type is None:
                import ctypes

                drive_type = ctypes.windll.kernel32.GetDriveTypeW
            return drive_type(drive + "\\") == 4  # DRIVE_REMOTE
        except (AttributeError, OSError):
            return False
    if mounts is None:
        mounts = _mounts(platform)
    best, kind = "", ""
    for line in mounts.splitlines():
        if platform == "darwin":
            found = re.match(r".+? on (.+) \(([\w.]+)", line)
            point, fstype = (found[1], found[2]) if found else ("", "")
        else:
            fields = line.split()
            point, fstype = (fields[1], fields[2]) if len(fields) > 2 else ("", "")
            point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), point)
        if point and len(point) >= len(best) and (full == point or full.startswith(point.rstrip("/") + "/")):
            best, kind = point, fstype
    return kind in _NETWORK_TYPES


def _mounts(platform: str) -> str:
    try:
        if platform == "darwin":
            return subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL).stdout
        return Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def warnings(settings) -> list[str]:
    """What to say of where CloseDesk's folder and its data folder are."""
    from controller_inbox import version

    said = place_warning(version.ROOT, what="CloseDesk's folder") if (Path(version.ROOT) / "scripts" / "launch.py").is_file() else ""
    data = place_warning(settings.data_dir, what="CloseDesk's data folder")
    program_in_it = said and Path(settings.data_dir).resolve().is_relative_to(Path(version.ROOT).resolve())
    return [one for one in (said, "" if program_in_it else data) if one]
